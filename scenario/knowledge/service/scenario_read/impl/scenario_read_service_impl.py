"""实现场景客观知识只读查询服务（含确定性检索排序、时间锁复权切片与原件路径校验）。"""

from __future__ import annotations

from datetime import date
import logging
from pathlib import Path

from rapidfuzz import fuzz

from scenario.common.enums import PriceAdjustmentMode
from scenario.common.errors import (
    ScenarioDataIntegrityError,
    SecurityNotFoundError,
)
from scenario.common.index import CompanyIndex, SecurityIndex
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
)
from scenario.knowledge.storage.announcement_repository import AnnouncementRepository
from scenario.knowledge.storage.company_repository import CompanyRepository
from scenario.knowledge.storage.financial_report_repository import (
    FinancialReportRepository,
)
from scenario.knowledge.storage.market_data_repository import MarketDataRepository
from scenario.schema.adjustment import (
    aggregate_price_bars,
    compute_adjusted_daily_bars,
)
from scenario.schema.entity.announcement_entity import AnnouncementEntity
from scenario.schema.entity.company_entity import CompanyEntity, SecurityEntity
from scenario.schema.entity.financial_report_entity import FinancialReportFilingEntity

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
    ) -> None:
        """装配四套同步只读仓储与受控工作区根目录。

        :param company_repo: 公司与上市证券总表仓储。
        :param market_repo: 单市场日线行情与除权除息仓储。
        :param report_repo: 单市场官方财报原件目录与路径解析仓储。
        :param announcement_repo: 单市场官方其他法定公告目录与路径解析仓储。
        :param workspace_root: 本地工作区根目录，用于生成相对工作区的受控 PDF 路径。
        """
        #: 公司与上市证券总表只读仓储。
        self._company_repo = company_repo
        #: 行情与除权事件只读仓储。
        self._market_repo = market_repo
        #: 官方财报原件目录与路径校验只读仓储。
        self._report_repo = report_repo
        #: 官方其他法定公告目录与路径校验只读仓储。
        self._announcement_repo = announcement_repo
        #: 已解析的本地工作区根目录绝对路径。
        self._workspace_root = workspace_root.resolve()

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
