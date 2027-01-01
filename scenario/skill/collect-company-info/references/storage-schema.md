# 本地存储格式与领域契约（厂商无关）

本手册是工作区 `data/scenario/` 的**唯一本地存储格式规范（Single Source of Truth）**，等同于场景模块的本地数据接口定义。

本契约**完全不感知具体外部数据厂商**（无论是东方财富、腾讯财经、Yahoo Finance、巨潮资讯网、港交所披露易，还是未来的同花顺、BaoStock、SEC EDGAR），所有外部接口拉取到的原始数据，在落盘前均须按对应拉取手册无损清洗并映射为本文定义的业界标准格式。

## 1. 目录拓扑与命名规范

```text
data/scenario/
├── company_info.json                             # 原跨博主核验表（后续计划改名 company_name_registry.json，专供场景稿分片核对公司名）
├── companies.json                                # 场景知识库公司与上市市场总表
└── companies/
    └── <0001_slug>/                              # 4 位零填充整数编号 + 下划线名称 slug（落盘即冻结）
        ├── demands/                              # [采集运维元信息] 按博主拆分的需求索引（ScenarioReadService 不读取）
        │   └── <avatar_slug>.json                # 提及频次、分层回溯区间并集、每段触发视频列表与 manual_overrides
        └── markets/
            └── <EXCHANGE>.<CODE>/                # 交易所标准枚举 + 保留前导零的证券代码（如 SSE.600900、HKEX.02202）
                ├── coverage.json                 # [采集运维元信息] 纯客观已拉日期区间水位线（不含博主名，只读服务不读取）
                ├── daily_bars.jsonl              # 不复权日线股价（1D，含原始 volume 与 amount）
                ├── corporate_actions.json        # 对齐 ISO 20022 的标准除权除息事件（纯复权专用）
                ├── share_capital.json            # 对齐 CRSP StkShareHist / ISO 20022 的股本结构变动表（总股本/流通股本）
                ├── financial_reports/            # 该上市市场的交易所一手官方定期财报原件
                │   ├── index.json                # 全局财报发布索引（按 published_at 倒序，便于快速时间锁筛选）
                │   ├── 2021-08-31/               # 以官方发布日期命名的文件夹（市场得知时间）
                │   │   └── 2021-06-30_HY.pdf     # <period_end>_<report_type>.pdf
                │   └── 2022-04-30/               # 同日发布多份财报（如年报 + 一季报）天然防重名
                │       ├── 2021-12-31_FY.pdf
                │       └── 2022-03-31_Q1.pdf
                └── announcements/                # [Phase 1B] 非定期财报、非纯机械复权的交易所强制法定公告
                    ├── index.json                # 法定公告全局发布索引（按 published_at 倒序）
                    └── 2022-07-01/               # 按官方发布日期分文件夹
                        └── 1213904567_share_repurchase.pdf  # <announcement_id>_<category>.pdf
```

### 核心组织约定
1. **按公司内聚、按市场隔离**：一家公司（如万科 A+H）的所有客观数据集中在同一个 `companies/<0001_slug>/` 目录下；其在不同交易所上市的股价、除权事件、定期财报原件以及非财报类法定公告，统一在 `markets/<EXCHANGE>.<CODE>/` 下物理隔离，形成完全对称的四件套（`daily_bars.jsonl` / `corporate_actions.json` / `financial_reports/` / `announcements/`）。
2. **公司目录名 `dir_name` 规则**：
   - 格式为 `<4位零填充编号>_<slug>`，例如 `0001_chang_jiang_dian_li`、`0003_wan_ke_a`、`0004_teng_xun_kong_gu`；
   - 中国公司使用小写下划线拼音；海外英文公司（二期美股等）直接使用小写下划线英文原名（如 `0005_apple`）；
   - **`dir_name` 一旦落盘即冻结**：显式登记在 `companies.json` 中，后续若公司改名仅更新 `canonical_name` 与 `aliases`，**绝不重命名物理目录**。
