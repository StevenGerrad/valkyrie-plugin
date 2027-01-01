# 大盘指数与全市场资金面拉取手册（Phase 1C-1）

调用下列接口前，必须严格遵守 [场景外部 API 使用规范](../../scenario-api-standards/SKILL.md) 中各厂商的并发上限与最小请求间隔。

---

## 一、15 条核心宽基指数清单与数据源映射

| `index_id` | 指数名称 | 市场 | 主力数据源（Tier） | 原始成交额 `amount` | 官方原始估值 |
| --- | --- | :---: | --- | :---: | :---: |
| `SSE.000001` | 上证综指 | CN | 中证官网 `csindex`（Tier 2） / `Baostock`（Tier 1） | 是（沪市总成交额） | `pe_ttm` (`peg`) |
| `SZSE.399001` | 深证成指 | CN | `Baostock`（Tier 1，含 `amount`） | 是（深市总成交额） | — |
| `CSI.000300` | 沪深 300 | CN | 中证官网 `csindex`（Tier 2） | 是 | `pe_ttm` (`peg`) |
| `SSE.000016` | 上证 50 | CN | 中证官网 `csindex`（Tier 2） | 是 | `pe_ttm` (`peg`) |
| `CSI.000905` | 中证 500 | CN | 中证官网 `csindex`（Tier 2） | 是 | `pe_ttm` (`peg`) |
| `CSI.000852` | 中证 1000 | CN | 中证官网 `csindex`（Tier 2） | 是 | `pe_ttm` (`peg`) |
| `SZSE.399006` | 创业板指 | CN | `Baostock`（Tier 1，含 `amount`） | 是 | — |
| `SSE.000688` | 科创 50 | CN | 中证官网 `csindex`（Tier 2） | 是 | `pe_ttm` (`peg`) |
| `CSI.000922` | 中证红利 | CN | 中证官网 `csindex`（Tier 2） | 是 | `pe_ttm` (`peg`) |
| `HKEX.HSI` | 恒生指数 | HK | Yahoo Finance `^HSI` + 腾讯 `hkHSI` 补成交额（Tier 3） | 是（港元，2018 起） | 后续按需补恒生官网 |
| `HKEX.HSTECH` | 恒生科技指数 | HK | 腾讯 `newfqkline` `hkHSTECH`（Tier 3；Yahoo `HSTECH.HK` 仅返 1 条） | 是（港元，2020-07-27 起） | 后续按需补恒生官网 |
| `HKEX.HSCEI` | 恒生国企指数 | HK | Yahoo Finance `^HSCE` + 腾讯 `hkHSCEI` 补成交额（Tier 3） | 是（港元，2018 起） | 后续按需补恒生官网 |
| `US.SPX` | 标普 500 | US | Yahoo Finance `^GSPC`（Tier 3） | 否（`null`） | — |
| `US.IXIC` | 纳斯达克综合 | US | Yahoo Finance `^IXIC`（Tier 3） | 否（`null`） | — |
| `US.DJI` | 道琼斯工业 | US | Yahoo Finance `^DJI`（Tier 3） | 否（`null`） | — |

### 关键清洗口径
1. **中证官网 `index-perf`**：`GET https://www.csindex.com.cn/csindex-home/perf/index-perf?indexCode=<6位代码>&startDate=YYYYMMDD&endDate=YYYYMMDD`（须带 `Referer: https://www.csindex.com.cn/`，严格单线程、间隔 `≥ 1.5s`）。
   - `tradingValue` 原始单位为**亿元**，落盘 `amount` 时须 `× 100,000,000` 统一换算为**元**；
   - `peg` 字段即为中证官方滚动市盈率，写入 `daily_valuation.jsonl` 的 `pe_ttm`。
2. **`Baostock`**：使用 `bs.query_history_k_data_plus("sz.399001", "date,open,high,low,close,volume,amount", ...)`，原始 `amount` 单位即为**元**。

---

## 二、全市场官方资金面数据源映射

### 1. A 股全市场融资融券汇总（`market/flows/cn_margin_daily.jsonl`）
- **接口**：东财数据中心 `datacenter-web.eastmoney.com`（Tier 3，`concurrency=1`, 间隔 `≥ 0.6s`）：
  - `GET https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPTA_RZRQ_LSHJ&columns=DIM_DATE,RZYE,RQYE,RZRQYE,LTSZ&pageNumber=<p>&pageSize=500&sortColumns=DIM_DATE&sortTypes=-1`
- **字段映射**：`DIM_DATE[:10] -> trade_date`、`RZYE -> margin_balance`、`RQYE -> short_balance`、`RZRQYE -> total_balance`、`LTSZ -> float_market_cap`（原始单位均为元）。

### 2. 沪深港通每日官方流水（`market/flows/hsgt_daily.jsonl`）
- **接口**：东财数据中心 `RPT_MUTUAL_DEAL_HISTORY`（Tier 3，`concurrency=1`, 间隔 `≥ 0.6s`）：
  - `GET https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_MUTUAL_DEAL_HISTORY&columns=MUTUAL_TYPE,TRADE_DATE,BUY_AMT,SELL_AMT,DEAL_AMT,NET_DEAL_AMT&pageNumber=<p>&pageSize=500&sortColumns=TRADE_DATE&sortTypes=-1&filter=(MUTUAL_TYPE="<001|002|003|004>")`
- **通道与单位映射**：
  - `001` → `northbound_sh`（`CNY`），`003` → `northbound_sz`（`CNY`），`002` → `southbound_sh`（`HKD`），`004` → `southbound_sz`（`HKD`）；
  - 原始 `BUY_AMT / SELL_AMT / DEAL_AMT / NET_DEAL_AMT` 单位为**百万元**，落盘须 `× 1,000,000` 统一为“元/港元”；
  - `2024-08-19` 起北向 `BUY_AMT / SELL_AMT / NET_DEAL_AMT` 官方停止披露，返回 `null` 时原样保留 `null`。
