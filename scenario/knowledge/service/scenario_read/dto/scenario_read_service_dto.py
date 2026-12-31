"""定义场景客观知识只读查询服务的业务入参模型与无派生冗余输出 DTO。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated, Self

from pydantic import BaseModel, Field, PlainSerializer, field_validator, model_validator

from scenario.common.enums import (
    AnnouncementCategory,
    BarPeriod,
    CorporateActionType,
    Currency,
    Exchange,
    ListingChangeReason,
    MarketSegment,
    PriceAdjustmentMode,
    ReportType,
)
from scenario.common.index import SecurityCoord
from scenario.schema.entity.announcement_entity import (
    AnnouncementCatalogEntity,
    AnnouncementEntity,
)
from scenario.schema.entity.company_entity import (
    CompanyEntity,
    ListingHistoryEntry,
    SecurityEntity,
)
from scenario.schema.entity.corporate_action_entity import (
    CorporateActionEntity,
    CorporateActionScheduleEntity,
)
from scenario.schema.entity.financial_report_entity import (
    FinancialReportCatalogEntity,
    FinancialReportFilingEntity,
)
from scenario.schema.entity.market_price_entity import ComputedPriceBarEntity

_PRICE_QUANT = Decimal("0.0001")
_FACTOR_QUANT = Decimal("0.000001")


def _format_plain_decimal(value: Decimal) -> str:
    """将十进制数格式化为无科学计数法且去除无意义尾零的标准小数字符串。

    :param value: 待序列化的 `Decimal` 数值。
    :returns: 规范十进制字符串（如 `"19.93"`、`"0.000001"`、`"0"`）。
    """
    normalized = value.normalize()
    if normalized == 0:
        return "0"
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


#: JSON 序列化时输出无科学计数法规范小数字符串的十进制类型别名。
type PlainDecimal = Annotated[
    Decimal,
    PlainSerializer(_format_plain_decimal, return_type=str, when_used="json"),
]


class ResolveCompanyParam(BaseModel, frozen=True):
    """按公司简称、别名、发行人全称或证券代码检索已登记公司的查询入参。"""

    #: 检索关键词（支持中文简称、别名、全称、纯代码如 `600900`/`00700` 或标准标识 `SSE.600900`）。
    query: Annotated[str, Field(min_length=1, max_length=128)]
    #: 最多返回的候选公司条数。
    limit: Annotated[int, Field(strict=True, ge=1, le=20)] = 10
    #: 可选时间锁截止日；传入时严格按 CRSP 时间窗仅检索并展示截至该日生效的历史名称与代码，防止未来更名/换号剧透。
    as_of: date | None = None

    @field_validator("query")
    @classmethod
    def _strip_non_empty_query(cls, value: str) -> str:
        """去除关键词首尾空白并确保检索词非空。

        :param value: 原始输入关键词。
        :returns: 去除首尾空白后的检索关键词。
        :raises ValueError: 去除空白后为空字符串时抛出。
        """
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("query 不能为空白字符串")
        return cleaned


class GetMarketPricesParam(BaseModel, frozen=True):
    """在 `as_of` 时间锁下查询单只上市证券行情序列的业务入参。"""

    #: 强制时间锁截止日（含当天）：仅读取 `trade_date <= as_of` 的行情与 `ex_date <= as_of` 的除权事件。
    as_of: date
    #: 可选查询起始交易日（含当天），为空时从最早可用交易日开始。
    start_date: date | None = None
    #: 复权计算口径，默认返回纯不复权原始成交价。
    adjustment: PriceAdjustmentMode = PriceAdjustmentMode.NONE
    #: K 线展示周期，默认返回日线（周线与月线由日线在内存中实时聚合）。
    period: BarPeriod = BarPeriod.DAILY
    #: 可选最大返回根数（仅保留靠近 `as_of` 的最近 N 根 K 线），为空时返回区间全量。
    limit: Annotated[int, Field(strict=True, ge=1, le=1000)] | None = None

    @model_validator(mode="after")
    def _validate_date_range(self) -> Self:
        """校验起始日期不晚于时间锁截止日 `as_of`。

        :returns: 校验通过的当前查询参数对象。
        :raises ValueError: `start_date > as_of` 时抛出。
        """
        if self.start_date is not None and self.start_date > self.as_of:
            raise ValueError(
                f"start_date ({self.start_date}) 不能晚于 as_of ({self.as_of})",
            )
        return self


class ListCorporateActionsParam(BaseModel, frozen=True):
    """在 `as_of` 时间锁下查询单只上市证券已生效除权除息事件的业务入参。"""

    #: 强制时间锁截止日（含当天）：仅返回 `ex_date <= as_of` 的已除权生效事件。
    as_of: date
    #: 可选起始除权日（含当天），为空时不限起点。
    start_date: date | None = None
    #: 可选 ISO 20022 事件类型白名单，为空时返回全部 5 类事件。
    event_types: list[CorporateActionType] | None = None

    @model_validator(mode="after")
    def _validate_date_range(self) -> Self:
        """校验起始除权日不晚于时间锁截止日 `as_of`。

        :returns: 校验通过的当前查询参数对象。
        :raises ValueError: `start_date > as_of` 时抛出。
        """
        if self.start_date is not None and self.start_date > self.as_of:
            raise ValueError(
                f"start_date ({self.start_date}) 不能晚于 as_of ({self.as_of})",
            )
        return self


class ListFinancialReportsParam(BaseModel, frozen=True):
    """在 `as_of` 时间锁下查询单个上市市场已公开披露财报原件目录的业务入参。"""

    #: 强制时间锁截止日（含当天）：严格按 `published_at <= as_of` 过滤。
    as_of: date
    #: 为 True 时仅返回截至 `as_of` 离该日最近的一份符合条件财报（优先级高于 `limit`）。
    latest_only: bool = False
    #: 可选财报类型白名单（如仅查正式定期报告），为空时返回全部类型。
    report_types: list[ReportType] | None = None
    #: 最大返回条数（`latest_only=True` 时固定至多返回 1 条）。
    limit: Annotated[int, Field(strict=True, ge=1, le=50)] = 20


class ListAnnouncementsParam(BaseModel, frozen=True):
    """在 `as_of` 时间锁下查询单个上市市场其他法定公告目录的业务入参。"""

    #: 强制时间锁截止日（含当天）：严格按 `published_at <= as_of` 过滤。
    as_of: date
    #: 可选起始发布日期（含当天），为空时不限起点（须满足 `start_date <= as_of`）。
    start_date: date | None = None
    #: 可选 10+2 公告分类白名单，为空时返回全部分类。
    categories: list[AnnouncementCategory] | None = None
    #: 可选标题或交易所标签子串关键词，为空时不按关键词过滤。
    keyword: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    #: 为 True 时仅返回已落盘本地原件 PDF 的公告（自动过滤仅存 JSON 元数据的条目）。
    only_with_local_pdf: bool = False
    #: 最大返回条数（默认 20，最大 100）。
    limit: Annotated[int, Field(strict=True, ge=1, le=100)] = 20

    @field_validator("keyword")
    @classmethod
    def _strip_keyword(cls, value: str | None) -> str | None:
        """清理关键词首尾空白并拒绝纯空白字符串。

        :param value: 原始输入关键词或 None。
        :returns: 清理后的关键词或 None。
        :raises ValueError: 传入非空字符串但去除空白后为空时抛出。
        """
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("keyword 不能为空白字符串")
        return cleaned

    @model_validator(mode="after")
    def _validate_date_range(self) -> Self:
        """校验起始发布日期不晚于时间锁截止日 `as_of`。

        :returns: 校验通过的当前查询参数对象。
        :raises ValueError: `start_date > as_of` 时抛出。
        """
        if self.start_date is not None and self.start_date > self.as_of:
            raise ValueError(
                f"start_date ({self.start_date}) 不能晚于 as_of ({self.as_of})",
            )
        return self


class ListingHistoryInfo(BaseModel, frozen=True):
    """单段 CRSP `DSENAMES` 风格挂牌历史切片输出 DTO。"""

    #: 该历史切片内生效的标准证券标识（格式 `<EXCHANGE>.<CODE>`）。
    security_id: str
    #: 该历史切片内生效的交易所代码枚举。
    exchange: Exchange
    #: 该历史切片内生效的证券代码。
    code: str
    #: 该历史切片内对外展示的证券简称。
    short_name: str
    #: 该历史切片所属市场板块枚举（ISO 10383 Segment），缺失时为空。
    segment: MarketSegment | None = None
    #: 生效起始日（含），为空表示自上市起。
    effective_from: date | None = None
    #: 生效截止日（含），为空表示持续有效至查询时点。
    effective_to: date | None = None
    #: 变更原因枚举，缺失时为空。
    change_reason: ListingChangeReason | None = None

    @classmethod
    def from_entity(cls, entity: ListingHistoryEntry) -> Self:
        """从挂牌历史切片领域实体投影为输出 DTO。

        :param entity: 挂牌历史切片实体。
        :returns: 挂牌历史切片 DTO。
        """
        return cls(
            security_id=entity.coord.get_security_id(),
            exchange=entity.coord.exchange,
            code=entity.coord.code,
            short_name=entity.short_name,
            segment=entity.segment,
            effective_from=entity.effective_from,
            effective_to=entity.effective_to,
            change_reason=entity.change_reason,
        )


class SecurityInfo(BaseModel, frozen=True):
    """交付下游定位单只上市证券的精简 DTO，实现 `SecurityIndex`。"""

    #: 标准证券唯一标识（格式 `<EXCHANGE>.<CODE>`，如 `SSE.600900`）。
    security_id: str
    #: 标准交易所代码枚举。
    exchange: Exchange
    #: 保留前导零的证券代码。
    code: str
    #: 交易所官方披露的发行人法定全称。
    issuer_name: str
    #: 该上市市场的交易与派息计价币种枚举。
    currency: Currency
    #: 所属市场板块枚举（ISO 10383 Segment），未标注时为空。
    market_segment: MarketSegment | None = None
    #: 截至查询时点可见的 CRSP 风格挂牌历史切片列表。
    listing_history: list[ListingHistoryInfo] = Field(default_factory=list)
    #: 跨板块转板或合并承接的前驱证券标识，无前驱时为空。
    predecessor_security_id: str | None = None
    #: 跨板块转板或合并承接的后继证券标识（在 `as_of` 时间锁下不提前暴露未生效转板），无后继时为空。
    successor_security_id: str | None = None

    def get_security_coord(self) -> SecurityCoord:
        """读取上市证券全局唯一坐标。

        :returns: 证券坐标值对象。
        """
        return SecurityCoord(exchange=self.exchange, code=self.code)

    @classmethod
    def from_entity(
        cls,
        entity: SecurityEntity,
        *,
        as_of: date | None = None,
    ) -> Self:
        """从上市证券领域实体投影为精简输出 DTO，支持按 `as_of` 做防泄露历史投影。

        :param entity: 上市证券领域实体。
        :param as_of: 可选时间锁截止日；传入时按该日生效的历史切片展示代码、板块与切片历史。
        :returns: 上市证券信息 DTO。
        """
        if as_of is None:
            coord = entity.coord
            segment = entity.market_segment
            history = entity.listing_history
            successor_id = entity.successor_security_id
        else:
            history = entity.visible_history_on(as_of)
            active = entity.active_entry_on(as_of)
            coord = active.coord if active is not None else entity.coord
            segment = (
                active.segment
                if active is not None and active.segment is not None
                else entity.market_segment
            )
            # 若存在历史切片且在 as_of 当日仍未终止，则隐藏未来才发生的转板后继指针
            successor_id = (
                None
                if active is not None and active.effective_to is None
                else entity.successor_security_id
            )

        return cls(
            security_id=coord.get_security_id(),
            exchange=coord.exchange,
            code=coord.code,
            issuer_name=entity.issuer_name,
            currency=entity.currency,
            market_segment=segment,
            listing_history=[ListingHistoryInfo.from_entity(item) for item in history],
            predecessor_security_id=entity.predecessor_security_id,
            successor_security_id=successor_id,
        )


def _project_company_names(
    entity: CompanyEntity,
    *,
    as_of: date | None,
) -> tuple[str, list[str]]:
    """在 `as_of` 时间锁下投影公司简称与别名，防止泄露晚于 `as_of` 的未来更名。

    :param entity: 公司聚合根实体。
    :param as_of: 可选时间锁截止日；为空时原样返回当前标准名称与全部别名。
    :returns: `(canonical_name, aliases)` 二元组。
    """
    if as_of is None:
        return entity.canonical_name, list(entity.aliases)

    future_names: set[str] = set()
    visible_names: set[str] = set()
    active_short_name: str | None = None
    for sec in entity.securities:
        for entry in sec.listing_history:
            if entry.is_visible_on(as_of):
                visible_names.add(entry.short_name)
            else:
                future_names.add(entry.short_name)
        if active_short_name is None:
            active = sec.active_entry_on(as_of)
            if active is not None:
                active_short_name = active.short_name

    # 剔除仅出现在未来切片中的新名称，避免历史回测/实验剧透未来更名
    only_future = future_names - visible_names
    projected_canonical = active_short_name or entity.canonical_name
    projected_aliases = [
        alias
        for alias in entity.aliases
        if alias != projected_canonical
        and alias not in only_future
        and not any(fn and fn in alias for fn in only_future)
    ]
    return projected_canonical, projected_aliases


class CompanyInfo(BaseModel, frozen=True):
    """对外交付的公司精简身份与旗下上市市场列表 DTO，实现 `CompanyIndex`。"""

    #: 全局唯一的正整数公司 ID。
    company_id: int
    #: 标准中文简称（传入 `as_of` 时自动投影为截至该日生效的历史简称）。
    canonical_name: str
    #: 别名、繁体名与英文名列表（传入 `as_of` 时自动过滤未来更名）。
    aliases: list[str]
    #: 该公司旗下已登记的全部上市证券列表。
    securities: list[SecurityInfo]

    def get_company_index(self) -> int:
        """读取公司全局唯一整数标识。

        :returns: 正整数公司 ID。
        """
        return self.company_id

    @classmethod
    def from_entity(
        cls,
        entity: CompanyEntity,
        *,
        as_of: date | None = None,
    ) -> Self:
        """从公司聚合根实体投影为精简信息 DTO。

        :param entity: 公司领域实体。
        :param as_of: 可选时间锁截止日。
        :returns: 公司精简信息 DTO。
        """
        canonical_name, aliases = _project_company_names(entity, as_of=as_of)
        return cls(
            company_id=entity.company_id,
            canonical_name=canonical_name,
            aliases=aliases,
            securities=[
                SecurityInfo.from_entity(sec, as_of=as_of)
                for sec in entity.securities
            ],
        )


class CompanyDetail(CompanyInfo, frozen=True):
    """包含冻结物理目录名的完整公司登记详情 DTO，实现 `ResolvedCompanyIndex`。"""

    #: 落盘即冻结的本地物理目录名（如 `0003_wan_ke_a`）。
    dir_name: str

    def get_company_dir_name(self) -> str:
        """读取公司已冻结的本地物理目录名。

        :returns: 物理目录名。
        """
        return self.dir_name

    @classmethod
    def from_entity(
        cls,
        entity: CompanyEntity,
        *,
        as_of: date | None = None,
    ) -> Self:
        """从公司聚合根实体构造完整登记详情 DTO。

        :param entity: 公司领域实体。
        :param as_of: 可选时间锁截止日。
        :returns: 公司完整详情 DTO。
        """
        canonical_name, aliases = _project_company_names(entity, as_of=as_of)
        return cls(
            company_id=entity.company_id,
            dir_name=entity.dir_name,
            canonical_name=canonical_name,
            aliases=aliases,
            securities=[
                SecurityInfo.from_entity(sec, as_of=as_of)
                for sec in entity.securities
            ],
        )


class PriceBarInfo(BaseModel, frozen=True):
    """单根日线、周线或月线 K 线的行情输出 DTO。"""

    #: 该根 K 线的收盘代表交易日（日线为当日；周/月线为周期最后一个实际交易日）。
    trade_date: date
    #: 该根 K 线覆盖的首个实际交易日（日线时与 `trade_date` 相同）。
    period_start_date: date
    #: 周期开盘价（按指定复权口径折算）。
    open: PlainDecimal
    #: 周期最高价（按指定复权口径折算）。
    high: PlainDecimal
    #: 周期最低价（按指定复权口径折算）。
    low: PlainDecimal
    #: 周期收盘价（按指定复权口径折算）。
    close: PlainDecimal
    #: 周期累计成交量（股）。
    volume: PlainDecimal
    #: 周期累计成交金额（元），来源缺失时为空。
    amount: PlainDecimal | None
    #: 应用于该根 K 线收盘日的累计等比复权因子（不复权时恒为 `1`）。
    adjustment_factor: PlainDecimal

    @classmethod
    def from_entity(
        cls,
        entity: ComputedPriceBarEntity,
        *,
        adjustment: PriceAdjustmentMode,
    ) -> Self:
        """从内存计算行情实体投影为输出 DTO，对复权计算结果做可控小数位量化。

        :param entity: 复权和/或周期聚合后的计算行情实体。
        :param adjustment: 本次查询采用的复权口径（`NONE` 时保留原始小数位，其余口径价格量化至 4 位小数、因子量化至 6 位小数）。
        :returns: K 线行情输出 DTO。
        """
        if adjustment is PriceAdjustmentMode.NONE:
            open_val = entity.open
            high_val = entity.high
            low_val = entity.low
            close_val = entity.close
            factor_val = entity.adjustment_factor
        else:
            open_val = entity.open.quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
            high_val = entity.high.quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
            low_val = entity.low.quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
            close_val = entity.close.quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
            factor_val = entity.adjustment_factor.quantize(
                _FACTOR_QUANT,
                rounding=ROUND_HALF_UP,
            )

        return cls(
            trade_date=entity.trade_date,
            period_start_date=entity.period_start_date,
            open=open_val,
            high=high_val,
            low=low_val,
            close=close_val,
            volume=entity.volume,
            amount=entity.amount,
            adjustment_factor=factor_val,
        )


class MarketPriceSeriesDetail(BaseModel, frozen=True):
    """单只上市证券在 `as_of` 时间锁下的行情序列查询详情 DTO，实现 `CompanyIndex` 与 `SecurityIndex`。"""

    #: 所属公司整数 ID。
    company_id: int
    #: 标准证券唯一标识（如 `SSE.600900`）。
    security_id: str
    #: 公司标准中文简称。
    canonical_name: str
    #: 行情计价币种枚举。
    currency: Currency
    #: 本次查询生效的时间锁截止日。
    as_of: date
    #: 本次查询生效的复权口径枚举。
    adjustment: PriceAdjustmentMode
    #: 本次查询生效的 K 线周期枚举。
    period: BarPeriod
    #: 按 `trade_date` 升序排列的 K 线序列；无可见行情时为空列表。
    bars: list[PriceBarInfo]

    def get_company_index(self) -> int:
        """读取所属公司整数标识。

        :returns: 正整数公司 ID。
        """
        return self.company_id

    def get_security_coord(self) -> SecurityCoord:
        """读取上市证券全局唯一坐标。

        :returns: 证券坐标值对象。
        """
        return SecurityCoord.parse(self.security_id)

    @classmethod
    def from_entity(
        cls,
        company: CompanyEntity,
        security: SecurityEntity,
        bars: list[ComputedPriceBarEntity],
        *,
        as_of: date,
        adjustment: PriceAdjustmentMode,
        period: BarPeriod,
    ) -> Self:
        """从公司实体、证券实体与内存计算行情列表组装行情序列详情 DTO。

        :param company: 所属公司聚合根实体。
        :param security: 目标上市证券实体。
        :param bars: 经时间锁过滤、复权与周期聚合后的 K 线实体列表。
        :param as_of: 本次查询生效的时间锁截止日。
        :param adjustment: 本次查询采用的复权口径。
        :param period: 本次查询采用的 K 线周期。
        :returns: 行情序列查询详情 DTO。
        """
        return cls(
            company_id=company.company_id,
            security_id=security.coord.get_security_id(),
            canonical_name=company.canonical_name,
            currency=security.currency,
            as_of=as_of,
            adjustment=adjustment,
            period=period,
            bars=[
                PriceBarInfo.from_entity(bar, adjustment=adjustment)
                for bar in bars
            ],
        )


class CorporateActionInfo(BaseModel, frozen=True):
    """单条 ISO 20022 标准除权除息事件的输出 DTO。"""

    #: ISO 20022 五类标准公司行为枚举。
    event_type: CorporateActionType
    #: 除权除息日。
    ex_date: date
    #: 股权登记日，缺失时为空。
    record_date: date | None
    #: 派息日或新股上市日，缺失时为空。
    pay_date: date | None
    #: 官方公告日，缺失时为空。
    announced_at: date | None
    #: 每 1 股税前现金派息或实物分派折算公允价值，非现金类事件为空。
    cash_amount: PlainDecimal | None
    #: 变动前股数基数，非股本变动类事件为空。
    split_from: PlainDecimal | None
    #: 变动后股数，非股本变动类事件为空。
    split_to: PlainDecimal | None
    #: 每股配股认购价，非配股事件为空。
    rights_price: PlainDecimal | None
    #: 原始方案简述，缺失时为空。
    description: str | None
    #: 溯源数据来源标识。
    source: str

    @classmethod
    def from_entity(cls, entity: CorporateActionEntity) -> Self:
        """从除权除息领域实体投影为输出 DTO。

        :param entity: 除权除息事件领域实体。
        :returns: 除权除息事件信息 DTO。
        """
        return cls(
            event_type=entity.event_type,
            ex_date=entity.ex_date,
            record_date=entity.record_date,
            pay_date=entity.pay_date,
            announced_at=entity.announced_at,
            cash_amount=entity.cash_amount,
            split_from=entity.split_from,
            split_to=entity.split_to,
            rights_price=entity.rights_price,
            description=entity.description,
            source=entity.source,
        )


class CorporateActionListDetail(BaseModel, frozen=True):
    """单只上市证券在 `as_of` 时间锁下的除权除息事件详情 DTO，实现 `CompanyIndex` 与 `SecurityIndex`。"""

    #: 所属公司整数 ID。
    company_id: int
    #: 标准证券唯一标识。
    security_id: str
    #: 公司标准中文简称。
    canonical_name: str
    #: 除权事件计价币种枚举。
    currency: Currency
    #: 本次查询生效的时间锁截止日。
    as_of: date
    #: 按 `(ex_date, event_type)` 升序排列的已生效除权事件列表；无事件时为空列表。
    events: list[CorporateActionInfo]

    def get_company_index(self) -> int:
        """读取所属公司整数标识。

        :returns: 正整数公司 ID。
        """
        return self.company_id

    def get_security_coord(self) -> SecurityCoord:
        """读取上市证券全局唯一坐标。

        :returns: 证券坐标值对象。
        """
        return SecurityCoord.parse(self.security_id)

    @classmethod
    def from_entity(
        cls,
        company: CompanyEntity,
        security: SecurityEntity,
        events: list[CorporateActionEntity],
        *,
        as_of: date,
        schedule: CorporateActionScheduleEntity | None = None,
    ) -> Self:
        """从公司、证券实体与筛选后的除权事件列表组装除权详情 DTO。

        :param company: 所属公司聚合根实体。
        :param security: 目标上市证券实体。
        :param events: 经 `as_of` 与可选条件过滤后的除权事件实体列表。
        :param as_of: 本次查询生效的时间锁截止日。
        :param schedule: 可选的底层除权事件集合实体（提供时以其币种为准，否则回退至证券币种）。
        :returns: 除权除息事件列表详情 DTO。
        """
        currency = schedule.currency if schedule is not None else security.currency
        return cls(
            company_id=company.company_id,
            security_id=security.coord.get_security_id(),
            canonical_name=company.canonical_name,
            currency=currency,
            as_of=as_of,
            events=[CorporateActionInfo.from_entity(event) for event in events],
        )


class FinancialReportInfo(BaseModel, frozen=True):
    """单份交易所一手官方财报原件元数据及本地受控 PDF 路径 DTO。"""

    #: 交易所官方发布日期（时间锁过滤依据）。
    published_at: date
    #: 交易所精确到分钟的发布时间文本，按日披露时为空。
    published_datetime: str | None
    #: 财报会计报告期截止日。
    period_end: date
    #: 官方定期报告或港股业绩公告类型枚举。
    report_type: ReportType
    #: 交易所官方原文标题。
    title: str
    #: 官方披露平台标识（如 `cninfo`、`hkexnews`）。
    source: str
    #: 交易所原件 PDF 官方直链。
    source_url: str
    #: 相对工作区根目录的本地 PDF 原件受控路径（使用正斜杠，方便代理或脚本直接定位原件）。
    local_pdf_path: str

    @classmethod
    def from_entity(
        cls,
        entity: FinancialReportFilingEntity,
        *,
        local_pdf_path: str,
    ) -> Self:
        """从官方财报条目实体与解析后的工作区相对路径投影为输出 DTO。

        :param entity: 财报原件登记条目实体。
        :param local_pdf_path: 经仓储校验后格式化为相对工作区根目录的 PDF 路径。
        :returns: 官方财报原件信息 DTO。
        """
        return cls(
            published_at=entity.published_at,
            published_datetime=entity.published_datetime,
            period_end=entity.period_end,
            report_type=entity.report_type,
            title=entity.title,
            source=entity.source,
            source_url=entity.source_url,
            local_pdf_path=local_pdf_path,
        )


class FinancialReportListDetail(BaseModel, frozen=True):
    """单个上市市场在 `as_of` 时间锁下已公开财报原件目录详情 DTO，实现 `CompanyIndex` 与 `SecurityIndex`。"""

    #: 所属公司整数 ID。
    company_id: int
    #: 标准证券唯一标识。
    security_id: str
    #: 公司标准中文简称。
    canonical_name: str
    #: 本次查询生效的时间锁截止日。
    as_of: date
    #: 按 `(published_at, period_end)` 倒序排列的已公开财报原件列表；无记录时为空列表。
    reports: list[FinancialReportInfo]

    def get_company_index(self) -> int:
        """读取所属公司整数标识。

        :returns: 正整数公司 ID。
        """
        return self.company_id

    def get_security_coord(self) -> SecurityCoord:
        """读取上市证券全局唯一坐标。

        :returns: 证券坐标值对象。
        """
        return SecurityCoord.parse(self.security_id)

    @classmethod
    def from_entity(
        cls,
        company: CompanyEntity,
        security: SecurityEntity,
        report_pairs: list[tuple[FinancialReportFilingEntity, str]],
        *,
        as_of: date,
        catalog: FinancialReportCatalogEntity | None = None,
    ) -> Self:
        """从公司、证券实体及 `(财报条目, 本地相对路径)` 列表组装官方财报目录详情 DTO。

        :param company: 所属公司聚合根实体。
        :param security: 目标上市证券实体。
        :param report_pairs: 经时间锁过滤与原件路径校验后的 `(FinancialReportFilingEntity, local_pdf_path)` 列表。
        :param as_of: 本次查询生效的时间锁截止日。
        :param catalog: 可选的财报目录聚合根实体（预留一致性审计扩展）。
        :returns: 官方财报目录详情 DTO。
        """
        _ = catalog
        return cls(
            company_id=company.company_id,
            security_id=security.coord.get_security_id(),
            canonical_name=company.canonical_name,
            as_of=as_of,
            reports=[
                FinancialReportInfo.from_entity(filing, local_pdf_path=pdf_path)
                for filing, pdf_path in report_pairs
            ],
        )


class AnnouncementInfo(BaseModel, frozen=True):
    """单条交易所一手其他法定公告元数据、官方直链列表及可选本地原件路径 DTO。"""

    #: 交易所官方唯一公告编号。
    announcement_id: str
    #: 交易所官方发布日期（时间锁过滤依据）。
    published_at: date
    #: 交易所精确到分钟的发布时间文本，缺失时为空。
    published_datetime: str | None
    #: 跨市场统一的 10+2 法定公告分类枚举。
    category: AnnouncementCategory
    #: 交易所官方原文标题。
    title: str
    #: 交易所官方原始分类标签列表。
    exchange_tags: list[str]
    #: 官方披露平台标识（如 `cninfo`、`hkexnews`）。
    source: str
    #: 一手官方原件 URL 列表（支持多链接）。
    source_urls: list[str]
    #: 相对工作区根目录的本地 PDF 原件受控路径；仅存 JSON 元数据或无原件文件时为空。
    local_pdf_path: str | None

    @classmethod
    def from_entity(
        cls,
        entity: AnnouncementEntity,
        *,
        local_pdf_path: str | None,
    ) -> Self:
        """从法定公告领域实体与可选受控本地路径投影为输出 DTO。

        :param entity: 法定公告领域实体。
        :param local_pdf_path: 经仓储校验后格式化为相对工作区根目录的 PDF 路径；无本地原件时为 None。
        :returns: 法定公告信息 DTO。
        """
        return cls(
            announcement_id=entity.announcement_id,
            published_at=entity.published_at,
            published_datetime=entity.published_datetime,
            category=entity.category,
            title=entity.title,
            exchange_tags=list(entity.exchange_tags),
            source=entity.source,
            source_urls=list(entity.source_urls),
            local_pdf_path=local_pdf_path,
        )


class AnnouncementListDetail(BaseModel, frozen=True):
    """单个上市市场在 `as_of` 时间锁下已公开法定公告列表详情 DTO，实现 `CompanyIndex` 与 `SecurityIndex`。"""

    #: 所属公司整数 ID。
    company_id: int
    #: 标准证券唯一标识。
    security_id: str
    #: 公司标准中文简称。
    canonical_name: str
    #: 本次查询生效的时间锁截止日。
    as_of: date
    #: 按发布时间倒序排列的已公开法定公告列表；无匹配时为空列表。
    announcements: list[AnnouncementInfo]

    def get_company_index(self) -> int:
        """读取所属公司整数标识。

        :returns: 正整数公司 ID。
        """
        return self.company_id

    def get_security_coord(self) -> SecurityCoord:
        """读取上市证券全局唯一坐标。

        :returns: 证券坐标值对象。
        """
        return SecurityCoord.parse(self.security_id)

    @classmethod
    def from_entity(
        cls,
        company: CompanyEntity,
        security: SecurityEntity,
        announcement_pairs: list[tuple[AnnouncementEntity, str | None]],
        *,
        as_of: date,
        catalog: AnnouncementCatalogEntity | None = None,
    ) -> Self:
        """从公司、证券实体及 `(公告实体, 可选本地相对路径)` 列表组装法定公告详情 DTO。

        :param company: 所属公司聚合根实体。
        :param security: 目标上市证券实体。
        :param announcement_pairs: 经时间锁过滤与可选原件校验后的 `(AnnouncementEntity, local_pdf_path)` 列表。
        :param as_of: 本次查询生效的时间锁截止日。
        :param catalog: 可选的法定公告目录聚合根实体（预留一致性审计扩展）。
        :returns: 法定公告列表详情 DTO。
        """
        _ = catalog
        return cls(
            company_id=company.company_id,
            security_id=security.coord.get_security_id(),
            canonical_name=company.canonical_name,
            as_of=as_of,
            announcements=[
                AnnouncementInfo.from_entity(item, local_pdf_path=pdf_path)
                for item, pdf_path in announcement_pairs
            ],
        )
