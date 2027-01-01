---
name: collect-scenario-info
description: 按需采集或核验证券投资场景的客观背景资料，涵盖 A 股、港股（及二期美股）的不复权日线股价、ISO 20022 标准除权除息事件、交易所一手财报原件 PDF 与法定公告、市场指数、一手宏观政策与利率汇率（及二期期货大宗商品）。所有结果均按厂商无关的本地标准格式清洗落盘。
---

# 采集场景信息

本 Skill 面向本地 vibe coding 宿主，提供**无状态、可复用**的证券投资场景客观信息拉取规程与公开接口手册。所有数据源选择、参数口径与防坑规则均经本机实测核验，优先使用**免费、免 API Key 的官方一手源与公开接口**。

本 Skill 将**目标存储格式（厂商无关的本地数据契约）**与**外部接口调用及映射规则**物理分离：无论从哪家数据源拉取，最终落盘必须严格遵守[本地存储格式与领域契约](references/storage-schema.md)。

## 四条不可违背的拉取红线

1. **只拉客观事实，严拒市场噪音**：仅采集交易所、上市公司、统计局、央行与联储发布的客观数据与一手原件。**严禁**采集评论区情绪、打板/涨停连板榜单、游资龙虎榜、以及券商/媒体的二手加工研报解读。
2. **股价只拉纯不复权日线（1D）+ 独立除权事件**：不拉取分时图与分钟图，不直接落盘任何前复权或后复权价格（含已做拆股前复权的源）。周/月线聚合与任意历史时点 $T_0$ 的定点复权全部在本地实时计算。
3. **严格时间语义（Point-in-Time 防未来函数）**：财报、公告、宏观统计与政策原文必须严格区分「报告期/统计期（`period_end`）」与「首次公开披露时间（`published_at` / `disclosed_at`）」，**严禁**用报告期末日期替代公开披露日。
4. **交易所一手权威优先，初期不做二次加工**：财报原件 PDF 与法定公告直连交易所法定披露平台（A 股巨潮资讯网、港股港交所披露易、美股 SEC EDGAR）；Phase 1A 初期不录用私营网站二次加工的财务指标表，也不用 Agent 做前置财报总结。

## 按任务查阅参考手册

先确认目标落盘格式，再按本次要拉取的数据品类只读对应的接口手册：

| 本次要做什么 | 参考文档 |
| --- | --- |
| **查阅本地目录拓扑、文件命名与厂商无关的标准落盘格式（必读契约）** | [本地存储格式与领域契约](references/storage-schema.md) |
| 确认不复权/复权算法原则、时间锁口径、权威性分级与分期边界 | [核心数据原则与标准](references/principles-and-standards.md) |
| 拉取 A/港/美股不复权日线股价（1D）、处理单位换算与本地定点复权 | [股价日线拉取手册](references/market-prices.md) |
| 拉取除权除息事件（分红/送转/拆合股/配股/实物分派）并映射至 ISO 20022 标准 | [除权除息事件标准与映射](references/corporate-actions.md) |
| 直连交易所拉取定期财报原件 PDF（巨潮、披露易、SEC EDGAR） | [定期财报原件拉取手册](references/financial-reports-and-filings.md) |
| 直连交易所拉取非财报、非纯复权的其他强制法定公告与原件 PDF（回购注销、重整、增减持、业绩预告等） | [其他法定公告拉取手册](references/statutory-announcements.md) |
| 拉取大盘指数、一手宏观政策、利率汇率，以及二期期货大宗商品 | [宏观、利率汇率与大宗商品手册](references/macro-rates-fx-and-commodities.md) |
| 批量并发扩库治理、分波限流与实测边界处理（退市股/B 股/未来港股/快速降级） | [批量并发采集与边界手册](references/batch-collection-and-edge-cases.md) |
| 速查全部免费/申 Key/付费补盲接口状态、申请路径与避坑清单 | [数据源总账与补盲指南](references/api-catalog-and-fallback.md) |

## 内置可复用脚本（`scripts/`）

优先直接调用以下经过 601 家公司 / 628 市场实测验证的通用脚本，无需每次在 `.tmp/` 重写抓取逻辑：

