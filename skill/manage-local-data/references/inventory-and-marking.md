# 盘点与标记操作规范

本文档规定跨 Skill 进行本地覆盖率盘点、识别 `processing.status == "skipped"` 跳过项以及持锁写入/保留跳过标记的统一口径。

## 本地覆盖率盘点口径

1. **定位范围**：从工作区根 `data/avatar.json` 确认博主 `avatar_id` 和 `slug`，读取目标渠道的目录快照（视频字幕为 `video_subtitle/submissions.json`，网页图文为对应合集/目录）与 `material.json`。
2. **先分流跳过项**：展开每个最小处理单元（视频字幕为 `BV + CID` 分 P）时，先检查是否存在 `processing.status == "skipped"`：
   - 若存在，直接归入「**已跳过（`<reason>`）**」，**不再计入**未采集、缺原稿、缺加工稿、缺场景稿或待做数据集的缺口；
   - 若不存在，再按 `material.json` 指针与磁盘实际文件逐层核验覆盖状态。
3. **视频字幕四层校验口径**：
   - **原稿达标**：`raw.srt` 存在、可解析，且全部字幕的 Unicode 字母与数字计数 `≤ 50`（盘点总覆盖时可区分“有原稿”与“原稿 `≤ 50` 字达标”）；
   - **最新版加工稿**：`processed.json` 存在、含 `review_issues` 字段且通过 `validate_processed.py --one-to-one`；
   - **最新版场景稿**：`chunk_by_scenario.json` 存在、为四字段（含 `start_time` / `end_time`）且通过 `scenario_chunks.py` 与当前加工稿逐字对齐；二字段旧稿单列为“旧版场景稿”；
   - **正式数据集**：`dataset.json` 存在且通过 `validate_dataset.py`（含 `scenario_sha256` 匹配当前最新版场景稿）。
4. **选期脚本消费**：`ingestion/skill/collect-bilibili-info/scripts/batch/plan_batch.py` 冻结选期时，默认自动跳过 `processing.status == "skipped"` 的分 P（仅在显式传入 `--include-skipped` 时强制纳入），并在选期输出中单列跳过项及 `reason`。

## 统一盘点与单阶段建批脚本

日常全库盘点或启动单阶段批量任务时，**直接调用内置脚本**，不再临时手写统计代码：

- **全库/区间盘点**：`.venv\Scripts\python.exe -B skill/manage-local-data/scripts/inventory.py [--range 1-900]`（严格按 `submissions.json` 分流 `skipped`，输出四层覆盖率与样本数）。
- **导出单阶段冻结清单**：`.venv\Scripts\python.exe -B skill/manage-local-data/scripts/inventory.py --export-manifest logs/vibe-coding/<BATCH>/manifest.json --stage {processed|scenario|dataset} --batch-id <BATCH> --limit 30`（自动按时长降序排列，并附带 `published_at` 与 `sc_sha256`）。

## 写入、清除与刷新保留标记

1. **写入前提**：仅对已核实无需进入处理流程的条目打标（例如无字幕且本地 VAD/ASR 均无有效口播的短视频，或经确认符合 `non_substantive_content` 口径的纯搞笑整活、生活开箱/设备展示、审核退回补发划水、比赛宣发、收入自证、纯办卡/免佣/App 工具攻略及完全重复投稿；标题玩梗但正文含实质投资/宏观/心态分析的不得误杀）。
2. **原子落盘、读回与自定义系列同步**：在工作区写锁（`write_lock()`）内重读目标目录快照，向目标分 P/条目写入：
   ```json
   "processing": {
     "status": "skipped",
     "reason": "<枚举值>"
   }
   ```
   使用原子写入保存后立即读回核对目标条目及整份 JSON 完整性；同时将该投稿 `bvid` 同步归入同渠道 `custom_collections/custom-entertainment.json`（标题「无实质内容（无投资知识内容的视频）」）。若此前已入库 `material.json` 与四层文稿，保留原记录与文件不删除，以保证全量视频接口完整。若条目此前误打标需恢复处理，持写锁删除 `processing` 字段并从 `custom-entertainment.json` 移除即可。
3. **刷新快照必须继承**：联网刷新 `submissions.json` 或其他目录快照时，按稳定来源 ID（如 `bvid` + `cid`）继承原有分 P 明细时，**必须原样保留分 P 上已有的 `processing` 对象**，禁止因重新拉取平台列表而丢失已确认的跳过标记。
