"""定义面向只读 MCP 与数据集背景导出的场景客观知识异步查询服务接口。"""

from datetime import date
from typing import Protocol

from scenario.common.index import CompanyIndex, MarketIndexIndex, SecurityIndex
from scenario.knowledge.service.scenario_read.dto.market_macro_dto import (
    GetIndexPricesParam,
    GetIndexValuationParam,
    GetMacroFxParam,
    GetMacroRatesParam,
    GetMarketFlowsParam,
    GetSecurityCapitalMetricsParam,
    IndexValuationDetail,
    MacroFxDetail,
    MacroRatesDetail,
    MarketFlowsDetail,
    MarketIndexInfo,
    MarketIndexSeriesDetail,
    SecurityCapitalMetricsDetail,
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
)


class ScenarioReadService(Protocol):
    """在强制 `as_of` 时间锁约束下交付已登记公司、历史行情、标准除权事件与交易所一手财报原件目录。"""

    async def resolve_company(self, param: ResolveCompanyParam) -> list[CompanyInfo]:
        """按公司中文简称、别名、发行人全称、纯证券代码或标准证券标识检索已登记公司。

        返回列表按匹配优先级排序（精确证券标识/代码 > 精确名称/别名 > 子串匹配）。

        :param param: 检索关键词与返回上限参数。
        :returns: 匹配的公司精简信息列表；无命中或总表为空时返回空列表。
        :raises ScenarioDataIntegrityError: 底层公司总表文件损坏。
        """
        ...

    async def get_company(
        self,
        company: CompanyIndex,
        *,
        as_of: date | None = None,
    ) -> CompanyDetail | None:
        """按公司整数索引查询完整登记详情及旗下全部上市证券列表。

        :param company: 公司身份索引。
        :param as_of: 可选时间锁截止日；传入时按该日生效的历史切片投影名称与证券代码。
        :returns: 公司完整登记详情；目标公司尚未登记时返回 None。
        :raises ScenarioDataIntegrityError: 底层公司总表文件损坏。
        """
        ...

    async def list_companies(
        self,
        *,
        as_of: date | None = None,
    ) -> list[CompanyInfo]:
        """按 `company_id` 升序查询工作区内全部已登记公司精简列表。

        :param as_of: 可选时间锁截止日；传入时按该日生效的历史切片投影名称与证券代码。
        :returns: 已登记公司列表；总表尚未创建或无记录时返回空列表。
        :raises ScenarioDataIntegrityError: 底层公司总表文件损坏。
        """
        ...

    async def get_market_prices(
        self,
        security: SecurityIndex,
        param: GetMarketPricesParam,
    ) -> MarketPriceSeriesDetail:
        """在 `as_of` 时间锁下查询单只上市证券的历史行情序列。

        支持纯不复权（`none`）、以 `as_of` 为锚点的零泄露定点等比前复权（`forward_as_of`）与等比后复权（`backward`），
        并支持在内存中将日线实时聚合为自然周线或自然月线。

        :param security: 目标上市证券身份索引。
        :param param: 含必填 `as_of` 时间锁、可选起止与复权/周期设置的查询参数。
        :returns: 行情序列查询详情；该证券在目标区间无可见行情时 `bars` 为空列表。
        :raises SecurityNotFoundError: 目标证券未在场景公司总表中登记。
        :raises InvalidTimeWindowError: 日期范围非法或除权复权基准价格异常。
        :raises ScenarioDataIntegrityError: 底层日线或除权文件损坏、日期乱序或锚点不一致。
        """
        ...

    async def list_corporate_actions(
        self,
        security: SecurityIndex,
        param: ListCorporateActionsParam,
    ) -> CorporateActionListDetail:
        """在 `as_of` 时间锁下查询单只上市证券已除权生效（`ex_date <= as_of`）的 ISO 20022 除权除息事件列表。

        :param security: 目标上市证券身份索引。
        :param param: 含必填 `as_of` 时间锁及可选起始日期与事件类型白名单的查询参数。
        :returns: 除权除息事件详情；无已生效事件或事件文件尚未落盘时 `events` 为空列表。
        :raises SecurityNotFoundError: 目标证券未在场景公司总表中登记。
        :raises InvalidTimeWindowError: 日期范围非法。
        :raises ScenarioDataIntegrityError: 底层除权文件损坏、锚点错位或字段非法。
        """
        ...

    async def list_financial_reports(
        self,
        security: SecurityIndex,
        param: ListFinancialReportsParam,
    ) -> FinancialReportListDetail:
        """在 `as_of` 时间锁下查询单个上市市场已公开披露（`published_at <= as_of`）的交易所官方财报原件目录。

        结果按 `(published_at, period_end)` 倒序排列；设 `param.latest_only=True` 时仅返回截至 `as_of`
        最近发布的一份符合条件财报，并对返回条目的本地原件 PDF 执行受控路径与 `%PDF` 文件头校验。

        :param security: 目标上市证券身份索引（按上市市场隔离查询，避免 A+H 会计准则混排）。
        :param param: 含必填 `as_of` 时间锁、`latest_only` 标志及可选类型白名单的查询参数。
        :returns: 官方财报原件目录详情；无已公开财报或索引尚未落盘时 `reports` 为空列表。
        :raises SecurityNotFoundError: 目标证券未在场景公司总表中登记。
        :raises ScenarioDataIntegrityError: 索引文件损坏、锚点错位、因果时间锁违规或本地原件 PDF 缺失/损坏。
        """
        ...

    async def list_announcements(
        self,
        security: SecurityIndex,
        param: ListAnnouncementsParam,
    ) -> AnnouncementListDetail:
        """在 `as_of` 时间锁下查询单个上市市场已公开披露（`published_at <= as_of`）的其他法定公告列表。

        结果按 `(published_at, published_datetime, announcement_id)` 倒序排列；
        对命中条目中 `local_pdf` 非空的公告执行受控路径与 `%PDF` 文件头校验并输出相对工作区路径，
        对仅存 JSON 元数据的条目直接返回 `local_pdf_path=None` 与完整官方直链 `source_urls`。

        :param security: 目标上市证券身份索引（按上市市场隔离查询）。
        :param param: 含必填 `as_of` 时间锁及可选起止、分类、关键词与原件筛选条件的查询参数。
        :returns: 法定公告列表详情；目录尚未落盘或无匹配公告时 `announcements` 为空列表。
        :raises SecurityNotFoundError: 目标证券未在场景公司总表中登记。
        :raises ScenarioDataIntegrityError: 索引损坏、锚点错位、ID 重复或非空 `local_pdf` 缺失/损坏。
        """
        ...

    async def get_security_capital_and_metrics(
        self,
        security: SecurityIndex,
        param: GetSecurityCapitalMetricsParam,
    ) -> SecurityCapitalMetricsDetail:
        """在 `as_of` 时间锁下查询单只证券股本变动表及按日实时计算的换手率、均价 VWAP 与总/流通市值。

        :param security: 目标上市证券身份索引。
        :param param: 含必填 `as_of` 时间锁的股本与交易指标查询入参。
        :returns: 股本变动明细与实时日度交易估值指标详情。
        :raises SecurityNotFoundError: 目标证券未在场景公司总表中登记。
        :raises ScenarioDataIntegrityError: 日线或股本变动表损坏或锚点错位。
        """
        ...

    async def list_market_indices(self) -> list[MarketIndexInfo]:
        """列出本地场景知识库中登记的全部核心宽基大盘指数元数据。

        :returns: 宽基指数元数据信息列表；注册表不存在时返回空列表。
        :raises ScenarioDataIntegrityError: 指数注册表文件损坏。
        """
        ...

    async def get_index_prices(
        self,
        index: MarketIndexIndex,
        param: GetIndexPricesParam,
    ) -> MarketIndexSeriesDetail:
        """在 `as_of` 时间锁下查询单条宽基指数的日线、自然周线或自然月线点位与成交额序列。

        :param index: 目标宽基指数身份索引。
        :param param: 含必填 `as_of` 时间锁与周期/限数设置的查询入参。
        :returns: 指数行情序列详情。
        :raises MarketIndexNotFoundError: 目标宽基指数未在 `indices.json` 中登记。
        :raises ScenarioDataIntegrityError: 指数日线文件损坏或日期乱序。
        """
        ...

    async def get_index_valuation(
        self,
        index: MarketIndexIndex,
        param: GetIndexValuationParam,
    ) -> IndexValuationDetail:
        """在 `as_of` 时间锁下查询宽基指数官方原始 PE 序列及实时计算的 3/5/10 年/全历史分位与股债性价比。

        :param index: 目标宽基指数身份索引。
        :param param: 含必填 `as_of` 时间锁与明细范围设置的查询入参。
        :returns: 指数估值摘要与原始估值序列详情。
        :raises MarketIndexNotFoundError: 目标宽基指数未在 `indices.json` 中登记。
        :raises ScenarioDataIntegrityError: 估值或中债收益率文件损坏。
        """
        ...

    async def get_market_flows(
        self,
        param: GetMarketFlowsParam,
    ) -> MarketFlowsDetail:
        """在 `as_of` 时间锁下查询全市场官方资金面（A 股两融余额与杠杆率、沪深港通流水与沪深两市总成交额）。

        :param param: 含必填 `as_of` 时间锁与子序列开关的查询入参。
        :returns: 全市场官方资金面详情。
        :raises ScenarioDataIntegrityError: 底层两融、沪深港通或指数日线文件损坏。
        """
        ...

    async def get_macro_rates(
        self,
        param: GetMacroRatesParam,
    ) -> MacroRatesDetail:
        """在 `as_of` 时间锁下查询中国 LPR、中债收益率曲线、美联储 EFFR 与美债收益率曲线。

        :param param: 含必填 `as_of` 时间锁、序列白名单与 `latest_only` 标志的查询入参。
        :returns: 核心基准利率详情。
        :raises ScenarioDataIntegrityError: 底层利率文件损坏或日期乱序。
        """
        ...

    async def get_macro_fx(
        self,
        param: GetMacroFxParam,
    ) -> MacroFxDetail:
        """在 `as_of` 时间锁下查询 ECB 官方参考汇率（含实时 `hkd_cny`）与美元指数 DXY 日线。

        :param param: 含必填 `as_of` 时间锁与 `latest_only` 标志的查询入参。
        :returns: 官方汇率与美元指数详情。
        :raises ScenarioDataIntegrityError: 底层汇率或 DXY 文件损坏。
        """
        ...
