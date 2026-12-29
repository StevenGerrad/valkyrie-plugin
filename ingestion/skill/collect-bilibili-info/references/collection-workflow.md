# 字幕采集流程

## 固定入口

在工作区根目录使用项目 Python（Windows 为 `.\.venv\Scripts\python.exe`，命令示例中的 PY 指该解释器）。脚本随 Skill 维护，运行文件遵循[执行 Skill 的批次状态协议](../../../../skill/vibe-coding-execution/references/batches.md)。

联网读取前，在插件根目录运行 `uv sync --locked --inexact --extra bilibili`。采集命令从当前工作区的 `.sessions/bilibili.json` 加载登录状态。用 `PY -m integration.fetcher.bilibili.session status` 核对；需要续登时运行 `PY -m integration.fetcher.bilibili.session login`，扫描命令显示路径下的二维码并确认。登录成功后会话原子更新。

1. 只盘点时直接读本地目录。执行批次时用 `PY -B ingestion/skill/collect-bilibili-info/scripts/batch/plan_batch.py BATCH AVATAR START END` 固定选期；仅在所选 BV 缺分 P 时加 `--fetch-pages`。输出清单后展示下述覆盖表和目标表。已有批次直接读取原清单。
2. 优先使用已校验的用户字幕。需要查平台时运行 [probe_captions.py](../scripts/subtitle/probe_captions.py) 的 `BATCH` 入口，按冻结的 BV + CID 查询公开中文字幕。返回可用、未提供或查询失败，并把可用 SRT 写入批次的 `captions/`。明确未提供时转写音轨。查询失败先核对原因，决定是否重试或从音轨补齐。遇风控时暂停网络队列，记录错误码并单独核对会话状态。
   - 运行 [run_queue.py](../scripts/batch/run_queue.py) 的 `BATCH --captions DIR`，传入已校验的字幕目录，文件名为 `<任务ID>.srt`。无可用字幕目录时省略参数。联动补缺时给两个入口都加 `--for-processing`，保留开批时已有加工稿，由加工入口读回复用。首次转写前按[首次转写说明](transcription.md)准备 FFmpeg、FFprobe、CPU 环境和本地 SeACo 权重。
3. 下载和转写各自调度。本地 SeACo 的默认并发取自[项目配置](../../../../core/config.toml)的 `[asr]` 节。多进程时持续留一路处理已就绪短稿，其余按长稿调度；按首份原稿就绪时间和整批耗时评估。每份 SRT 单独校验、持锁提交、读回并发出 raw_ready，主代理可立即安排校对。
4. 断点以音频摘要、模型、参数、词表版本隔离。恢复时根据事件只重试失败或未完成阶段；已校验的原稿、音轨和兼容切块依次复用。单项补采入口为 [collect.py](../scripts/subtitle/collect.py) 的 audio / raw 子命令。网络重试只影响网络队列。

## 采集前盘点

1. 从工作区的 `data/avatar.json` 取得 `avatar_id`、来源账号和 slug，核对投稿目录的 UID。读取本地快照，展示其获取时间和实际覆盖范围。首次使用且文件缺失时按[投稿目录](catalog.md)初始化。
2. 对有资料的 BV，先按[盘点与标记操作规范](../../../../skill/manage-local-data/references/inventory-and-marking.md)检查分 P 是否标有 `processing.status == "skipped"`，跳过项在覆盖表中记为 `跳过（<reason>）`，不计入缺原稿 `-`。其余分 P 按博主、字幕类型、BV 和 CID 匹配 `data/<slug>/bilibili/material.json`，按相对该博主 `bilibili/` 的 `raw_file` 读取 SRT。至少有一段可解析的时间码和非空正文才记为“有”。没有有效原稿填半角减号 `-`。有资料但分 P 总数不明时注明“分 P 覆盖未取得”。纯盘点无需为所有投稿联机补齐 `pages`。已登记但原稿缺失或损坏时，在表下注明序号与原因。
3. 在采集前展示下表。按投稿顺序从头到尾排列，只合并序号连续且原稿状态相同的投稿，单条直接写序号。表头旁标明列表获取时间与实际盘点期数。

| 投稿序号区间 | 本地是否有原稿 | 期数 |
|---|---|---:|

仅查询或盘点时，到此即可返回。供 [加工材料](../../process-material/SKILL.md) 调用时，将本批逐期对应关系一并交回：序号、标题、BV 号、来源链接、发布时间、原视频时长、已有资料 ID、原稿状态与路径。调用方复用同一份列表和获取时间。批次盘点单独计时一次。

