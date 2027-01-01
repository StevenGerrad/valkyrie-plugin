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

优先直接调用以下经过 65 家公司 / 81 市场实测验证的通用脚本，无需每次在 `.tmp/` 重写抓取逻辑：

| 脚本 | 职责 | 典型用法 |
| --- | --- | --- |
| [register_companies.py](scripts/register_companies.py) | 扫描数据集缺口、解析巨潮（含退市股兜底）与港交所官方 ID、去重并过滤 B 股、原子更新 `companies.json` 并输出分片清单 | `.venv/Scripts/python.exe scenario/skill/collect-scenario-info/scripts/register_companies.py --slug shi_shi_jiu_cai --max-step 20 --dry-run` |
| [fetch_scenario_worker.py](scripts/fetch_scenario_worker.py) | 支持 `--workers 3` 本地多线程（0 子代理）拉取纯不复权日线（东财快探自动降级腾讯/新浪/Yahoo）、ISO 20022 除权、财报原件 PDF 与 10+2 法定公告（15 MB 上限），内置 HTTP `429/403` 零重试硬熔断（退出码 `42`）、`--extend-window` 增量续窗合并、断点续传与正式仓储读回验收 | `.venv/Scripts/python.exe scenario/skill/collect-scenario-info/scripts/fetch_scenario_worker.py --company-ids 66,67,68 --workers 3 --reports-dir .tmp/<batch>/reports` |
| [verify_scenario_store.py](scripts/verify_scenario_store.py) | 通过正式 `ScenarioReadServiceImpl` 对 `data/scenario/` 全库做服务层读回冒烟校验并统计磁盘占用（剔除/包含财报 PDF） | `.venv/Scripts/python.exe scenario/skill/collect-scenario-info/scripts/verify_scenario_store.py` |

## 通用拉取与验收流程（5 步 SOP）

1. **确认标的与官方身份锚点**
   - 核对工作区 `data/scenario/companies.json`（及历史公司名称核验表 `company_info.json`），确定稳定的 `company_id`、冻结目录名 `dir_name`（`<0001_slug>`）以及保留前导零的证券代码 `EXCHANGE.CODE`。
   - 解析交易所官方内部 ID：A 股从巨潮 `szse_stock.json` 一次性查取 `cninfo_org_id`；港股从披露易 `prefix.do` 查取 `hkex_stock_id`；美股取 10 位补零 `CIK`。
2. **选定时间范围与数据源**
   - 日线股价与除权事件推荐直接拉取**上市首日至今全量历史**（单股仅数百 KB）；财报 PDF 按任务目标窗口拉取。
   - 默认优先调用[数据源总账](references/api-catalog-and-fallback.md)中**免费免 Key 且已本机跑通**的主力接口；遇到限流或断连按手册切换备选源。
3. **礼貌限速抓取、防断连与断点复用**
   - 使用项目根 Python 环境（`.venv/Scripts/python.exe`）与已安装的 `httpx` / `requests` 执行抓取；一次性脚本与中间日志统一写入项目根目录 `.tmp/<批次ID>/`。
   - 批量请求间保持 `0.3s ~ 1.0s` 间隔；对东方财富等易主动断开空闲长连接的接口建议显式携带 `Connection: close` 并配退避重试（2~3 次）。
   - 支持断点复用：已落盘且通过校验的 `daily_bars.jsonl`、`corporate_actions.json` 与 PDF 原件直接复用，不重复下载。
4. **标准化映射与强制验收**
   - 按[本地存储格式与领域契约](references/storage-schema.md)完成字段映射、单位统一（成交量统一“股”、除权统一“每 1 股”）与十进制字符串序列化。
   - 必须全部通过 6 项验收：十进制精度、单位统一、日线严格升序去重、财报因果校验（`published_at >= period_end`）、原件 PDF 文件头（`%PDF`）非空校验，以及法定公告 `announcement_id` 唯一倒序且与 `financial_reports/` 无重复。
5. **正式落盘与汇报**
   - 按[本地存储格式与领域契约](references/storage-schema.md)写入 `data/scenario/companies.json` 及 `data/scenario/companies/<dir_name>/markets/<EXCHANGE>.<CODE>/` 下对应文件。
   - 交付时汇总：覆盖公司与证券、日线条数与起止日期、除权事件数、PDF 数量与体积、实际使用的数据源（含触发降级情况），以及需人工复核的异常项。
