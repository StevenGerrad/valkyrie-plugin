# 批次状态维护协议

从工作区根目录执行。下文 PY 是项目虚拟环境解释器，B 是执行 Skill 的[批次命令入口](../scripts/batch.py)。清单和事件的事务读写统一由 [core.execution.batch](../../../core/execution/batch.py) 提供。每批显式指定 BATCH，不同输入快照或意图用不同 ID。B 站字幕的正式资料身份和路径以该博主的 `bilibili/material.json` 为准。历史清单保留开批时的目录，重跑时由字幕入口按冻结的博主、UID、BV 和 CID 解析当前路径。

## 存放与归属

- `logs/vibe-coding/BATCH/batch.sqlite3` 保存冻结清单与带序号的事件；正式资料 ID、原稿摘要、计时、进度都从实际事件取得。采集入口调用 initialize 创建清单。同批一名主调度者，多个执行者只领取各自任务。
- `logs/vibe-coding/BATCH/TASK/` 保存任务事件、摘要、耗时和错误；稿件正文、历史备份及可恢复的转写缓存保存到项目根目录 `.tmp/BATCH/TASK/`。Skill 目录只存静态方法。运行事件不含凭据、签名下载 URL 或字幕全文。换模型或重启时打开同一 BATCH，避免按最新投稿顺序重新选期。
- 纯查询无需创建批次。运行文件由调用者的工作区持有；报告默认仅打印在本窗口。
- 补充批次沿用主批次的作者、快照时间和投稿序号，明确关联主批次。每个 BV + CID 同一时刻由一个批次推进。完成后通过 `report.py BATCH --include-batch SUPPLEMENT` 合并冻结清单和逐项事件，再读正式索引核对。

## 调度命令