## 逐期采集

1. 将用户指定的序号按本批列表固定为 BV。需要采集时先展示目标清单，每个分 P 一行，包含投稿序号、链接到原视频的标题和单列 BV 号。已有有效原稿时复用原稿和资料 ID。整条投稿展开 pages；指定分 P 则只处理所选页。每个 BV + CID 独立分配一个 material_id。
2. 开始处理该期来源时记录起点。优先取得用户提供或平台已有的字幕。需要转写时保存音轨，调用本地 SeACo，读取当前博主的 `prompt/<slug>/transcription/glossary.txt`。保留正文和时间码，准备 `data/<slug>/bilibili/video_subtitle/materials/<BV>/<CID>/raw.srt`。
3. 用 `collect.py BATCH TASK raw` 提交原稿。恢复历史暂存稿时先核对来源、CID、SRT 摘要和段数，再传 `--srt 路径`。在工作区写锁内重读该博主的 `bilibili/material.json`，按作者、渠道、字幕类型、BV 和 CID 沿用既有资料 ID，新记录取渠道索引的 `next_id`。先原子写入正式 SRT，再登记来源、分 P 元数据、时间、相对渠道目录的 `raw_file` 和原稿 SHA-256（`content_hash`）。新记录的 `processed_file` 初始为 `null`，复用时保留原有指针。
4. 从正式索引读回原稿，核对 BV、CID、路径、摘要、时间码和实际段数后结束计时。按同一投稿快照复核选中分 P 的原稿覆盖。若快照缺少分 P 元数据，按[投稿目录](catalog.md)使用可追溯的整条详情补齐；原稿是否已入库始终由索引和正式 SRT 推导，不要向 `submissions.json` 写入库进度；仅确认无需处理的分 P 按[盘点与标记操作规范](../../../../skill/manage-local-data/references/inventory-and-marking.md)写入 `processing` 跳过标记。失败时记录原因和截至失败的耗时，重试计入本期。采集只记录耗时，复用原稿填“复用”。
5. 用户要求加工时，每期原稿正式读回后即可交给加工 Skill，返回 avatar_id、资料 ID、BV、CID、page、分 P 标题和时长、原稿路径、段数和采集耗时。联动任务由加工 Skill 出一份合并报告。

原稿已登记、加工稿缺失且时间码有明确异常时，先用同一分 P 音轨的实际时间边界确认可修范围。将修正时间后的 SRT 放在批次暂存目录，再通过 `collect.py BATCH TASK raw --srt CANDIDATE --replace-raw-sha OLD_SHA` 提交。入口核对原文和旧版摘要，备份旧原稿，沿用资料 ID 并更新索引摘要。已经有加工稿的历史资料保持复用，时间异常由加工报告列出。

已校验的完整音轨以 `audio.<实际扩展名>` 长期保存在 `raw.srt` 的同一目录，转写完成及清理批次暂存时保留。后续校验并复用同一分 P 的音轨。索引保留 source_key=BV，顶层写 cid、page、part_title、duration_seconds，source_url 带 ?p=页号。写入前用所选 CID 请求平台字幕或音轨。运行 `PY -m ingestion.bilibili.subtitle <raw.srt> --duration <分P秒数>`，通过后持锁更新索引。

## 并发和计时

- 按本批快照固定序号与 BV，按 BV 去重。再按所选分 P 展开任务，以 BV + CID 去重。
- 使用独立的下载和转写队列。最多同时下载 4 条。音轨下载完成后校验可解码、时长与所选分 P 相符，立即进入转写队列。
- 每个转写进程同一时间处理一个分 P。长期调整并发时，修改 `[asr]` 下的 `processes` 和 `cpu_threads`。单批覆盖用 `run_queue.py BATCH --asr 4 --cpu-threads 1`；单项补采也可用 `collect.py BATCH TASK raw --cpu-threads 1`。两个参数均取正整数。开批记录生效的进程上限和每进程线程数，结束时另外统计实际并发峰值。
- 同一 BV + CID 同时只有一个写稿任务，索引串行持锁更新。按事件分别统计音轨获取、音轨就绪到转写开始的等待、转写及原稿入库、采集总耗时。采集总耗时包含中间排队和重试。原稿复用、外部字幕导入和本地转写分别记录来源。本地转写注明模型，采集阶段不统计 token。
