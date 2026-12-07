---
name: collect-bilibili-info
description: 初始化、读取或手动刷新已登记 UP 主的 Bilibili 投稿与视频栏目目录，按 BV 查询合集、系列和小节归属，按投稿快照序号盘点原稿覆盖。支持按序号、BV 号或链接采集字幕、下载音频和首次转写 SRT，也可供加工材料 Skill 调用。
---

# 采集 Bilibili 信息

## 固定入口

在工作区根目录使用项目 Python（Windows 为 `.\.venv\Scripts\python.exe`，命令示例中的 PY 指该解释器）。脚本随 Skill 维护，运行文件遵循[执行 Skill 的批次状态协议](../vibe-coding-execution/references/batches.md)。

1. 只盘点时直接读本地目录。执行批次时用 `PY -B skill/collect-bilibili-info/scripts/plan_batch.py BATCH AVATAR START END` 固定选期；仅在所选 BV 缺分 P 时加 `--fetch-pages`。输出清单后展示下述覆盖表和目标表。已有批次直接读取原清单。
2. 优先使用已校验的用户字幕。需要查平台时运行 [probe_captions.py](scripts/probe_captions.py) 的 `BATCH` 入口，按冻结的 BV + CID 查询公开中文字幕。返回可用、未提供或查询失败，并把可用 SRT 写入批次的 `captions/`。明确未提供时转写音轨。查询失败先核对原因，决定是否重试或从音轨补齐。遇风控时暂停网络队列，记录错误码并单独核对会话状态。
   - 运行 [run_queue.py](scripts/run_queue.py) 的 `BATCH --captions DIR`，传入已校验的字幕目录，文件名为 `<任务ID>.srt`。无可用字幕目录时省略参数。联动补缺时给两个入口都加 `--for-processing`，保留开批时已有加工稿，由加工入口读回复用。首次转写前按下方说明准备 FFmpeg、FFprobe、CPU 环境和本地 SeACo 权重。
3. 下载和转写各自调度。本地 SeACo 的默认并发取自[项目配置](../../core/config.toml)的 `[asr]` 节，当前为 1 个转写进程、每进程 4 个 CPU 推理线程。多进程时持续留一路处理已就绪短稿，其余按长稿调度；按首份原稿就绪时间和整批耗时评估。每份 SRT 单独校验、持锁提交、读回并发出 raw_ready，主代理可立即安排校对。
4. 断点以音频摘要、模型、参数、词表版本隔离。恢复时根据事件只重试失败或未完成阶段；已校验的原稿、音轨和兼容切块依次复用。单项补采入口为 [collect.py](scripts/collect.py) 的 audio / raw 子命令。网络重试只影响网络队列。

## 本地音频首次转写

在插件根目录执行 `uv sync --locked --project skill/collect-bilibili-info/asr --python 3.12` 安装 CPU 转写环境。采集脚本会用该环境运行 SeACo，已有字幕的登记和复用可直接通过项目 Python 完成。

使用 ModelScope 的 `iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch` 模型目录。将完整权重与配置放入 [core/config.toml](../../core/config.toml) 的 `[asr].model` 指定位置；已有本地副本时也可用 `--model 本地目录` 覆盖。每个分 P 按静音分块恢复，Silero VAD 标出语音区间，SeACo 识别这些区间并生成 SRT。

从任务目录取得博主 slug。读取该工作区的 `prompt/<slug>/transcription/glossary.txt`，每行一个确认的 UTF-8 正写词。术语维护时对照该博主的 `proofreading.md`，保留已确认的简称，把误写、例句和待核项留给校对。缺少术语表时按无提示模式转写。`raw_ready` 事件记录 `origin=seaco`、模型与词表摘要、词数和 FunASR 版本。已有原稿按原批次规则复用；词表更新后，新转写使用新的缓存版本。

## 投稿目录

