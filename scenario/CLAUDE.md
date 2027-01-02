# 场景客观知识模块 (`scenario/`)

`scenario/` 负责承接独立于博主主观观点的**客观金融与宏观背景知识**（当前已覆盖公司身份、不复权日线行情与成交额、股本结构变动表、除权除息事件、一手定期财报原件、法定公告，以及 Phase 1C-1 的 15 条核心宽基指数/中证官方估值、全市场两融与沪深港通官方资金面、中美核心利率与 ECB 汇率/美元指数），为下游数据集背景生成、训练受控 MCP 及直接查询提供统一的本地只读服务。

## 读写与依赖边界

- **严格读写分离**：`scenario` 的正式 Python 代码（`storage` / `service` / `interaction.mcp`）**仅提供本地只读查询**，不封装远端行情或公告写入接口；对 `data/scenario/` 的增量拉取、登记与验收统一由 [collect-company-info](skill/collect-company-info/SKILL.md) 与 [collect-market-macro-info](skill/collect-market-macro-info/SKILL.md) 驱动，所有外部接口调用须遵循 [scenario-api-standards](skill/scenario-api-standards/SKILL.md)。
- **单向依赖红线**：`scenario` 不得反向依赖 `ingestion`、`agent`、`training`。
- **打包边界**：[pyproject.toml](../pyproject.toml) 已排除 `scenario.docs*`、`scenario.skill*`、`scenario.test*`，正式业务代码禁止导入这三个目录。

## 代码分层与包结构

模块遵循自底向上的单向分层，新增实体或查询能力按以下层次归位：

```text
scenario/
├── common/                           # 跨层共享枚举（Exchange/MarketSegment/ListingChangeReason/MarketRegion/HsgtChannel/RateSeriesType/ValuationWindow 等）、值对象（SecurityCoord/MarketIndexId）、身份协议（CompanyIndex/ResolvedCompanyIndex/SecurityIndex/MarketIndexIndex）与异常
├── schema/                           # 不可变领域实体（entity/）与无 I/O 纯内存计算域（adjustment.py：Decimal 等比复权与周/月线聚合；metrics.py：股本 As-Of Join 换手率/市值、指数估值分位、股债性价比、两市总成交额）
├── knowledge/
│   ├── storage/                      # 6 个只读仓储 Protocol（公司/行情股本/财报/公告/市场基准/宏观金融）及 impl/local_file/ 本地文件实现（直读 data/scenario/）
│   ├── service/scenario_read/        # 核心只读服务 Protocol、dto/（Pydantic 冻结无冗余出参）与 impl/（历史代码透明路由 + CRSP as_of 投影 + 实时指标计算）
│   └── interaction/mcp/server.py     # 薄适配层（CLI 入口 valkyrie-scenario-mcp，13 个只读工具）：仅做参数校验、调 Service 与序列化，严禁写业务逻辑或指标计算
├── docs/                             # 顶层分期规划与数据源调研档案（不打包）
├── skill/                            # 场景采集与 API 规范 Skill 族（不打包）
│   ├── scenario-api-standards/       # 外部 API 公开性分级、官方文档、按厂商分时并发与反爬/解封日志
│   ├── collect-company-info/         # 公司与上市证券采集、需求范围索引、分片脚本与全库验收
│   └── collect-market-macro-info/    # 大盘指数、资金面、利率汇率（及后续统计/政策/商品）采集规范
└── test/                             # 单元测试与 MCP stdio 集成测试（不打包）
```

## 不可违背的领域不变量

1. **纯原始事实存储 + 内存实时复权**
   - 磁盘仅存唯一一份不复权真实成交日线与独立除权除息表（对齐 ISO 20022 5 类）；**严禁落盘复权价、周/月 K 线或预计算均线/技术指标**。
   - 复权必须在内存中用 `Decimal`（`ROUND_HALF_UP`）通过累积乘法因子直接乘原始价计算，禁止逐日截断连乘；`FORWARD_AS_OF` 严格仅纳入 `ex_date <= as_of` 的已除权事件。