| 脚本 | 职责 | 典型用法 |
| --- | --- | --- |
| [register_companies.py](scripts/register_companies.py) | 扫描数据集缺口、解析巨潮（含退市股兜底）与港交所官方 ID、跨公司同股去重 + 单公司北交所旧/新码去重、兼容 `SH`/`SZ`/`A股` 市场名、过滤 B 股、原子更新 `companies.json` 并输出分片清单 | `.venv/Scripts/python.exe scenario/skill/collect-scenario-info/scripts/register_companies.py --slug shi_shi_jiu_cai --max-step 456 --dry-run` |
| [sync_scenario_demands.py](scripts/sync_scenario_demands.py) | 扫描指定博主全部有效场景稿，按分级回溯规则生成/更新 `companies/<dir>/demands/<slug>.json`（保留既有 `manual_overrides`），并支持 `--init-coverage` 回填既有市场 `coverage.json` | `.venv/Scripts/python.exe scenario/skill/collect-scenario-info/scripts/sync_scenario_demands.py --slug shi_shi_jiu_cai` |
| [plan_scenario_fetch.py](scripts/plan_scenario_fetch.py) | 聚合所有博主 `demands/*.json` 区间并集并减去市场 `coverage.json`，输出精确多区间差集 `fetch_plan.json` 与均衡分片 `shards.json`（已满足公司自动跳过） | `.venv/Scripts/python.exe scenario/skill/collect-scenario-info/scripts/plan_scenario_fetch.py --shard-size 45 --plan-out .tmp/b/fetch_plan.json --shards-out .tmp/b/shards.json` |
| [fetch_scenario_worker.py](scripts/fetch_scenario_worker.py) | 支持 `--workers 3` 本地多线程（0 子代理）与 `--plan-file` 多段区间增量拉取纯不复权日线（东财连续失败 3 次进程级快跳，自动降级腾讯/新浪/Yahoo，北交所 `83/87/88` 自动续接 `920` 新码日线）、ISO 20022 除权、财报原件 PDF 与 10+2 法定公告（15 MB 上限），验收后自动更新 `coverage.json`，内置 HTTP `429/403` 零重试硬熔断（退出码 `42`）与断点续传 | `.venv/Scripts/python.exe scenario/skill/collect-scenario-info/scripts/fetch_scenario_worker.py --plan-file .tmp/b/fetch_plan.json --shards-file .tmp/b/shards.json --shard 1 --workers 3 --reports-dir .tmp/b/reports` |
| [audit_crsp_renames.py](scripts/audit_crsp_renames.py) | 纯本地扫描新入库公司的北交所换号股、核验表同码多名称及「变更证券简称」公告，输出候选清单辅助补齐 CRSP `listing_history` 防泄露 | `.venv/Scripts/python.exe scenario/skill/collect-scenario-info/scripts/audit_crsp_renames.py --min-company-id 602` |
| [verify_scenario_store.py](scripts/verify_scenario_store.py) | 通过正式 `ScenarioReadServiceImpl` 对 `data/scenario/` 全库做服务层读回冒烟校验并统计磁盘占用（剔除/包含财报 PDF） | `.venv/Scripts/python.exe scenario/skill/collect-scenario-info/scripts/verify_scenario_store.py` |

## 通用拉取与验收流程（两阶段 6 步 SOP）

> **推荐两阶段协作**：步骤 1~2 由主模型（高推理模型）一次性完成前置注册、需求范围索引同步与精确差集分片；步骤 3~6 为确定性批处理监控，可切换低成本模型直接按计划串行执行。

1. **确认标的与官方身份锚点**
   - 核对工作区 `data/scenario/companies.json`（及历史公司名称核验表 `company_info.json`），运行 `register_companies.py` 确定稳定的 `company_id`、冻结目录名 `dir_name`（`<0001_slug>`）以及交易所官方内部编号（巨潮 `cninfo_org_id` / 披露易 `hkex_stock_id` / 美股 10 位 `CIK`）。
2. **同步博主需求索引并计算精确差集计划**
   - 运行 `sync_scenario_demands.py --slug <slug>` 扫描该博主全量有效场景稿，生成/更新各公司 `demands/<slug>.json`（日线与除权永远全历史；财报按 `core >= 10` 900d / 常规 A·北交所 450d / 非核心港股 760d 取并集；公告严格按 90d 取并集并附反向视频列表，保留既有 `manual_overrides`）。
   - 运行 `plan_scenario_fetch.py` 汇总所有博主的 `demands/*.json` 并集并减去各市场 `coverage.json`，生成精确多区间差集计划 `fetch_plan.json` 与均衡分片 `shards.json`（已满足公司自动跳过，已下载 PDF 只增不删）。
3. **礼貌限速分片抓取、硬熔断与断点复用**
   - 使用 `.venv/Scripts/python.exe` 运行 `fetch_scenario_worker.py --plan-file <fetch_plan.json> --shards-file <shards.json> --shard <k> --workers 3`；小批量分片（每片 40~45 家，片间冷却 20 秒），一次性中间日志与报告统一写入项目根目录 `.tmp/<批次ID>/`。
   - 内置 HTTP `429/403` 零重试硬熔断（累计 3 次或连败 5 家立即以退出码 `42` 退出）；见到退出码 `42` 必须立刻停批告警，严禁反复重试。
4. **标准化映射与强制验收**
   - 按[本地存储格式与领域契约](references/storage-schema.md)完成字段映射、单位统一（成交量统一“股”、除权统一“每 1 股”）与十进制字符串序列化；每家验收通过后自动合并更新 `markets/<SID>/coverage.json`。
   - 必须全部通过 6 项验收：十进制精度、单位统一、日线严格升序去重、财报因果校验（`published_at >= period_end`）、原件 PDF 文件头（`%PDF`）非空校验，以及法定公告 `announcement_id` 唯一倒序且与 `financial_reports/` 无重复。
5. **全库服务层验收与边界补齐**
   - 运行 `audit_crsp_renames.py --min-company-id <起始ID>` 自动检出本批北交所换号股与疑似更名股，按官方生效日补齐 CRSP `listing_history`，再运行 `verify_scenario_store.py` 确认全库 0 warning / 0 error。
6. **正式落盘与汇报**
   - 交付时汇总：覆盖公司与证券、本批差集拉取耗时与限流计数、最新磁盘占用（剔除/包含财报 PDF）、触发降级与特殊边界案例（退市/更名/北交所/超限 PDF），随后按需运行 `generate_scenario_background.py` 刷新对应视频背景索引。
