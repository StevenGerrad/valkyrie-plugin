# 宏观、利率汇率与大宗商品拉取手册

本手册覆盖市场指数、一手宏观政策、利率汇率（Phase 1C ~ 1D），以及二期预留的国内外期货与大宗商品现货接口（Phase 2）。所有接口均明确标注本机实测状态与踩坑绕过方式。

## 1. 市场大盘指数与成交额（Phase 1C-1）

- **主力免 Key 接口**：沿用东方财富 `push2his.eastmoney.com/api/qt/stock/kline/get`（`klt=101&fqt=0`），常用宽基指数 `secid`：
  - 上证指数：`1.000001`
  - 沪深 300：`1.000300`
  - 深证成指：`0.399001`
  - 创业板指：`0.399006`
  - 科创 50：`1.000688`
  - 恒生指数：`100.HSI`
  - 恒生科技指数：`124.HSTECH`
- **二期扩展（指数估值与全收益）**：AKShare 封装的中证指数官网接口 `stock_zh_index_value_csindex` 可免费拉取中证宽基/红利指数的历史市盈率与股息率，适合兼容「ETF 拯救世界」场景。

## 2. 货币利率与外汇兑换（Phase 1C-1，已本机免 Key 实测跑通）

### 2.1 中国利率
- **LPR 贷款市场报价利率（已实测 `85ms`）**：
  - `GET https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPTA_WEB_RATE&columns=TRADE_DATE,LPR1Y,LPR5Y&pageNumber=1&pageSize=100&sortColumns=TRADE_DATE&sortTypes=-1`
  - 返回 `1,579` 条历史记录（至最新月度定盘）。
- **中债国债收益率曲线 & Shibor / DR007（按需装 `akshare` 调用）**：
  - 中债收益率：`ak.bond_china_yield(start_date, end_date)`（**【必看限制】单次查询跨度必须 `< 1 年`**，拉多年历史需按年循环切片）；
  - Shibor / 银行间回购：`ak.interest_rate_interbank_em`、`ak.interest_rate_repo_query_cm`；
  - 外管局人民币官方中间价：`ak.fx_central_parity_safe`。

### 2.2 全球与人民币历史汇率
- **Frankfurter ECB 官方历史汇率（首选免 Key，已实测 `924ms`）**：
  - `GET https://api.frankfurter.dev/v1/<start_date>..<end_date>?base=USD&symbols=CNY,HKD,EUR,JPY`
  - 本机实测单次请求直接返回 10 年全量（`2015-12-31 ~ 2026-12-24`，`2,813` 个交易日），无 Key、无限流配额、数据源自欧洲央行官方参考汇率，支持追溯至 1999 年。
- **美国财政部官方汇率 API（季度，已实测 `682ms`）**：
  - `GET https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/rates_of_exchange?filter=country:eq:China&page[size]=100&sort=-record_date`
  - 免 Key 官方 REST JSON，按季度发布，适合作为跨境财报折算的官方参考基准。

## 3. 中国宏观经济统计（Phase 1C-2）

- **本机实测坑点**：国家统计局官网 `https://data.stats.gov.cn/easyquery.htm` 直接使用 `httpx` 请求返回 **`HTTP 403 Forbidden`**（网关拦截裸 HTTP 请求）。
- **推荐替代方案**：
  - 优先通过**东方财富免费宏观数据接口**（或 `akshare` 的 `macro_china_cpi_monthly` / `macro_china_ppi` / `macro_china_pmi` / `macro_china_consumer_goods_retail` / `macro_china_new_house_price`）拉取同源的统计局月度全历史序列；
  - 若必须直连统计局官网，需在本地浏览器会话中获取有效 Cookie 后采集。
- **时间锁注意**：中国月度宏观统计数据通常只标统计月份（如 `2021-06`），**不带具体发布日且为最新修正值**。入库时须按国家统计局常规发布日程（如 PMI 月底公布、CPI/PPI 次月 9~10 日、社零/地产/固投次月 15~17 日）赋予保守的 `published_at`，避免提前泄露。

## 4. 一手官方宏观政策原文（Phase 1D）

