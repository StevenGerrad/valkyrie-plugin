# 从场景稿制作判断数据集（v1 · 已弃用历史留档）

> **[已弃用 / 历史留档]**：本文件保留 `dataset_v1`（写入 `data/.../dataset.json` 再拷贝导出至 `dataset/<slug>/common_dataset`）的历史制题与验收流程，仅用于回溯核查存量 v1 产物。**新任务与数据集重修请一律使用独立流程 [制作判断数据集 v2](dataset_v2.md)**（直写 `dataset/<slug>/dataset_v2/`）。

## 读取用户指定的场景稿

1. 按用户指定的范围处理。用 `data/avatar.json` 与对应渠道的 `material.json` 定位博主和资料。用户给投稿序号时，先用 `video_subtitle/submissions.json` 映射到 BV 与分 P；遇到 `processing.status == "skipped"` 的分 P（见[本地资料规范与管理](../../../../../skill/manage-local-data/SKILL.md)）直接跳过并按 `reason` 汇报，不视为缺失异常。每份分 P 独立制作，输入对应目录当前的 `chunk_by_scenario.json`。
2. 检查场景稿每块都有 `key`、`start_time`、`end_time`、`text`，并以当前正式加工稿运行 `PY -B agent/dataset/skill/organize-dataset/scripts/scenario_chunks.py PROCESSED SCENARIO`。`PY` 为项目解释器，命令从工作区根目录运行。若选中的是两字段旧稿、文件缺失或校验失败，报告该份及原因，继续处理范围内其余合格的分 P。用户另有迁移要求时，按[场景稿迁移流程](scenario.md#迁移旧稿和同步修订)办理。
3. 批量建批时直接通过 `PY -B skill/manage-local-data/scripts/inventory.py --export-manifest ... --stage dataset` 冻结清单；主代理派工时直接传入 `published_at`（视频发布日期）、`scenario_sha256`（来源场景稿完整字节的小写 SHA-256）、`sc_path` 与 `cand_path`，避免子代理重复计算哈希或缺失时间锚点。场景稿有修订时，读取修订后的正式稿，复核受影响的题目。

## 提取和出题

1. 通读同一分 P 的场景稿，找出博主明确表达的判断。先标出支持判断和理由的原句及场景块，区分已披露的操作、当时的看法和条件性选择。只提到公司、仅介绍事实或判断归属不清的片段可以跳过。
2. 每题只问一个决策或判断任务（单题不超过 2 个问号）。需要比较多只股票时，把比较对象和场景稿可以支持的必要前提写在同一道题。多个不连续的场景块若在讲同一判断，可以共同支持一道题。跟同一公司有关的片段只有确实支持该判断时才引用。严禁把“已披露操作”写成“猜标的/猜操作”的日记回忆题（如问“博主买了哪只股”），应改写为给出标的与前提的独立决策题。遇到关键前提在当期未交代的候选可以跳过，并在结果中说明。
3. 给题面保留会影响答案的时间（结合派工传入的 `published_at` 补全年月锚点，避免只写“当日/第N日”）、对象、条件和备选，博主的选择、相对估值判断和理由留在答案里。首版用同一分 P 的场景稿制题，题面直接承载前提。题目各自独立，正式格式暂不设处境字段或后续追问。
4. `judgment.text` 忠实概括作者怎么判断、为什么，`judgment.original_text` 摘录支持结论和评分理由的关键原话。评分点按答卷中可独立核对的内容拆分，保留否定、时间尺度、适用条件和主体。只有明确判断而未讲理由的题，可只保留结论评分点。复核时接受同义表达，作者观点与客观事实分别表述。

## 文件和证据格式

正式文件是和 `raw.srt`、`processed.json`、`chunk_by_scenario.json` 同目录的 UTF-8 `dataset.json`。所在目录确定 BV 和 CID。顶层字段如下。

| 字段 | 内容 |
| --- | --- |
| `schema_version` | 整数 `1`。 |
| `scenario_sha256` | 当前来源场景稿完整文件的 SHA-256，使用小写十六进制。 |
| `samples` | 按各题第一个证据块的播放顺序排列。空数组表示整份已审核且无合格题目（仅用于本身属于有效投资/宏观/干货内容、但当期确无独立可考判断的视频；纯无实质内容视频按 `manage-local-data` 规范打 `skipped / non_substantive_content` 并归入 `custom-entertainment`）。没有正式文件表示尚未完成制作。 |

| 样本字段 | 内容 |
| --- | --- |
| `question` | 可独立回答的中文题面。 |
| `judgment.conclusion` | 简短的作者判断结论。 |
| `judgment.text` | 供人阅读的判断和理由。 |
| `judgment.original_text` | 一条或多条原话摘录，每条为 `{text, start_time, end_time}`，保存场景块里的连续原文和该块的起止时间。 |
| `scoring_points` | 一个结论点和零个或多个理由点。每项为 `{type, text, evidence}`，`type` 取 `conclusion` 或 `reason`。`text` 写可判分的语义，`evidence` 为非空区间数组。 |

区间对象是 `{start_time, end_time}`。两个字段都是同一分 P 的视频秒数，沿用场景稿的毫秒精度，整对端点须精确匹配一个场景块。一个评分点用到多个块时逐块记录。不同评分点可以引用同一块。题面同时涉及两家公司时，可以引用不同公司标签的场景块。例如比较福寿园和腾讯时，若同一块已包含比较和理由，两项评分可以一起引用该块的实际场景端点 `7580.117` 和 `7630.689`。

## 校验和保存

1. 子代理读取长场景稿优先使用 `read_file` 大块读取，减少碎片化多轮翻阅；可将候选稿直接用 `write_file` 落盘，或用脚本按起止短锚点从场景块 `text` 切片提取 `original_text`。若校验仅提示个别原话标点不匹配，直接用 `edit_file` 局部修改，禁止为几处标点重写整份生成脚本。
2. 将候选稿写到 `.tmp/<批次ID>/<BV>-<CID>/`，运行 `PY -B agent/dataset/skill/organize-dataset/scripts/validate_dataset.py SCENARIO CANDIDATE`。脚本逐题验证格式、重复题面、多问拼盘、猜标的回忆题、相对时间缺日期锚点、场景稿摘要、端点和原文摘录（如确属通用语境可传 `--allow-relative-time`）。
3. 批量执行时，主代理验收以 `PY -B agent/dataset/skill/organize-dataset/scripts/validate_dataset.py SCENARIO CANDIDATE --publish` 退出码为准，无需逐份人工通读候选稿，避免主代理成为并发卡点。脚本在工作区写锁内重新核对来源，原子写入来源目录的 `dataset.json` 并读回验证。正式文件已是同一份内容时直接复用。替换既有数据集时先读回其内容和摘要，保留旧稿供复核，再给发布命令传入 `--replace-sha256 OLD_SHA256`。若来源或待替换文件已变更，读取新版并复核后续写。
4. 中断后先对当前 `SCENARIO` 和正式 `dataset.json` 运行校验。通过且与已审核候选一致时复用，其他情况从当前稿件继续对应步骤。批次按[现有协议](../../../../../skill/vibe-coding-execution/references/batches.md)记录逐份范围、版本摘要、候选与正式路径、样本数、跳过原因、耗时和可取得的用量。交付以正式读回结果为准。

用于评测时，作答会话只读取 `question`，逐题判分时再读取 `judgment`、`scoring_points` 和相应证据。用于训练时，按本轮已开放的材料范围读取对应的判断和理由。
