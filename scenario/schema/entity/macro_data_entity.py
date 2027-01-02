"""定义 Phase 1C-1 宏观金融基准（核心利率与官方参考汇率/美元指数）领域实体。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

_ZERO = Decimal("0")


@dataclass(frozen=True)
class CnLprRecordEntity:
    """中国贷款市场报价利率（LPR）单条官方记录实体（百分比数值，如 `3.5` 表示 `3.5%`）。"""

    #: 生效/公布日期（严格升序）。
    effective_date: date
    #: 1 年期 LPR 利率（%），缺失时为空。
    lpr_1y: Decimal | None
    #: 5 年期以上 LPR 利率（%），2019-08-20 改革前为空。
    lpr_5y: Decimal | None


@dataclass(frozen=True)
class CnGovBondYieldEntity:
    """中国国债收益率曲线单日实体（百分比数值）。"""

    #: 交易日（严格升序）。
    trade_date: date
    #: 2 年期中债国债收益率（%），缺失时为空。
    y2: Decimal | None
    #: 5 年期中债国债收益率（%），缺失时为空。
    y5: Decimal | None
    #: 10 年期中债国债收益率（%，A 股无风险收益率锚），缺失时为空。
    y10: Decimal | None
    #: 30 年期中债国债收益率（%），缺失时为空。
    y30: Decimal | None


@dataclass(frozen=True)
class UsFedEffrEntity:
    """纽约联储官方有效联邦基金利率（EFFR）与目标区间单日实体（百分比数值）。"""

    #: 生效日期（严格升序）。
    effective_date: date
    #: 有效联邦基金利率 EFFR（%），缺失时为空。
    effr: Decimal | None
    #: 联邦基金目标利率下限（%），缺失时为空。
    target_rate_lower: Decimal | None
    #: 联邦基金目标利率上限（%），缺失时为空。
    target_rate_upper: Decimal | None


@dataclass(frozen=True)
class UsTreasuryYieldEntity:
    """美国财政部官方每日国债收益率曲线单日实体（百分比数值）。"""

    #: 交易日（严格升序）。
    trade_date: date
    #: 3 个月美债收益率（%），缺失时为空。
    m3: Decimal | None
    #: 2 年期美债收益率（%），缺失时为空。
    y2: Decimal | None
    #: 5 年期美债收益率（%），缺失时为空。
    y5: Decimal | None
    #: 10 年期美债收益率（%，全球资产定价无风险锚），缺失时为空。
    y10: Decimal | None
    #: 30 年期美债收益率（%），缺失时为空。
    y30: Decimal | None


@dataclass(frozen=True)
class FxRateRecordEntity:
    """欧洲央行（ECB / Frankfurter）官方参考汇率单日实体（仅持久化原始汇率，不落盘交叉派生汇率）。"""

    #: 交易日（严格升序）。
    trade_date: date
    #: 1 美元兑人民币汇率（USD/CNY），缺失时为空。
    usd_cny: Decimal | None
    #: 1 美元兑港元汇率（USD/HKD），缺失时为空。
    usd_hkd: Decimal | None
    #: 1 欧元兑美元汇率（EUR/USD），缺失时为空。
    eur_usd: Decimal | None
    #: 1 美元兑日元汇率（USD/JPY），缺失时为空。
    usd_jpy: Decimal | None
    #: 数据来源标识（如 `frankfurter_ecb`）。
    source: str

    def hkd_cny(self) -> Decimal | None:
        """基于当日原始 `usd_cny` 与 `usd_hkd` 实时计算交叉汇率 `HKD/CNY = usd_cny / usd_hkd`。

        :returns: 1 港元兑人民币交叉汇率；任一原始汇率缺失或 `usd_hkd <= 0` 时返回 None。
        """
        if self.usd_cny is None or self.usd_hkd is None or self.usd_hkd <= _ZERO:
            return None
        return self.usd_cny / self.usd_hkd


@dataclass(frozen=True)
class DxyBarEntity:
    """美元指数（DXY）单日 OHLC 行情实体。"""

    #: 交易日（严格升序）。
    trade_date: date
    #: 当日开盘点位。
    open: Decimal
    #: 当日最高点位。
    high: Decimal
    #: 当日最低点位。
    low: Decimal
    #: 当日收盘点位。
    close: Decimal