3. **标准交易所枚举 `EXCHANGE`**：`SSE`（上交所）、`SZSE`（深交所）、`BSE`（北交所）、`HKEX`（港交所）；二期扩展 `NASDAQ`、`NYSE`。

## 2. 四类标准文件精确格式契约

### 2.1 公司与上市市场总表：`data/scenario/companies.json`

```json
{
  "schema_version": 1,
  "next_company_id": 5,
  "updated_at": "2026-12-29T15:42:00+00:00",
  "records": {
    "3": {
      "company_id": 3,
      "dir_name": "0003_wan_ke_a",
      "canonical_name": "万科A",
      "aliases": ["万科企业", "萬科企業"],
      "securities": [
        {
          "security_id": "SZSE.000002",
          "exchange": "SZSE",
          "code": "000002",
          "issuer_name": "万科企业股份有限公司",
          "currency": "CNY",
          "cninfo_org_id": "gssz0000002"
        },
        {
          "security_id": "HKEX.02202",
          "exchange": "HKEX",
          "code": "02202",
          "issuer_name": "萬科企業股份有限公司",
          "currency": "HKD",
          "hkex_stock_id": "20671"
        }
      ]
    }
  }
}
```
- `securities` 按 `(exchange, code)` 唯一去重；各市场对应的交易所官方内部编号（`cninfo_org_id` / `hkex_stock_id` / `sec_cik`）按需挂在对应证券项下。
- **可选 CRSP / ISO 10383 演进元数据（100% 向后兼容）**：
  - `market_segment`：参考 **ISO 10383 Segment MIC** 标注所属制度板块（`SSE_MAIN` / `SSE_STAR` / `SZSE_MAIN` / `SZSE_CHINEXT` / `BSE_MAIN` / `HKEX_MAIN` / `HKEX_GEM`）；
  - `listing_history`：参考 **CRSP `DSENAMES` / `stksecurityinfohist`** 记录按时间连续切片的 `{exchange, code, short_name, segment, effective_from, effective_to, change_reason}`：
    - **同板块行政换号**（如北交所 `83xxxx → 920xxx`）：放同一 `markets/` 目录保留客观连续日线，在 `listing_history` 显式标注 `exchange_code_migration` 与生效日；读取层按 `as_of` 时间窗透明路由并展示历史代码，防未来剧透；
    - **同代码更名/控股权变更/借壳**（如 `银亿股份 → 山子高科`）：通过 `listing_history` 标注 `rename` / `rename_restructuring` 与生效日，`as_of` 查询自动遮蔽未来新名；
  - `predecessor_security_id` / `successor_security_id`：参考 **CRSP `dsedelist` / `ACPERM`** 标记**跨板块/跨交易所转板**（如北交所 → 创业板/科创板）或吸收合并前后承接关系——**物理目录严格拆为独立证券，绝不跨制度拼接假连续股价**。
- **母子公司与控股关系原则**：每家独立上市法人始终对应唯一的扁平 `company_id` 目录，**严禁目录嵌套，也不额外维护全局公司关系大表**；母子公司控股结构与控制权变动以各公司官方定期财报原件 PDF 与法定公告事件（`governance_control` / `ma_restructuring` / `shareholder_change`）为唯一客观真源。

### 2.2 不复权日线股价：`markets/<EXCHANGE>.<CODE>/daily_bars.jsonl`

每行一条 UTF-8 JSON 对象，按 `trade_date` **严格升序且无重复**：

```json
{"trade_date": "2021-06-01", "open": "19.86", "high": "20.07", "low": "19.72", "close": "19.93", "volume": "44219900", "amount": "881254321"}
```

