# 批量并发采集治理与实测边界处理手册

本手册沉淀自 **780 家公司 / 812 只上市证券（覆盖 SSE/SZSE/BSE/HKEX 4 大交易所）** 的批量落盘实战，用于指导后续扩库时安全高效地使用 `scripts/` 下的可复用工具。所有外部接口调用并发与防封细节以 [场景外部 API 使用规范](../../scenario-api-standards/SKILL.md) 为准。

## 1. 标准需求驱动四步批量扩库流程

1. **Step 0 — 单写者预登记（主代理执行）**
   - 运行 `scripts/register_companies.py` 扫描目标数据集缺口，一次性解析巨潮 `cninfo_org_id` 与港交所 `hkex_stock_id`，跨公司按 `security_id` 去重合并曾用名、单公司内自动合并北交所 `83/87/88 -> 920` 双码并过滤 B 股，备份并原子更新 `data/scenario/companies.json`。
   - **并发写隔离硬规矩**：后续拉取进程**严禁修改 `data/scenario/companies.json`**，只写各自互不重叠的 `data/scenario/companies/<dir_name>/` 目录。
2. **Step 1 — 需求同步与多博主差集计划（0 网络请求、秒级完成）**
   - 运行 `scripts/sync_scenario_demands.py --slug <slug>` 扫描该博主全量有效非跳过场景稿，刷新所有已登记公司的 `demands/<slug>.json`（保留既有 `manual_overrides`）；首次迁移老底库时可用 `--init-coverage` 一次性初始化既有市场 `coverage.json`。
   - 运行 `scripts/plan_scenario_fetch.py` 汇总各公司下**全部博主** `demands/*.json` 区间并集并减去市场 `coverage.json`，生成精确多区间差集 `.tmp/<批次ID>/fetch_plan.json` 与均衡分片 `.tmp/<批次ID>/shards.json`（支持 `--max-step` / `--company-ids` / `--cap-date` 控批；已满足公司自动跳过，整体可省 ~75%~80% PDF 占盘）。
3. **Step 2 — 单脚本受控多线程精准拉取与限流硬熔断（推荐，0 子代理 Token）**
   - 直接由主代理在后台运行 `scripts/fetch_scenario_worker.py --plan-file .tmp/<批次ID>/fetch_plan.json --shards-file .tmp/<批次ID>/shards.json --shard <k> --workers 3 --reports-dir .tmp/<批次ID>/reports`（**全程 100% 确定性逻辑，无需启动子代理**）。
   - **只增不删 + 自动回写水位线**：日线与除权全历史断点复用；财报与公告按计划中的多段区间逐段拉取、去重合并入 `index.json`，验收通过后自动将已拉区间并入 `markets/<SID>/coverage.json`。
   - **并发上限服从外部免费接口抗限流能力**：实测 **`--workers 3`**（单请求间隔 `0.25~0.45s`，整机 QPS 约 `3~5 req/s`）可实现 0 限流；建议按每片 40~45 家小批量推进，片间冷却 20 秒。
   - **防 IP 拉黑硬熔断（Fail-Fast Circuit Breaker）**：`fetch_scenario_worker.py` 内置线程安全熔断器：遇到 HTTP **`429` / `403` 零重试**并立即记录；一旦累计命中 **`3` 次 `429/403`**（`--max-rate-limit-hits`）或**连续 `5` 家公司失败**（`--max-consecutive-failures`），立即取消待执行队列、落盘部分完成报告并以专用退出码 **`42`** 退出，监控代理须第一时间停批向用户告警，严禁继续盲目重试。
4. **Step 3 — 自动化更名/换号审计与全局生产服务层验收**
   - 运行 `scripts/audit_crsp_renames.py --min-company-id <本批起始ID>` 自动扫描新入库公司的北交所换号股、核验表同码多名称及「变更证券简称」公告，按官方生效日补齐 `companies.json` 的 CRSP `listing_history`。
   - 运行 `scripts/verify_scenario_store.py` 直接通过 `ScenarioReadServiceImpl` 对全库执行日线、定点前复权月线、除权、财报与公告全量读回校验（可自动捕获如 1992 老八股 100 元面值分红单位错配、日线字段类型错误等异常），并核对剔除财报与包含财报的磁盘占用。

## 2. 已实测的 12 类高频边界处理

