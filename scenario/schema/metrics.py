"""提供无 I/O 副作用的证券换手率/市值 As-Of Join、指数周期聚合、历史估值分位与股债性价比纯领域计算函数。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from scenario.common.enums import BarPeriod, Currency, ValuationWindow
from scenario.common.errors import ScenarioDataIntegrityError
from scenario.schema.entity.market_benchmark_entity import (
    ComputedIndexBarEntity,
    MarketIndexBarEntity,
    MarketIndexValuationEntity,
)
from scenario.schema.entity.market_price_entity import MarketPriceBarEntity
from scenario.schema.entity.share_capital_entity import ShareCapitalScheduleEntity

_ZERO = Decimal("0")
_HUNDRED = Decimal("100")


@dataclass(frozen=True)
class ComputedSecurityDailyMetricEntity:
    """单只上市证券单日基于不复权日线与生效股本实时计算得到的交易与市值指标实体。"""

    #: 交易日。
    trade_date: date
    #: 当日纯不复权收盘价（市值严格基于不复权价计算）。
    close: Decimal
    #: 当日成交量（股）。
    volume: Decimal
    #: 当日成交额（交易币种元/港元），缺失时为空。
    amount: Decimal | None
    #: 当日成交均价 VWAP（`amount / volume`），成交量为 0 或成交额缺失时为空。
    vwap: Decimal | None
    #: 当日生效总股本（股），早于首条股本记录或股本表缺失时为空。
    total_shares: Decimal | None
    #: 当日生效可流通股本（股），早于首条股本记录或股本表缺失时为空。
    float_shares: Decimal | None
    #: 当日换手率百分比（`volume / float_shares * 100`），流通股本缺失或非正时为空。
    turnover_rate_pct: Decimal | None
    #: 当日总市值（`close * total_shares`，交易币种元/港元），总股本缺失时为空。
    total_market_cap: Decimal | None
    #: 当日流通市值（`close * float_shares`，交易币种元/港元），流通股本缺失时为空。
    float_market_cap: Decimal | None


@dataclass(frozen=True)
class ValuationWindowStatsEntity:
    """宽基指数在指定回溯窗口内（严格截断至 `as_of`）的市盈率历史分位统计实体。"""

    #: 回溯窗口枚举（`3y` / `5y` / `10y` / `all`）。
    window: ValuationWindow
    #: 窗口内有效 `pe_ttm` 样本交易日数。
    sample_count: int
    #: 窗口内最低 `pe_ttm`。
    min_pe: Decimal
    #: 窗口内中位数 `pe_ttm`。
    median_pe: Decimal
    #: 窗口内最高 `pe_ttm`。
    max_pe: Decimal
    #: 最新 `pe_ttm` 在窗口内的经验分位百分比（`count(pe <= latest) / N * 100`）。
    percentile_pct: Decimal


@dataclass(frozen=True)
class IndexValuationSummaryEntity:
    """宽基指数截至 `as_of` 的实时估值分位与股债性价比汇总实体。"""

    #: 截至 `as_of` 最近一个含官方 `pe_ttm` 的交易日。
    latest_trade_date: date
    #: 该交易日的官方滚动市盈率 `pe_ttm`。
    latest_pe_ttm: Decimal
    #: 3 年 / 5 年 / 10 年 / 全历史四个窗口的实时分位统计映射。
    windows: dict[ValuationWindow, ValuationWindowStatsEntity]
    #: 联动计算股债性价比所采用的中债 10Y 交易日，未启用或缺失时为空。
    cn_10y_yield_date: date | None
    #: 截至 `as_of` 最新中债 10 年期国债收益率（%），未启用或缺失时为空。
    cn_10y_yield_pct: Decimal | None
    #: 实时股债性价比 / 股权风险溢价（`100 / latest_pe_ttm - cn_10y_yield_pct`，%），无法计算时为空。
    equity_risk_premium_pct: Decimal | None


@dataclass(frozen=True)
class CnTwoMarketTurnoverEntity:
    """按交易日实时合算的沪深两市总成交额实体（`SSE.000001 + SZSE.399001`）。"""

    #: 交易日。
    trade_date: date
    #: 上证综指当日成交额（人民币元）。
    sse_amount: Decimal
    #: 深证成指当日成交额（人民币元）。
    szse_amount: Decimal
    #: 沪深两市合计总成交额（人民币元）。
    total_amount: Decimal
    #: 币种（`CNY`）。
    currency: Currency


def _subtract_years(anchor: date, years: int) -> date:
    """安全将基准日期向前推移指定自然年数（处理闰年 2 月 29 日）。

    :param anchor: 基准截止日期。
    :param years: 回溯自然年数。
    :returns: 推移后的起始日期。
    """
    target_year = anchor.year - years
    try:
        return anchor.replace(year=target_year)
    except ValueError:
        return anchor.replace(year=target_year, day=28)


def _compute_median(sorted_values: Sequence[Decimal]) -> Decimal:
    """计算已升序排列的非空 `Decimal` 序列中位数。

    :param sorted_values: 升序排列的非空数值序列。
    :returns: 中位数 `Decimal`。
    """
    count = len(sorted_values)
    mid = count // 2
    if count % 2 == 1:
        return sorted_values[mid]
    return (sorted_values[mid - 1] + sorted_values[mid]) / Decimal("2")


def compute_security_daily_metrics(
    bars: Sequence[MarketPriceBarEntity],
    capital_schedule: ShareCapitalScheduleEntity | None,
    *,
    as_of: date,
) -> list[ComputedSecurityDailyMetricEntity]:
    """在 `as_of` 时间锁下通过 $O(N+M)$ 双指针 As-Of Join 实时计算每日均价、换手率与总/流通市值。

    严格遵守金融不变量：市值与换手率必须永远基于纯不复权原始收盘价与当日生效实际股本计算，
    且仅纳入 `trade_date <= as_of` 的日线与 `effective_date <= as_of` 的股本变动记录。

    :param bars: 按 `trade_date` 严格升序排列的纯不复权日线序列。
    :param capital_schedule: 该证券的股本变动表聚合根，文件不存在时可为 None。
    :param as_of: 强制时间锁截止日（含当天）。
    :returns: 按 `trade_date` 升序排列的单日交易估值指标实体列表。
    :raises ScenarioDataIntegrityError: 输入日线日期非严格升序时抛出。
    """
    for idx in range(1, len(bars)):
        if bars[idx].trade_date <= bars[idx - 1].trade_date:
            raise ScenarioDataIntegrityError(
                f"日线交易日必须严格升序：{bars[idx].trade_date} <= {bars[idx - 1].trade_date}",
            )

    visible_bars = [bar for bar in bars if bar.trade_date <= as_of]
    if not visible_bars:
        return []

    cap_records = capital_schedule.records_up_to(as_of) if capital_schedule is not None else ()
    cap_idx = -1
    cap_count = len(cap_records)

    metrics: list[ComputedSecurityDailyMetricEntity] = []
    for bar in visible_bars:
        while cap_idx + 1 < cap_count and cap_records[cap_idx + 1].effective_date <= bar.trade_date:
            cap_idx += 1

        active_cap = cap_records[cap_idx] if cap_idx >= 0 else None
        total_shares = active_cap.total_shares if active_cap is not None else None
        float_shares = active_cap.float_shares if active_cap is not None else None

        vwap = (
            bar.amount / bar.volume
            if (bar.amount is not None and bar.volume > _ZERO)
            else None
        )
        turnover_rate_pct = (
            (bar.volume / float_shares) * _HUNDRED
            if (float_shares is not None and float_shares > _ZERO)
            else None
        )
        total_market_cap = (
            bar.close * total_shares
            if total_shares is not None
            else None
        )
        float_market_cap = (
            bar.close * float_shares
            if float_shares is not None
            else None
        )

        metrics.append(
            ComputedSecurityDailyMetricEntity(
                trade_date=bar.trade_date,
                close=bar.close,
                volume=bar.volume,
                amount=bar.amount,
                vwap=vwap,
                total_shares=total_shares,
                float_shares=float_shares,
                turnover_rate_pct=turnover_rate_pct,
                total_market_cap=total_market_cap,
                float_market_cap=float_market_cap,
            ),
        )
    return metrics


def _index_bucket_key(trade_date: date, period: BarPeriod) -> tuple[int, int]:
    """计算指数交易日所属的周期聚合桶键。

    :param trade_date: 交易日。
    :param period: 目标周期（周线或月线）。
    :returns: `(year, week_or_month)` 分组键。
    """
    if period is BarPeriod.WEEKLY:
        iso = trade_date.isocalendar()
        return (iso.year, iso.week)
    return (trade_date.year, trade_date.month)


def aggregate_index_bars(
    daily_bars: Sequence[MarketIndexBarEntity],
    *,
    period: BarPeriod,
) -> list[ComputedIndexBarEntity]:
    """将宽基指数原始日线按自然周（ISO 周）或自然月在内存中实时聚合。

    :param daily_bars: 按 `trade_date` 严格升序排列的指数日线序列。
    :param period: 目标周期枚举（`DAILY` / `WEEKLY` / `MONTHLY`）。
    :returns: 按周期收盘日升序排列的指数 K 线实体列表。
    :raises ScenarioDataIntegrityError: 输入日线日期非严格升序时抛出。
    """
    for idx in range(1, len(daily_bars)):
        if daily_bars[idx].trade_date <= daily_bars[idx - 1].trade_date:
            raise ScenarioDataIntegrityError(
                f"指数日线交易日必须严格升序：{daily_bars[idx].trade_date} <= {daily_bars[idx - 1].trade_date}",
            )
    if not daily_bars:
        return []
    if period is BarPeriod.DAILY:
        return [
            ComputedIndexBarEntity(
                trade_date=b.trade_date,
                period_start_date=b.trade_date,
                open=b.open,
                high=b.high,
                low=b.low,
                close=b.close,
                volume=b.volume,
                amount=b.amount,
            )
            for b in daily_bars
        ]

    aggregated: list[ComputedIndexBarEntity] = []
    current_key: tuple[int, int] | None = None
    bucket: list[MarketIndexBarEntity] = []

    def _flush(items: list[MarketIndexBarEntity]) -> ComputedIndexBarEntity:
        """归约单个周期内的全部指数日线。

        :param items: 同一周期内的非空日线列表。
        :returns: 归约后的单根周期指数 K 线实体。
        """
        vol_sum: Decimal | None = (
            None
            if any(item.volume is None for item in items)
            else sum((item.volume for item in items if item.volume is not None), _ZERO)
        )
        amt_sum: Decimal | None = (
            None
            if any(item.amount is None for item in items)
            else sum((item.amount for item in items if item.amount is not None), _ZERO)
        )
        return ComputedIndexBarEntity(
            trade_date=items[-1].trade_date,
            period_start_date=items[0].trade_date,
            open=items[0].open,
            high=max(item.high for item in items),
            low=min(item.low for item in items),
            close=items[-1].close,
            volume=vol_sum,
            amount=amt_sum,
        )

    for bar in daily_bars:
        key = _index_bucket_key(bar.trade_date, period)
        if current_key is None or key == current_key:
            current_key = key
            bucket.append(bar)
        else:
            aggregated.append(_flush(bucket))
            current_key = key
            bucket = [bar]
    if bucket:
        aggregated.append(_flush(bucket))
    return aggregated


def compute_index_valuation_summary(
    valuations: Sequence[MarketIndexValuationEntity],
    *,
    as_of: date,
    cn_10y_yield_pct: Decimal | None = None,
    cn_10y_yield_date: date | None = None,
) -> IndexValuationSummaryEntity | None:
    """在强制 `as_of` 时间锁下实时计算指数 `3y/5y/10y/all` PE 历史分位与股债性价比。

    :param valuations: 按 `trade_date` 严格升序排列的指数官方估值全历史序列。
    :param as_of: 强制时间锁截止日（含当天）。
    :param cn_10y_yield_pct: 可选截至 `as_of` 最新中债 10Y 收益率（%），提供时联动计算股债性价比。
    :param cn_10y_yield_date: 可选对应中债 10Y 交易日。
    :returns: 实时估值汇总实体；截至 `as_of` 无任何有效 `pe_ttm` 时返回 None。
    :raises ScenarioDataIntegrityError: 估值序列日期非严格升序时抛出。
    """
    for idx in range(1, len(valuations)):
        if valuations[idx].trade_date <= valuations[idx - 1].trade_date:
            raise ScenarioDataIntegrityError(
                f"指数估值日期必须严格升序：{valuations[idx].trade_date} <= {valuations[idx - 1].trade_date}",
            )

    valid_points = [
        (item.trade_date, item.pe_ttm)
        for item in valuations
        if item.trade_date <= as_of and item.pe_ttm is not None and item.pe_ttm > _ZERO
    ]
    if not valid_points:
        return None

    latest_date, latest_pe = valid_points[-1]
    window_specs: tuple[tuple[ValuationWindow, int | None], ...] = (
        (ValuationWindow.YEARS_3, 3),
        (ValuationWindow.YEARS_5, 5),
        (ValuationWindow.YEARS_10, 10),
        (ValuationWindow.ALL, None),
    )

    windows: dict[ValuationWindow, ValuationWindowStatsEntity] = {}
    for win, years in window_specs:
        if years is None:
            pes = [pe for _, pe in valid_points]
        else:
            cutoff = _subtract_years(latest_date, years)
            pes = [pe for td, pe in valid_points if td >= cutoff]
        if not pes:
            continue
        sorted_pes = sorted(pes)
        le_count = sum(1 for pe in sorted_pes if pe <= latest_pe)
        percentile = (Decimal(le_count) / Decimal(len(sorted_pes))) * _HUNDRED
        windows[win] = ValuationWindowStatsEntity(
            window=win,
            sample_count=len(sorted_pes),
            min_pe=sorted_pes[0],
            median_pe=_compute_median(sorted_pes),
            max_pe=sorted_pes[-1],
            percentile_pct=percentile,
        )

    erp: Decimal | None = None
    if cn_10y_yield_pct is not None and latest_pe > _ZERO:
        erp = (_HUNDRED / latest_pe) - cn_10y_yield_pct

    return IndexValuationSummaryEntity(
        latest_trade_date=latest_date,
        latest_pe_ttm=latest_pe,
        windows=windows,
        cn_10y_yield_date=cn_10y_yield_date if cn_10y_yield_pct is not None else None,
        cn_10y_yield_pct=cn_10y_yield_pct,
        equity_risk_premium_pct=erp,
    )


def compute_cn_two_market_turnover(
    sse_bars: Sequence[MarketIndexBarEntity],
    szse_bars: Sequence[MarketIndexBarEntity],
    *,
    as_of: date,
) -> list[CnTwoMarketTurnoverEntity]:
    """按交易日内连接上证综指与深证成指成交额，实时计算沪深两市总成交额序列。

    :param sse_bars: 上证综指（`SSE.000001`）日线序列。
    :param szse_bars: 深证成指（`SZSE.399001`）日线序列。
    :param as_of: 强制时间锁截止日（含当天）。
    :returns: 按 `trade_date` 升序排列的沪深两市总成交额实体列表。
    """
    sse_by_date = {
        bar.trade_date: bar.amount
        for bar in sse_bars
        if bar.trade_date <= as_of and bar.amount is not None
    }
    out: list[CnTwoMarketTurnoverEntity] = []
    for bar in szse_bars:
        if bar.trade_date > as_of or bar.amount is None:
            continue
        sse_amt = sse_by_date.get(bar.trade_date)
        if sse_amt is None:
            continue
        out.append(
            CnTwoMarketTurnoverEntity(
                trade_date=bar.trade_date,
                sse_amount=sse_amt,
                szse_amount=bar.amount,
                total_amount=sse_amt + bar.amount,
                currency=Currency.CNY,
            ),
        )
    out.sort(key=lambda item: item.trade_date)
    return out
