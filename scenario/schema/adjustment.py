"""提供无 I/O 副作用的股价定点等比复权与周/月线周期聚合纯领域计算函数。"""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from scenario.common.enums import (
    BarPeriod,
    CorporateActionType,
    PriceAdjustmentMode,
)
from scenario.common.errors import (
    InvalidTimeWindowError,
    ScenarioDataIntegrityError,
)
from scenario.schema.entity.corporate_action_entity import CorporateActionEntity
from scenario.schema.entity.market_price_entity import (
    ComputedPriceBarEntity,
    MarketPriceBarEntity,
)

_ONE = Decimal("1")
_ZERO = Decimal("0")


def _validate_ascending_market_bars(bars: Sequence[MarketPriceBarEntity]) -> None:
    """校验原始日线序列按 `trade_date` 严格递增且无重复。

    :param bars: 待校验的原始日线实体序列。
    :raises ScenarioDataIntegrityError: 存在日期逆序或重复交易日时抛出。
    """
    for idx in range(1, len(bars)):
        prev_date = bars[idx - 1].trade_date
        curr_date = bars[idx].trade_date
        if curr_date <= prev_date:
            raise ScenarioDataIntegrityError(
                f"日线交易日必须严格升序无重复，在索引 {idx} 发现 {curr_date} <= {prev_date}",
            )


def _validate_ascending_computed_bars(bars: Sequence[ComputedPriceBarEntity]) -> None:
    """校验待聚合的计算日线序列按 `trade_date` 严格递增且无重复。

    :param bars: 待校验的计算日线实体序列。
    :raises ScenarioDataIntegrityError: 存在日期逆序或重复交易日时抛出。
    """
    for idx in range(1, len(bars)):
        prev_date = bars[idx - 1].trade_date
        curr_date = bars[idx].trade_date
        if curr_date <= prev_date:
            raise ScenarioDataIntegrityError(
                f"计算日线交易日必须严格升序无重复，在索引 {idx} 发现 {curr_date} <= {prev_date}",
            )


def _compute_ex_date_factor(
    ex_date: date,
    day_events: Sequence[CorporateActionEntity],
    prev_close: Decimal,
) -> Decimal:
    """合并同一除权日的全部公司行为并计算单日等比复权因子 `ex_ref_price / prev_close`。

    采用交易所通用除权除息参考价公式：
    `P_ex = (P_prev - D + R * P_r) / (S + R)`，`f_t = P_ex / P_prev`。

    :param ex_date: 当前除权除息日。
    :param day_events: 同一除权日生效的全部事件列表。
    :param prev_close: 除权日前最近一个交易日的原始不复权收盘价。
    :returns: 大于 0 的单日等比复权因子。
    :raises InvalidTimeWindowError: 前收盘价或计算出的理论除权参考价非正时抛出。
    :raises ScenarioDataIntegrityError: 事件缺少所属类型要求的数值字段或数值非法时抛出。
    """
    if prev_close <= _ZERO:
        raise InvalidTimeWindowError(
            f"除权日 {ex_date} 的前收盘价必须大于 0，当前为 {prev_close}",
        )

    total_cash = _ZERO
    share_multiplier = _ONE
    rights_ratio = _ZERO
    rights_cash = _ZERO

    for event in day_events:
        if event.event_type in (
            CorporateActionType.CASH_DIVIDEND,
            CorporateActionType.SPIN_OFF,
        ):
            if event.cash_amount is None or event.cash_amount < _ZERO:
                raise ScenarioDataIntegrityError(
                    f"除权日 {ex_date} 的 {event.event_type.value} 事件缺少合法 cash_amount：{event.cash_amount}",
                )
            total_cash += event.cash_amount
        elif event.event_type in (
            CorporateActionType.STOCK_DIVIDEND,
            CorporateActionType.SPLIT,
        ):
            if (
                event.split_from is None
                or event.split_to is None
                or event.split_from <= _ZERO
                or event.split_to <= _ZERO
            ):
                raise ScenarioDataIntegrityError(
                    f"除权日 {ex_date} 的 {event.event_type.value} 事件缺少合法拆送股比例："
                    f"split_from={event.split_from}, split_to={event.split_to}",
                )
            share_multiplier *= event.split_to / event.split_from
        elif event.event_type is CorporateActionType.RIGHTS_ISSUE:
            if (
                event.split_from is None
                or event.split_to is None
                or event.rights_price is None
                or event.split_from <= _ZERO
                or event.split_to < event.split_from
                or event.rights_price < _ZERO
            ):
                raise ScenarioDataIntegrityError(
                    f"除权日 {ex_date} 的配股事件参数非法："
                    f"split_from={event.split_from}, split_to={event.split_to}, rights_price={event.rights_price}",
                )
            added_per_share = (event.split_to - event.split_from) / event.split_from
            rights_ratio += added_per_share
            rights_cash += added_per_share * event.rights_price

    denominator = share_multiplier + rights_ratio
    if denominator <= _ZERO:
        raise ScenarioDataIntegrityError(
            f"除权日 {ex_date} 合并后的股本分母非正：{denominator}",
        )

    ex_ref_price = (prev_close - total_cash + rights_cash) / denominator
    if ex_ref_price <= _ZERO:
        raise InvalidTimeWindowError(
            f"除权日 {ex_date} 计算得到的理论除权参考价非正：{ex_ref_price}（前收盘价 {prev_close}，每股派息 {total_cash}）",
        )
    return ex_ref_price / prev_close


