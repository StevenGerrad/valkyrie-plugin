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
        └── markets/
            └── <EXCHANGE>.<CODE>/                # 交易所标准枚举 + 保留前导零的证券代码（如 SSE.600900、HKEX.02202）
                ├── daily_bars.jsonl              # 不复权日线股价（1D）
                ├── corporate_actions.json        # 对齐 ISO 20022 的标准除权除息事件
                └── financial_reports/            # 该上市市场的交易所一手官方财报原件
                    ├── index.json                # 全局财报发布索引（按 published_at 倒序，便于快速时间锁筛选）
                    ├── 2021-08-31/               # 以官方发布日期命名的文件夹（市场得知时间）
                    │   └── 2021-06-30_HY.pdf     # <period_end>_<report_type>.pdf
                    └── 2022-04-30/               # 同日发布多份财报（如年报 + 一季报）天然防重名
                        ├── 2021-12-31_FY.pdf
                        └── 2022-03-31_Q1.pdf
```

### 核心组织约定
1. **按公司内聚、按市场隔离**：一家公司（如万科 A+H）的所有客观数据集中在同一个 `companies/<0001_slug>/` 目录下；其在不同交易所上市的股价、除权事件以及**不同会计准则/发布节奏的财报原件**，统一在 `markets/<EXCHANGE>.<CODE>/` 下物理隔离，形成完全对称的三件套（未来 Phase 1B 的法定公告作为同级第四件套 `announcements/` 接入）。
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

## 3. 通用落盘强制验收清单

任意外部数据源拉取并写入 `data/scenario/` 后，必须全部通过以下 5 项校验：
1. **数值精度**：所有价格、金额、股本、比例均为规范十进制字符串（无科学计数法、无 `NaN`/`Infinity`）。
2. **单位统一**：日线 `volume` 统一为“股”；除权金额与送转比例统一为“每 1 股”。
3. **日期序与唯一性**：`daily_bars.jsonl` 的 `trade_date` 严格递增无重复；`financial_reports/index.json` 按 `published_at` 倒序。
4. **因果时间锁校验**：每条财报严格满足 `published_at >= period_end`。
5. **原件完整性校验**：`index.json` 引用的每个 `local_pdf` 必须物理存在、大小 `>= 1 KB` 且前 4 字节为 `%PDF`。
