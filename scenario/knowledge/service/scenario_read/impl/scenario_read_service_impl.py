"""实现场景客观知识只读查询服务（含确定性检索排序、时间锁复权切片与原件路径校验）。"""

from __future__ import annotations

from datetime import date
import logging
from pathlib import Path

from rapidfuzz import fuzz

from scenario.common.enums import MarketRegion, PriceAdjustmentMode, RateSeriesType
from scenario.common.errors import (
    MarketIndexNotFoundError,
    ScenarioDataIntegrityError,
    SecurityNotFoundError,
)
from scenario.common.index import (
    CompanyIndex,
    MarketIndexId,
    MarketIndexIndex,
    SecurityIndex,
)
from scenario.knowledge.service.scenario_read.dto.market_macro_dto import (
    CnGovBondYieldInfo,
    CnLprInfo,
    CnMarginInfo,
    CnTwoMarketTurnoverInfo,
    DxyBarInfo,
    FxRateInfo,
    GetIndexPricesParam,
    GetIndexValuationParam,
    GetMacroFxParam,
    GetMacroRatesParam,
    GetMarketFlowsParam,
    GetSecurityCapitalMetricsParam,
    HsgtFlowInfo,
    IndexValuationDetail,
    MacroFxDetail,
    MacroRatesDetail,
    MarketFlowsDetail,
    MarketIndexInfo,
    MarketIndexSeriesDetail,
    SecurityCapitalMetricsDetail,
    UsFedEffrInfo,
    UsTreasuryYieldInfo,
)
from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    AnnouncementListDetail,
    CompanyDetail,
    CompanyInfo,
    CorporateActionListDetail,
    FinancialReportListDetail,
    GetMarketPricesParam,
    ListAnnouncementsParam,
    ListCorporateActionsParam,
    ListFinancialReportsParam,
    MarketPriceSeriesDetail,
    ResolveCompanyParam,
    _project_company_names,
)
from scenario.knowledge.storage.announcement_repository import AnnouncementRepository
from scenario.knowledge.storage.company_repository import CompanyRepository
from scenario.knowledge.storage.financial_report_repository import (
    FinancialReportRepository,
)
from scenario.knowledge.storage.impl.local_file.macro_data_repository_impl import (
    LocalMacroDataRepository,
)
from scenario.knowledge.storage.impl.local_file.market_benchmark_repository_impl import (
    LocalMarketBenchmarkRepository,
)
from scenario.knowledge.storage.macro_data_repository import MacroDataRepository
from scenario.knowledge.storage.market_benchmark_repository import (
    MarketBenchmarkRepository,
)
from scenario.knowledge.storage.market_data_repository import MarketDataRepository
from scenario.schema.adjustment import (
    aggregate_price_bars,
    compute_adjusted_daily_bars,
)
from scenario.schema.entity.announcement_entity import AnnouncementEntity
from scenario.schema.entity.company_entity import CompanyEntity, SecurityEntity
from scenario.schema.entity.financial_report_entity import FinancialReportFilingEntity
from scenario.schema.entity.market_benchmark_entity import MarketIndexMetaEntity
from scenario.schema.metrics import (
    aggregate_index_bars,
    compute_cn_two_market_turnover,
    compute_index_valuation_summary,
    compute_security_daily_metrics,
)

logger = logging.getLogger("scenario.knowledge.service.scenario_read")


