# 除权除息事件（Corporate Actions）标准与接口映射

除权除息事件不像 K 线那样天生字段统一，各家私营数据商的命名、单位和过滤状态差异极大。本手册以国际金融通信底层标准 **ISO 20022 / SWIFT MT564** 为统一基准，说明业界 6 家主流接口的格式对照，以及如何将原始响应无损映射到[本地存储格式与领域契约](storage-schema.md#23-标准除权除息事件marketsexchangecodecorporate_actionsjson)中的 `corporate_actions.json`。

## 1. 国际底层标准（ISO 20022 / SWIFT MT564）

全球交易所、托管行与机构数据商底层均沿用 ISO 20022（及其前身 SWIFT MT564）对公司行动的核心定义：

### 1.1 五类核心复权事件码与统一枚举
| ISO 20022 事件码 | 本项目统一 `event_type` | 业务含义 | 必需核心数值字段（统一折算为“每 1 股”） |
| --- | --- | --- | --- |
| `DVCA` | `cash_dividend` | 现金分红（含特别股息） | `cash_amount`（每 1 股税前派息金额） |
| `DVSE` | `stock_dividend` | 送股 / 资本公积转增股本 | `split_from`、`split_to`（如 10 送 2 → `"1"` 变 `"1.2"`） |
| `SPLF` / `SPLR` | `split` | 拆股 / 合股 | `split_from`、`split_to`（如 1 拆 5 → `"1"` 变 `"5"`；10 合 1 → `"10"` 变 `"1"`） |
| `RHTS` | `rights_issue` | 供股 / 配股 | `split_from`、`split_to`、`rights_price`（配股价） |
| `SOFF` | `spin_off` | 分拆 / 实物分派（如腾讯派美团、长和拆长实） | `cash_amount`（除权日折算每股公允价值）+ `description` |

> **注意**：若同一证券在同一 `ex_date` 同时发生现金分红与送转股（A 股常见如“10 派 5 送 3”），可存为同日两条标准事件，计算复权时按 `ex_date` 分组合并计算当日理论除权参考价。

### 1.2 四大标准日期字段
1. `announced_at`（公告日 / 预案日）：公司宣布分红送转方案的日期（决定市场何时得知消息）。
2. `ex_date`（**除权除息日，MT564 `EXDT`**）：盘面价格发生除权缺口的交易日，**是本地复权计算的唯一生效锚点**（仅纳入 `ex_date <= as_of` 的事件）。
3. `record_date`（股权登记日，MT564 `RDTE`）：收盘持股享有本次权益的最后日期。
4. `pay_date`（派息日 / 红利到账日，MT564 `PAYD`）：现金或红股实际打入股东账户的日期。

## 2. 业界 6 套公开接口格式对照表

| 标准 / 接口 | 事件区分方式 | 日期字段 | 核心数值字段与口径陷阱 |
| --- | --- | --- | --- |
| **ISO 20022 / MT564** | `CAEV` 代码：`DVCA`/`DVSE`/`SPLF`/`RHTS`/`SOFF` | `EXDT`、`RDTE`、`PAYD` | 币种 + 每股金额、新旧股比例、配股价 |
| **Polygon.io** | 拆为 `/v3/reference/dividends` 与 `/splits` | `declaration_date`、`ex_dividend_date`、`record_date`、`pay_date`；`execution_date` | `cash_amount`、`currency`、`split_from`、`split_to`（每 1 股） |
| **Yahoo Finance** | `events.dividends` 与 `events.splits` | Unix 时间戳 `date`（除权日） | `amount`（每 1 股派息）；`numerator` / `denominator`（拆股分子分母） |
| **Tushare Pro (`dividend`)** | 单表，含 `div_proc`（预案/股东大会/实施） | `ann_date`、`record_date`、`ex_date`、`pay_date` | **已折算为每 1 股**：`cash_div_tax`、`stk_bo_rate`、`stk_co_rate`；**必须筛 `div_proc == '实施'`** |
| **BaoStock (`query_dividend_data`)** | 仅已实施记录 | `dividPlanAnnounceDate`、`dividRegistDate`、`dividOperateDate`、`dividPayDate` | **已折算为每 1 股**：`dividCashPsBeforeTax`、`dividStocksPs`、`dividReserveToStockPs` |
| **东方财富 (`RPT_SHAREBONUS_DET`)** | 单表，含 `ASSIGN_PROGRESS`（预案/实施等） | `PLAN_NOTICE_DATE`/`NOTICE_DATE`、`EQUITY_RECORD_DATE`、`EX_DIVIDEND_DATE` | **【大坑】为每 10 股口径**：`PRETAX_BONUS_RMB`、`BONUS_IT_RATIO`（送转合计）、`BONUS_RATIO`（送股）、`IT_RATIO`（转增） |

## 3. 本机已实测免 Key 主力拉取方案与映射坑点

### 3.1 A 股主力：东方财富 `RPT_SHAREBONUS_DET`
- **端点**：`GET https://datacenter-web.eastmoney.com/api/data/v1/get`
- **参数**：
  - `reportName=RPT_SHAREBONUS_DET`
  - `columns=SECURITY_CODE,REPORT_DATE,PLAN_NOTICE_DATE,NOTICE_DATE,EQUITY_RECORD_DATE,EX_DIVIDEND_DATE,PRETAX_BONUS_RMB,BONUS_IT_RATIO,BONUS_RATIO,IT_RATIO,ASSIGN_PROGRESS,IMPL_PLAN_PROFILE`
  - `filter=(SECURITY_CODE="600900")`
  - `pageNumber=1&pageSize=100&sortColumns=REPORT_DATE&sortTypes=-1`
- **必需请求头**：`User-Agent`、`Referer: https://data.eastmoney.com/`
- **实测表现与强制清洗规则**：
  - 本机实测 `600900` 返回 `25` 条记录（`2004-06-01 ~ 2026-07-17`，`115ms`）。
  - **规则 1（过滤未实施预案）**：仅保留 `EX_DIVIDEND_DATE` 非空且 `ASSIGN_PROGRESS` 为已实施/实施分配的记录（过滤“董事会预案”“不分配”等）。
  - **规则 2（每 10 股 → 每 1 股）**：
    - `cash_amount = PRETAX_BONUS_RMB / 10`；
    - 若 `BONUS_IT_RATIO > 0`，生成 `stock_dividend` 事件，`split_from = "1"`，`split_to = str(1 + BONUS_IT_RATIO / 10)`。

### 3.2 港股 / 美股主力：Yahoo Finance `events=div,splits`
- **端点**：`GET https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?period1=946684800&period2=<now>&interval=1d&events=div,splits`
- **实测表现与映射规则**：
  - 本机实测 `0700.HK`（2016~2025）成功返回 `10` 次分红事件（`467ms`）。
  - `events.dividends` 每项映射到 `cash_dividend`（`ex_date` 取 UTC/港股交易日，`cash_amount = amount`）；
  - `events.splits` 每项映射到 `split`（`split_from = denominator`，`split_to = numerator`）。
  - **【港股特殊事件警示】**：港股偶尔发生**实物分派 / 分拆**（如腾讯控股派发京东、美团股票，长和分拆长实）或**特别股息币种与交易币种不同**（如港元交易但美元/人民币宣派），Yahoo 可能遗漏或折算存在偏差。遇到此类重大除权缺口时，须结合**港交所披露易派息/实物分派公告**人工或定向核验并记录为 `spin_off` 事件。