def compute_adjusted_daily_bars(
    bars: Sequence[MarketPriceBarEntity],
    actions: Sequence[CorporateActionEntity],
    *,
    as_of: date,
    mode: PriceAdjustmentMode,
) -> list[ComputedPriceBarEntity]:
    """基于纯不复权日线与 ISO 20022 除权事件，在 `as_of` 时间锁下执行零泄露等比复权计算。

    仅纳入 `trade_date <= as_of` 的日线与 `ex_date <= as_of` 的已生效除权事件；
    `FORWARD_AS_OF` 以 `as_of` 为锚点向前累乘单日因子（`as_of` 当日复权因子恒为 1），
    `BACKWARD` 以上市首日为锚点向后累乘单日因子的倒数。

    :param bars: 按 `trade_date` 严格升序排列的纯不复权日线序列。
    :param actions: 该证券的除权除息事件序列（允许包含 `as_of` 之后的事件，本函数会严格截断）。
    :param as_of: 时间锁截止日（含当天）。
    :param mode: 目标复权口径枚举。
    :returns: 按 `trade_date` 升序排列的复权日线计算结果列表；无可见日线时返回空列表。
    :raises InvalidTimeWindowError: 除权基准前收盘价或理论除权参考价非正时抛出。
    :raises ScenarioDataIntegrityError: 日线乱序重复或除权事件数值字段缺失非法时抛出。
    """
    _validate_ascending_market_bars(bars)
    visible_bars = [bar for bar in bars if bar.trade_date <= as_of]
    if not visible_bars:
        return []

    if mode is PriceAdjustmentMode.NONE:
        return [
            ComputedPriceBarEntity(
                trade_date=bar.trade_date,
                period_start_date=bar.trade_date,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
                amount=bar.amount,
                adjustment_factor=_ONE,
            )
            for bar in visible_bars
        ]

    # 按除权日聚合截至 as_of 已生效的除权事件，确保同日送股+派现按交易所标准公式一次性合并。
    events_by_ex_date: dict[date, list[CorporateActionEntity]] = defaultdict(list)
    for action in actions:
        if action.ex_date <= as_of:
            events_by_ex_date[action.ex_date].append(action)

    trade_dates = [bar.trade_date for bar in visible_bars]
    bar_count = len(visible_bars)
    factors: list[Decimal] = [_ONE] * bar_count

    if mode is PriceAdjustmentMode.FORWARD_AS_OF:
        # 每次除权作用于所有 trade_date < ex_date 的历史柱，在 prev_idx 处挂接因子并从后向前 O(N) 累乘。
        mult_at_prev: dict[int, Decimal] = {}
        for ex_date in sorted(events_by_ex_date):
            first_on_or_after = bisect_left(trade_dates, ex_date)
            prev_idx = first_on_or_after - 1
            if prev_idx < 0:
                # 除权日不晚于首条日线时无历史柱可折算，直接跳过。
                continue
            step_factor = _compute_ex_date_factor(
                ex_date,
                events_by_ex_date[ex_date],
                visible_bars[prev_idx].close,
            )
            mult_at_prev[prev_idx] = mult_at_prev.get(prev_idx, _ONE) * step_factor

        running_factor = _ONE
        for idx in range(bar_count - 1, -1, -1):
            if idx in mult_at_prev:
                running_factor *= mult_at_prev[idx]
            factors[idx] = running_factor
    elif mode is PriceAdjustmentMode.BACKWARD:
        # 每次除权作用于所有 trade_date >= ex_date 的后续柱，在 first_on_or_after 处挂接倒数因子并从前向后 O(N) 累乘。
        mult_at_start: dict[int, Decimal] = {}
        for ex_date in sorted(events_by_ex_date):
            first_on_or_after = bisect_left(trade_dates, ex_date)
            prev_idx = first_on_or_after - 1
            if prev_idx < 0 or first_on_or_after >= bar_count:
                continue
            step_factor = _compute_ex_date_factor(
                ex_date,
                events_by_ex_date[ex_date],
                visible_bars[prev_idx].close,
            )
            mult_at_start[first_on_or_after] = (
                mult_at_start.get(first_on_or_after, _ONE) * (_ONE / step_factor)
            )

        running_factor = _ONE
        for idx in range(bar_count):
            if idx in mult_at_start:
                running_factor *= mult_at_start[idx]
            factors[idx] = running_factor

    return [
        ComputedPriceBarEntity(
            trade_date=bar.trade_date,
            period_start_date=bar.trade_date,
            open=bar.open * factor,
            high=bar.high * factor,
            low=bar.low * factor,
            close=bar.close * factor,
            volume=bar.volume,
            amount=bar.amount,
            adjustment_factor=factor,
        )
        for bar, factor in zip(visible_bars, factors, strict=True)
    ]


