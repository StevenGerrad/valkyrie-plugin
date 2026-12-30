"""定义不复权原始日线股价与内存计算行情的不可变领域实体。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class MarketPriceBarEntity:
    """持久化落盘的单日纯不复权客观成交行情实体，严格 1:1 映射 `daily_bars.jsonl`。"""

    #: 交易所当地交易日。
    trade_date: date
    #: 当日纯不复权原始开盘价（交易币种元）。
    open: Decimal
    #: 当日纯不复权原始最高价（交易币种元）。
    high: Decimal
    #: 当日纯不复权原始最低价（交易币种元）。
    low: Decimal
    #: 当日纯不复权原始收盘价（交易币种元）。
    close: Decimal
    #: 当日成交量（强制统一为“股”，非“手”）。
    volume: Decimal
    #: 当日成交金额（交易币种元；数据源缺失时为空）。
    amount: Decimal | None


@dataclass(frozen=True)
class ComputedPriceBarEntity:
    """在内存中经等比复权折算和/或周月线周期聚合得到的计算行情实体（绝不持久化落盘）。"""

    #: 该根 K 线的收盘代表交易日（日线为当日；周线/月线为周期内最后一个实际交易日）。
    trade_date: date
    #: 该根 K 线覆盖的首个实际交易日（日线时等于 `trade_date`）。
    period_start_date: date
    #: 经目标复权口径折算后的周期开盘价。
    open: Decimal
    #: 经目标复权口径折算后的周期最高价。
    high: Decimal
    #: 经目标复权口径折算后的周期最低价。
    low: Decimal
    #: 经目标复权口径折算后的周期收盘价。
    close: Decimal
    #: 周期内原始成交量累计之和（股）。
    volume: Decimal
    #: 周期内原始成交金额累计之和（元；周期内任一日线缺失金额时为空）。
    amount: Decimal | None
    #: 应用于该根 K 线收盘日的累计等比复权因子（不复权模式恒为 `1`）。
    adjustment_factor: Decimal
