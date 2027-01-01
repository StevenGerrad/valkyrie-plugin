# 利率与汇率拉取手册（Phase 1C-1）

优先全部采用 Tier 1 官方正式开放 API，仅中国 LPR 与中债收益率曲线使用东财数据中心（Tier 3，串行低频一次拉全历史并永久缓存）。

---

## 一、核心利率（4 组）

### 1. 中国 LPR（`macro/rates/cn_lpr.jsonl`）
- **接口**：`GET https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPTA_WEB_RATE&columns=TRADE_DATE,LPR1Y,LPR5Y&pageNumber=<p>&pageSize=500&sortColumns=TRADE_DATE&sortTypes=-1`
- **清洗**：`TRADE_DATE[:10] -> effective_date`、`LPR1Y -> lpr_1y`、`LPR5Y -> lpr_5y`（百分比十进制字符串）。

### 2. 中国国债收益率曲线（`macro/rates/cn_gov_bond_yield.jsonl`）
- **接口**：`GET https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPTA_WEB_TREASURYYIELD&columns=SOLAR_DATE,EMM00588704,EMM00166462,EMM00166466,EMM00166469&pageNumber=<p>&pageSize=500&sortColumns=SOLAR_DATE&sortTypes=-1`
- **字段映射**：`SOLAR_DATE[:10] -> trade_date`、`EMM00588704 -> y2`（2 年期）、`EMM00166462 -> y5`（5 年期）、`EMM00166466 -> y10`（10 年期，**股债性价比分母**）、`EMM00166469 -> y30`（30 年期）。

### 3. 美国联邦基金利率（`macro/rates/us_fed_effr.jsonl`）— Tier 1 纽约联储官方 API
- **接口**：`GET https://markets.newyorkfed.org/api/rates/unsecured/effr/search.json?startDate=2015-01-01&endDate=2026-12-31`（官方免 Key，按需分段每 3~5 年一次，间隔 `≥ 0.5s`）。
- **字段映射**：`effectiveDate -> effective_date`、`percentRate -> effr`、`targetRateFrom -> target_rate_lower`、`targetRateTo -> target_rate_upper`。

### 4. 美国国债收益率曲线（`macro/rates/us_treasury_yield.jsonl`）— Tier 1 美国财政部官方 CSV
- **接口**：按自然年循环请求 `GET https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/<YYYY>/all?type=daily_treasury_yield_curve&field_tdr_date_value=<YYYY>&page&_format=csv`（2010~2026 仅 17 次请求，间隔 `≥ 0.5s`）。
- **字段映射**：`Date`（`MM/DD/YYYY` 转 `YYYY-MM-DD`）`-> trade_date`、`3 Mo -> m3`、`2 Yr -> y2`、`5 Yr -> y5`、`10 Yr -> y10`、`30 Yr -> y30`。

---

## 二、核心汇率与美元指数（2 组）

### 1. 全球与人民币官方参考汇率（`macro/fx/fx_rates_daily.jsonl`）— Tier 1 Frankfurter ECB
- **接口**：`GET https://api.frankfurter.dev/v1/2010-01-01..2026-12-31?base=USD&symbols=CNY,HKD,EUR,JPY`（单次请求即返全历史，免 Key）。
- **清洗与换算**：
  - `usd_cny = rates[d]["CNY"]`
  - `usd_hkd = rates[d]["HKD"]`
  - `hkd_cny = round(Decimal(CNY) / Decimal(HKD), 6)`（精确十进制交叉汇率，或仅存原始 `usd_cny` / `usd_hkd` 与 `eur_usd`、`usd_jpy`）
  - `eur_usd = round(Decimal(1) / Decimal(EUR), 6)`（业界惯例为 1 欧元兑美元）
  - `usd_jpy = rates[d]["JPY"]`

### 2. 美元指数 DXY（`macro/fx/dxy_daily.jsonl`）
- **接口**：Yahoo Finance `GET https://query1.finance.yahoo.com/v8/finance/chart/DX-Y.NYB?period1=1262304000&period2=<now>&interval=1d`（Tier 3，`concurrency=1`）。
