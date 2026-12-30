"""定义跨 schema 与 knowledge 子模块共用的场景领域枚举。"""

from enum import StrEnum


class Exchange(StrEnum):
    """Phase 1A 支持的标准交易所代码枚举。"""

    #: 上海证券交易所。
    SSE = "SSE"
    #: 深圳证券交易所。
    SZSE = "SZSE"
    #: 北京证券交易所。
    BSE = "BSE"
    #: 香港联合交易所。
    HKEX = "HKEX"


class Currency(StrEnum):
    """证券交易、派息与财报计价币种枚举。"""

    #: 人民币。
    CNY = "CNY"
    #: 港元。
    HKD = "HKD"
    #: 美元。
    USD = "USD"


class CorporateActionType(StrEnum):
    """对齐 ISO 20022 / SWIFT MT564 标准的公司除权除息行为枚举。"""

    #: 现金分红（ISO 20022 DVCA）。
    CASH_DIVIDEND = "cash_dividend"
    #: 送股或资本公积转增股本（ISO 20022 DVSE）。
    STOCK_DIVIDEND = "stock_dividend"
    #: 拆股或合股（ISO 20022 SPLF / SPLR）。
    SPLIT = "split"
    #: 配股（ISO 20022 RHTS）。
    RIGHTS_ISSUE = "rights_issue"
    #: 实物分派或分拆（ISO 20022 SOFF）。
    SPIN_OFF = "spin_off"


class ReportType(StrEnum):
    """交易所一手官方定期报告与港股业绩公告类型枚举。"""

    #: 年度报告。
    FY = "FY"
    #: 半年度报告（中报）。
    HY = "HY"
    #: 第一季度报告。
    Q1 = "Q1"
    #: 第三季度报告。
    Q3 = "Q3"
    #: 港股全年业绩公告。
    RESULTS_FY = "RESULTS_FY"
    #: 港股中期业绩公告。
    RESULTS_HY = "RESULTS_HY"


class PriceAdjustmentMode(StrEnum):
    """股价复权计算口径枚举（仅在内存中按需实时计算，不落盘持久化）。"""

    #: 纯不复权原始成交价。
    NONE = "none"
    #: 以查询截止日 `as_of` 为零泄露锚点的定点等比前复权。
    FORWARD_AS_OF = "forward_as_of"
    #: 以上市首日为锚点的等比后复权。
    BACKWARD = "backward"


class BarPeriod(StrEnum):
    """K 线展示周期枚举（周线与月线由日线在内存中实时聚合）。"""

    #: 日线（1D），直接对应持久化客观成交日线。
    DAILY = "daily"
    #: 周线，按自然周（ISO 周）聚合。
    WEEKLY = "weekly"
    #: 月线，按自然月聚合。
    MONTHLY = "monthly"