| 边界场景 | 典型样本 | 标准处理口径 |
| --- | --- | --- |
| **东财 `push2his` 行情网关静默断连** | A/H 股普遍出现无状态码 `Server disconnected` | 已记入 [反爬事故与解封恢复日志](../../scenario-api-standards/references/incident-and-recovery-log.md)。`fetch_scenario_worker.py` **默认跳过 `push2his.eastmoney.com`**（仅显式传 `--enable-em-bars` 开启，且连败 3 次即进程级快跳）；A 股日线与原始 `amount` 改用 Tier 1 官方协议 `Baostock`，港/北交所改用腾讯 `newfqkline/get`。 |
| **科创板（`SSE.688xxx`）成交量 100 倍放大陷阱** | 全库 18 只科创板（如 `688032 禾迈股份`、`688256 寒武纪`、`688981 中芯国际`） | 腾讯 K 线对主板/创业板返回「手（100 股）」，但对支持 200+1 股申报的科创板**直接返回「股」**。`fetch_scenario_worker.py` 已修补 `not code.startswith("688")`；`backfill_bars_and_capital.py` 通过 VWAP 物理校验自动拦截并隔离，必要时以 Baostock 真值（股、元）覆盖修复。 |
| **VWAP 物理区间三级校验与长尾异常** | 告警：`SSE.600651`、`SSE.600602`、`BSE.833819`；隔离：`HKEX.00922`、`HKEX.02314` | 每日用 `amount / volume` 对照 `[low, high]`（常规 `0.90~1.10`，港股 `<0.10 HKD` 仙股 `0.85~1.15`）：`≤2%` 放行，`2%~5%` 告警放行（1990s 老股或早期新三板舍入），`>5%` **拒绝写盘并隔离**，严防 10/100/10000 倍单位错配污染底库。 |
| **港股创业板转主板（GEM → Main Board）`amount` 截断与续传防空刷** | `01066 威高股份`、`03613 同仁堂国药`、`01666 同仁堂科技` | 腾讯 `newfqkline` 仅保留转主板后新代码下的成交额，转板前早期 `amount` 自然为 `null`（覆盖率 ~63%~72% 属客观数据源边界）。断点续传跳过条件须判定「`null == 0` **或**已回填比例 `≥ 50%`」，防止重跑分片时反复空刷。 |
| **退市/私有化港股股本变动表返回空集** | `01839 中集车辆`、`01383 太阳城集团`、`03333 中国恒大` | 东财 `RPT_HKF10_INFO_EQUITY` 对个别已退市/私有化港股返回 0 条（退市 A 股如 `002770 科迪乳业` 正常有记录）。合法落盘 `{"schema_version": 1, ..., "records": []}` 并在报告归类为 `empty_capital`，不视为网络失败、不触发熔断。 |
| **1990–1992 年老股票「100 元面值」历史分红单位差异** | 1992 年老八股等早期沪深标的 | 极早期部分接口按 100 元面值记录派息而非现行 1 元面值，易导致复权因子异常跳变；拉取与验收阶段须由 `verify_scenario_store.py` 读回校验自动检出并按 1 元面值归一化。 |
| **已退市 A/港股解析官方 ID** | `天成控股(600112)`、`中国恒大(03333)`、`中航机电(002013)`、`ST金刚(300064)`、`同济堂(600090)`、`阳光城(000671)` | 巨潮在市股票表缺失退市股时，`register_companies.py` 自动回退 `topSearch/detailOfQuery` 与历史规则 `gssh0/gssz0 + code` 验真；港交所披露易 `prefix.do` 在市 `type=A` 未命中时自动回退已退市 `type=I`；日线自然截至退市日。 |
| **北交所统一换号与日线自动续接** | `华维设计(833427→920427)`、`国义招标(831039→920039)`、`吉林碳谷(836077→920077)`、`梓橦宫(832566→920566)` | 腾讯 `bj83xxxx` 易返空，`fetch_scenario_worker.py` 对 `BSE` 自动启用**新浪财经 `CN_MarketData.getKLineData`**；若 `83/87/88` 旧码日线停在 `2025-10-08` 前，自动探测并合并 `bj920` + 后三位新码日线（严格保留 `volume` 十进制字符串），并在 `companies.json` 以 CRSP `listing_history` 显式标注 `exchange_code_migration` 与生效日。 |
| **核验表非规范市场名与 B 股过滤** | `上海证券交易所`/`北京证券交易所`/`A股`/`SH`/`SZ`/`SZSE`；`京东方A` 附带 `SZSE.200725`（B 股） | `register_companies.py` 兼容全称、`SH`/`SZ`/`SSE`/`SZSE`/`HK` 缩写与 `"A股"`（按代码前缀自动归位至 `SSE`/`SZSE`/`BSE`），自动写入 ISO 10383 `market_segment`，并跳过深市 `200xxx` 与沪市 `900xxx` B 股以及全国股转系统（新三板）。 |
| **未来才上市的关联港股** | `中国中免 01880`、`恒瑞医药 01276`、`彤程新材 09607`、`宁德时代 03750`、`顺丰控股 06936` | 底库正常登记并拉取其港股上市以来的日线与除权；在 `2019~2022-05` 历史窗口内财报与公告为 0 属客观事实（落盘空 `index.json` 即可），下游生成早期视频 `scenario_background` 时会自动屏蔽未上市市场。 |
| **窗口中途 IPO / 曾停牌** | `三峡能源 600905`、`楚天龙 003040`、`金龙鱼 300999`、`皇台酒业 000995` | IPO 日前无日线/财报、停牌期日线自然留空均属客观事实，不得造假补齐。 |
| **超 15 MB 法定公告 PDF** | `上海电影`、`众泰汽车`、`赣锋锂业 A` 个别公告 | 严格执行 15 MB 单文件硬上限：超限则不落盘 PDF（`local_pdf: null`），保留完整 JSON 元数据与交易所官方直链 `source_urls`，报告中记 `oversized_pdf:<id>` 告警，不影响 `repo_verified: true`。 |