每个 UP 主使用一份 UTF-8 文件 `data/<slug>/bilibili/submissions.json`，供 Vibe Coding 工具读取。列出投稿、按序号选期和续做上一批时，默认读取这份文件。开始批次时固定 `snapshot_at` 和所选序号对应的 BV。经过几天本身不触发刷新。

| 位置 | 字段及含义 |
|---|---|
| 目录 | `schema_version`（当前为 1）、`mid`、`author_name`、`source_url`、`order`（`pubdate_desc`）、`snapshot_at`（列表获取时间，带时区）、`platform_total`（平台总数，不能确认填 null）、`complete`、`submissions`（有序数组）。可用 `source` 记录列表来源、翻页终点和总数差异。 |
| 每条投稿 | `rank`（本快照内可见投稿从 1 开始的顺序）、`bvid`（保留大小写）、`title`、`published_at`（带时区）、`source_url`、`duration_seconds`（总时长，未知填 null）、`pages_checked_at`（分 P 核对时间，未知填 null）、`pages`。 |
| 分 P | `pages` 未取得时填 null；取得整条视频的分 P 列表后按页号保存 `page`、`cid`、`part_title`、`duration_seconds`。单 P 也保留 CID。 |

- **初始化**：先核对 UID，优先采用同一 UP 主、顺序和日期可追溯的本地列表快照。需要联网时，通过已配置的 B 站会话调用投稿接口，串行分页至末页或所需范围。保留平台倒序，同发布时间沿用平台返回顺序，跨页按 BV 去重。记录末页和计数证据；未走完分页、分页漂移或总数有无法解释的差异时标 `complete: false` 并注明覆盖情况。未取得的序号标“未取得”。用 `material.json` 核对库内 BV 的覆盖；缺项单列，不从本地资料 ID 推算投稿序号。
- **补充分 P 详情**。选中 BV 的 `pages` 缺失时，先找同一作者和 BV 可追溯的本地完整详情，核对发布时间、页号、CID、分 P 标题和时长。只有已有详情不足、来源冲突或用户要求线上复核时，才查询该 BV。核对来源账号（含联合投稿的 staff）后更新整条 `pages`、投稿总时长和 `pages_checked_at`。复用旧快照时沿用详情的采集时间，未知填 null。保留列表的序号和 `snapshot_at`。
- **手动刷新**：用户要求刷新或核对线上投稿变化时，取得新的列表快照，按 BV 对比新增、当前不再列出、改名和序号变化。对保留的 BV 继承已有分 P 明细和核对时间。普通采集只使用当批已固定的 BV；按序号续做时核对上批快照时间和边界 BV，若目录已刷新则明确编号依据。
- **写入**：向同目录暂存文件写出候选 JSON 并读回，检查 UID、BV 唯一、序号连续、发布时间顺序和所含分 P 的页号/CID。持工作区写锁重新核对当前版本，合并并发补录的详情，再原子替换。刷新中断或新快照覆盖不可靠时保留旧目录。接口提示频率限制或风控时停止本次刷新；用登录状态接口单独确认会话是否过期。

## 视频合集与系列

字幕采集仍从作者的投稿目录选期。需要了解作者如何组织这些投稿时，使用 [video_collections.py](scripts/video_collections.py)。在工作区根目录运行：

| 目的 | 命令 |
|---|---|
| 列出本地栏目 | `PY -B skill/collect-bilibili-info/scripts/video_collections.py SLUG` |
| 查看某个 BV 的全部归属 | 在上述命令后加 `--bv BV号`。返回合集或系列的名称、平台 ID，以及命中的小节。 |
| 首次建立或按用户要求刷新 | 在列目录命令后加 `--refresh`。脚本按投稿目录的 UID 串行读取作者栏目、合集小节和系列分页，核对数量后发布快照。网络或风控错误时停止刷新。 |

每位作者的 `collections/_snapshot.json` 位于其 `bilibili/` 目录下，记录 UID、快照时间、完整性、栏目文件名及摘要。按清单读取 `season-平台ID.json` 和 `series-平台ID.json`。合集按平台顺序保存 `sections[].videos`，平铺系列保存 `videos`；成员只存 BV。标题、投稿序号和分 P 从投稿目录关联。保留所有命中的归属，同一 BV 可出现在多个栏目。仅在该快照完整且文件摘要一致时，将未命中的 BV 标为“未归类”；资料不足时标“归属未知”。普通查询和字幕任务使用本地快照。

