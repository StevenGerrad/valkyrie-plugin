# Tier 1：官方正式开放 API 清单（含官方文档网址与明文限额）

本档案仅收录**具有正式对外说明文档与明确使用条款**的开放 API。凡存在本清单覆盖的数据品类，一律优先选用，禁止舍近求远抓取网页私有接口。

---

## 1. Baostock（证券宝）— A 股不复权日线（含成交额 `amount`）与指数日线

- **官方文档网址**：`http://www.baostock.com/baostock/index.php/首页`
- **接口性质**：免费开源证券数据平台官方 Python API（非网页爬虫逆向），提供规范 `bs.login()` / `bs.logout()` 协议。
- **认证要求**：免注册、免 API Key。
- **覆盖品类**：A 股全历史不复权日线（`adjustflag="3"`，1990s 至今），字段自带 `open, high, low, close, volume, amount, turn`；同时覆盖 A 股主要指数日线。
- **并发与频控要求**：
  - 免费通道社区实测安全线约 `≤ 20 QPS`；过快可能触发临时 IP 限制；
  - **本项目推荐配额**：`max_concurrency = 1`（单连接串行最稳）、请求间隔 `0.25s`；
  - **本机生产实测基准（2027-01-01）**：连续拉取 **629 只 A 股全历史不复权日线**（拆 8 片、片间冷却 40s），服务端自然耗时约 `4~5s/股`，全程 **0 报错 / 0 限流**，精度直达分（元），且 `688xxx` 科创板成交量原生为“股”无 100 倍陷阱。
- **本项目定位**：替代高危的 `push2his.eastmoney.com`，作为 A 股历史日线与补全原始 `amount`（成交额）的首选主力源。

---

## 2. 纽约联储 Markets Data API — 美国联邦基金利率（EFFR / 目标利率区间）

- **官方文档网址**：`https://markets.newyorkfed.org/static/docs/markets-api.html`
- **接口性质**：纽约联邦储备银行（FRBNY）官方正式 REST API（支持 JSON / CSV / XML）。
- **认证要求**：完全免 Key、免注册。
- **核心端点（已本机实测 `200 OK`）**：
  - 最新：`GET https://markets.newyorkfed.org/api/rates/unsecured/effr/last/10.json`
  - 历史区间：`GET https://markets.newyorkfed.org/api/rates/unsecured/effr/search.json?startDate=2015-01-01&endDate=2026-12-31`
  - 返回字段自带 `effectiveDate`、`percentRate`（EFFR）、`targetRateFrom`（目标区间下限）、`targetRateTo`（目标区间上限）。
- **并发与频控要求**：
  - 官方未发布硬性数值配额，遵循央行基础设施礼貌访问原则（缓存结果、避免高频轮询或超大单次拉取拖慢连接）；
  - **本项目推荐配额**：`max_concurrency = 1`，间隔 `≥ 0.5s`。

---

## 3. 美国财政部官方数据服务 — 美债每日收益率曲线 & 官方季度汇率

- **官方文档网址**：
  - 每日国债收益率曲线：`https://home.treasury.gov/resource-center/data-chart-center/interest-rates`
  - Fiscal Data REST API：`https://fiscaldata.treasury.gov/api-documentation/`
- **接口性质**：美国财政部官方免费公开数据服务（美债 Par Yield Curve 通过 `home.treasury.gov` 官方 CSV/XML 提供，汇率等通过 `api.fiscaldata.treasury.gov` REST JSON 提供）。
- **认证要求**：完全免 Key、免注册。
- **核心端点（已本机实测 `200 OK`）**：
  - 按年美债 Par Yield Curve CSV：`GET https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/<YYYY>/all?type=daily_treasury_yield_curve&field_tdr_date_value=<YYYY>&page&_format=csv`（覆盖 `1M, 2M, 3M, 6M, 1Y, 2Y, 3Y, 5Y, 7Y, 10Y, 20Y, 30Y`）
  - 财政部季度官方汇率：`GET https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/rates_of_exchange?filter=country:eq:China&page[size]=100&sort=-record_date`
- **并发与频控要求**：
  - 官方无硬性数值配额，倡导礼貌控速（`≥ 0.5s`）与本地持久化缓存；
  - **本项目推荐配额**：`max_concurrency = 1`，间隔 `≥ 0.5s`。

---

## 4. Frankfurter 官方汇率 API — 欧洲央行（ECB）等全球官方参考汇率

- **官方文档网址**：`https://frankfurter.dev/docs`
- **接口性质**：MIT 开源、基于欧洲央行（ECB）及 50+ 央行官方参考汇率的正式公开 REST API（`api.frankfurter.dev` 取代旧域名 `frankfurter.app`）。
- **认证要求**：完全免 Key、免注册（允许个人研究与商业使用，建议标明来源归属）。
- **核心端点（已本机实测 `200 OK`）**：
  - `GET https://api.frankfurter.dev/v1/<start_date>..<end_date>?base=USD&symbols=CNY,HKD,EUR,JPY`（支持追溯至 1999 年，单次请求返回多年全量交易日；v2 路径为 `/v2`）。
- **并发与频控要求**：
  - 官方明确**无日/月总额配额**，仅设防 DDoS 滥用限流，强烈建议本地缓存；
  - **本项目推荐配额**：`max_concurrency = 1`，单次按区间拉全后本地永久缓存。

---

## 5. 美联储官网 RSS 与 FOMC 政策归档（Phase 1D 预留）

- **官方网址**：
  - 货币政策 RSS：`https://www.federalreserve.gov/feeds/press_monetary.xml`
  - 历史 FOMC 声明与纪要归档：`https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm`
- **接口性质**：美联储官网正式公开订阅与静态归档，完全免 Key，已本机实测 `200 OK`。
- **本项目推荐配额**：`max_concurrency = 1`，间隔 `≥ 1.0s`。

---

## 6. SEC EDGAR REST API（Phase 2 美股预留）

- **官方文档网址**：`https://www.sec.gov/search-filings/edgar-application-programming-interfaces`
- **接口性质**：美国证监会（SEC）官方开放 API（`data.sec.gov/api/xbrl/companyfacts/CIK{cik10}.json`、`data.sec.gov/submissions/CIK{cik10}.json`）。
- **认证与强制头要求**：免 API Key，但**必须声明带联系信息的自定义 `User-Agent`**（如 `ValkyrieResearch contact@example.com`）；默认 Python UA 会直接触发 HTTP `403`。
- **官方明文限额**：**严格 `≤ 10 req/s`**（单 IP），超限可能触发约 10 分钟临时封锁。
- **本项目推荐配额**：`max_concurrency = 1`，控速 `≤ 5 req/s`（间隔 `≥ 0.25s`）。

---

## 7. 圣路易斯联储 FRED / ALFRED API（Phase 1C-2 / 1D 按需启用）

- **官方文档网址**：`https://fred.stlouisfed.org/docs/api/fred/`
- **接口性质**：圣路易斯联储官方宏观经济数据库 API，支持 ALFRED `realtime_start/realtime_end` 还原历史未修正初值。
- **认证要求**：需免费注册 `FRED_API_KEY`（本机裸直连免 Key CSV 存在超时，启用时走官方 API Key + 代理）。
- **官方明文限额**：**严格 `≤ 120 req/min`**（每 API Key），超限返回 HTTP `429`；大批量同步建议使用官方 Bulk 文件。
- **本项目推荐配额**：`max_concurrency = 1`，间隔 `≥ 0.6s`。