只拉官方一手公告、声明与公文原文，绝不拉二手媒体解读：
- **美联储 FOMC（已本机实测跑通 `336ms`）**：
  - 最新官方 RSS：`GET https://www.federalreserve.gov/feeds/press_monetary.xml`（无反爬，返回最新议息声明与纪要链接及精确 `pubDate`）；
  - 历史归档页面：`https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm`（1996 年起全部 FOMC 议息声明 Statements 与 3 周后公布的会议纪要 Minutes HTML 原文，均带精确发布日期）。
- **圣路易斯联储 FRED / ALFRED（美国宏观与美债收益率）**：
  - **本机实测坑点**：免 Key CSV 直链 `https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10` 在本机直连 `30s ReadTimeout` 超时；
  - **解法**：配置代理访问，或免费申请 `FRED_API_KEY` 走 `https://api.stlouisfed.org/fred/series/observations`（不仅可拉美债 `DGS2`/`DGS10`、联邦基金利率 `DFEDTARU`、`SOFR`、美国 CPI/PCE/非农全量历史，还可传入 **ALFRED `realtime_start` / `realtime_end`** 精确还原历史某一天市场看到的**未修正初值**）。
- **中国国务院与央行一手政策原文**：
  - **本机实测坑点**：国务院政策库 JSON 搜索端点 `sousuo.www.gov.cn/search-gov/data` 裸调返回 `data: null`（需前端动态签名），中国人民银行官网部分栏目带前端 JS Cookie 防护。
  - **解法**：前期不对中国公文做全量自动化爬虫，改为按数据集涉及的关键行业/宏观节点（如双减、集采、保供稳价、降准降息），通过官网静态公文页或浏览器会话定向抓取一手原文并保留文号与发布日期。

## 5. 期货与大宗商品行情（Phase 2 预留，已本机免 Key 实测跑通）

当未来扩展至周期股（煤炭、有色、生猪、原油、黄金等）背景时，直接使用以下已验证免 Key 接口：

### 5.1 新浪国内期货主连全量历史日线
- **端点**：`GET https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_CU0=/InnerFuturesNewService.getDailyKLine?symbol=<品种代码>`
- **必需请求头**：`Referer: https://finance.sina.com.cn/`
- **常用连续合约代码**：沪铜 `CU0`、沪铝 `AL0`、沪金 `AU0`、螺纹钢 `RB0`、铁矿石 `I0`、焦煤 `JM0`、原油 `SC0`、纯碱 `SA0`、生猪 `LH0`、碳酸锂 `LC0`。
- **实测表现**：`CU0` 单次返回 `5,347` 条（`2005-01-04 ~ 2026-12-25`，`269ms`），含开/高/低/收、成交量 `v`、持仓量 `p`、结算价 `s`。

### 5.2 新浪国际大宗商品全量历史日线
- **端点**：`GET https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_XAU=/GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=<品种代码>`
- **必需请求头**：`Referer: https://finance.sina.com.cn/`
- **常用代码**：伦敦金 `XAU`、伦敦银 `XAG`、NYMEX 原油 `CL`、布伦特原油 `OIL`、LME 铜 `CAD`。
- **实测踩坑提示**：
  1. 完整方法名必须是 **`GlobalFuturesService.getGlobalFuturesDailyKLine`**（省略 `GlobalFuturesService.` 会返回非列表对象）；
  2. 返回的 JSONP 文本外层带有注释与圆括号（如 `var _XAU=([...]);`），解析正则须兼容外层 `(` 与 `)`；本机实测 `XAU` 单次返回 `5,185` 条（`2006-12-26 ~ 2026-12-24`，`276ms`）。

### 5.3 国内大宗商品现货价格与期现基差（生意社 100ppi）
- 通过 `akshare` 的 `futures_spot_price_previous(date="YYYYMMDD")` 可按交易日回溯 **2011 年至今**的大宗商品现货报价与期现基差（需显式传入日期遍历并控速）。
- **避坑提醒**：东方财富网页端期货仓单/库存接口仅滚动保留**近 60 个交易日**，不能用于多年历史仓单回填。