def _score_company_match(
    company: CompanyEntity,
    query: str,
    *,
    as_of: date | None = None,
) -> float:
    """按确定性优先级计算单个公司实体对检索关键词的匹配得分（支持 CRSP 历史切片与 `as_of` 时间锁）。

    优先级依次为：精确证券标识/代码（100）> 去前导零数字代码匹配（95）>
    精确简称/别名匹配（90）> 简称/别名/发行人全称子串匹配（70~80）> 轻度模糊兜底（50~69）。

    :param company: 候选公司聚合根实体。
    :param query: 已去除首尾空白的检索关键词。
    :param as_of: 可选时间锁截止日；传入时仅匹配截至该日已生效的证券代码与名称切片。
    :returns: 大于 0 表示命中，0 表示不匹配。
    """
    q_lower = query.lower()
    q_upper = query.upper()
    q_is_digits = query.isdigit()

    # 1. 证券唯一标识或精确证券代码命中优先级最高（包含同板块历史改号切片）
    candidate_coords = []
    history_names: list[str] = []
    future_only_names: set[str] = set()
    visible_hist_names: set[str] = set()

    for sec in company.securities:
        if as_of is None:
            candidate_coords.append(sec.coord)
            for entry in sec.listing_history:
                candidate_coords.append(entry.coord)
                history_names.append(entry.short_name)
        else:
            vis = sec.visible_history_on(as_of)
            if vis:
                for entry in vis:
                    candidate_coords.append(entry.coord)
                    history_names.append(entry.short_name)
                    visible_hist_names.add(entry.short_name)
            else:
                candidate_coords.append(sec.coord)
            for entry in sec.listing_history:
                if not entry.is_visible_on(as_of):
                    future_only_names.add(entry.short_name)

    only_future = future_only_names - visible_hist_names

    for coord in candidate_coords:
        sec_id_upper = coord.get_security_id().upper()
        code_upper = coord.code.upper()
        if q_upper in (sec_id_upper, code_upper):
            return 100.0
        if q_is_digits and coord.code.isdigit() and int(coord.code) == int(query):
            return 95.0

    # 2. 标准简称、历史切片简称或已登记别名精确匹配（在 as_of 下屏蔽仅属未来的新名）
    filtered_aliases = [
        alias
        for alias in company.aliases
        if as_of is None
        or (alias not in only_future and not any(fn and fn in alias for fn in only_future))
    ]
    names = [
        *(n for n in (company.canonical_name,) if as_of is None or n not in only_future),
        *filtered_aliases,
        *history_names,
    ]
    for name in names:
        if name.lower() == q_lower:
            return 90.0

    # 3. 简称、别名、发行人全称或证券标识子串包含匹配
    all_texts = [*names, *(sec.issuer_name for sec in company.securities)]
    best_substring = 0.0
    for text in all_texts:
        text_lower = text.lower()
        if q_lower in text_lower:
            prefix_bonus = 5.0 if text_lower.startswith(q_lower) else 0.0
            compact_bonus = min(5.0, (len(q_lower) / max(len(text_lower), 1)) * 5.0)
            best_substring = max(best_substring, 70.0 + prefix_bonus + compact_bonus)
    if best_substring > 0.0:
        return best_substring

    # 4. 长度不少于 2 时启用 rapidfuzz 轻度容错兜底，避免短字母或单字产生噪声误召回
    if len(q_lower) >= 2 and not q_is_digits:
        best_fuzzy = 0.0
        for text in all_texts:
            ratio = float(fuzz.WRatio(q_lower, text.lower()))
            if ratio >= 75.0:
                best_fuzzy = max(best_fuzzy, 50.0 + (ratio - 75.0) * 0.7)
        return best_fuzzy

    return 0.0


