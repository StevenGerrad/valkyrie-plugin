"""定义 Phase 1C-1 股本交易指标、宽基指数与估值分位、全市场资金面及宏观利率/汇率的入参与输出 DTO。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated, Self

from pydantic import BaseModel, Field, model_validator

from scenario.common.enums import (
    BarPeriod,
    Currency,
    HsgtChannel,
    MarketRegion,
    RateSeriesType,
    ValuationWindow,
)
from scenario.common.index import SecurityCoord
from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    PlainDecimal,
)
from scenario.schema.entity.company_entity import CompanyEntity, SecurityEntity
from scenario.schema.entity.macro_data_entity import (
    CnGovBondYieldEntity,
    CnLprRecordEntity,
    DxyBarEntity,
    FxRateRecordEntity,
    UsFedEffrEntity,
    UsTreasuryYieldEntity,
)
from scenario.schema.entity.market_benchmark_entity import (
    CnMarginRecordEntity,
    ComputedIndexBarEntity,
    HsgtFlowRecordEntity,
    MarketIndexMetaEntity,
    MarketIndexValuationEntity,
)
from scenario.schema.entity.share_capital_entity import ShareCapitalRecordEntity
from scenario.schema.metrics import (
    CnTwoMarketTurnoverEntity,
    ComputedSecurityDailyMetricEntity,
    IndexValuationSummaryEntity,
    ValuationWindowStatsEntity,
)

_QUANT_2 = Decimal("0.01")
_QUANT_4 = Decimal("0.0001")
_QUANT_6 = Decimal("0.000001")


def _q(val: Decimal | None, quant: Decimal) -> Decimal | None:
    """对非空计算结果执行 `ROUND_HALF_UP` 定点量化。

    :param val: 原始 `Decimal` 或 None。
    :param quant: 量化精度模板。
    :returns: 量化后的 `Decimal` 或 None。
    """
    if val is None:
        return None
    return val.quantize(quant, rounding=ROUND_HALF_UP)


# =============================================================================
# 1. 公司股本结构与实时换手率 / 市值指标
# =============================================================================


class GetSecurityCapitalMetricsParam(BaseModel, frozen=True):
    """在 `as_of` 时间锁下查询单只证券股本变动表及按日实时换手率/市值指标的入参。"""

    #: 强制时间锁截止日（含当天）：仅纳入 `trade_date <= as_of` 日线与 `effective_date <= as_of` 股本记录。
    as_of: date
    #: 可选指标序列起始交易日（含当天），为空时不限起点。
    start_date: date | None = None
    #: 最多返回靠近 `as_of` 的最近 N 个交易日指标（1 至 1000，默认 120；传空返回区间全量）。
    limit: Annotated[int, Field(strict=True, ge=1, le=1000)] | None = 120
    #: 为 True 时在出参中附带截至 `as_of` 的股本结构变动明细列表。
    include_capital_events: bool = True

    @model_validator(mode="after")
    def _validate_date_range(self) -> Self:
        """校验 `start_date <= as_of`。

        :returns: 校验通过的参数实例。
        :raises ValueError: 起始日期晚于 `as_of` 时抛出。
        """
        if self.start_date is not None and self.start_date > self.as_of:
            raise ValueError(f"start_date ({self.start_date}) 不能晚于 as_of ({self.as_of})")
        return self


class ShareCapitalEventInfo(BaseModel, frozen=True):
    """单条股本结构变动事件输出 DTO。"""

    #: 股本结构生效日期。
    effective_date: date
    #: 官方公告日，缺失时为空。
    announced_at: date | None
    #: 总股本（股）。
    total_shares: PlainDecimal
    #: 可流通股本（股）。
    float_shares: PlainDecimal
    #: 限售股本（股），无分项时为空。
    restricted_shares: PlainDecimal | None
    #: 股本变动原因原文，缺失时为空。
    change_reason: str | None
    #: 溯源数据来源标识。
    source: str

    @classmethod
    def from_entity(cls, entity: ShareCapitalRecordEntity) -> Self:
        """从股本变动领域实体投影为输出 DTO。

        :param entity: 股本结构变动实体。
        :returns: 股本变动信息 DTO。
        """
        return cls(
            effective_date=entity.effective_date,
            announced_at=entity.announced_at,
            total_shares=entity.total_shares,
            float_shares=entity.float_shares,
            restricted_shares=entity.restricted_shares,
            change_reason=entity.change_reason,
            source=entity.source,
        )


class SecurityDailyMetricInfo(BaseModel, frozen=True):
    """单只证券单日基于纯不复权日线与生效股本实时计算的交易估值指标 DTO。"""

    #: 交易日。
    trade_date: date
    #: 当日纯不复权收盘价。
    close: PlainDecimal
    #: 当日成交量（股）。
    volume: PlainDecimal
    #: 当日成交额（元/港元），缺失时为空。
    amount: PlainDecimal | None
    #: 当日成交均价 VWAP（`amount / volume`，量化至 4 位小数），缺失时为空。
    vwap: PlainDecimal | None
    #: 当日生效总股本（股），无股本记录时为空。
    total_shares: PlainDecimal | None
    #: 当日生效可流通股本（股），无股本记录时为空。
    float_shares: PlainDecimal | None
    #: 当日实时换手率百分比（`volume / float_shares * 100`，量化至 4 位小数），缺失时为空。
    turnover_rate_pct: PlainDecimal | None
    #: 当日总市值（`close * total_shares`，元/港元，量化至 2 位小数），缺失时为空。
    total_market_cap: PlainDecimal | None
    #: 当日流通市值（`close * float_shares`，元/港元，量化至 2 位小数），缺失时为空。
    float_market_cap: PlainDecimal | None

    @classmethod
    def from_entity(cls, entity: ComputedSecurityDailyMetricEntity) -> Self:
        """从内存计算单日交易指标实体投影为输出 DTO。

        :param entity: 单日交易指标计算实体。
        :returns: 交易估值指标 DTO。
        """
        return cls(
            trade_date=entity.trade_date,
            close=entity.close,
            volume=entity.volume,
            amount=entity.amount,
            vwap=_q(entity.vwap, _QUANT_4),
            total_shares=entity.total_shares,
            float_shares=entity.float_shares,
            turnover_rate_pct=_q(entity.turnover_rate_pct, _QUANT_4),
            total_market_cap=_q(entity.total_market_cap, _QUANT_2),
            float_market_cap=_q(entity.float_market_cap, _QUANT_2),
        )


class SecurityCapitalMetricsDetail(BaseModel, frozen=True):
    """单只证券在 `as_of` 时间锁下的股本变动历史与实时换手率/市值详情 DTO，实现 `CompanyIndex` 与 `SecurityIndex`。"""

    #: 所属公司整数 ID。
    company_id: int
    #: 标准证券唯一标识。
    security_id: str
    #: 公司标准中文简称（按 `as_of` 历史投影）。
    canonical_name: str
    #: 计价币种枚举。
    currency: Currency
    #: 本次查询生效的时间锁截止日。
    as_of: date
    #: 截至 `as_of` 生效的股本变动明细（`include_capital_events=False` 时为空列表）。
    capital_events: list[ShareCapitalEventInfo]
    #: 按 `trade_date` 升序排列的实时日度交易与市值指标序列。
    daily_metrics: list[SecurityDailyMetricInfo]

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
        capital_events: list[ShareCapitalRecordEntity],
        daily_metrics: list[ComputedSecurityDailyMetricEntity],
        *,
        as_of: date,
        canonical_name: str | None = None,
    ) -> Self:
        """从公司/证券实体、股本记录与计算指标列表组装详情 DTO。

        :param company: 公司聚合根实体。
        :param security: 上市证券实体。
        :param capital_events: 经时间锁过滤的股本变动记录列表。
        :param daily_metrics: 实时计算得到的日度指标列表。
        :param as_of: 时间锁截止日。
        :param canonical_name: 可选按 `as_of` 投影后的历史简称。
        :returns: 股本与交易估值详情 DTO。
        """
        return cls(
            company_id=company.company_id,
            security_id=security.coord.get_security_id(),
            canonical_name=canonical_name or company.canonical_name,
            currency=security.currency,
            as_of=as_of,
            capital_events=[ShareCapitalEventInfo.from_entity(e) for e in capital_events],
            daily_metrics=[SecurityDailyMetricInfo.from_entity(m) for m in daily_metrics],
        )


# =============================================================================
# 2. 宽基大盘指数行情与官方估值分位
# =============================================================================


class MarketIndexInfo(BaseModel, frozen=True):
    """宽基大盘指数精简元数据输出 DTO，实现 `MarketIndexIndex`。"""

    #: 规范宽基指数唯一标识（如 `CSI.000300`）。
    index_id: str
    #: 原始指数代码。
    code: str
    #: 指数中文标准名称。
    name: str
    #: 所属市场区域（`CN` / `HK` / `US`）。
    market: MarketRegion
    #: 成交额计价币种。
    currency: Currency
    #: 编制机构或来源标识。
    provider: str
    #: 是否具备指数公司官方每日原始估值文件。
    has_official_valuation: bool

    def get_index_id(self) -> str:
        """读取宽基指数全局唯一标识。

        :returns: 规范指数标识字符串。
        """
        return self.index_id

    @classmethod
    def from_entity(cls, entity: MarketIndexMetaEntity) -> Self:
        """从宽基指数元数据实体投影为输出 DTO。

        :param entity: 宽基指数元数据实体。
        :returns: 宽基指数信息 DTO。
        """
        return cls(
            index_id=entity.get_index_id(),
            code=entity.code,
            name=entity.name,
            market=entity.market,
            currency=entity.currency,
            provider=entity.provider,
            has_official_valuation=entity.has_official_valuation,
        )


class GetIndexPricesParam(BaseModel, frozen=True):
    """在 `as_of` 时间锁下查询单条宽基指数日/周/月线行情的业务入参。"""

    #: 强制时间锁截止日（含当天）。
    as_of: date
    #: 可选查询起始交易日（含当天）。
    start_date: date | None = None
    #: K 线周期（`daily` / `weekly` / `monthly`，默认日线）。
    period: BarPeriod = BarPeriod.DAILY
    #: 最多返回靠近 `as_of` 的最近 N 根 K 线（1 至 1000，默认 120；传空返回区间全量）。
    limit: Annotated[int, Field(strict=True, ge=1, le=1000)] | None = 120

    @model_validator(mode="after")
    def _validate_date_range(self) -> Self:
        """校验 `start_date <= as_of`。

        :returns: 校验通过的参数实例。
        :raises ValueError: 起始日期晚于 `as_of` 时抛出。
        """
        if self.start_date is not None and self.start_date > self.as_of:
            raise ValueError(f"start_date ({self.start_date}) 不能晚于 as_of ({self.as_of})")
        return self


class MarketIndexBarInfo(BaseModel, frozen=True):
    """单根宽基指数日线/周线/月线输出 DTO。"""

    #: 周期收盘代表交易日。
    trade_date: date
    #: 周期首个实际交易日。
    period_start_date: date
    #: 周期开盘点位。
    open: PlainDecimal
    #: 周期最高点位。
    high: PlainDecimal
    #: 周期最低点位。
    low: PlainDecimal
    #: 周期收盘点位。
    close: PlainDecimal
    #: 周期累计成交量（股），境外指数缺失时为空。
    volume: PlainDecimal | None
    #: 周期累计成交额（元/港元/美元），美股指数缺失时为空。
    amount: PlainDecimal | None

    @classmethod
    def from_entity(cls, entity: ComputedIndexBarEntity) -> Self:
        """从指数 K 线计算实体投影为输出 DTO。

        :param entity: 指数 K 线计算实体。
        :returns: 指数 K 线输出 DTO。
        """
        return cls(
            trade_date=entity.trade_date,
            period_start_date=entity.period_start_date,
            open=entity.open,
            high=entity.high,
            low=entity.low,
            close=entity.close,
            volume=entity.volume,
            amount=entity.amount,
        )


class MarketIndexSeriesDetail(BaseModel, frozen=True):
    """单条宽基指数在 `as_of` 时间锁下的行情序列详情 DTO，实现 `MarketIndexIndex`。"""

    #: 规范宽基指数唯一标识。
    index_id: str
    #: 指数中文标准名称。
    name: str
    #: 所属市场区域。
    market: MarketRegion
    #: 成交额计价币种。
    currency: Currency
    #: 本次查询生效的时间锁截止日。
    as_of: date
    #: 本次查询生效的 K 线周期。
    period: BarPeriod
    #: 按 `trade_date` 升序排列的指数 K 线列表。
    bars: list[MarketIndexBarInfo]

    def get_index_id(self) -> str:
        """读取宽基指数全局唯一标识。

        :returns: 规范指数标识字符串。
        """
        return self.index_id

    @classmethod
    def from_entity(
        cls,
        meta: MarketIndexMetaEntity,
        bars: list[ComputedIndexBarEntity],
        *,
        as_of: date,
        period: BarPeriod,
    ) -> Self:
        """从指数元数据与计算 K 线列表组装详情 DTO。

        :param meta: 宽基指数元数据实体。
        :param bars: 聚合后的指数 K 线列表。
        :param as_of: 时间锁截止日。
        :param period: K 线周期枚举。
        :returns: 指数行情序列详情 DTO。
        """
        return cls(
            index_id=meta.get_index_id(),
            name=meta.name,
            market=meta.market,
            currency=meta.currency,
            as_of=as_of,
            period=period,
            bars=[MarketIndexBarInfo.from_entity(bar) for bar in bars],
        )


class GetIndexValuationParam(BaseModel, frozen=True):
    """在 `as_of` 时间锁下查询宽基指数官方原始估值序列及实时历史分位/股债性价比的入参。"""

    #: 强制时间锁截止日（含当天）。
    as_of: date
    #: 可选明细序列起始交易日（不影响 3y/5y/10y/all 全历史分位计算）。
    start_date: date | None = None
    #: 最多返回靠近 `as_of` 的最近 N 条估值明细（1 至 1000，默认 60；传空返区间全量）。
    limit: Annotated[int, Field(strict=True, ge=1, le=1000)] | None = 60
    #: 为 True 且目标为 A 股指数时，自动联动截至 `as_of` 最新中债 10Y 收益率计算股债性价比。
    include_equity_risk_premium: bool = True

    @model_validator(mode="after")
    def _validate_date_range(self) -> Self:
        """校验 `start_date <= as_of`。

        :returns: 校验通过的参数实例。
        :raises ValueError: 起始日期晚于 `as_of` 时抛出。
        """
        if self.start_date is not None and self.start_date > self.as_of:
            raise ValueError(f"start_date ({self.start_date}) 不能晚于 as_of ({self.as_of})")
        return self


class ValuationWindowStatsInfo(BaseModel, frozen=True):
    """单个回溯窗口内的指数 PE 历史分位统计输出 DTO。"""

    #: 窗口内有效样本交易日数。
    sample_count: int
    #: 窗口内最低 `pe_ttm`。
    min_pe: PlainDecimal
    #: 窗口内中位数 `pe_ttm`（量化至 4 位小数）。
    median_pe: PlainDecimal
    #: 窗口内最高 `pe_ttm`。
    max_pe: PlainDecimal
    #: 最新 `pe_ttm` 在窗口内的经验分位百分比（0~100，量化至 2 位小数）。
    percentile_pct: PlainDecimal

    @classmethod
    def from_entity(cls, entity: ValuationWindowStatsEntity) -> Self:
        """从窗口统计计算实体投影为输出 DTO。

        :param entity: 估值窗口统计实体。
        :returns: 窗口统计 DTO。
        """
        return cls(
            sample_count=entity.sample_count,
            min_pe=entity.min_pe,
            median_pe=entity.median_pe.quantize(_QUANT_4, rounding=ROUND_HALF_UP),
            max_pe=entity.max_pe,
            percentile_pct=entity.percentile_pct.quantize(_QUANT_2, rounding=ROUND_HALF_UP),
        )


class IndexValuationSummaryInfo(BaseModel, frozen=True):
    """宽基指数截至 `as_of` 的实时估值分位与股债性价比摘要 DTO。"""

    #: 截至 `as_of` 最近一个有效估值交易日。
    latest_trade_date: date
    #: 该日官方滚动市盈率 `pe_ttm`。
    latest_pe_ttm: PlainDecimal
    #: `3y` / `5y` / `10y` / `all` 四个窗口的实时分位统计映射。
    windows: dict[ValuationWindow, ValuationWindowStatsInfo]
    #: 联动计算股债性价比所采用的中债 10Y 交易日，未启用或缺失时为空。
    cn_10y_yield_date: date | None
    #: 截至 `as_of` 最新中债 10 年期国债收益率（%），未启用或缺失时为空。
    cn_10y_yield_pct: PlainDecimal | None
    #: 实时股债性价比（`100 / latest_pe_ttm - cn_10y_yield_pct`，%，量化至 4 位小数），无法计算时为空。
    equity_risk_premium_pct: PlainDecimal | None

    @classmethod
    def from_entity(cls, entity: IndexValuationSummaryEntity) -> Self:
        """从估值汇总计算实体投影为输出 DTO。

        :param entity: 估值汇总实体。
        :returns: 估值摘要 DTO。
        """
        return cls(
            latest_trade_date=entity.latest_trade_date,
            latest_pe_ttm=entity.latest_pe_ttm,
            windows={
                win: ValuationWindowStatsInfo.from_entity(stats)
                for win, stats in entity.windows.items()
            },
            cn_10y_yield_date=entity.cn_10y_yield_date,
            cn_10y_yield_pct=entity.cn_10y_yield_pct,
            equity_risk_premium_pct=_q(entity.equity_risk_premium_pct, _QUANT_4),
        )


class IndexValuationPointInfo(BaseModel, frozen=True):
    """单日宽基指数官方原始估值输出 DTO。"""

    #: 交易日。
    trade_date: date
    #: 官方滚动市盈率 `pe_ttm`，缺失时为空。
    pe_ttm: PlainDecimal | None
    #: 官方市净率，缺失时为空。
    pb: PlainDecimal | None
    #: 官方股息率（%），缺失时为空。
    dividend_yield: PlainDecimal | None
    #: 官方数据源标识。
    source: str

    @classmethod
    def from_entity(cls, entity: MarketIndexValuationEntity) -> Self:
        """从单日指数官方估值实体投影为输出 DTO。

        :param entity: 单日官方估值实体。
        :returns: 单日估值 DTO。
        """
        return cls(
            trade_date=entity.trade_date,
            pe_ttm=entity.pe_ttm,
            pb=entity.pb,
            dividend_yield=entity.dividend_yield,
            source=entity.source,
        )


class IndexValuationDetail(BaseModel, frozen=True):
    """单条宽基指数在 `as_of` 时间锁下的官方估值序列与实时历史分位/股债性价比详情 DTO。"""

    #: 规范宽基指数唯一标识。
    index_id: str
    #: 指数中文标准名称。
    name: str
    #: 本次查询生效的时间锁截止日。
    as_of: date
    #: 该指数是否具备官方每日原始估值数据。
    has_official_valuation: bool
    #: 截至 `as_of` 的实时分位与股债性价比摘要，无有效估值时为空。
    summary: IndexValuationSummaryInfo | None
    #: 按 `trade_date` 升序排列的每日原始估值明细列表。
    series: list[IndexValuationPointInfo]

    def get_index_id(self) -> str:
        """读取宽基指数全局唯一标识。

        :returns: 规范指数标识字符串。
        """
        return self.index_id

    @classmethod
    def from_entity(
        cls,
        meta: MarketIndexMetaEntity,
        summary: IndexValuationSummaryEntity | None,
        series: list[MarketIndexValuationEntity],
        *,
        as_of: date,
    ) -> Self:
        """从指数元数据、汇总实体与明细列表组装估值详情 DTO。

        :param meta: 指数元数据实体。
        :param summary: 实时计算的估值分位摘要或 None。
        :param series: 筛选后的每日官方估值实体列表。
        :param as_of: 时间锁截止日。
        :returns: 指数估值详情 DTO。
        """
        return cls(
            index_id=meta.get_index_id(),
            name=meta.name,
            as_of=as_of,
            has_official_valuation=meta.has_official_valuation,
            summary=IndexValuationSummaryInfo.from_entity(summary) if summary is not None else None,
            series=[IndexValuationPointInfo.from_entity(item) for item in series],
        )


# =============================================================================
# 3. 全市场官方资金面（两融 + 沪深港通 + 沪深两市总成交额）
# =============================================================================


class GetMarketFlowsParam(BaseModel, frozen=True):
    """在 `as_of` 时间锁下查询全市场官方资金面（两融、沪深港通与沪深两市总成交额）的业务入参。"""

    #: 强制时间锁截止日（含当天）。
    as_of: date
    #: 可选查询起始交易日（含当天）。
    start_date: date | None = None
    #: 是否返回 A 股全市场两融余额与杠杆率序列。
    include_margin: bool = True
    #: 是否返回沪深港通官方流水序列。
    include_hsgt: bool = True
    #: 可选沪深港通通道白名单，为空时返回全部 4 通道。
    hsgt_channels: list[HsgtChannel] | None = None
    #: 是否返回实时合算的沪深两市总成交额（`SSE.000001 + SZSE.399001`）。
    include_cn_two_market_turnover: bool = True
    #: 每组序列最多返回靠近 `as_of` 的最近 N 个交易日（1 至 500，默认 60）。
    limit: Annotated[int, Field(strict=True, ge=1, le=500)] = 60

    @model_validator(mode="after")
    def _validate_date_range(self) -> Self:
        """校验 `start_date <= as_of`。

        :returns: 校验通过的参数实例。
        :raises ValueError: 起始日期晚于 `as_of` 时抛出。
        """
        if self.start_date is not None and self.start_date > self.as_of:
            raise ValueError(f"start_date ({self.start_date}) 不能晚于 as_of ({self.as_of})")
        return self


class CnMarginInfo(BaseModel, frozen=True):
    """A 股全市场单日融资融券官方汇总与实时杠杆率输出 DTO。"""

    #: 交易日。
    trade_date: date
    #: 全市场融资余额（元），缺失时为空。
    margin_balance: PlainDecimal | None
    #: 全市场融券余额（元），缺失时为空。
    short_balance: PlainDecimal | None
    #: 全市场两融总余额（元），缺失时为空。
    total_balance: PlainDecimal | None
    #: 当日 A 股流通总市值（元），缺失时为空。
    float_market_cap: PlainDecimal | None
    #: 实时融资余额占流通市值百分比（`margin_balance / float_market_cap * 100`，量化至 4 位小数）。
    leverage_ratio_pct: PlainDecimal | None
    #: 币种（`CNY`）。
    currency: Currency

    @classmethod
    def from_entity(cls, entity: CnMarginRecordEntity) -> Self:
        """从两融汇总领域实体投影为输出 DTO。

        :param entity: 两融汇总实体。
        :returns: 两融信息 DTO。
        """
        return cls(
            trade_date=entity.trade_date,
            margin_balance=entity.margin_balance,
            short_balance=entity.short_balance,
            total_balance=entity.total_balance,
            float_market_cap=entity.float_market_cap,
            leverage_ratio_pct=_q(entity.leverage_ratio_pct(), _QUANT_4),
            currency=entity.currency,
        )


class HsgtFlowInfo(BaseModel, frozen=True):
    """沪深港通单通道单日官方跨境资金流水输出 DTO。"""

    #: 交易日。
    trade_date: date
    #: 通道枚举（沪股通/深股通/港股通沪/港股通深）。
    channel: HsgtChannel
    #: 结算币种（北向 `CNY`，南向 `HKD`）。
    currency: Currency
    #: 买入成交额（元/港元）；2024-08-19 起北向官方停披为空。
    buy_amount: PlainDecimal | None
    #: 卖出成交额（元/港元）；2024-08-19 起北向官方停披为空。
    sell_amount: PlainDecimal | None
    #: 买卖总成交额（元/港元）。
    total_turnover: PlainDecimal | None
    #: 净买入额（元/港元）；2024-08-19 起北向官方停披为空。
    net_buy_amount: PlainDecimal | None

    @classmethod
    def from_entity(cls, entity: HsgtFlowRecordEntity) -> Self:
        """从沪深港通流水领域实体投影为输出 DTO。

        :param entity: 沪深港通流水实体。
        :returns: 沪深港通流水 DTO。
        """
        return cls(
            trade_date=entity.trade_date,
            channel=entity.channel,
            currency=entity.currency,
            buy_amount=entity.buy_amount,
            sell_amount=entity.sell_amount,
            total_turnover=entity.total_turnover,
            net_buy_amount=entity.net_buy_amount,
        )


class CnTwoMarketTurnoverInfo(BaseModel, frozen=True):
    """单日实时合算的沪深两市总成交额输出 DTO。"""

    #: 交易日。
    trade_date: date
    #: 上证综指当日成交额（元）。
    sse_amount: PlainDecimal
    #: 深证成指当日成交额（元）。
    szse_amount: PlainDecimal
    #: 沪深两市合计总成交额（元）。
    total_amount: PlainDecimal
    #: 币种（`CNY`）。
    currency: Currency

    @classmethod
    def from_entity(cls, entity: CnTwoMarketTurnoverEntity) -> Self:
        """从两市总成交额计算实体投影为输出 DTO。

        :param entity: 两市总成交额实体。
        :returns: 两市总成交额 DTO。
        """
        return cls(
            trade_date=entity.trade_date,
            sse_amount=entity.sse_amount,
            szse_amount=entity.szse_amount,
            total_amount=entity.total_amount,
            currency=entity.currency,
        )


class MarketFlowsDetail(BaseModel, frozen=True):
    """在 `as_of` 时间锁下聚合返回的全市场官方资金面详情 DTO。"""

    #: 本次查询生效的时间锁截止日。
    as_of: date
    #: A 股全市场两融余额与杠杆率序列。
    cn_margin: list[CnMarginInfo]
    #: 沪深港通 4 通道官方流水序列。
    hsgt_flows: list[HsgtFlowInfo]
    #: 沪深两市总成交额序列（`SSE.000001 + SZSE.399001`）。
    cn_two_market_turnover: list[CnTwoMarketTurnoverInfo]


# =============================================================================
# 4. 宏观金融基准：利率与汇率 / 美元指数
# =============================================================================


class GetMacroRatesParam(BaseModel, frozen=True):
    """在 `as_of` 时间锁下查询核心基准利率序列（支持快照模式 `latest_only`）的业务入参。"""

    #: 强制时间锁截止日（含当天）。
    as_of: date
    #: 可选查询起始日期（含当天）。
    start_date: date | None = None
    #: 可选利率序列白名单，为空时返回全部 4 组（LPR、中债、美联储 EFFR、美债）。
    series: list[RateSeriesType] | None = None
    #: 为 True 时每组仅返回截至 `as_of` 最新 1 条记录（优先于 `limit`）。
    latest_only: bool = False
    #: 每组序列最多返回靠近 `as_of` 的最近 N 条记录（1 至 500，默认 60）。
    limit: Annotated[int, Field(strict=True, ge=1, le=500)] = 60

    @model_validator(mode="after")
    def _validate_date_range(self) -> Self:
        """校验 `start_date <= as_of`。

        :returns: 校验通过的参数实例。
        :raises ValueError: 起始日期晚于 `as_of` 时抛出。
        """
        if self.start_date is not None and self.start_date > self.as_of:
            raise ValueError(f"start_date ({self.start_date}) 不能晚于 as_of ({self.as_of})")
        return self


class CnLprInfo(BaseModel, frozen=True):
    """中国 LPR 单条官方记录 DTO（百分比数值）。"""

    #: 生效/公布日期。
    effective_date: date
    #: 1 年期 LPR（%），缺失时为空。
    lpr_1y: PlainDecimal | None
    #: 5 年期以上 LPR（%），缺失时为空。
    lpr_5y: PlainDecimal | None

    @classmethod
    def from_entity(cls, entity: CnLprRecordEntity) -> Self:
        """从 LPR 领域实体投影为输出 DTO。

        :param entity: LPR 领域实体。
        :returns: LPR 信息 DTO。
        """
        return cls(
            effective_date=entity.effective_date,
            lpr_1y=entity.lpr_1y,
            lpr_5y=entity.lpr_5y,
        )


class CnGovBondYieldInfo(BaseModel, frozen=True):
    """中债国债收益率曲线单日 DTO（百分比数值）。"""

    #: 交易日。
    trade_date: date
    #: 2 年期收益率（%）。
    y2: PlainDecimal | None
    #: 5 年期收益率（%）。
    y5: PlainDecimal | None
    #: 10 年期收益率（%）。
    y10: PlainDecimal | None
    #: 30 年期收益率（%）。
    y30: PlainDecimal | None

    @classmethod
    def from_entity(cls, entity: CnGovBondYieldEntity) -> Self:
        """从中债收益率实体投影为输出 DTO。

        :param entity: 中债收益率实体。
        :returns: 中债收益率 DTO。
        """
        return cls(
            trade_date=entity.trade_date,
            y2=entity.y2,
            y5=entity.y5,
            y10=entity.y10,
            y30=entity.y30,
        )


class UsFedEffrInfo(BaseModel, frozen=True):
    """美联储有效联邦基金利率与目标区间单日 DTO（百分比数值）。"""

    #: 生效日期。
    effective_date: date
    #: 有效联邦基金利率 EFFR（%）。
    effr: PlainDecimal | None
    #: 联邦基金目标利率下限（%）。
    target_rate_lower: PlainDecimal | None
    #: 联邦基金目标利率上限（%）。
    target_rate_upper: PlainDecimal | None

    @classmethod
    def from_entity(cls, entity: UsFedEffrEntity) -> Self:
        """从美联储 EFFR 实体投影为输出 DTO。

        :param entity: 美联储 EFFR 实体。
        :returns: EFFR 信息 DTO。
        """
        return cls(
            effective_date=entity.effective_date,
            effr=entity.effr,
            target_rate_lower=entity.target_rate_lower,
            target_rate_upper=entity.target_rate_upper,
        )


class UsTreasuryYieldInfo(BaseModel, frozen=True):
    """美国财政部国债收益率曲线单日 DTO（百分比数值）。"""

    #: 交易日。
    trade_date: date
    #: 3 个月收益率（%）。
    m3: PlainDecimal | None
    #: 2 年期收益率（%）。
    y2: PlainDecimal | None
    #: 5 年期收益率（%）。
    y5: PlainDecimal | None
    #: 10 年期收益率（%）。
    y10: PlainDecimal | None
    #: 30 年期收益率（%）。
    y30: PlainDecimal | None

    @classmethod
    def from_entity(cls, entity: UsTreasuryYieldEntity) -> Self:
        """从美债收益率实体投影为输出 DTO。

        :param entity: 美债收益率实体。
        :returns: 美债收益率 DTO。
        """
        return cls(
            trade_date=entity.trade_date,
            m3=entity.m3,
            y2=entity.y2,
            y5=entity.y5,
            y10=entity.y10,
            y30=entity.y30,
        )


class MacroRatesDetail(BaseModel, frozen=True):
    """在 `as_of` 时间锁下聚合返回的全球核心基准利率详情 DTO。"""

    #: 本次查询生效的时间锁截止日。
    as_of: date
    #: 中国 LPR 序列。
    cn_lpr: list[CnLprInfo]
    #: 中债国债收益率曲线序列。
    cn_gov_bond: list[CnGovBondYieldInfo]
    #: 美联储 EFFR 与目标利率区间序列。
    us_fed_effr: list[UsFedEffrInfo]
    #: 美国财政部国债收益率曲线序列。
    us_treasury: list[UsTreasuryYieldInfo]


class GetMacroFxParam(BaseModel, frozen=True):
    """在 `as_of` 时间锁下查询官方参考汇率与美元指数 DXY 的业务入参。"""

    #: 强制时间锁截止日（含当天）。
    as_of: date
    #: 可选查询起始交易日（含当天）。
    start_date: date | None = None
    #: 是否返回 ECB 官方参考汇率序列（含内存实时交叉汇率 `hkd_cny`）。
    include_fx_rates: bool = True
    #: 是否返回美元指数 DXY 日线序列。
    include_dxy: bool = True
    #: 为 True 时各仅返回截至 `as_of` 最新 1 条记录（优先于 `limit`）。
    latest_only: bool = False
    #: 每组序列最多返回靠近 `as_of` 的最近 N 条记录（1 至 500，默认 60）。
    limit: Annotated[int, Field(strict=True, ge=1, le=500)] = 60

    @model_validator(mode="after")
    def _validate_date_range(self) -> Self:
        """校验 `start_date <= as_of`。

        :returns: 校验通过的参数实例。
        :raises ValueError: 起始日期晚于 `as_of` 时抛出。
        """
        if self.start_date is not None and self.start_date > self.as_of:
            raise ValueError(f"start_date ({self.start_date}) 不能晚于 as_of ({self.as_of})")
        return self


class FxRateInfo(BaseModel, frozen=True):
    """单日官方参考汇率及实时计算交叉汇率 `hkd_cny` 输出 DTO。"""

    #: 交易日。
    trade_date: date
    #: 美元兑人民币汇率（USD/CNY）。
    usd_cny: PlainDecimal | None
    #: 美元兑港元汇率（USD/HKD）。
    usd_hkd: PlainDecimal | None
    #: 实时交叉汇率港元兑人民币（`usd_cny / usd_hkd`，量化至 6 位小数）。
    hkd_cny: PlainDecimal | None
    #: 欧元兑美元汇率（EUR/USD）。
    eur_usd: PlainDecimal | None
    #: 美元兑日元汇率（USD/JPY）。
    usd_jpy: PlainDecimal | None
    #: 数据来源标识。
    source: str

    @classmethod
    def from_entity(cls, entity: FxRateRecordEntity) -> Self:
        """从官方参考汇率领域实体投影为输出 DTO。

        :param entity: 官方参考汇率实体。
        :returns: 汇率信息 DTO。
        """
        return cls(
            trade_date=entity.trade_date,
            usd_cny=entity.usd_cny,
            usd_hkd=entity.usd_hkd,
            hkd_cny=_q(entity.hkd_cny(), _QUANT_6),
            eur_usd=entity.eur_usd,
            usd_jpy=entity.usd_jpy,
            source=entity.source,
        )


class DxyBarInfo(BaseModel, frozen=True):
    """美元指数 DXY 单日 OHLC 输出 DTO。"""

    #: 交易日。
    trade_date: date
    #: 开盘点位（量化至 4 位小数）。
    open: PlainDecimal
    #: 最高点位（量化至 4 位小数）。
    high: PlainDecimal
    #: 最低点位（量化至 4 位小数）。
    low: PlainDecimal
    #: 收盘点位（量化至 4 位小数）。
    close: PlainDecimal

    @classmethod
    def from_entity(cls, entity: DxyBarEntity) -> Self:
        """从 DXY 领域实体投影为输出 DTO。

        :param entity: DXY 日线实体。
        :returns: DXY 信息 DTO。
        """
        return cls(
            trade_date=entity.trade_date,
            open=entity.open.quantize(_QUANT_4, rounding=ROUND_HALF_UP),
            high=entity.high.quantize(_QUANT_4, rounding=ROUND_HALF_UP),
            low=entity.low.quantize(_QUANT_4, rounding=ROUND_HALF_UP),
            close=entity.close.quantize(_QUANT_4, rounding=ROUND_HALF_UP),
        )


class MacroFxDetail(BaseModel, frozen=True):
    """在 `as_of` 时间锁下聚合返回的官方参考汇率与美元指数详情 DTO。"""

    #: 本次查询生效的时间锁截止日。
    as_of: date
    #: 官方参考汇率序列（含实时 `hkd_cny`）。
    fx_rates: list[FxRateInfo]
    #: 美元指数 DXY 日线序列。
    dxy_bars: list[DxyBarInfo]
