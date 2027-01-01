# 批量并发采集治理与实测边界处理手册

本手册沉淀自 65 家公司 / 81 个上市市场（A 股 + 港股）的批量落盘实战，用于指导后续扩库时安全高效地使用 `scripts/` 下的可复用工具。

## 1. 标准三步批量扩库流程

1. **Step 0 — 单写者预登记（主代理执行）**
   - 运行 `scripts/register_companies.py` 扫描目标数据集缺口，一次性解析巨潮 `cninfo_org_id` 与港交所 `hkex_stock_id`，备份并原子更新 `data/scenario/companies.json`，写出均衡分片清单 `.tmp/<批次ID>/shards.json`。
   - **并发写隔离硬规矩**：后续所有分片子代理**严禁修改 `data/scenario/companies.json`**，只写各自互不重叠的 `data/scenario/companies/<dir_name>/` 目录。
2. **Step 1 — 单脚本受控多线程拉取与限流硬熔断（推荐，0 子代理 Token）**
   - 直接由主代理在后台运行 `scripts/fetch_scenario_worker.py --company-ids <起..止> --workers 3 --reports-dir .tmp/<批次ID>/reports`（**全程 100% 确定性逻辑，无需启动子代理**）。
   - **并发上限服从外部免费接口抗限流能力**：虽然 Antigravity 宿主子代理软上限为 14，但外部免费公开接口（巨潮/披露易/东财）在批量下载 PDF 原件时并发过高易触发断连或 429；实测 **`--workers 3`**（单请求间隔 `0.25~0.45s`，整机 QPS 约 `3~5 req/s`）可实现 0 限流、50 家约 12 分钟全量完成；建议按每片 45~50 家小批量推进，片间冷却 20 秒。
   - **防 IP 拉黑硬熔断（Fail-Fast Circuit Breaker）**：`fetch_scenario_worker.py` 内置线程安全熔断器：遇到 HTTP **`429` / `403` 零重试**并立即记录；一旦累计命中 **`3` 次 `429/403`**（`--max-rate-limit-hits`）或**连续 `5` 家公司失败**（`--max-consecutive-failures`），立即取消待执行队列、落盘部分完成报告并以专用退出码 **`42`** 退出，监控代理须第一时间停批向用户告警，严禁继续盲目重试。
3. **Step 2 — 全局生产服务层验收**
   - 运行 `scripts/verify_scenario_store.py` 直接通过 `ScenarioReadServiceImpl` 对全库执行日线、定点前复权月线、除权、财报与公告全量读回校验，并核对剔除财报与包含财报的磁盘占用。

## 2. 已实测的 6 类高频边界处理

| 边界场景 | 典型样本 | 标准处理口径 |
| --- | --- | --- |
| **东财日线接口高频断连** | A/H 股普遍出现 `Server disconnected` | `fetch_scenario_worker.py` 对东财仅做 **1 次快速探测（`retries=1`）**，断连立即无缝降级至腾讯 `kline/kline`（A 股，自动手→股）或 Yahoo Finance（港股），单批可省约 3 分钟无效重试等待。 |
| **已退市 A/港股解析官方 ID** | `天成控股(600112)`、`中国恒大(03333)`、`中航机电(002013)`、`ST金刚(300064)`、`同济堂(600090)`、`阳光城(000671)` | 巨潮在市股票表缺失退市股时，`register_companies.py` 自动回退 `topSearch/detailOfQuery` 与历史规则 `gssh0/gssz0 + code` 验真；港交所披露易 `prefix.do` 在市 `type=A` 未命中时自动回退已退市 `type=I`；日线自然截至退市日。 |
| **北交所统一换号与日线兜底** | `华维设计(833427→920427)`、`盖世食品(836826→920826)`、`驱动力(838275→920275)`、`惠丰钻石(839725→920725)` | 腾讯 `bj83xxxx` 易返空或仅单日，`fetch_scenario_worker.py` 对 `BSE` 自动启用**新浪财经 `CN_MarketData.getKLineData`** 兜底拉取全历史连续日线；并在 `companies.json` 中以 CRSP `listing_history` 显式标注 `exchange_code_migration` 与生效日。 |
| **核验表非规范市场名与 B 股过滤** | `上海证券交易所`/`北京证券交易所`/`A股`/`SZSE`；`京东方A` 附带 `SZSE.200725`（B 股） | `register_companies.py` 兼容全称、缩写与 `"A股"`（按代码前缀自动归位至 `SSE`/`SZSE`/`BSE`），自动写入 ISO 10383 `market_segment`，并跳过深市 `200xxx` 与沪市 `900xxx` B 股。 |
| **未来才上市的关联港股** | `中国中免 01880`、`恒瑞医药 01276`、`彤程新材 09607`、`宁德时代 03750`、`顺丰控股 06936` | 底库正常登记并拉取其港股上市以来的日线与除权；在 `2019~2022-05` 历史窗口内财报与公告为 0 属客观事实（落盘空 `index.json` 即可），下游生成早期视频 `scenario_background` 时会自动屏蔽未上市市场。 |
| **窗口中途 IPO / 曾停牌** | `三峡能源 600905`、`楚天龙 003040`、`金龙鱼 300999`、`皇台酒业 000995` | IPO 日前无日线/财报、停牌期日线自然留空均属客观事实，不得造假补齐。 |
| **超 15 MB 法定公告 PDF** | `上海电影`、`众泰汽车`、`赣锋锂业 A` 个别公告 | 严格执行 15 MB 单文件硬上限：超限则不落盘 PDF（`local_pdf: null`），保留完整 JSON 元数据与交易所官方直链 `source_urls`，报告中记 `oversized_pdf:<id>` 告警，不影响 `repo_verified: true`。 |