| 字段 | 类型 | 必填 | 单位与规范说明 |
| --- | --- | :---: | --- |
| `trade_date` | `str` | 是 | 交易所当地交易日 `YYYY-MM-DD`。 |
| `open` / `high` / `low` / `close` | `str` | 是 | 当日**纯不复权原始成交价**（十进制字符串，交易币种“元”）。 |
| `volume` | `str` | 是 | 当日成交量（十进制字符串，**强制统一为“股”**，非“手”）。 |
| `amount` | `str \| None` | 否 | 当日成交金额（十进制字符串，交易币种“元”；来源缺失时为 `null`）。 |

> **禁止落盘派生字段**：不存涨跌幅、涨跌额、振幅、任意前/后复权价、周/月线或每日估值比率。

### 2.3 标准除权除息事件：`markets/<EXCHANGE>.<CODE>/corporate_actions.json`

对齐 **ISO 20022 / SWIFT MT564** 国际底层标准，按 `(ex_date, event_type)` 升序排列：

```json
{
  "schema_version": 1,
  "security_id": "SSE.600900",
  "currency": "CNY",
  "updated_at": "2026-12-29T15:42:00+00:00",
  "events": [
    {
      "event_type": "cash_dividend",
      "ex_date": "2021-07-08",
      "record_date": "2021-07-07",
      "pay_date": "2021-07-08",
      "announced_at": "2021-07-02",
      "cash_amount": "0.7",
      "description": "10派7.00元(含税)",
      "source": "eastmoney"
    }
  ]
}
```

| 字段 | 类型 | 必填 | 规范说明 |
| --- | --- | :---: | --- |
| `event_type` | `str` | 是 | 对应 ISO 20022 的 5 类枚举：`cash_dividend`（`DVCA` 现金分红）、`stock_dividend`（`DVSE` 送股/转增）、`split`（`SPLF`/`SPLR` 拆合股）、`rights_issue`（`RHTS` 配股）、`spin_off`（`SOFF` 实物分派/分拆）。 |
| `ex_date` | `str` | 是 | 除权除息日 `YYYY-MM-DD`（复权计算唯一生效锚点；仅落盘已实施或已确认除权日的事件）。 |
| `record_date` / `pay_date` / `announced_at` | `str \| None` | 否 | 股权登记日 / 派息日 / 公告日（`YYYY-MM-DD`，来源缺失时为 `null`）。 |
| `cash_amount` | `str` | 条件必填 | `cash_dividend` / `spin_off` 必填：**每 1 股**税前现金派息或折算公允价值（十进制字符串）。 |
| `split_from` / `split_to` | `str` | 条件必填 | `stock_dividend` / `split` / `rights_issue` 必填：变动前股数与变动后股数（如 10 送 2 → `"1"` 与 `"1.2"`；1 拆 5 → `"1"` 与 `"5"`）。 |
| `rights_price` | `str` | 条件必填 | `rights_issue` 必填：每股配股认购价（十进制字符串）。 |
| `description` | `str` | 否 | 原始方案简述，便于人工核对。 |
| `source` | `str` | 是 | 数据来源标识（仅用于溯源，不影响本契约结构）。 |

### 2.4 官方财报原件索引与 PDF：`markets/<EXCHANGE>.<CODE>/financial_reports/`

- **目录与文件命名**：按官方发布日期建 `<YYYY-MM-DD>/` 子目录，内部 PDF 原件命名为 `<period_end>_<report_type>.pdf`。
- **全局索引 `index.json`**：按 `(published_at, period_end)` **倒序排列**，便于时间锁查询直接筛选 `published_at <= as_of` 取首条即得当时最新财报。

```json
{
  "schema_version": 1,
  "company_id": 1,
  "security_id": "SSE.600900",
  "canonical_name": "长江电力",
  "updated_at": "2026-12-29T15:42:00+00:00",
  "reports": [
    {
      "published_at": "2022-04-30",
      "period_end": "2022-03-31",
      "report_type": "Q1",
      "title": "长江电力2022年第一季度报告",
      "source": "cninfo",
      "source_url": "https://static.cninfo.com.cn/finalpage/2022-04-30/1213270606.PDF",
      "local_pdf": "2022-04-30/2022-03-31_Q1.pdf"
    }
  ]
}
```

