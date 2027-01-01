# 定期财报原件 PDF 拉取手册

本手册聚焦**交易所一手官方定期财报原件**（A 股年报/中报/一季报/三季报、港股年报/中期报告/全年与中期业绩公告、二期美股 10-K/20-F/10-Q）。**非定期财报的其他交易所强制法定公告**（回购注销、业绩预告、并购重组、增减持、经营简报等）请见[其他法定公告拉取手册](statutory-announcements.md)，两者物理分离、严禁重复归档。

拉取到的 PDF 原件与官方发布元数据须按市场物理隔离，统一落盘至[本地存储格式与领域契约](storage-schema.md#24-官方财报原件索引与-pdfmarketsexchangecodefinancial_reports)定义的 `financial_reports/index.json` 及 `<YYYY-MM-DD>/<period_end>_<report_type>.pdf`。

## 1. 交易所一手财报原件 PDF 与法定公告（均已本机免 Key 实测跑通）

### 1.1 A 股：巨潮资讯网（中国证监会指定法定披露平台）
- **端点**：`POST https://www.cninfo.com.cn/new/hisAnnouncement/query`
- **必需请求头**：
  - `User-Agent`（常规浏览器 UA）
  - `Referer: https://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search`
  - `X-Requested-With: XMLHttpRequest`
- **常用表单参数**：
  - `pageNum=1`、`pageSize=30`（可翻页）、`tabName=fulltext`、`isHLtitle=false`
  - `column`：沪市 `sse`、深市 `szse`、北交所 `bj`（或港股专栏 `hke`）
  - `stock`：`<6位代码>,<orgId>`（如 `600900,gssh0600900`；`orgId` 可从巨潮全市场股票列表 JSON `https://www.cninfo.com.cn/new/data/szse_stock.json` 获取并本地缓存）
  - `seDate`：`YYYY-MM-DD~YYYY-MM-DD`（如 `2021-01-01~2022-05-01`）
  - `category`（多个类别以分号 `;` 拼接）：
    - `category_ndbg_szsh`：年度报告（年报）
    - `category_bndbg_szsh`：半年度报告（中报）
    - `category_yjdbg_szsh`：一季度报告
    - `category_sjdbg_szsh`：三季度报告
    - `category_yjygjxz_szsh`：业绩预告及修正
    - `category_qyfpxzcs_szsh`：权益分派（分红送转）
- **返回解析与 PDF 原件直链**：
  - `announcements[i].announcementTime`：毫秒级 Unix 时间戳（官方发布时间）；
  - `announcements[i].announcementTitle`：官方原文标题；
  - **PDF 直链**：`https://static.cninfo.com.cn/` + `announcements[i].adjunctUrl`（如 `finalpage/2021-08-31/1210927098.PDF`）。
- **实测与清洗注意**：
  - 本机实测 `600900` 一次准确返回年报、中报、一季报、三季报 PDF 与精确发布日（`558ms`）。
  - 下载财报正文原件时，按标题过滤掉含“摘要”“英文版”“更正公告”“取消”的衍生文件（除非专门排查更正）。
  - 批量拉取时保持 `0.5s ~ 1.0s` 礼貌间隔，防止触发 IP 临时限流。

### 1.2 港股：港交所披露易（HKEXnews 官方平台）
- **两步调用法（必须先换 `stockId`）**：
  1. **第一步：解析内部 `stockId`**
     - `GET https://www1.hkexnews.hk/search/prefix.do?callback=callback&lang=ZH&type=A&name=<5位代码>&market=SEHK`
     - 必需头：`Referer: https://www1.hkexnews.hk/search/titlesearch.xhtml?lang=zh`
     - 从 JSONP 返回的 `stockInfo[0].stockId` 取得内部数字 ID（例如腾讯 `00700` → `7609`）。
  2. **第二步：检索公告与财报原件列表**
     - `GET https://www1.hkexnews.hk/search/titleSearchServlet.do`
     - 核心参数：`sortDir=0&sortByOptions=DateTime&category=0&market=SEHK&stockId=<stockId>&documentType=-1&fromDate=YYYYMMDD&toDate=YYYYMMDD&title=&searchType=1&t1code=<分类码>&t2Gcode=-2&t2code=-2&rowRange=50&lang=ZH`
     - 关键 `t1code` 分类：
       - `t1code=40000`：**财务报表**（正式《年报》《中期报告》，含完整财务附注与业务分部）；
       - `t1code=10000`：公告及通告（含**业绩公告**、**翌日披露报表/股份回购**、派息与重整通函；全量检索传 `searchType=0&t1code=-2`）。
- **返回解析与 PDF 原件直链**：
  - `result` 字段本身是**嵌套的 JSON 字符串**，须再做一次 `json.loads()`；
  - `DATE_TIME`：精确到分钟的官方发布时间（格式 `DD/MM/YYYY HH:MM`，如 `31/08/2021 18:30`）；
  - **PDF 直链**：`https://www1.hkexnews.hk` + `FILE_LINK`（如 `/listedco/listconews/sehk/2021/0831/2021083101285_c.pdf`）。
- **【港股重要金融实务】业绩公告 vs 正式年报的时间差，以及中文年份坑**：
  - 港股上市公司通常先发布**《全年业绩公告 / 中期业绩公告》**（核心财务数字已全部公开，一般在 3 月下旬 / 8 月中旬），**2~3 周后**才发布排版精美的正式**《年报 / 中期报告》**（含完整附注与分部）。做严格时间锁（确定市场何时最早知道利润数字）时，应以**业绩公告的发布时间**为准；做深度业务分部拆解时，读取正式年报 PDF。
  - **【2026-12-29 实测标题坑】**：部分港股公告标题使用**繁体中文年份**（如万科 H `二零二一年度業績公告`），解析 `period_end` 时必须先将 `零〇一二三四五六七八九` 映射为阿拉伯数字，且所有财报入库前必须强制校验 `published_at >= period_end`。
  - **【业绩发布会通知过滤】**：港交所 `業績` 分类下偶有《關於召開…業績發佈會並徵集問題的公告》《董事會會議召開日期》等通知类文件，归入定期财报前须按标题排除含 `召開`、`發佈會`、`電話會議`、`會議日期` 的非正文通知。

### 1.3 美股与中概股：SEC EDGAR（二期预留，已本机实测跑通）
- **合规前提**：免费免 Key，但**必须**在请求头中携带包含名称与联系邮箱的自定义 `User-Agent`（如 `ValkyriePluginResearch/0.1 (research@valkyrie-local.org)`），否则直接 `403 Forbidden`；限速 **`<= 10 req/s`**。
- **两大官方端点**（`CIK` 须补零至 10 位，如 Apple `CIK0000320193`）：
  1. **法定申报与重大事件目录**：`GET https://data.sec.gov/submissions/CIK##########.json`（覆盖 `10-K` 年报、`20-F` 外国发行人年报、`10-Q` 季报、`8-K`/`6-K` 重大事件，精确到秒的 `acceptanceDateTime`，本机实测 `72ms`）。
  2. **结构化 XBRL 财报全历史**：`GET https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json`（2009 年起全部结构化科目，每条数据自带 `filed` 披露日与 `accn` 申报单号，本机实测 `495ms`）。*(中概股 `20-F` 需同时读取 `facts.us-gaap` 与 `facts.ifrs-full`)*。

## 2. 极简核心财务数字接口（后期可选参考，Phase 1A 初期不录用）

> **当前策略**：Phase 1A 初期不做私营网站财务指标的二次摘录入库，也不使用 Agent 加工总结，仅存上文的交易所一手官方原件 PDF 与目录。以下接口保留作后期参考：

### 2.1 A 股：东方财富三表接口（自带 `NOTICE_DATE` 披露日）
- **端点**：`GET https://datacenter-web.eastmoney.com/api/data/v1/get`（需带 `Referer: https://data.eastmoney.com/`）
- **三大报表 `reportName`**：
  - 利润表：`RPT_DMSK_FN_INCOME`（核心字段：`REPORT_DATE`、`NOTICE_DATE`、`TOTAL_OPERATE_INCOME`、`PARENT_NETPROFIT`、`DEDUCT_PARENT_NETPROFIT`）
  - 资产负债表：`RPT_DMSK_FN_BALANCE`（核心字段：`REPORT_DATE`、`NOTICE_DATE`、`TOTAL_ASSETS`、`TOTAL_LIABILITIES`、`TOTAL_EQUITY`、`MONETARYFUNDS`）
  - 现金流量表：`RPT_DMSK_FN_CASHFLOW`（核心字段：`REPORT_DATE`、`NOTICE_DATE`、`NETCASH_OPERATE`）
  - 主要指标补充：`RPT_LICO_FN_CPD`（含 `BASIC_EPS`、`BPS`）
- **实测表现**：`600900` 单次返回 `97` 期（`2014 ~ 2026`，`48ms`），均明确带有 `NOTICE_DATE` 首次披露日。
- **局限**：网页宽表在公司发生会计追溯重述后会覆盖原始披露值（不保留重述前原值），且不含按产品/地区拆分的主营业务分部。

### 2.2 港股：东方财富港股主要指标（**缺披露日，须对接披露易校准**）
- **端点**：`GET https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_HKF10_FN_MAININDICATOR&columns=ALL&filter=(SECURITY_CODE="00700")&pageNumber=1&pageSize=50&sortColumns=REPORT_DATE&sortTypes=-1`
- **核心字段**：`REPORT_DATE`、`STD_REPORT_DATE`、`REPORT_TYPE`、`CURRENCY`（原始币种）、`OPERATE_INCOME`、`HOLDER_PROFIT`、`NETCASH_OPERATE`、`TOTAL_ASSETS`、`TOTAL_LIABILITIES`、`END_CASH`、`ISSUED_COMMON_SHARES`、`BASIC_EPS`。
- **【强制防坑规则】**：
  1. 该接口**没有披露日期字段**，**严禁**直接拿 `REPORT_DATE` 当作披露日！必须通过上文 **港交所披露易** 检索到的对应业绩公告/财报 `DATE_TIME` 对齐 `published_at`；若个别早期历史无法自动唯一匹配，按港交所主板法定最晚期限保守兜底（中报 `+2 个月`、年报 `+3 个月`）。
  2. 注意不同港股记账币种不同（如腾讯 RMB/HKD 折算标识 `CURRENCY`、`IS_CNY_CODE`）及非自然年财年（如 3 月 31 日年结），入库时原样保留 `currency` 与 `period_end`。

### 2.3 明确避坑：不要用 `yfinance` 拉取历史财报
- Yahoo Finance 免费端对 `income_stmt` / `balance_sheet` / `cashflow` 实行硬截断：**仅返回最近 4 年年报与最近 5 个季度**（且 Yahoo Finance Plus 付费也无法在 `yfinance` 中解锁），无法满足 2021 年以来的历史回溯需求。
