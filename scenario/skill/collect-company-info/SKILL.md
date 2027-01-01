---
name: collect-company-info
description: 专职采集与验收证券投资场景中「公司与上市证券层面（L1/L2）」的客观资料，涵盖 A 股、北交所、港股（及二期美股）的身份登记、博主需求范围索引、不复权日线股价、ISO 20022 除权除息、交易所一手定期财报原件 PDF 与 10+2 类法定公告。所有外部接口调用必须先遵守 scenario-api-standards 规范。
---

# 采集公司客观信息

本 Skill 专职负责工作区 `data/scenario/companies/` 下**公司与上市证券层面**的客观事实采集、清洗与验收（经 **780 家公司 / 812 只上市证券（覆盖 SSE/SZSE/BSE/HKEX 4 大交易所）** 实战验证）。非公司层面的大盘指数、资金面与利率汇率请使用 [collect-market-macro-info](../collect-market-macro-info/SKILL.md)。

> [!IMPORTANT]
> **强制前置依赖**：本 Skill 发起任何外部网络请求前，必须先遵守 [场景外部 API 使用规范与反爬账本](../scenario-api-standards/SKILL.md)（三层公开性分级、按厂商隔离分时并发、`429/403` 与 TCP 静默断连双熔断，以及默认不主动探测高危 `push2his.eastmoney.com`）。

本 Skill 将**厂商无关的本地存储契约**与**外部采集实现**物理分离：无论从哪家数据源拉取，最终落盘必须严格遵守 [公司本地存储格式与领域契约](references/storage-schema.md)。

## 四条不可违背的拉取红线

1. **只拉客观事实，严拒市场噪音**：仅采集交易所与上市公司发布的客观数据与一手原件；严禁采集评论区情绪、打板/涨停连板榜单、游资龙虎榜以及券商/媒体二手研报解读。
2. **股价只拉纯不复权日线（1D）+ 独立除权事件**：不拉取分时图与分钟图，不落盘任何前复权或后复权价格；周/月线聚合与任意历史时点 $T_0$ 定点复权全部由 `ScenarioReadService` 在内存中用 `Decimal` 实时计算。
3. **严格 Point-in-Time 时间语义**：财报与法定公告必须严格区分报告期（`period_end`）与首次公开披露日（`published_at`），严禁用报告期末替代公开披露日；更名与换号须补齐 CRSP `listing_history` 防未来名称/代码泄露。
4. **交易所一手权威优先，初期不做二次加工**：定期财报原件 PDF 与法定公告直连交易所法定披露平台（A 股/北交所巨潮资讯网、港股港交所披露易、二期美股 SEC EDGAR），不做前置 Agent 总结，且已下载 PDF 只增不删。

## 按任务查阅参考手册

| 本次要做什么 | 参考文档 |
| --- | --- |
| **查阅外部 API 公开性分级、官方文档网址、单厂并发红线与反爬日志（必读依赖）** | [场景外部 API 使用规范](../scenario-api-standards/SKILL.md) |
| **查阅公司目录拓扑、文件命名与厂商无关的标准落盘契约（必读 SSOT）** | [公司本地存储格式与领域契约](references/storage-schema.md) |
| 确认不复权/复权算法原则、CRSP/ISO 10383 身份演进、时间锁与权威性分级 | [核心数据原则与标准](references/principles-and-standards.md) |
| 拉取 A/北交所/港/美股不复权日线股价（1D）、单位换算与 `amount` 补全 | [股价日线拉取手册](references/market-prices.md) |
| 拉取除权除息事件（分红/送转/拆合股/配股/实物分派）并映射至 ISO 20022 标准 | [除权除息事件标准与映射](references/corporate-actions.md) |
| 直连交易所拉取定期财报原件 PDF（巨潮、披露易、SEC EDGAR） | [定期财报原件拉取手册](references/financial-reports-and-filings.md) |
| 直连交易所拉取非财报、非纯复权的 10+2 类强制法定公告与原件 PDF | [其他法定公告拉取手册](references/statutory-announcements.md) |
| 批量并发扩库治理、分片限流、熔断与实测边界处理（退市/B 股/北交所换号/超限 PDF） | [批量并发采集与边界手册](references/batch-collection-and-edge-cases.md) |

## 内置可复用脚本（`scripts/`）

优先直接调用以下经过 **780 家公司 / 812 只上市证券** 实测验证的通用脚本，无需在 `.tmp/` 重写抓取逻辑：

