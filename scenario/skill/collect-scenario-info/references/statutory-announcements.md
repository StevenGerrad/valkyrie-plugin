# 交易所一手其他法定公告拉取手册

本手册负责拉取**非定期财报、非纯机械除权**的交易所强制法定公告（如股份回购与注销、业绩预告/快报、并购重组/重整、重要股东增减持、再融资、监管问询、控制权与管理层变更、高频经营简报、股权激励、分红规划原件等），并按[本地存储格式与领域契约](storage-schema.md#25-交易所一手官方其他法定公告marketsexchangecodeannouncements)落盘至 `markets/<EXCHANGE>.<CODE>/announcements/`。

## 1. 核心原则与三方去重边界

1. **只拉公司直接发布的交易所一手原件**：A 股直连巨潮资讯网、港股直连港交所披露易、美股直连 SEC EDGAR，严禁以券商研报、财经门户二次加工新闻替代。
2. **原件分级落盘（10 + 2 规则，立省 ~83% 空间）**：
   - **10 类核心权益公告**（`share_repurchase` 含港股《翌日披露报表》、`earnings_guidance`、`shareholder_change`、`ma_restructuring`、`refinancing_equity` 仅股权稀释类、`regulatory_risk`、`governance_control`、`operating_update`、`equity_incentive`、`dividend_notice`）：直接下载公司官方原件 PDF 至 `<YYYY-MM-DD>/<announcement_id>_<category>.pdf`（单文件硬上限 **`15 MB`**，超过上限的极少数巨型扫描件不自动落盘、`local_pdf: null`）。
   - **2 类空间黑洞/杂项**（`debt_financing` 普通公司债/票据/募集说明书/评级报告/债券付息回售、`other` 例行担保/股东大会杂项）：默认**仅存 `index.json` 元数据与 `source_urls` 官方直链（`local_pdf: null`）**，不自动下载 PDF；后续需要查阅某条时按需凭 `source_urls` 定向补下。
3. **与 `financial_reports/` 严格去重**：凡已归入 `financial_reports/` 的定期报告正文（年报、中报、一/三季报、港股全年/中期业绩公告）及其摘要、英文版、财务报表拆分件，**全部排除出 `announcements/`**。
4. **过滤纯程序性行政壳文件**：在不引入大模型的前提下，按确定性标题/标签规则过滤无基本面价值的纯行政附件：
   - **港股过滤**：`致登記股東之通知信函`、`致非登記持有人之通知信函`、`申請表格`、`展示文件`、`公司通訊之新安排`、`更換股份過戶登記處`、`董事名單與其角色和職能`、`憲章文件`；
   - **A 股过滤**：`独立董事述职报告`、`独立董事候选人声明`、`独立董事提名人声明`、`法律意见书`、`保荐机构核查意见`、`内部控制审计报告`、`内幕信息知情人`、`募集资金存放与实际使用情况的专项报告`、`年度审计报告`、`财务报表及附注`、`英文版`、`摘要`、`章程修正案`、`议事规则`、`工作细则`、`制度`、`会议资料`、`会议文件`、`提示性公告`（仅限纯程序性网络投票/召开提示）。

## 2. 交易所一手接口调用规程（均已本机免 Key 实测跑通）

### 2.1 A 股：巨潮资讯网（`hisAnnouncement/query`）
- **端点与请求头**：与定期财报完全一致（`POST https://www.cninfo.com.cn/new/hisAnnouncement/query`，带 `Referer`、`X-Requested-With: XMLHttpRequest` 与 `Connection: close`）。
- **关键实测踩坑提示（必读）**：
  - 2026-12-30 本机实测发现，巨潮部分旧分类参数（如 `category_bgcz_szsh`、`category_cqfxyc_szsh`）会被服务端忽略并回退返回全量列表；
  - **推荐最佳实践**：直接设 **`category=""`** 按目标日期区间（`seDate=YYYY-MM-DD~YYYY-MM-DD`）翻页拉取该证券全量公告列表（`pageSize=30`），在本地一次性完成“排除定期报告 → 过滤行政壳文件 → 确定性映射 10+1 类枚举 → 下载原件 PDF”。相比按类别分 10 次请求，既省配额又零遗漏。
- **字段映射**：
  - `announcement_id` ← `str(item["announcementId"])`
  - `published_at` / `published_datetime` ← `item["announcementTime"]`（毫秒时间戳转东八区 `UTC+8` 日期与 `YYYY-MM-DD HH:MM`）
  - `title` ← `item["announcementTitle"]`（去除可能残留的 `<em>` 标签）
  - `source` ← `"cninfo"`
  - `source_urls` ← `["https://static.cninfo.com.cn/" + item["adjunctUrl"]]`（仅保留 `.pdf`/`.PDF` 结尾直链）

### 2.2 港股：港交所披露易（`titleSearchServlet.do`）
- **端点与请求头**：与定期财报完全一致（先用 `prefix.do` 换 `hkex_stock_id`，再调 `GET https://www1.hkexnews.hk/search/titleSearchServlet.do`）。
- **按 `t1code` 分三类拉取并按 `NEWS_ID` 合并去重**：
  1. **`t1code=10000`（公告及通告）**：覆盖盈喜/盈警、须予公布的交易（并购）、关连交易、股份奖励/期权计划、季度未经审核业绩、配售、董事变更、派息通告等；
  2. **`t1code=50000`（翌日披露报表）**：**港股每日股份回购与注销黄金一手源**，官方标签 `SHORT_TEXT` 自带 `[股份購回]` / `[已發行股份變動]`；
  3. **`t1code=20000`（通函）**：覆盖重大收购/出售通函、发行及购回股份一般授权通函（按行政噪音规则过滤掉通知信函与申请表格）。
- **字段映射**：
  - `announcement_id` ← `str(item["NEWS_ID"])`
  - `published_at` / `published_datetime` ← `item["DATE_TIME"]`（`DD/MM/YYYY HH:MM` 转 `YYYY-MM-DD` 与 `YYYY-MM-DD HH:MM`）
  - `exchange_tags` ← 解析 `item["SHORT_TEXT"]` 中方括号内以 `&#x2f;`（`/`）分隔的官方二级标签列表
  - `source` ← `"hkexnews"`
  - `source_urls` ← `["https://www1.hkexnews.hk" + item["FILE_LINK"]]`

### 2.3 美股与中概股：SEC EDGAR（二期预留）
- 复用 `GET https://data.sec.gov/submissions/CIK##########.json`，提取 `8-K`、`6-K`、`SC 13D`、`SC 13G`、`4` 等非定期财报申报，以 `accessionNumber` 作为 `announcement_id`。

## 3. 确定性跨市场分类映射规则（10 + 2 枚举，零大模型、100% 可复现）

按以下自上而下的优先级，优先匹配交易所官方 `exchange_tags`，再匹配简繁体归一化后的原文标题：

| 优先级 | 目标 `category` | 默认下 PDF | 匹配关键词（简繁体统一识别） |
| :---: | --- | :---: | --- |
| 1 | `share_repurchase` | **是** | `回购`、`購回`、`翌日披露`、`月報表`（含回购/股本变动）、`注销`（回购股份注销） |
| 2 | `earnings_guidance` | **是** | `业绩预告`、`业绩快报`、`盈利警告`、`盈利喜讯`、`正面盈利預告`、`季度業績`（港股未经审核季报）、`業績快報` |
| 3 | `regulatory_risk` | **是** | `问询函`、`关注函`、`监管函`、`立案`、`行政处罚`、`风险提示`、`退市风险`、`ST`、`违约`、`诉讼`、`仲裁`、`澄清公告`、`停牌`、`复牌` |
| 4 | `ma_restructuring` | **是** | `收购`、`並購`、`并购`、`重组`、`重整`、`出售`、`剥离`、`分拆`、`须予公布的交易`、`須予公佈的交易`、`主要交易`、`非常重大`、`关连交易`、`關連交易`、`关联交易`、`合资`、`对外投资`、`對外投資`、`实物分派`、`實物分派` |
| 5 | `shareholder_change` | **是** | `增持`、`减持`、`減持`、`举牌`、`權益變動`、`权益变动`、`股权转让`、`股權轉讓`、`持股变动`、`简式权益`、`详式权益` |
| 6 | `refinancing_equity` | **是** | **仅股权稀释类**：`定向增发`、`向特定对象发行`、`非公开发行`、`配售`、`配股`、`可转债`、`可轉換債券`、`限售股`、`解禁`、`上市流通`、`发行股份`、`發行股份`、`以股代息`、`股本结构` |
| 7 | `governance_control` | **是** | `实际控制人`、`控制权`、`辞职`、`辭任`、`委任`、`董事长`、`董事長`、`首席执行官`、`财务总监`、`变更董事`、`變更董事`、`董事變更`、`质押`、`質押`、`冻结`、`凍結` |
| 8 | `operating_update` | **是** | `销售简报`、`銷售簡報`、`合同销售`、`发电量`、`發電量`、`产销`、`保费`、`经营数据`、`經營數據`、`营业收入简报`、`营收简报`、`中标`、`重大合同`、`战略合作` |
| 9 | `equity_incentive` | **是** | `股权激励`、`股權激勵`、`股票期权`、`購股權`、`股份奖励`、`股份獎勵`、`员工持股`、`限制性股票`、`股份計劃` |
| 10 | `dividend_notice` | **是** | `分红`、`派息`、`股息`、`权益分派`、`股東回報規劃`、`股东回报规划`、`利润分配`、`利潤分配` |
| 11 | `debt_financing` | **否（仅元数据）** | `公司债`、`公司債`、`募集说明书`、`评级报告`、`跟踪评级`、`付息`、`回售`、`票面利率`、`超短期融资券`、`中期票据`、`票據`、`债项`、`债券`、`債券`、`摘牌公告`（债券摘牌） |
| 12 | `other` | **否（仅元数据）** | 其余经去噪后保留的法定临时公告（如子公司例行担保、股东大会通知/决议/资料等） |

## 4. 东方财富结构化专题表说明（仅作后期补充参考）

本机实测（2026-12-30）东方财富 `datacenter-web.eastmoney.com/api/data/v1/get` 中，以下 A 股专题表目前可用，但**不作为 `announcements/` 的数据源**（仅作未来阶段若需结构化数值检索时的参考）：
- 可用：`RPT_PUBLIC_OP_NEWPREDICT`（业绩预告）、`RPT_FCI_PERFORMANCEE`（业绩快报）、`RPT_EXECUTIVE_HOLD_DETAILS`（董监高持股变动）、`RPT_SEO_DETAIL`（定增）、`RPT_LIFT_STAGE`（限售解禁）、`RPT_CSDC_LIST`（股权质押）、`RPT_DATA_BLOCKTRADE`（大宗交易）；
- **已失效避坑**：网上常见的 `RPT_SHARE_REPURCHASE`、`RPT_REPURCHASE_SURVEY`、`RPT_HOLDER_REDUCTION`、`RPTA_WEB_GETHGLIST` 均返回 `False`，切勿依赖。