| 目的 | 命令与约定 |
|---|---|
| 开批确认容量 | 按当前宿主子流程核对容量（Codex 运行 [capacity.py](../scripts/capacity.py)，宿主明确公开含主代理的总席位才传 `--host-total N`，有已加载的项目配置时传 `--layer PATH`；Antigravity 无本地席位配置，按[Antigravity 子流程](antigravity.md#容量与并发治理)登记默认上限）。来源不可见填未知。把配置上限、宿主上限、模型选择、下载和转写并发写入批级事件。|
| 看摘要与新增事件 | `PY -B B BATCH summary` 返回各阶段计数和最新游标。`PY -B B BATCH events --since CURSOR` 仅返回游标后的事件，首次从 0 开始。收到阶段完成通知再读取，避免轮询切块目录。|
| 查看自己的任务 | `PY -B B BATCH task TASK` 返回单项输入和事件；raw_ready 含 material_id、原稿摘要、段数。|
| 派工或登记异常 | `PY -B B BATCH event TASK PREVIOUS KIND --detail-file FILE`。PREVIOUS 是**该任务**的上一事件序号，首次为 0。程序记录 UTC 时刻，在数据库事务中比较前置版本；冲突时重新读取。detail 是短 JSON，放在批次目录。|
| 全批事件 | 同一命令把 TASK 换成 `"@batch"`，用该批级事件流自己的前置序号。分别记录开批、容量变化、收尾（实际峰值、模型/用量来源）。|
| 窗口交付 | 运行 [report.py](../../process-material/scripts/report.py)，只需原稿时加 `--raw-only`。|

## 阶段和恢复

1. 平台字幕探测写批级 `caption_probe`，记录分 P 和可用、未提供或查询失败。音轨转写记录 `audio_started`、`audio_ready`、`raw_started`、`raw_ready`。外部字幕及原稿复用可直接走原稿阶段。`raw_ready` 记录来源。仅采原稿时以该事件及正式读回为完成条件。
2. 原稿就绪后主代理登记 `dispatched`，写入稳定的 worker、可核实的 session_id、模型来源和用量基线。通知失败时先确认有没有开工。新加工按[整期校字与全局分段](../../process-material/references/processing.md#整期校字与全局分段)操作。开工后由原执行者恢复已有草稿，单纯重读、局部保存和通知重试均不增加修订轮次。
3. 常规字幕两遍加工由 proof.py 登记 `proof_started`（workflow 为 two_pass，role 为 initial、child_repair 或 main_repair）、`draft_saved`、`staged` 或 `proof_rejected`。每次写入绑定任务游标。实验草稿跟随事件保存；返修从最新有效草稿开始。常规加工的每个分 P 只允许原子代理返修一次，再失败由主代理接手。repair 写明上一版本、原因和责任人；接手立即计入实验，最终验收单列。已交接的旧执行者停写。
4. 常规字幕加工由主代理核对段落端点与正文复核回执，凭最新暂存摘要 commit；需要正文复核时一并传入回执摘要，再通过独立 MCP verify。已提交而读回中断只重试 verify。历史稿走 verify-reuse。已开工的旧格式稿仍可按旧版 prepare、stage、retry 收尾；新版的待修稿统一走 repair。已验收的新流程稿件如获准重新加工，另开批次保留原实验记录。
5. 用 summary 和 task 恢复，按摘要核对音频、切块、原稿或加工稿，只补缺阶段。索引在工作区写锁内分配 ID，恢复跨文件写入时只接受相同来源、相同版本的产物。

### 按原稿区间重整

[区间重整](../../process-material/references/realign-to-raw-cues.md)使用独立的冻结清单和任务事件。子代理封存候选后记录 `staged`，单一归档程序读取增量事件并自动处理。归档记录 `committing`、`committed`、`verified`，其中 `committing` 在正式写入前持久化，`committed` 后的中断只补读回。拒收、一次返修及终止失败也写入同一任务事件流。报告独立计算文本一致率，阶段流转不依赖统计结果。常规加工的 `proof.py repair`、正文复核回执和主代理接手规则不适用。

恢复时先读本批停止状态、按 BV + CID 去重后的终止失败数和本份返修记录。已退回过的稿件只能继续同一次返修或校验已交回的返修稿。累计 10 份时，主代理在 `@batch` 记录停批原因、失败数量和时点。若中断前已达到上限，先补记停批，不恢复派工。停批后须有用户明确指示才可恢复，不能通过更换任务 ID 或新建批次重置失败数及返修次数。

## 时间与用量

- 音轨获取取 `audio_started → audio_ready`，等待转写取 `audio_ready → raw_started`，转写并入库取 `raw_started → raw_ready` 中实际转写的任务。采集总耗时从第一次实际采集开始到原稿读回。标记复用和外部字幕导入。
- 等待校对取 `raw_ready → 首次 proof_started`，首次校对到第一次交回（`staged` 或 `proof_rejected`），含返工的校对到最终 `staged`，暂存后的验收取最终 `staged → verified`，加工总耗时取首次校对到最终读回。中断或返工的经过时间保留，缺少事件的区间标未知。
- 阶段汇总给出样本数、中位数、P90 和首项开始至末项结束的时间。阶段可以重叠，整批耗时按实际起止时刻计算。用最后一份新原稿就绪时尚未最终核对的数量及后续耗时识别交付瓶颈。实际并发按不同执行者的重叠工作区间统计。
- 用量优先宿主 usage（如 Antigravity 直接汇总 `transcript.jsonl` 中对应步骤的 `input_tokens`、`cache_read_tokens`、`output_tokens`），否则按一次派工或返工的起止快照取差，随 `staged` 或该次失败、重试事件记 `usage.scope: "attempt"`。同一尝试只记一处，重试可累加已明确归属的尝试。缓存输入已含在输入中。只有批次数据时保留批级值，逐期填“未取得”。
- 场景稿沿用上述用量归属和批次耗时口径，逐份计时及记录路径见[场景稿整理](../../organize-dataset/references/scenario.md#逐份耗时和-token)。

