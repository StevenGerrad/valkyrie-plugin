# 批次状态维护协议

从工作区根目录执行。下文 PY 是项目虚拟环境解释器，B 是 [batch.py](../scripts/batch.py)。每批显式指定 BATCH，不同输入快照或意图用不同 ID。正式资料身份和路径以 data/material.json 为准。

## 存放与归属

- `logs/vibe-coding/BATCH/batch.sqlite3` 保存冻结清单与带序号的事件；正式资料 ID、原稿摘要、计时、进度都从实际事件取得。采集入口调用 initialize 创建清单。同批一名主调度者，多个执行者只领取各自任务。
- `logs/vibe-coding/BATCH/TASK/` 保存校对段、加工暂存件及可恢复的转写缓存。Skill 目录只存静态方法。运行事件不含凭据、签名下载 URL 或字幕全文。换模型或重启时打开同一 BATCH，避免按最新投稿顺序重新选期。
- 纯查询无需创建批次。运行文件由调用者的工作区持有；报告默认仅打印在本窗口。

## 调度命令

| 目的 | 命令与约定 |
|---|---|
| 开批确认容量 | 运行 [capacity.py](../scripts/capacity.py)。宿主明确公开含主代理的总席位才传 `--host-total N`；有已加载的项目配置时传 `--layer PATH`。来源不可见填未知。把配置上限、宿主上限、模型选择、下载和转写并发写入批级事件。|
| 看摘要与新增事件 | `PY -B B BATCH summary` 返回各阶段计数和最新游标。`PY -B B BATCH events --since CURSOR` 仅返回游标后的事件，首次从 0 开始。收到阶段完成通知再读取，避免轮询切块目录。|
| 查看自己的任务 | `PY -B B BATCH task TASK` 返回单项输入和事件；raw_ready 含 material_id、原稿摘要、段数。|
| 派工或登记异常 | `PY -B B BATCH event TASK PREVIOUS KIND --detail-file FILE`。PREVIOUS 是**该任务**的上一事件序号，首次为 0。程序记录 UTC 时刻，在数据库事务中比较前置版本；冲突时重新读取。detail 是短 JSON，放在批次目录。|
| 全批事件 | 同一命令把 TASK 换成 `"@batch"`，用该批级事件流自己的前置序号。分别记录开批、容量变化、收尾（实际峰值、模型/用量来源）。|
| 窗口交付 | 运行 [report.py](../../process-material/scripts/report.py)，只需原稿时加 `--raw-only`。|

## 阶段和恢复

1. 采集脚本记录 audio_started → audio_ready（复用时可省略）→ raw_started → raw_ready。仅采原稿时 raw_ready 即完成。
2. 原稿就绪后主代理先写 dispatched，detail 含 worker、可核实的 session_id、模型来源和用量基线，再通知执行者。续派只给 BATCH、TASK 与任务类型。通知失败先核对是否已启动。子代理不查询投稿列表，不自行继续委派。
3. 执行者 prepare → stage 发出 proof_started、staged。主代理 commit → verify 发出 committed、verified。有效加工稿可直接由 raw_ready 验收，记 verified/reused。工具发出的事件不再手工重复登记。
4. 失败记录阶段、错误类别、原因和尝试次数。采集脚本自动写 failed。进程退出时若仍在 started，先核实实际进程、文件和索引；确认执行者已退出再追加 retry，按原 TASK 重做该采集阶段或 prepare。暂存校验失败可修正 edits 再 stage；正式写盘成功、事件缺失时用相同暂存件重跑 commit；已记 committed 只重试 verify。验收失败保持可恢复阶段，原因写入任务运行目录。原稿哈希变化则重新取得原稿版本、重新校对。
5. 用 summary 和 task 恢复，按摘要核对音频、切块、原稿或加工稿，只补缺阶段。索引在工作区写锁内分配 ID，恢复跨文件写入时只接受相同来源、相同版本的产物。

## 时间与用量

- 取事件发生时的实际时间。采集计首次开始至 raw_ready（含排队和重试）；A=首次 proof_started、B=最终 staged、C=verified。B−A 是校对耗时，C−A 是加工总耗时。复用标“复用”，本地转写不计 API token。
- 用量优先宿主 usage，否则按可核实的会话 ID 查询对应 Codex JSONL，使用结束与开始的累计量差；返工计入同项。缓存输入已含在输入中。只有批次数据时不估拆；缺失写“未取得”，公共协调单列。
- 比较首份原稿就绪延迟、整批耗时、实际校对峰值、失败/返工数和可归属的每小时原视频 token。按实际工作区间重叠统计不同执行者的峰值；配置上限和排队项不计入实测。