| 字段 | 类型 | 必填 | 规范说明 |
| --- | --- | :---: | --- |
| `published_at` | `str` | 是 | 交易所官方发布日期 `YYYY-MM-DD`（时间锁筛选主字段，须严格满足 `published_at >= period_end`）。 |
| `published_datetime` | `str` | 否 | 交易所精确到分钟的发布时间（如港交所披露易 `"2021-08-31 18:30"`）。 |
| `period_end` | `str` | 是 | 财报报告期截止日 `YYYY-MM-DD`。 |
| `report_type` | `str` | 是 | 枚举：`FY`（年报）、`HY`（半年报/中报）、`Q1`（一季报）、`Q3`（三季报）、`RESULTS_FY`（港股全年业绩公告）、`RESULTS_HY`（港股中期业绩公告）。 |
| `title` | `str` | 是 | 交易所官方原文标题。 |
| `source` / `source_url` | `str` | 是 | 官方披露平台标识（`cninfo` / `hkexnews` / `sec_edgar`）与原件直链。 |
| `local_pdf` | `str` | 是 | 相对当前 `financial_reports/` 目录的本地 PDF 路径。 |

> **Phase 1A 策略声明**：初期仅存交易所一手原件 PDF 与上述官方目录，**不生成 `summary.json`**，不录用私营门户二次加工的财务指标，也不用 Agent 做前置财报总结。

### 2.5 交易所一手官方其他法定公告：`markets/<EXCHANGE>.<CODE>/announcements/`

用于存放**非定期财报、非纯机械除权**的交易所强制法定公告（如股份回购与注销、业绩预告/快报、并购重组/重整、重要股东增减持、再融资、监管问询、控制权与高管变更、高频经营简报、股权激励、分红规划原件等），与 `corporate_actions.json`（纯复权数值）及 `financial_reports/`（定期财报原件）严格物理分离、**绝不重复归档定期财报正文**。

- **原件分级下载原则（10 + 2 规则）**：
  - **10 类核心权益公告**（`share_repurchase`、`earnings_guidance`、`shareholder_change`、`ma_restructuring`、`refinancing_equity`、`regulatory_risk`、`governance_control`、`operating_update`、`equity_incentive`、`dividend_notice`）：直接下载公司发布的官方原件 PDF 落盘至 `<YYYY-MM-DD>/<announcement_id>_<category>.pdf`（单文件硬上限 `15 MB`，超过上限的极少数巨型扫描件不自动落盘、`local_pdf` 置 `null`）。
  - **2 类空间黑洞/低优先级公告**（`debt_financing` 普通公司债与评级公文、`other` 常规担保/股东大会杂项）：默认**仅存 `index.json` 元数据与 `source_urls` 官方直链，`local_pdf` 置为 `null`**，需要时按需定向补下。
  - 若某条公告本身不存在原件文件（纯文本/JSON 消息），`local_pdf` 亦为 `null`。
- **全局索引 `index.json`**：按 `(published_at, published_datetime, announcement_id)` **严格倒序排列**。

```json
{
  "schema_version": 1,
  "company_id": 3,
  "security_id": "SZSE.000002",
  "canonical_name": "万科A",
  "updated_at": "2026-12-30T14:45:00+00:00",
  "announcements": [
    {
      "announcement_id": "1213904567",
      "published_at": "2022-07-01",
      "published_datetime": "2022-07-01 00:00",
      "category": "share_repurchase",
      "title": "关于公司A股股份回购结果暨股份变动情况的公告",
      "exchange_tags": ["股权变动"],
      "source": "cninfo",
      "source_urls": [
        "https://static.cninfo.com.cn/finalpage/2022-07-01/1213904567.PDF"
      ],
      "local_pdf": "2022-07-01/1213904567_share_repurchase.pdf"
    }
  ]
}
```