class ScenarioReadServiceImpl:
    """基于同步只读仓储与纯领域复权计算引擎的场景客观知识异步查询服务实现。"""

    def __init__(
        self,
        company_repo: CompanyRepository,
        market_repo: MarketDataRepository,
        report_repo: FinancialReportRepository,
        announcement_repo: AnnouncementRepository,
        *,
        workspace_root: Path,
        benchmark_repo: MarketBenchmarkRepository | None = None,
        macro_repo: MacroDataRepository | None = None,
    ) -> None:
        """装配六套同步只读仓储与受控工作区根目录（市场与宏观仓储缺省时按工作区默认路径自动装配）。

        :param company_repo: 公司与上市证券总表仓储。
        :param market_repo: 单市场日线行情、股本变动与除权除息仓储。
        :param report_repo: 单市场官方财报原件目录与路径解析仓储。
        :param announcement_repo: 单市场官方其他法定公告目录与路径解析仓储。
        :param workspace_root: 本地工作区根目录，用于生成相对工作区的受控 PDF 路径及默认仓储路径。
        :param benchmark_repo: 可选非公司市场基准仓储（宽基指数/估值/两融/沪深港通）。
        :param macro_repo: 可选宏观金融基准仓储（利率/汇率/DXY）。
        """
        #: 公司与上市证券总表只读仓储。
        self._company_repo = company_repo
        #: 行情、股本与除权事件只读仓储。
        self._market_repo = market_repo
        #: 官方财报原件目录与路径校验只读仓储。
        self._report_repo = report_repo
        #: 官方其他法定公告目录与路径校验只读仓储。
        self._announcement_repo = announcement_repo
        #: 已解析的本地工作区根目录绝对路径。
        self._workspace_root = workspace_root.resolve()
        default_scenario_root = self._workspace_root / "data" / "scenario"
        #: 宽基指数与全市场资金面只读仓储。
        self._benchmark_repo: MarketBenchmarkRepository = (
            benchmark_repo
            if benchmark_repo is not None
            else LocalMarketBenchmarkRepository(default_scenario_root)
        )
        #: 基准利率与汇率/美元指数只读仓储。
        self._macro_repo: MacroDataRepository = (
            macro_repo
            if macro_repo is not None
            else LocalMacroDataRepository(default_scenario_root)
        )

    def _resolve_registered_index(
        self,
        index: MarketIndexIndex,
    ) -> MarketIndexMetaEntity:
        """按宽基指数身份索引反查并校验已登记的指数元数据实体。

        :param index: 目标宽基指数身份索引。
        :returns: 已登记的宽基指数元数据实体。
        :raises MarketIndexNotFoundError: 指数未在 `market/indices.json` 中登记。
        """
        meta = self._benchmark_repo.get_index_meta(index)
        if meta is None:
            raise MarketIndexNotFoundError(
                f"宽基指数未在市场指数总表中登记：{index.get_index_id()}",
            )
        return meta

    def _resolve_registered_security(
        self,
        security: SecurityIndex,
    ) -> tuple[CompanyEntity, SecurityEntity]:
        """根据证券坐标反查并校验所属已登记公司及上市证券实体。

        :param security: 目标上市证券身份索引。
        :returns: `(公司聚合根, 匹配上市证券实体)` 二元组。
        :raises SecurityNotFoundError: 证券未在场景公司总表中登记。
        :raises ScenarioDataIntegrityError: 公司总表返回的实体内部缺少对应证券项。
        """
        coord = security.get_security_coord()
        company = self._company_repo.get_company_by_security(security)
        if company is None:
            raise SecurityNotFoundError(
                f"证券未在场景公司总表中登记：{coord.get_security_id()}",
            )
        sec_entity = company.get_security(security)
        if sec_entity is None:
            raise ScenarioDataIntegrityError(
                f"公司 {company.company_id} 总表记录与索引证券 {coord.get_security_id()} 不一致",
            )
        return company, sec_entity

    async def resolve_company(self, param: ResolveCompanyParam) -> list[CompanyInfo]:
        """按名称、别名、全称或证券代码检索已登记公司，并按确定性优先级排序。

        :param param: 检索关键词、返回上限与可选 `as_of` 时间锁参数。
        :returns: 匹配的公司精简信息列表；无命中返回空列表。
        """
        companies = self._company_repo.list_companies()
        scored: list[tuple[float, int, CompanyEntity]] = []
        for company in companies:
            score = _score_company_match(company, param.query, as_of=param.as_of)
            if score > 0.0:
                scored.append((score, company.company_id, company))
        scored.sort(key=lambda item: (-item[0], item[1]))
        matched = [
            CompanyInfo.from_entity(company, as_of=param.as_of)
            for _, _, company in scored[: param.limit]
        ]
        logger.info(
            "resolve_company query=%r as_of=%s total=%d matched=%d",
            param.query,
            param.as_of,
            len(companies),
            len(matched),
        )
        return matched

    async def get_company(
        self,
        company: CompanyIndex,
        *,
        as_of: date | None = None,
    ) -> CompanyDetail | None:
        """按公司整数索引查询完整登记详情。

        :param company: 公司身份索引。
        :param as_of: 可选时间锁截止日；传入时按该日生效的历史切片投影名称与证券代码。
        :returns: 公司完整详情；未登记时返回 None。
        """
        entity = self._company_repo.get_company(company)
        if entity is None:
            return None
        return CompanyDetail.from_entity(entity, as_of=as_of)

    async def list_companies(
        self,
        *,
        as_of: date | None = None,
    ) -> list[CompanyInfo]:
        """按 `company_id` 升序返回全部已登记公司精简列表。

        :param as_of: 可选时间锁截止日；传入时按该日生效的历史切片投影名称与证券代码。
        :returns: 已登记公司精简信息列表。
        """
        companies = self._company_repo.list_companies()
        logger.info("list_companies as_of=%s count=%d", as_of, len(companies))
        return [CompanyInfo.from_entity(company, as_of=as_of) for company in companies]

    async def get_market_prices(
        self,
        security: SecurityIndex,
        param: GetMarketPricesParam,
    ) -> MarketPriceSeriesDetail:
        """在强制 `as_of` 时间锁下执行日线读取、零泄露复权折算与周/月线聚合。

        计算前复权与后复权时，会先读取截至 `as_of` 的完整前置历史日线以保证除权前收盘价与后复权上市首日锚点
        不因 `start_date` 切片而发生漂移，计算完成后再按 `start_date` 切片与周期聚合。

        :param security: 目标上市证券身份索引。
        :param param: 行情查询业务入参。
        :returns: 行情序列查询详情 DTO。
        :raises SecurityNotFoundError: 证券未登记。
        :raises InvalidTimeWindowError: 复权基准价格异常。
        :raises ScenarioDataIntegrityError: 底层行情或除权文件损坏。
        """
        company, sec_entity = self._resolve_registered_security(security)

        if param.adjustment is PriceAdjustmentMode.NONE:
            raw_bars = self._market_repo.list_daily_bars(
                company,
                sec_entity,
                start_date=param.start_date,
                end_date=param.as_of,
            )
            computed_daily = compute_adjusted_daily_bars(
                raw_bars,
                actions=(),
                as_of=param.as_of,
                mode=PriceAdjustmentMode.NONE,
            )
        else:
            # 复权计算必须基于截至 as_of 的完整历史日线，避免 start_date 切片导致后复权基准或除权前收盘价丢失。
            raw_bars = self._market_repo.list_daily_bars(
                company,
                sec_entity,
                start_date=None,
                end_date=param.as_of,
            )
            schedule = self._market_repo.get_corporate_actions(company, sec_entity)
            actions = schedule.events if schedule is not None else ()
            computed_daily = compute_adjusted_daily_bars(
                raw_bars,
                actions,
                as_of=param.as_of,
                mode=param.adjustment,
            )
            if param.start_date is not None:
                computed_daily = [
                    bar for bar in computed_daily if bar.trade_date >= param.start_date
                ]

        aggregated = aggregate_price_bars(computed_daily, period=param.period)
        if param.limit is not None and len(aggregated) > param.limit:
            aggregated = aggregated[-param.limit :]

        logger.info(
            "get_market_prices security_id=%s as_of=%s adj=%s period=%s bars=%d",
            sec_entity.coord.get_security_id(),
            param.as_of,
            param.adjustment.value,
            param.period.value,
            len(aggregated),
        )
        return MarketPriceSeriesDetail.from_entity(
            company,
            sec_entity,
            aggregated,
            as_of=param.as_of,
            adjustment=param.adjustment,
            period=param.period,
        )

    async def list_corporate_actions(
        self,
        security: SecurityIndex,
        param: ListCorporateActionsParam,
    ) -> CorporateActionListDetail:
        """在 `as_of` 时间锁下查询已除权生效的标准除权除息事件列表。

        :param security: 目标上市证券身份索引。
        :param param: 除权事件查询业务入参。
        :returns: 除权除息事件列表详情 DTO。
        :raises SecurityNotFoundError: 证券未登记。
        :raises ScenarioDataIntegrityError: 底层除权文件损坏。
        """
        company, sec_entity = self._resolve_registered_security(security)
        schedule = self._market_repo.get_corporate_actions(company, sec_entity)
        if schedule is None:
            events = []
        else:
            type_filter = (
                frozenset(param.event_types) if param.event_types is not None else None
            )
            events = list(
                schedule.events_up_to(
                    param.as_of,
                    start_date=param.start_date,
                    event_types=type_filter,
                ),
            )

        logger.info(
            "list_corporate_actions security_id=%s as_of=%s events=%d",
            sec_entity.coord.get_security_id(),
            param.as_of,
            len(events),
        )
        return CorporateActionListDetail.from_entity(
            company,
            sec_entity,
            events,
            as_of=param.as_of,
            schedule=schedule,
        )

    async def list_financial_reports(
        self,
        security: SecurityIndex,
        param: ListFinancialReportsParam,
    ) -> FinancialReportListDetail:
        """在 `as_of` 时间锁下查询单个上市市场已公开披露的官方财报原件目录并核验原件 PDF 路径。

        :param security: 目标上市证券身份索引。
        :param param: 财报查询业务入参。
        :returns: 官方财报原件目录详情 DTO。
        :raises SecurityNotFoundError: 证券未登记。
        :raises ScenarioDataIntegrityError: 目录损坏、锚点错位或关联原件 PDF 越界/损坏。
        """
        company, sec_entity = self._resolve_registered_security(security)
        catalog = self._report_repo.get_report_catalog(company, sec_entity)
        if catalog is None:
            return FinancialReportListDetail.from_entity(
                company,
                sec_entity,
                [],
                as_of=param.as_of,
                catalog=None,
            )

        type_filter = (
            frozenset(param.report_types) if param.report_types is not None else None
        )
        visible = catalog.reports_up_to(param.as_of, report_types=type_filter)
        max_items = 1 if param.latest_only else param.limit
        selected = visible[:max_items]

        report_pairs: list[tuple[FinancialReportFilingEntity, str]] = []
        for filing in selected:
            pdf_abs = self._report_repo.resolve_report_pdf_path(
                company,
                sec_entity,
                filing.local_pdf,
            ).resolve()
            if not pdf_abs.is_relative_to(self._workspace_root):
                raise ScenarioDataIntegrityError(
                    f"财报原件 PDF 路径越出受控工作区根目录：{pdf_abs}",
                )
            rel_path = pdf_abs.relative_to(self._workspace_root).as_posix()
            report_pairs.append((filing, rel_path))

        logger.info(
            "list_financial_reports security_id=%s as_of=%s latest_only=%s reports=%d",
            sec_entity.coord.get_security_id(),
            param.as_of,
            param.latest_only,
            len(report_pairs),
        )
        return FinancialReportListDetail.from_entity(
            company,
            sec_entity,
            report_pairs,
            as_of=param.as_of,
            catalog=catalog,
        )

    async def list_announcements(
        self,
        security: SecurityIndex,
        param: ListAnnouncementsParam,
    ) -> AnnouncementListDetail:
        """在 `as_of` 时间锁下查询单个上市市场已公开披露的其他法定公告列表，并校验非空本地 PDF 路径。

        :param security: 目标上市证券身份索引。
        :param param: 法定公告查询业务入参。
        :returns: 法定公告列表详情 DTO。
        :raises SecurityNotFoundError: 证券未登记。
        :raises ScenarioDataIntegrityError: 索引损坏、锚点错位或非空 `local_pdf` 对应文件缺失/越界/损坏。
        """
        company, sec_entity = self._resolve_registered_security(security)
        catalog = self._announcement_repo.get_announcement_catalog(company, sec_entity)
        if catalog is None:
            return AnnouncementListDetail.from_entity(
                company,
                sec_entity,
                [],
                as_of=param.as_of,
                catalog=None,
            )

        category_filter = (
            frozenset(param.categories) if param.categories is not None else None
        )
        visible = catalog.announcements_up_to(
            param.as_of,
            start_date=param.start_date,
            categories=category_filter,
            keyword=param.keyword,
            only_with_local_pdf=param.only_with_local_pdf,
        )
        selected = visible[: param.limit]

        announcement_pairs: list[tuple[AnnouncementEntity, str | None]] = []
        for item in selected:
            if item.local_pdf is None:
                announcement_pairs.append((item, None))
                continue
            pdf_abs = self._announcement_repo.resolve_announcement_pdf_path(
                company,
                sec_entity,
                item.local_pdf,
            ).resolve()
            if not pdf_abs.is_relative_to(self._workspace_root):
                raise ScenarioDataIntegrityError(
                    f"法定公告原件 PDF 路径越出受控工作区根目录：{pdf_abs}",
                )
            rel_path = pdf_abs.relative_to(self._workspace_root).as_posix()
            announcement_pairs.append((item, rel_path))

        logger.info(
            "list_announcements security_id=%s as_of=%s only_pdf=%s matched=%d",
            sec_entity.coord.get_security_id(),
            param.as_of,
            param.only_with_local_pdf,
            len(announcement_pairs),
        )
        return AnnouncementListDetail.from_entity(
            company,
            sec_entity,
            announcement_pairs,
            as_of=param.as_of,
            catalog=catalog,
        )

    async def get_security_capital_and_metrics(
        self,
        security: SecurityIndex,
        param: GetSecurityCapitalMetricsParam,
    ) -> SecurityCapitalMetricsDetail:
        """在 `as_of` 时间锁下执行不复权日线与股本变动表的内存 As-Of Join，实时计算换手率、均价与总/流通市值。

        :param security: 目标上市证券身份索引。
        :param param: 股本与交易指标查询入参。
        :returns: 股本变动明细与日度实时指标详情 DTO。
        :raises SecurityNotFoundError: 证券未登记。
        :raises ScenarioDataIntegrityError: 底层日线或股本文件损坏。
        """
        company, sec_entity = self._resolve_registered_security(security)
        raw_bars = self._market_repo.list_daily_bars(
            company,
            sec_entity,
            start_date=param.start_date,
            end_date=param.as_of,
        )
        schedule = self._market_repo.get_share_capital(company, sec_entity)
        daily_metrics = compute_security_daily_metrics(
            raw_bars,
            schedule,
            as_of=param.as_of,
        )
        if param.limit is not None and len(daily_metrics) > param.limit:
            daily_metrics = daily_metrics[-param.limit :]

        capital_events = (
            list(schedule.records_up_to(param.as_of))
            if (param.include_capital_events and schedule is not None)
            else []
        )
        projected_name, _ = _project_company_names(company, as_of=param.as_of)

        logger.info(
            "get_security_capital_and_metrics security_id=%s as_of=%s cap_events=%d metrics=%d",
            sec_entity.coord.get_security_id(),
            param.as_of,
            len(capital_events),
            len(daily_metrics),
        )
        return SecurityCapitalMetricsDetail.from_entity(
            company,
            sec_entity,
            capital_events,
            daily_metrics,
            as_of=param.as_of,
            canonical_name=projected_name,
        )

    async def list_market_indices(self) -> list[MarketIndexInfo]:
        """列出全部已登记的核心宽基大盘指数元数据。

        :returns: 宽基指数元数据信息列表。
        """
        indices = self._benchmark_repo.list_indices()
        logger.info("list_market_indices count=%d", len(indices))
        return [MarketIndexInfo.from_entity(item) for item in indices]

    async def get_index_prices(
        self,
        index: MarketIndexIndex,
        param: GetIndexPricesParam,
    ) -> MarketIndexSeriesDetail:
        """在 `as_of` 时间锁下查询单条宽基指数的日/周/月线行情序列。

        :param index: 目标宽基指数身份索引。
        :param param: 指数行情查询入参。
        :returns: 指数行情序列详情 DTO。
        :raises MarketIndexNotFoundError: 指数未登记。
        """
        meta = self._resolve_registered_index(index)
        raw_bars = self._benchmark_repo.list_index_daily_bars(
            meta,
            start_date=param.start_date,
            end_date=param.as_of,
        )
        aggregated = aggregate_index_bars(raw_bars, period=param.period)
        if param.limit is not None and len(aggregated) > param.limit:
            aggregated = aggregated[-param.limit :]

        logger.info(
            "get_index_prices index_id=%s as_of=%s period=%s bars=%d",
            meta.get_index_id(),
            param.as_of,
            param.period.value,
            len(aggregated),
        )
        return MarketIndexSeriesDetail.from_entity(
            meta,
            aggregated,
            as_of=param.as_of,
            period=param.period,
        )

    async def get_index_valuation(
        self,
        index: MarketIndexIndex,
        param: GetIndexValuationParam,
    ) -> IndexValuationDetail:
        """在 `as_of` 时间锁下查询指数官方原始 PE 序列并实时计算 3/5/10 年/全历史分位与股债性价比。

        :param index: 目标宽基指数身份索引。
        :param param: 指数估值查询入参。
        :returns: 指数估值摘要与明细详情 DTO。
        :raises MarketIndexNotFoundError: 指数未登记。
        """
        meta = self._resolve_registered_index(index)
        # 计算 3/5/10 年与全历史分位必须读取截至 as_of 的全量历史，不受 start_date/limit 截断影响。
        all_vals = self._benchmark_repo.list_index_valuations(
            meta,
            start_date=None,
            end_date=param.as_of,
        )

        cn_10y_val = None
        cn_10y_date = None
        if param.include_equity_risk_premium and meta.market is MarketRegion.CN and all_vals:
            cn_bonds = self._macro_repo.list_cn_gov_bond_yields(
                start_date=None,
                end_date=param.as_of,
            )
            for bond in reversed(cn_bonds):
                if bond.y10 is not None:
                    cn_10y_val = bond.y10
                    cn_10y_date = bond.trade_date
                    break

        summary = compute_index_valuation_summary(
            all_vals,
            as_of=param.as_of,
            cn_10y_yield_pct=cn_10y_val,
            cn_10y_yield_date=cn_10y_date,
        )

        series = [
            item
            for item in all_vals
            if param.start_date is None or item.trade_date >= param.start_date
        ]
        if param.limit is not None and len(series) > param.limit:
            series = series[-param.limit :]

        logger.info(
            "get_index_valuation index_id=%s as_of=%s total_vals=%d returned=%d",
            meta.get_index_id(),
            param.as_of,
            len(all_vals),
            len(series),
        )
        return IndexValuationDetail.from_entity(
            meta,
            summary,
            series,
            as_of=param.as_of,
        )

    async def get_market_flows(
        self,
        param: GetMarketFlowsParam,
    ) -> MarketFlowsDetail:
        """在 `as_of` 时间锁下查询 A 股两融汇总、沪深港通 4 通道流水与沪深两市总成交额。

        :param param: 全市场资金面查询入参。
        :returns: 全市场资金面详情 DTO。
        """
        margin_dtos: list[CnMarginInfo] = []
        if param.include_margin:
            margin_rows = self._benchmark_repo.list_cn_margin_records(
                start_date=param.start_date,
                end_date=param.as_of,
            )
            if len(margin_rows) > param.limit:
                margin_rows = margin_rows[-param.limit :]
            margin_dtos = [CnMarginInfo.from_entity(row) for row in margin_rows]

        hsgt_dtos: list[HsgtFlowInfo] = []
        if param.include_hsgt:
            ch_filter = (
                frozenset(param.hsgt_channels)
                if param.hsgt_channels is not None
                else None
            )
            hsgt_rows = self._benchmark_repo.list_hsgt_flow_records(
                start_date=param.start_date,
                end_date=param.as_of,
                channels=ch_filter,
            )
            # 按交易日计数截取靠近 as_of 的最近 limit 个交易日（保留当日全部选中通道）
            unique_dates = sorted({row.trade_date for row in hsgt_rows})
            if len(unique_dates) > param.limit:
                keep_dates = set(unique_dates[-param.limit :])
                hsgt_rows = [row for row in hsgt_rows if row.trade_date in keep_dates]
            hsgt_dtos = [HsgtFlowInfo.from_entity(row) for row in hsgt_rows]

        turnover_dtos: list[CnTwoMarketTurnoverInfo] = []
        if param.include_cn_two_market_turnover:
            sse_bars = self._benchmark_repo.list_index_daily_bars(
                MarketIndexId("SSE.000001"),
                start_date=param.start_date,
                end_date=param.as_of,
            )
            szse_bars = self._benchmark_repo.list_index_daily_bars(
                MarketIndexId("SZSE.399001"),
                start_date=param.start_date,
                end_date=param.as_of,
            )
            turnovers = compute_cn_two_market_turnover(
                sse_bars,
                szse_bars,
                as_of=param.as_of,
            )
            if len(turnovers) > param.limit:
                turnovers = turnovers[-param.limit :]
            turnover_dtos = [CnTwoMarketTurnoverInfo.from_entity(t) for t in turnovers]

        logger.info(
            "get_market_flows as_of=%s margin=%d hsgt=%d turnover=%d",
            param.as_of,
            len(margin_dtos),
            len(hsgt_dtos),
            len(turnover_dtos),
        )
        return MarketFlowsDetail(
            as_of=param.as_of,
            cn_margin=margin_dtos,
            hsgt_flows=hsgt_dtos,
            cn_two_market_turnover=turnover_dtos,
        )

    async def get_macro_rates(
        self,
        param: GetMacroRatesParam,
    ) -> MacroRatesDetail:
        """在 `as_of` 时间锁下查询中国 LPR、中债收益率、美联储 EFFR 与美债收益率序列。

        :param param: 宏观利率查询入参。
        :returns: 核心基准利率详情 DTO。
        """
        selected = (
            set(param.series)
            if param.series is not None
            else set(RateSeriesType)
        )
        max_rows = 1 if param.latest_only else param.limit

        cn_lpr_dtos: list[CnLprInfo] = []
        if RateSeriesType.CN_LPR in selected:
            rows = self._macro_repo.list_cn_lpr(start_date=param.start_date, end_date=param.as_of)
            cn_lpr_dtos = [CnLprInfo.from_entity(r) for r in rows[-max_rows:]]

        cn_bond_dtos: list[CnGovBondYieldInfo] = []
        if RateSeriesType.CN_GOV_BOND in selected:
            rows = self._macro_repo.list_cn_gov_bond_yields(
                start_date=param.start_date,
                end_date=param.as_of,
            )
            cn_bond_dtos = [CnGovBondYieldInfo.from_entity(r) for r in rows[-max_rows:]]

        effr_dtos: list[UsFedEffrInfo] = []
        if RateSeriesType.US_FED_EFFR in selected:
            rows = self._macro_repo.list_us_fed_effr(
                start_date=param.start_date,
                end_date=param.as_of,
            )
            effr_dtos = [UsFedEffrInfo.from_entity(r) for r in rows[-max_rows:]]

        ust_dtos: list[UsTreasuryYieldInfo] = []
        if RateSeriesType.US_TREASURY in selected:
            rows = self._macro_repo.list_us_treasury_yields(
                start_date=param.start_date,
                end_date=param.as_of,
            )
            ust_dtos = [UsTreasuryYieldInfo.from_entity(r) for r in rows[-max_rows:]]

        logger.info(
            "get_macro_rates as_of=%s latest_only=%s lpr=%d cn_bond=%d effr=%d ust=%d",
            param.as_of,
            param.latest_only,
            len(cn_lpr_dtos),
            len(cn_bond_dtos),
            len(effr_dtos),
            len(ust_dtos),
        )
        return MacroRatesDetail(
            as_of=param.as_of,
            cn_lpr=cn_lpr_dtos,
            cn_gov_bond=cn_bond_dtos,
            us_fed_effr=effr_dtos,
            us_treasury=ust_dtos,
        )

    async def get_macro_fx(
        self,
        param: GetMacroFxParam,
    ) -> MacroFxDetail:
        """在 `as_of` 时间锁下查询 ECB 官方参考汇率（含实时 `hkd_cny`）与美元指数 DXY 日线。

        :param param: 汇率与美元指数查询入参。
        :returns: 官方汇率与美元指数详情 DTO。
        """
        max_rows = 1 if param.latest_only else param.limit

        fx_dtos: list[FxRateInfo] = []
        if param.include_fx_rates:
            rows = self._macro_repo.list_fx_rates(
                start_date=param.start_date,
                end_date=param.as_of,
            )
            fx_dtos = [FxRateInfo.from_entity(r) for r in rows[-max_rows:]]

        dxy_dtos: list[DxyBarInfo] = []
        if param.include_dxy:
            rows = self._macro_repo.list_dxy_bars(
                start_date=param.start_date,
                end_date=param.as_of,
            )
            dxy_dtos = [DxyBarInfo.from_entity(r) for r in rows[-max_rows:]]

        logger.info(
            "get_macro_fx as_of=%s latest_only=%s fx=%d dxy=%d",
            param.as_of,
            param.latest_only,
            len(fx_dtos),
            len(dxy_dtos),
        )
        return MacroFxDetail(
            as_of=param.as_of,
            fx_rates=fx_dtos,
            dxy_bars=dxy_dtos,
        )