### 用户自定义系列

经用户指定，在同一博主的 `bilibili/custom_collections/custom-名称.json` 保存一份系列。文件名使用小写英文或数字、以连字符分词；顶层 `id` 与文件名去扩展名一致，另存 `title` 和明确入选的 `videos`（BV 数组）。平台刷新只负责平级的 `collections/`。自定义系列由 Vibe Coding 对照该作者的投稿快照维护，核对新增、移除、重复 BV 和标题变体；更新时在工作区写锁内核对旧版本，原子保存并读回。保留已确认的人工增删，遇到范围不明的候选先单列。

史诗级韭菜的 `custom-daily-investment` 收录以“第N日投资记录”“N日投资记录”或“第N&M日投资记录”开头的投稿（N、M 为十进制数字）。后续刷新投稿目录时按此口径检查新增候选。MCP 根据文件中的 BV 筛选已加工资料；通过 `list_series_processed_materials(avatar_id, series_id)` 分页读回，分别核对成员 BV 数与实际可读的分 P 资料数。

## 采集前盘点

1. 从工作区的 `data/avatar.json` 取得 `avatar_id`、来源账号和 slug，核对投稿目录的 UID。读取本地快照，展示其获取时间和实际覆盖范围。首次使用且文件缺失时按上节初始化。
2. 对有资料的 BV，按作者、平台、BV 和 CID 匹配 `data/material.json`，按相对 `data/` 的 `raw_file` 读取 SRT。至少有一段可解析的时间码和非空正文才记为“有”。没有有效原稿填半角减号 `-`。有资料但分 P 总数不明时注明“分 P 覆盖未取得”；纯盘点无需为所有投稿联机补齐 pages。已登记但原稿缺失或损坏时，在表下注明序号与原因。
3. 在采集前展示下表。按投稿顺序从头到尾排列，只合并序号连续且原稿状态相同的投稿，单条直接写序号。表头旁标明列表获取时间与实际盘点期数。

| 投稿序号区间 | 本地是否有原稿 | 期数 |
|---|---|---:|

仅查询或盘点时，到此即可返回。供 [加工材料](../process-material/SKILL.md) 调用时，将本批逐期对应关系一并交回：序号、标题、BV 号、来源链接、发布时间、原视频时长、已有资料 ID、原稿状态与路径。调用方复用同一份列表和获取时间。批次盘点单独计时一次。

## 逐期采集

1. 将用户指定的序号按本批列表固定为 BV。需要采集时先展示目标清单，每个分 P 一行，包含投稿序号、链接到原视频的标题和单列 BV 号。已有有效原稿时复用原稿和资料 ID。整条投稿展开 pages；指定分 P 则只处理所选页。每个 BV + CID 独立分配一个 material_id。
2. 开始处理该期来源时记录起点。优先取得用户提供或平台已有的字幕；需要转写时保存音轨，调用本地 SeACo，读取当前博主的 `prompt/<slug>/transcription/glossary.txt`。保留正文和时间码，准备 `data/<slug>/bilibili/<BV>/<CID>/raw.srt`。
3. 用 `collect.py BATCH TASK raw` 提交原稿。恢复历史暂存稿时先核对来源、CID、SRT 摘要和段数，再传 `--srt 路径`。在工作区写锁内重读 `data/material.json`，按作者、平台、BV、CID 沿用既有资料 ID，新记录取当前 `next_id`。先原子写入正式 SRT，再登记来源、分 P 元数据、时间、相对 `data/` 的 `raw_file` 及原稿 SHA-256（`content_hash`）。新记录的 `processed_file` 初始为 null，复用时保留原有指针。
4. 从正式索引读回原稿，核对 BV、CID、路径、摘要、时间码和实际段数后结束计时。按同一投稿快照复核选中分 P 的原稿覆盖。若快照缺少分 P 元数据，按“投稿目录”使用可追溯的整条详情补齐；原稿是否已入库始终由索引和正式 SRT 推导，无需向 `submissions.json` 写状态标记。失败时记录原因和截至失败的耗时，重试计入本期。采集只记录耗时，复用原稿填“复用”。
5. 每期原稿正式读回后即可交给加工 Skill，返回 avatar_id、资料 ID、BV、CID、page、分 P 标题和时长、原稿路径、段数和采集耗时。联动任务由加工 Skill 出一份合并报告。