| 字段 | 类型 | 必填 | 规范说明 |
| --- | --- | :---: | --- |
| `announcement_id` | `str` | 是 | 交易所官方唯一公告编号（巨潮 `announcementId` / 披露易 `NEWS_ID` / SEC `accn`），同一市场内唯一去重主键。 |
| `published_at` | `str` | 是 | 交易所官方发布日期 `YYYY-MM-DD`（时间锁筛选主字段）。 |
| `published_datetime` | `str \| None` | 否 | 交易所精确到分钟的发布时间（`YYYY-MM-DD HH:MM`，交易所当地时区）。 |
| `category` | `str` | 是 | 跨市场统一的 10+2 类厂商无关枚举：<br>**【必下 PDF 原件（10 类）】** `share_repurchase`（股份回购与注销，含港股《翌日披露报表》）、`earnings_guidance`（业绩预告/快报/盈喜盈警/港股季报）、`shareholder_change`（重要股东与高管增减持/举牌）、`ma_restructuring`（并购重组/破产重整/重大交易/实物分派）、`refinancing_equity`（**仅限股权稀释类**：定增/配售/配股/可转债/解禁/股本变动）、`regulatory_risk`（监管问询/立案处罚/诉讼/违约/风险警示）、`governance_control`（控制权与核心管理层变更/股权质押）、`operating_update`（高频经营简报与重大合同）、`equity_incentive`（股权激励与员工持股）、`dividend_notice`（分红规划与权益分派实施公告原件）；<br>**【仅存 JSON 元数据与直链（2 类）】** `debt_financing`（普通公司债/中期票据/超短融/募集说明书/信用与跟踪评级/债券付息回售）、`other`（子公司例行担保、股东大会常规通知/资料及其他杂项）。 |
| `title` | `str` | 是 | 交易所官方原文标题。 |
| `exchange_tags` | `list[str]` | 是 | 原样保留的交易所官方分类标签列表（可为空列表），便于审计与无损重分类。 |
| `source` | `str` | 是 | 官方披露平台标识（`cninfo` / `hkexnews` / `sec_edgar`）。 |
| `source_urls` | `list[str]` | 是 | 一手官方原件 URL 列表（支持记录多个来源/镜像直链，至少 1 条）。 |
| `local_pdf` | `str \| None` | 否 | 相对当前 `announcements/` 目录的本地原件 PDF 路径（`<YYYY-MM-DD>/<announcement_id>_<category>.pdf`）；仅当该公告本身无原件文件时为 `null`。 |

### 2.6 股本结构变动事件表：`markets/<EXCHANGE>.<CODE>/share_capital.json`

对齐 **CRSP CIZ `StkShareHist`** 与 **ISO 20022 `ShrsOutstndg`** 业界范式，将低频事件驱动的「公司股本演变」与高频时间驱动的「日线撮合流水 `daily_bars.jsonl`」物理分离存储，按 `effective_date` **严格升序去重**：

```json
{
  "schema_version": 1,
  "security_id": "SZSE.000002",
  "updated_at": "2027-01-01T15:30:00+00:00",
  "records": [
    {
      "effective_date": "2023-03-09",
      "announced_at": "2023-03-09",
      "total_shares": "11930709471",
      "float_shares": "9716935865",
      "restricted_shares": "7260668",
      "change_reason": "配售",
      "source": "eastmoney_datacenter"
    }
  ]
}
```

