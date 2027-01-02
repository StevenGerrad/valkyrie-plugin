"""定义 Phase 1C-1 非公司市场基准（宽基指数、官方原始估值、两融汇总与沪深港通）领域实体。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from scenario.common.enums import Currency, HsgtChannel, MarketRegion
from scenario.common.index import MarketIndexId

_HUNDRED = Decimal("100")
_ZERO = Decimal("0")


@dataclass(frozen=True)
class MarketIndexMetaEntity:
    """单条核心宽基指数的注册元数据实体，实现 `MarketIndexIndex`。"""

    #: 规范宽基指数唯一标识值对象（如 `CSI.000300`）。
    index_id: MarketIndexId
    #: 指数原始代码（如 `000300`、`HSI`、`SPX`）。
    code: str
    #: 指数中文标准名称（如 `沪深300`）。
    name: str
    #: 指数归属市场区域枚举（`CN` / `HK` / `US`）。
    market: MarketRegion
    #: 指数成交额计价币种枚举。
    currency: Currency
    #: 指数编制机构或来源标识（如 `csindex`、`szse`、`hsi`）。
    provider: str
    #: 是否已落盘指数公司官方每日原始估值文件（`daily_valuation.jsonl`）。
    has_official_valuation: bool

    def get_index_id(self) -> str:
        """读取宽基大盘指数全局唯一标识。

        :returns: 规范指数唯一标识字符串。
        """
        return self.index_id.get_index_id()


@dataclass(frozen=True)
class MarketIndexBarEntity:
    """单条宽基指数单个交易日的纯原始日线行情实体。"""

    #: 交易日（按日严格升序）。
    trade_date: date
    #: 当日开盘点位。
    open: Decimal
    #: 当日最高点位。
    high: Decimal
    #: 当日最低点位。
    low: Decimal
    #: 当日收盘点位。
    close: Decimal
    #: 成分股合计成交量（股），部分境外指数缺失时为空。
    volume: Decimal | None
    #: 成分股合计成交额（交易币种元/港元/美元），美股指数缺失时为空。
    amount: Decimal | None


@dataclass(frozen=True)
class ComputedIndexBarEntity:
    """经周期聚合（日线/自然周线/自然月线）后的宽基指数 K 线计算实体。"""

    #: 周期收盘代表交易日（日线为当日，周/月线为周期最后实际交易日）。
    trade_date: date
    #: 周期首个实际交易日。
    period_start_date: date
    #: 周期开盘点位。
    open: Decimal
    #: 周期最高点位。
    high: Decimal
    #: 周期最低点位。
    low: Decimal
    #: 周期收盘点位。
    close: Decimal
    #: 周期累计成交量（任一日缺失时置空）。
    volume: Decimal | None
    #: 周期累计成交额（任一日缺失时置空）。
    amount: Decimal | None


@dataclass(frozen=True)
class MarketIndexValuationEntity:
    """单条宽基指数单个交易日的官方原始估值实体（严禁落盘分位数与股债性价比）。"""

    #: 交易日（按日严格升序）。
    trade_date: date
    #: 指数公司官方滚动市盈率（TTM），缺失时为空。
    pe_ttm: Decimal | None
    #: 指数公司官方市净率，缺失时为空。
    pb: Decimal | None
    #: 指数公司官方股息率（百分比数值），缺失时为空。
    dividend_yield: Decimal | None
    #: 官方数据来源标识（如 `csindex`）。
    source: str


@dataclass(frozen=True)
class CnMarginRecordEntity:
    """A 股全市场融资融券官方盘后汇总单日实体。"""

    #: 交易日（按日严格升序）。
    trade_date: date
    #: 全市场融资余额（人民币元），缺失时为空。
    margin_balance: Decimal | None
    #: 全市场融券余额（人民币元），缺失时为空。
    short_balance: Decimal | None
    #: 全市场融资融券总余额（人民币元），缺失时为空。
    total_balance: Decimal | None
    #: 当日全市场 A 股流通总市值（人民币元），缺失时为空。
    float_market_cap: Decimal | None
    #: 金额计价币种（`CNY`）。
    currency: Currency

    def leverage_ratio_pct(self) -> Decimal | None:
        """实时计算当日全市场融资余额占流通总市值百分比（`margin_balance / float_market_cap * 100`）。

        :returns: 融资占比百分比（如 `2.4770` 表示 `2.4770%`）；缺少有效分子或分母非正时返回 None。
        """
        if (
            self.margin_balance is None
            or self.float_market_cap is None
            or self.float_market_cap <= _ZERO
        ):
            return None
        return (self.margin_balance / self.float_market_cap) * _HUNDRED


@dataclass(frozen=True)
class HsgtFlowRecordEntity:
    """沪深港通单通道单日官方跨境资金流水实体。"""

    #: 交易日。
    trade_date: date
    #: 跨境资金通道枚举（沪股通/深股通/港股通沪/港股通深）。
    channel: HsgtChannel
    #: 通道结算币种（北向 `CNY`，南向 `HKD`）。
    currency: Currency
    #: 买入成交额（元/港元）；2024-08-19 起北向官方停披为 None。
    buy_amount: Decimal | None
    #: 卖出成交额（元/港元）；2024-08-19 起北向官方停披为 None。
    sell_amount: Decimal | None
    #: 买卖总成交额（元/港元）。
    total_turnover: Decimal | None
    #: 净买入额（元/港元）；2024-08-19 起北向官方停披为 None。
    net_buy_amount: Decimal | None