| 脚本 | 职责 | 典型用法 |
| --- | --- | --- |
| [register_companies.py](scripts/register_companies.py) | 扫描数据集缺口、解析巨潮（含退市股兜底）与港交所官方 ID、跨公司同股去重 + 单公司北交所旧/新码去重、兼容 `SH`/`SZ`/`A股`、过滤 B 股与新三板、原子更新 `companies.json` | `.venv/Scripts/python.exe scenario/skill/collect-company-info/scripts/register_companies.py --slug shi_shi_jiu_cai --max-step 456 --dry-run` |
| [sync_scenario_demands.py](scripts/sync_scenario_demands.py) | 零网络扫描指定博主全部有效场景稿，按分级回溯规则生成/更新 `companies/<dir>/demands/<slug>.json`（保留既有 `manual_overrides`），支持 `--init-coverage` 回填既有 `coverage.json` | `.venv/Scripts/python.exe scenario/skill/collect-company-info/scripts/sync_scenario_demands.py --slug shi_shi_jiu_cai` |
| [plan_scenario_fetch.py](scripts/plan_scenario_fetch.py) | 零网络聚合所有博主 `demands/*.json` 区间并集并减去证券 `coverage.json`，输出精确多区间差集 `fetch_plan.json` 与均衡分片 `shards.json`（已满足公司自动 0 请求跳过） | `.venv/Scripts/python.exe scenario/skill/collect-company-info/scripts/plan_scenario_fetch.py --shard-size 45 --plan-out .tmp/b/fetch_plan.json --shards-out .tmp/b/shards.json` |
| [fetch_scenario_worker.py](scripts/fetch_scenario_worker.py) | 支持 `--workers 3` 本地多线程（0 子代理）与 `--plan-file` 多段区间增量拉取日线（默认跳过高危 `push2his`，直连稳定源并支持北交所 `83/87/88→920` 自动续接）、ISO 20022 除权、财报原件 PDF 与 10+2 法定公告（15 MB 上限），验收后自动更新 `coverage.json`，内置 HTTP `429/403` 零重试熔断（退出码 `42`） | `.venv/Scripts/python.exe scenario/skill/collect-company-info/scripts/fetch_scenario_worker.py --plan-file .tmp/b/fetch_plan.json --shards-file .tmp/b/shards.json --shard 1 --workers 3 --reports-dir .tmp/b/reports` |
| [backfill_bars_and_capital.py](scripts/backfill_bars_and_capital.py) | 三厂物理隔离并发（`Baostock` A 股 + 腾讯 `newfqkline` 港/北交所 + 东财 `datacenter-web` 股本表，单厂严格 `concurrency=1`）无损回填日线原始 `amount`（内置三级 VWAP 物理防火墙防单位错配）并拉取 `share_capital.json`，支持 `--shards-file`/`--shard` 分片断点续传与双熔断退出码 `42`（已完成全库 780 家 / 812 证券 0 限流实测验收） | `.venv/Scripts/python.exe scenario/skill/collect-company-info/scripts/backfill_bars_and_capital.py --shards-file .tmp/backfill_all_780/shards.json --shard 1 --report-out .tmp/backfill_all_780/shard_1_report.json` |
| [audit_crsp_renames.py](scripts/audit_crsp_renames.py) | 纯本地扫描新入库公司的北交所换号股、核验表同码多名称及「变更证券简称」公告，输出候选清单辅助补齐 CRSP `listing_history` 防泄露 | `.venv/Scripts/python.exe scenario/skill/collect-company-info/scripts/audit_crsp_renames.py --min-company-id 602` |
| [verify_scenario_store.py](scripts/verify_scenario_store.py) | 通过正式 `ScenarioReadServiceImpl` 对 `data/scenario/` 全库做服务层读回冒烟校验并统计磁盘占用（剔除/包含财报 PDF） | `.venv/Scripts/python.exe scenario/skill/collect-company-info/scripts/verify_scenario_store.py` |

## 通用拉取与验收流程（两阶段 6 步 SOP）

> **推荐两阶段协作**：步骤 1~2 由高推理模型一次性完成前置预登记、需求范围索引同步与精确差集分片；步骤 3~6 为确定性批处理监控，可切换低成本模型直接按计划串行执行。

1. **确认标的与官方身份锚点**：运行 `register_companies.py` 确定稳定的 `company_id`、冻结目录名 `dir_name`（`<0001_slug>`）以及交易所官方内部编号（巨潮 `cninfo_org_id` / 披露易 `hkex_stock_id` / 美股 10 位 `CIK`）。
2. **同步博主需求范围索引并计算精确差集计划（0 网络）**：依次运行 `sync_scenario_demands.py` 与 `plan_scenario_fetch.py`，生成精确多区间差集 `fetch_plan.json` 与均衡分片 `shards.json`（已满足公司自动跳过，已下载 PDF 只增不删）。
3. **礼貌限速分片抓取与双熔断保护**：运行 `fetch_scenario_worker.py --plan-file ... --shards-file ... --shard <k> --workers 3`，每片 40~45 家、片间冷却 20 秒；见到退出码 `42` 必须立刻停批告警，严禁反复重试。
4. **标准化映射与单公司强制验收**：严格遵守单位统一（成交量统一“股”、除权统一“每 1 股”）与十进制字符串序列化；每家通过 6 项验收后自动并入 `coverage.json`。
5. **更名/换号审计与全库服务层验收**：运行 `audit_crsp_renames.py` 检出并按官方生效日补齐 CRSP `listing_history`，再运行 `verify_scenario_store.py` 确认全库 `0 warning / 0 error`。
6. **交付汇报与下游背景刷新**：汇总覆盖公司/证券数、耗时、限流计数、最新磁盘占用与边界案例，随后按需调用 `agent/dataset/skill/organize-dataset/scripts/generate_scenario_background.py` 刷新视频背景索引。