2. **强制 Point-in-Time `as_of` 零泄露**
   - 行情（`trade_date <= as_of`）、除权（`ex_date <= as_of`）、财报/公告（`published_at <= as_of`）必须强制校验 `as_of`。
   - `list_companies`、`resolve_company`、`get_company` 传入 `as_of` 时，必须经过 CRSP `DSENAMES` 时间窗投影：展示截至 `as_of` 生效的历史简称与代码、过滤未来更名/退市别名，并将 `effective_to > as_of` 及未生效的 `successor_security_id` 置空。

3. **公司 / 证券分离与实体生命周期（CRSP + ISO 10383）**
   - 每家独立上市法人平铺建档为独立 `company_id`，**不嵌套母子公司目录、不建全局 `company_relations.json` 关系图**；控股权与关联关系以财报 PDF 及法定公告为唯一事实源。
   - 物理目录名 `dir_name`（`<4位零填充编号>_<slug>`）一经落盘永久冻结，公司后续更名不重命名目录。
   - **同板块行政换号**（如北交所 `83xxxx -> 920xxx`）：复用同一证券物理目录，在 `listing_history` 记录切片，由 `CompanyEntity.get_security()` 对历史代码做透明路由。
   - **跨板块 / 跨交易所转板**（`MarketSegment` 改变）：必须新建独立证券物理目录，通过 `predecessor_security_id` / `successor_security_id` 互指，**严禁跨交易制度拼接股价**。

4. **元表职责隔离、运维元信息隔离与原件 PDF 零复制**
   - `data/scenario/company_info.json`（跨博主场景稿名称核验表）与 `data/scenario/companies.json`（场景知识库公司注册总表）职责独立，不可混用。
   - `companies/<dir>/demands/<slug>.json`（博主需求索引）与 `markets/<SID>/coverage.json`（已拉日期水位线）仅属采集脚本运维元信息，**`ScenarioReadService` 及训练 MCP 严禁读取或依赖它们**。
   - 财报与 10 类核心公告落盘唯一原件 PDF，2 类（`debt_financing` / `other`）仅存 JSON 元数据；下游仅通过相对路径或白名单 `doc_id` 引用，严禁复制 PDF。

## 开发规范与本地验证

- **编码约束**：领域实体使用 `@dataclass(frozen=True)`，服务出参 DTO 使用 `BaseModel(frozen=True)` 并通过 `from_entity()` 单向投影，禁止派生冗余字段；所有公开符号写中文文档字符串、字段写 `#:` 注释；临时脚本统一写入项目根目录 `.tmp/`。
- **运行全量单元测试**：`scenario/test/` 下部分子目录不含 `__init__.py`，直接运行 `unittest discover -s scenario/test` 会漏跑大部分用例，应按以下方式遍历全部测试文件（PowerShell）：
  ```powershell
  $env:PYTHONPATH = "."
  $files = Get-ChildItem -Path scenario\test -Recurse -Filter "test_*.py" | ForEach-Object { $_.FullName }
  .\.venv\Scripts\python.exe -m unittest $files
  ```
- **底库结构与数据一致性验收**：改动 `companies.json` 或仓储解析逻辑后，执行：
  ```powershell
  .\.venv\Scripts\python.exe scenario/skill/collect-company-info/scripts/verify_scenario_store.py
  ```

## 权威文档与上下游指针

- 顶层分期规划与实体边界：[docs/spec/模块顶层规划.md](docs/spec/模块顶层规划.md)
- 公开金融与宏观数据源调研：[docs/relatedwork/261226_场景模块金融与宏观公开数据源调研.md](docs/relatedwork/261226_场景模块金融与宏观公开数据源调研.md)
- 外部 API 公开性、并发规范与反爬日志：[skill/scenario-api-standards/SKILL.md](skill/scenario-api-standards/SKILL.md)
- 公司采集落盘流程与存储 Schema 唯一真相源：[skill/collect-company-info/SKILL.md](skill/collect-company-info/SKILL.md) · [storage-schema.md](skill/collect-company-info/references/storage-schema.md)
- 市场与宏观采集规范与存储 Schema 唯一真相源：[skill/collect-market-macro-info/SKILL.md](skill/collect-market-macro-info/SKILL.md) · [storage-schema.md](skill/collect-market-macro-info/references/storage-schema.md)
- 下游数据集背景索引契约（消费 `ScenarioReadService`）：[scenario_background.md](../agent/dataset/skill/organize-dataset/references/scenario_background.md)