| 字段 | 类型 | 必填 | 单位与口径说明 |
| --- | --- | :---: | --- |
| `effective_date` | `str` | 是 | 股本变动生效日 `YYYY-MM-DD`（A 股/北交所取 `END_DATE`，港股取 `CHANGE_DATE`）；查询某交易日股本时在内存执行 **As-Of Join** 取 `effective_date <= trade_date` 最新记录。 |
| `announced_at` | `str \| None` | 否 | 官方公告披露日 `YYYY-MM-DD`（港股自带 `NOTICE_DATE`，A 股数据源未提供时为 `null`）。 |
| `total_shares` | `str` | 是 | 全公司已发行总股本（强制统一为“股”，十进制字符串）。 |
| `float_shares` | `str` | 是 | **本上市市场可流通股本**（股）：A 股/北交所取无限售流通 A 股（`LISTED_A_SHARES` / `UNLIMITED_SHARES`）；港股取本港已发行股数（`HK_SHARES`）。 |
| `restricted_shares` | `str \| None` | 否 | 本市场限售股本（股；港股无此区分时为 `null`）。 |
| `change_reason` | `str \| None` | 否 | 交易所原始变动原因（如“购回股份”“配售”“限售股份上市流通”“送股”）。 |
| `source` | `str` | 是 | 数据来源标识（审计溯源用）。 |

> **派生指标禁落盘红线**：`vwap = amount / volume`、`turnover_rate = volume / float_shares × 100%`、`total_market_cap = close × total_shares`、`float_market_cap = close × float_shares` 均由服务层在内存中按 `as_of` 实时计算，严禁落盘进 `daily_bars.jsonl`。

## 3. 采集运维元信息（业务只读服务层不可见）

以下两类轻量 JSON 仅用于需求驱动精准拉取与多博主增量差集调度，**`ScenarioReadService` 及训练 MCP 严禁读取或依赖它们**；未来扩展至期货（`commodities/<symbol>/`）或宏观政策（`macro/<topic>/`）时直接复用相同契约：

### 3.1 博主需求索引：`companies/<dir_name>/demands/<avatar_slug>.json`
- 由 `scripts/sync_scenario_demands.py` 确定性扫描博主全部有效非跳过场景稿生成，重复同步时严格保留既有 `manual_overrides`。
- 默认回溯口径：日线与除权永远 `"full_history"`；财报按 `core`（≥10 次）**900 天**、常规 A/北交所 **450 天**、非核心港股 **760 天**取区间并集；公告统一按 **90 天**取区间并集。
- `required_windows.financial_reports[]` 与 `required_windows.announcements[]` 的每段区间结构均为 `{start, end, video_count, videos: [{bvid, cid, published_at, title}]}`，便于直接反向溯源排查。

### 3.2 客观已拉覆盖水位线：`markets/<EXCHANGE>.<CODE>/coverage.json`
- 纯客观记录该市场已向官方披露源查询并落盘的日期闭区间列表（`financial_reports_windows: [[start, end], ...]`、`announcements_windows: [[start, end], ...]`、`daily_bars`、`corporate_actions`），不含任何博主信息。
- `scripts/plan_scenario_fetch.py` 汇总所有博主的 `demands/*.json` 并集后减去 `coverage.json`，得出精确差集计划 `fetch_plan.json`；每次 `fetch_scenario_worker.py` 验收通过后自动将新拉区间并入 `coverage.json`（只增不删）。

## 4. 通用落盘强制验收清单

任意外部数据源拉取并写入 `data/scenario/` 后，必须全部通过以下 6 项校验：
1. **数值精度**：所有价格、金额、股本、比例均为规范十进制字符串（无科学计数法、无 `NaN`/`Infinity`）。
2. **单位统一**：日线 `volume` 统一为“股”；除权金额与送转比例统一为“每 1 股”。
3. **日期序与唯一性**：`daily_bars.jsonl` 的 `trade_date` 严格递增无重复；`financial_reports/index.json` 按 `published_at` 倒序；`announcements/index.json` 的 `announcement_id` 唯一且按 `(published_at, published_datetime, announcement_id)` 倒序。
4. **因果时间锁校验**：每条财报严格满足 `published_at >= period_end`。
5. **原件完整性校验**：`financial_reports/index.json` 引用的每个 `local_pdf` 与 `announcements/index.json` 中每个非空 `local_pdf` 必须物理存在、大小 `>= 1 KB` 且前 4 字节为 `%PDF`。
6. **跨目录去重校验**：`announcements/index.json` 中不得重复收入已归档在 `financial_reports/index.json` 的定期财报原件。
