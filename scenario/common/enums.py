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


class MarketSegment(StrEnum):
    """参考 ISO 10383 Segment MIC 标准的市场板块枚举（用于区分准入门槛与交易制度边界）。"""

    #: 上海证券交易所主板。
    SSE_MAIN = "SSE_MAIN"
    #: 上海证券交易所科创板（STAR Market）。
    SSE_STAR = "SSE_STAR"
    #: 深圳证券交易所主板（含原中小板合并后）。
    SZSE_MAIN = "SZSE_MAIN"
    #: 深圳证券交易所创业板（ChiNext）。
    SZSE_CHINEXT = "SZSE_CHINEXT"
    #: 北京证券交易所。
    BSE_MAIN = "BSE_MAIN"
    #: 香港联合交易所主板。
    HKEX_MAIN = "HKEX_MAIN"
    #: 香港联合交易所 GEM（原创业板）。
    HKEX_GEM = "HKEX_GEM"


class ListingChangeReason(StrEnum):
    """参考 CRSP DSENAMES / dsedelist 标准的证券挂牌属性变更原因枚举。"""

    #: 首发上市或二次上市挂牌。
    IPO = "ipo"
    #: 交易所同板块统一行政换号（如北交所 83/87/88 切换至 920 代码段，主体与板块未变）。
    EXCHANGE_CODE_MIGRATION = "exchange_code_migration"
    #: 常规证券简称或公司名称变更。
    RENAME = "rename"
    #: 控股权变更、破产重整或借壳上市引发的更名与基本面实质变化。
    RENAME_RESTRUCTURING = "rename_restructuring"
    #: 跨板块或跨交易所转板（须独立建证券目录，不跨制度拼接股价）。
    BOARD_TRANSFER = "board_transfer"
    #: 终止上市 / 退市。
    DELISTED = "delisted"
    #: 换股吸收合并终止上市。
    MERGER_ABSORBED = "merger_absorbed"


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


class AnnouncementCategory(StrEnum):
    """跨市场统一的交易所强制法定公告 10+2 分类枚举（与定期财报及纯复权事件物理隔离）。"""

    #: 股份回购与注销（含港股《翌日披露报表》）。
    SHARE_REPURCHASE = "share_repurchase"
    #: 业绩预告、业绩快报、港股盈喜/盈警及季度业绩公告。
    EARNINGS_GUIDANCE = "earnings_guidance"
    #: 控股股东/重要股东及董监高增减持、举牌、权益变动。
    SHAREHOLDER_CHANGE = "shareholder_change"
    #: 并购重组、破产重整、重大资产交易、分拆与实物分派。
    MA_RESTRUCTURING = "ma_restructuring"
    #: 股权稀释类再融资与股本变动（定增、配售、配股、可转债、限售股解禁）。
    REFINANCING_EQUITY = "refinancing_equity"
    #: 监管问询/关注函、立案处罚、诉讼仲裁、债务违约与 ST 风险警示。
    REGULATORY_RISK = "regulatory_risk"
    #: 实控人变更、核心管理层变动与重大股权质押/冻结。
    GOVERNANCE_CONTROL = "governance_control"
    #: 高频经营简报（月度销售、发电量、产销、保费）与重大合同。
    OPERATING_UPDATE = "operating_update"
    #: 股权激励、股票期权/奖励计划与员工持股。
    EQUITY_INCENTIVE = "equity_incentive"
    #: 分红规划、特别股息说明与权益分派实施公告原件。
    DIVIDEND_NOTICE = "dividend_notice"
    #: 普通公司债、中期票据、超短融、募集说明书、信用与跟踪评级及付息回售（默认仅存 JSON 元数据）。
    DEBT_FINANCING = "debt_financing"
    #: 子公司例行担保、股东大会常规通知/资料及其他临时公告（默认仅存 JSON 元数据）。
    OTHER = "other"


class MarketRegion(StrEnum):
    """宽基大盘指数所属市场区域枚举。"""

    #: 中国内地市场（沪深/中证/北证）。
    CN = "CN"
    #: 中国香港市场。
    HK = "HK"
    #: 美国市场。
    US = "US"


class HsgtChannel(StrEnum):
    """沪深港通 4 条交易所官方跨境资金通道枚举。"""

    #: 沪股通（北向，人民币结算）。
    NORTHBOUND_SH = "northbound_sh"
    #: 深股通（北向，人民币结算）。
    NORTHBOUND_SZ = "northbound_sz"
    #: 港股通沪（南向，港元结算）。
    SOUTHBOUND_SH = "southbound_sh"
    #: 港股通深（南向，港元结算）。
    SOUTHBOUND_SZ = "southbound_sz"


class RateSeriesType(StrEnum):
    """Phase 1C-1 核心基准利率序列类型枚举。"""

    #: 中国贷款市场报价利率（LPR 1Y / 5Y）。
    CN_LPR = "cn_lpr"
    #: 中债国债收益率曲线（2Y / 5Y / 10Y / 30Y）。
    CN_GOV_BOND = "cn_gov_bond"
    #: 美联储有效联邦基金利率与目标区间（EFFR）。
    US_FED_EFFR = "us_fed_effr"
    #: 美国财政部国债收益率曲线（3M / 2Y / 5Y / 10Y / 30Y）。
    US_TREASURY = "us_treasury"


class ValuationWindow(StrEnum):
    """宽基指数估值历史百分位内存回溯窗口枚举。"""

    #: 近 3 年历史窗口（截至 `as_of` 回溯 3 年）。
    YEARS_3 = "3y"
    #: 近 5 年历史窗口（截至 `as_of` 回溯 5 年）。
    YEARS_5 = "5y"
    #: 近 10 年历史窗口（截至 `as_of` 回溯 10 年）。
    YEARS_10 = "10y"
    #: 截至 `as_of` 的全部可用历史窗口。
    ALL = "all"
