"""定义冻结数据集伴生客观背景只读服务（`BackgroundReadService`）的输入与输出 DTO。"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Self

from pydantic import BaseModel, Field

from agent.dataset.entity.background_entity import (
    BackgroundAnnouncementMetaEntity,
    BackgroundCompanyEntryEntity,
    BackgroundReportMetaEntity,
    MarketDataRefEntity,
    PdfInfoEntity,
    PdfPageContentEntity,
    PdfPagesEntity,
    PdfSearchHitEntity,
    PdfSearchResultEntity,
    PdfTocEntryEntity,
)
from scenario.common.enums import BarPeriod, PriceAdjustmentMode
from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    CorporateActionInfo,
    PriceBarInfo,
)


class BackgroundCompanyCatalogItem(BaseModel, frozen=True):
    """单期背景概览中的单家公司精简目录项（不含任何本地路径或视频标题）。"""

    #: 场景库全局唯一公司整数 ID。
    company_id: int
    #: 公司标准中文简称。
    canonical_name: str
    #: 公司别名列表。
    aliases: list[str]
    #: 截至观测日活跃上市的证券标识列表（如 `["SZSE.000002", "HKEX.02202"]`）。
    active_markets: list[str]

    @classmethod
    def from_entity(cls, entity: BackgroundCompanyEntryEntity) -> Self:
        """从背景总表公司条目实体构造输出 DTO。

        :param entity: 公司目录项实体。
        :returns: 精简公司目录项 DTO。
        """
        return cls(
            company_id=entity.company_id,
            canonical_name=entity.canonical_name,
            aliases=list(entity.aliases),
            active_markets=list(entity.active_markets),
        )


class BackgroundOverviewDetail(BaseModel, frozen=True):
    """单期视频的客观背景轻概览 DTO（缺失背景时以 `available=False` 优雅降级）。"""

    #: 该期视频是否已落盘客观背景快照。
    available: bool
    #: 客观背景观测截止日（时间锁上限）；无背景时为空。
    as_of: date | None = None
    #: 本期涉及的公司精简目录列表。
    companies: list[BackgroundCompanyCatalogItem] = Field(default_factory=list)
    #: 本期已授权可按需分页读取的本地 PDF 总数。
    allowed_pdf_count: int = 0


class MarketDataRefInfo(BaseModel, frozen=True):
    """单只证券在本地行情真源中的可用范围提示 DTO。"""

    #: 最早可用交易日。
    earliest_trade_date: date | None
    #: 截至观测日最晚可用交易日。
    latest_trade_date: date | None
    #: 截至观测日可用日线根数。
    bars_count_up_to_as_of: int
    #: 截至观测日已生效除权事件数。
    corporate_actions_count_up_to_as_of: int

    @classmethod
    def from_entity(cls, entity: MarketDataRefEntity) -> Self:
        """从行情范围索引实体构造输出 DTO。

        :param entity: 行情范围索引实体。
        :returns: 行情范围提示 DTO。
        """
        return cls(
            earliest_trade_date=entity.earliest_trade_date,
            latest_trade_date=entity.latest_trade_date,
            bars_count_up_to_as_of=entity.bars_count_up_to_as_of,
            corporate_actions_count_up_to_as_of=entity.corporate_actions_count_up_to_as_of,
        )


class LivePriceTechnicalSummary(BaseModel, frozen=True):
    """在 `as_of` 时间锁下由原始日线实时计算的高信息密度行情技术摘要（零磁盘冗余）。"""

    #: 最新交易日。
    latest_trade_date: date
    #: 最新交易日不复权原始收盘价（还原当时盘面真实整数关口）。
    latest_raw_close: float
    #: 最新交易日不复权原始最高价。
    latest_raw_high: float
    #: 最新交易日不复权原始最低价。
    latest_raw_low: float
    #: 最新交易日成交量。
    latest_volume: float | None = None
    #: 最新交易日成交额。
    latest_amount: float | None = None
    #: 当日涨跌幅（百分比，如 `2.35` 表示 `+2.35%`）。
    pct_change_1d: float | None = None
    #: 近 5 个交易日定点前复权涨跌幅（百分比）。
    pct_change_5d: float | None = None
    #: 近 20 个交易日定点前复权涨跌幅（百分比）。
    pct_change_20d: float | None = None
    #: 近 60 个交易日定点前复权涨跌幅（百分比）。
    pct_change_60d: float | None = None
    #: 近 120 个交易日定点前复权涨跌幅（百分比）。
    pct_change_120d: float | None = None
    #: 近 250 个交易日定点前复权涨跌幅（百分比）。
    pct_change_250d: float | None = None
    #: 5 日定点前复权均线。
    ma5: float | None = None
    #: 10 日定点前复权均线。
    ma10: float | None = None
    #: 20 日定点前复权均线。
    ma20: float | None = None
    #: 60 日定点前复权均线。
    ma60: float | None = None
    #: 120 日定点前复权均线（半年线）。
    ma120: float | None = None
    #: 250 日定点前复权均线（年线）。
    ma250: float | None = None
    #: 近 60 个交易日定点前复权最高价。
    high_60d: float | None = None
    #: 近 60 个交易日定点前复权最低价。
    low_60d: float | None = None
    #: 近 250 个交易日定点前复权最高价。
    high_250d: float | None = None
    #: 近 250 个交易日定点前复权最低价。
    low_250d: float | None = None
    #: 相对近 250 日高点的回撤幅度（百分比，负值表示回撤，如 `-24.5`）。
    drawdown_from_250d_high_pct: float | None = None
    #: 最新成交量相对近 20 日均量的倍数（量比）。
    volume_ratio_20d: float | None = None


class BackgroundReportInfo(BaseModel, frozen=True):
    """单条财报目录信息 DTO（以 `doc_id` 代理 PDF，绝不暴露硬盘路径）。"""

    #: 本地 PDF 句柄（非空时可传给 PDF 工具按需分页读）。
    doc_id: str | None
    #: 披露日期。
    published_at: date
    #: 报告期截止日。
    period_end: date
    #: 报告类型（`FY`/`HY`/`Q1`/`Q3` 等）。
    report_type: str
    #: 官方标题。
    title: str

    @classmethod
    def from_entity(cls, entity: BackgroundReportMetaEntity) -> Self:
        """从财报元数据实体构造输出 DTO。"""
        return cls(
            doc_id=entity.doc_id,
            published_at=entity.published_at,
            period_end=entity.period_end,
            report_type=entity.report_type,
            title=entity.title,
        )


class BackgroundAnnouncementInfo(BaseModel, frozen=True):
    """单条法定公告目录信息 DTO（以 `doc_id` 代理 PDF，绝不暴露硬盘路径）。"""

    #: 本地 PDF 句柄（无本地 PDF 原件时为 None）。
    doc_id: str | None
    #: 公告唯一标识。
    announcement_id: str
    #: 披露日期。
    published_at: date
    #: 公告分类编码。
    category: str
    #: 官方标题。
    title: str

    @classmethod
    def from_entity(cls, entity: BackgroundAnnouncementMetaEntity) -> Self:
        """从公告元数据实体构造输出 DTO。"""
        return cls(
            doc_id=entity.doc_id,
            announcement_id=entity.announcement_id,
            published_at=entity.published_at,
            category=entity.category,
            title=entity.title,
        )


class CompanyMarketBackgroundInfo(BaseModel, frozen=True):
    """单家公司在单个上市市场下的客观背景与实时行情摘要 DTO。"""

    #: 标准上市证券标识。
    security_id: str
    #: 交易所编码。
    exchange: str
    #: 证券代码。
    code: str
    #: 交易币种。
    currency: str
    #: 本地行情真源可用范围。
    market_data_ref: MarketDataRefInfo
    #: 实时计算的行情技术摘要（当 `include_price_summary=False` 或无行情时为空）。
    price_summary: LivePriceTechnicalSummary | None = None
    #: 近一年已生效的除权除息事件列表。
    recent_corporate_actions: list[CorporateActionInfo] = Field(default_factory=list)
    #: 截至观测日的近期财报目录列表。
    financial_reports: list[BackgroundReportInfo] = Field(default_factory=list)
    #: 截至观测日的近期法定公告目录列表。
    announcements: list[BackgroundAnnouncementInfo] = Field(default_factory=list)


class CompanyBackgroundDetail(BaseModel, frozen=True):
    """单家公司在指定观测时点下的完整按需客观背景详情 DTO。"""

    #: 观测截止日期（时间锁上限）。
    as_of: date
    #: 场景库全局唯一公司整数 ID。
    company_id: int
    #: 公司标准中文简称。
    canonical_name: str
    #: 公司别名列表。
    aliases: list[str]
    #: 各活跃上市市场背景与实时行情摘要列表。
    markets: list[CompanyMarketBackgroundInfo]


class BackgroundMarketPricesDetail(BaseModel, frozen=True):
    """在硬锁 `as_of` 下按需实时返回的证券 K 线序列详情 DTO。"""

    #: 标准上市证券标识。
    security_id: str
    #: 公司标准中文简称。
    canonical_name: str
    #: 计价币种。
    currency: str
    #: 硬锁生效的观测截止日。
    as_of: date
    #: 生效复权口径。
    adjustment: PriceAdjustmentMode
    #: 生效 K 线周期。
    period: BarPeriod
    #: 按交易日升序排列的 K 线序列。
    bars: list[PriceBarInfo]


class PdfTocEntryInfo(BaseModel, frozen=True):
    """PDF 书签大纲条目 DTO。"""

    #: 大纲层级。
    level: int
    #: 章节标题。
    title: str
    #: 1 基页码。
    page: int

    @classmethod
    def from_entity(cls, entity: PdfTocEntryEntity) -> Self:
        """从大纲实体构造 DTO。"""
        return cls(level=entity.level, title=entity.title, page=entity.page)


class BackgroundPdfInfoDetail(BaseModel, frozen=True):
    """受控 PDF 总页数、书签目录与封面摘要 DTO。"""

    #: 文档句柄。
    doc_id: str
    #: 总页数。
    total_pages: int
    #: 书签章节目录列表。
    toc: list[PdfTocEntryInfo]
    #: 无目录时附带的第 1 页摘要。
    cover_preview: str

    @classmethod
    def from_entity(cls, entity: PdfInfoEntity) -> Self:
        """从 PDF 信息实体构造 DTO。"""
        return cls(
            doc_id=entity.doc_id,
            total_pages=entity.total_pages,
            toc=[PdfTocEntryInfo.from_entity(item) for item in entity.toc],
            cover_preview=entity.cover_preview,
        )


class PdfSearchHitInfo(BaseModel, frozen=True):
    """PDF 关键词检索单条命中结果 DTO。"""

    #: 命中页码（1 基）。
    page: int
    #: 命中上下文摘录。
    snippet: str

    @classmethod
    def from_entity(cls, entity: PdfSearchHitEntity) -> Self:
        """从检索命中实体构造 DTO。"""
        return cls(page=entity.page, snippet=entity.snippet)


class BackgroundPdfSearchDetail(BaseModel, frozen=True):
    """受控 PDF 关键词检索结果 DTO。"""

    #: 文档句柄。
    doc_id: str
    #: 检索关键词。
    query: str
    #: 文档总页数。
    total_pages: int
    #: 命中条数。
    hit_count: int
    #: 命中详情列表。
    hits: list[PdfSearchHitInfo]

    @classmethod
    def from_entity(cls, entity: PdfSearchResultEntity) -> Self:
        """从检索结果实体构造 DTO。"""
        return cls(
            doc_id=entity.doc_id,
            query=entity.query,
            total_pages=entity.total_pages,
            hit_count=len(entity.hits),
            hits=[PdfSearchHitInfo.from_entity(item) for item in entity.hits],
        )


class PdfPageContentInfo(BaseModel, frozen=True):
    """PDF 单页正文 DTO。"""

    #: 1 基页码。
    page: int
    #: 页面纯文本内容。
    text: str

    @classmethod
    def from_entity(cls, entity: PdfPageContentEntity) -> Self:
        """从单页实体构造 DTO。"""
        return cls(page=entity.page, text=entity.text)


class BackgroundPdfPagesDetail(BaseModel, frozen=True):
    """受控 PDF 分页正文读取结果 DTO（单次硬上限 10 页）。"""

    #: 文档句柄。
    doc_id: str
    #: 文档总页数。
    total_pages: int
    #: 实际起始页码。
    start_page: int
    #: 实际结束页码。
    end_page: int
    #: 是否因达到字符上限截断。
    truncated: bool
    #: 按页码升序排列的正文列表。
    pages: list[PdfPageContentInfo]

    @classmethod
    def from_entity(cls, entity: PdfPagesEntity) -> Self:
        """从多页正文实体构造 DTO。"""
        return cls(
            doc_id=entity.doc_id,
            total_pages=entity.total_pages,
            start_page=entity.start_page,
            end_page=entity.end_page,
            truncated=entity.truncated,
            pages=[PdfPageContentInfo.from_entity(item) for item in entity.pages],
        )


class GetBackgroundMarketPricesParam(BaseModel, frozen=True):
    """按需实时查询背景白名单证券 K 线明细的参数 DTO（`as_of` 由服务端强制锁定，不开放传入）。"""

    #: 目标上市证券标识（必须属于当期背景白名单公司）。
    security_id: Annotated[str, Field(min_length=3, max_length=48)]
    #: K 线周期枚举（默认日线）。
    period: BarPeriod = BarPeriod.DAILY
    #: 复权口径枚举（默认以观测日为锚点的定点前复权，可选 `none` 查看当时真实不复权价）。
    adjustment: PriceAdjustmentMode = PriceAdjustmentMode.FORWARD_AS_OF
    #: 返回最近 N 根 K 线（硬上限 120 根防止撑爆上下文）。
    lookback_bars: Annotated[int, Field(strict=True, ge=1, le=120)] = 60