def _period_bucket_key(trade_date: date, period: BarPeriod) -> tuple[int, int]:
    """根据目标 K 线周期计算交易日所属的聚合桶键。

    :param trade_date: 交易日。
    :param period: 目标周期（周线或月线）。
    :returns: 用于分组的 `(year, period_index)` 元组。
    """
    if period is BarPeriod.WEEKLY:
        iso = trade_date.isocalendar()
        return (iso.year, iso.week)
    return (trade_date.year, trade_date.month)


def aggregate_price_bars(
    daily_bars: Sequence[ComputedPriceBarEntity],
    *,
    period: BarPeriod,
) -> list[ComputedPriceBarEntity]:
    """将已按目标口径复权后的日线序列按自然周（ISO 周）或自然月聚合为周线/月线。

    :param daily_bars: 按 `trade_date` 严格升序排列的日线计算结果序列。
    :param period: 目标展示周期（`DAILY` 时原样复制返回）。
    :returns: 按周期收盘交易日升序排列的聚合 K 线列表；输入为空时返回空列表。
    :raises ScenarioDataIntegrityError: 输入日线交易日乱序或重复时抛出。
    """
    _validate_ascending_computed_bars(daily_bars)
    if not daily_bars or period is BarPeriod.DAILY:
        return list(daily_bars)

    aggregated: list[ComputedPriceBarEntity] = []
    current_key: tuple[int, int] | None = None
    bucket: list[ComputedPriceBarEntity] = []

    def _flush_bucket(items: list[ComputedPriceBarEntity]) -> ComputedPriceBarEntity:
        """将单个自然周或自然月内的全部日线归约为一根周期 K 线。

        :param items: 同一周期内按交易日升序排列的非空日线列表。
        :returns: 归约后的周期 K 线实体。
        """
        total_volume = sum((item.volume for item in items), _ZERO)
        total_amount: Decimal | None
        if any(item.amount is None for item in items):
            total_amount = None
        else:
            total_amount = sum(
                (item.amount for item in items if item.amount is not None),
                _ZERO,
            )
        return ComputedPriceBarEntity(
            trade_date=items[-1].trade_date,
            period_start_date=items[0].period_start_date,
            open=items[0].open,
            high=max(item.high for item in items),
            low=min(item.low for item in items),
            close=items[-1].close,
            volume=total_volume,
            amount=total_amount,
            adjustment_factor=items[-1].adjustment_factor,
        )

    for bar in daily_bars:
        key = _period_bucket_key(bar.trade_date, period)
        if current_key is None or key == current_key:
            current_key = key
            bucket.append(bar)
        else:
            aggregated.append(_flush_bucket(bucket))
            current_key = key
            bucket = [bar]

    if bucket:
        aggregated.append(_flush_bucket(bucket))
    return aggregated