原稿已登记、加工稿缺失且时间码有明确异常时，先用同一分 P 音轨的实际时间边界确认可修范围。将修正时间后的 SRT 放在批次暂存目录，再通过 `collect.py BATCH TASK raw --srt CANDIDATE --replace-raw-sha OLD_SHA` 提交。入口核对原文和旧版摘要，备份旧原稿，沿用资料 ID 并更新索引摘要。已经有加工稿的历史资料保持复用，时间异常由加工报告列出。

## 并发和计时

- 按本批快照固定序号与 BV，按 BV 去重。再按所选分 P 展开任务，以 BV + CID 去重。
- 使用独立的下载和转写队列。最多同时下载 4 条。音轨下载完成后校验可解码、时长与所选分 P 相符，立即进入转写队列。
- 每个转写进程同一时间处理一个分 P。长期调整并发时，修改 `[asr]` 下的 `processes` 和 `cpu_threads`。单批覆盖用 `run_queue.py BATCH --asr 4 --cpu-threads 1`；单项补采也可用 `collect.py BATCH TASK raw --cpu-threads 1`。两个参数均取正整数。开批记录生效的进程上限和每进程线程数，结束时另外统计实际并发峰值。
- 同一 BV + CID 同时只有一个写稿任务，索引串行持锁更新。按事件分别统计音轨获取、音轨就绪到转写开始的等待、转写及原稿入库、采集总耗时。采集总耗时包含中间排队和重试。原稿复用、外部字幕导入和本地转写分别记录来源。本地转写注明模型，采集阶段不统计 token。

## 最终报告

按选中的不同 BV 统计请求期数，复用、跳过和失败均计入。每个分 P 一行，按快照投稿序号排列。注明 avatar_id、快照时间、整批实际耗时。失败或跳过注明原因。

- 在当前会话完整展示逐期结果，较大的批次可分表。仅在用户明确要求保存时写报告文件。
- 同时汇总请求期数、各阶段新增及复用数、跳过或失败的序号和原因、整批耗时；涉及加工时另列可取得的批次 token。
- 标题链接到原视频，BV 号单列，原视频时长用 HH:MM:SS。资料 ID 取正式索引实际值，本地链接指向已登记且可读的正式文件。缺失值填半角减号。只有暂存件时继续归档；受阻的项标明未完成及原因。

使用加工 Skill 的 [report.py](../process-material/scripts/report.py) 加 `--raw-only` 出表。每行包括投稿序号、标题链接、BV、分 P、CID、投稿及分 P 时长、资料 ID、原稿段数、正式原稿链接、分阶段耗时和结果。

## 多 P 交付

投稿总数按 BV，资料数按 BV + CID；明细先按投稿序号，再按 page 升序。覆盖表分别计算原稿与加工稿：全部齐填“有”，全部缺填 `-`，部分齐填“有效份数/总分 P 数”。列表未取得完整 pages 时标“未取得”。时间、重试和用量分别归属具体分 P。

保存音轨到同目录 audio.<实际扩展名>。索引保留 source_key=BV，顶层写 cid、page、part_title、duration_seconds，source_url 带 ?p=页号。写入前用所选 CID 请求平台字幕或音轨。运行 `python skill/collect-bilibili-info/scripts/validate_srt.py <raw.srt> --duration <分P秒数>`，通过后持锁更新索引。
