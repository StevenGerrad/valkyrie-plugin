# 批次状态维护协议

从工作区根目录执行。下文 PY 是项目虚拟环境解释器，B 是 [batch.py](../scripts/batch.py)。每批显式指定 BATCH，不同输入快照或意图用不同 ID。正式资料身份和路径以 data/material.json 为准。

## 存放与归属

- `logs/vibe-coding/BATCH/batch.sqlite3` 保存冻结清单与带序号的事件；正式资料 ID、原稿摘要、计时、进度都从实际事件取得。采集入口调用 initialize 创建清单。同批一名主调度者，多个执行者只领取各自任务。
- `logs/vibe-coding/BATCH/TASK/` 保存校对段、加工暂存件及可恢复的转写缓存。Skill 目录只存静态方法。运行事件不含凭据、签名下载 URL 或字幕全文。换模型或重启时打开同一 BATCH，避免按最新投稿顺序重新选期。
- 纯查询无需创建批次。运行文件由调用者的工作区持有；报告默认仅打印在本窗口。
- 补充批次沿用主批次的作者、快照时间和投稿序号，明确关联主批次。每个 BV + CID 同一时刻由一个批次推进。完成后通过 `report.py BATCH --include-batch SUPPLEMENT` 合并冻结清单和逐项事件，再读正式索引核对。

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

1. 平台字幕探测写批级 `caption_probe`，记录分 P 和可用、未提供或查询失败。音轨转写记录 `audio_started`、`audio_ready`、`raw_started`、`raw_ready`。外部字幕及原稿复用可直接走原稿阶段。`raw_ready` 记录来源。仅采原稿时以该事件及正式读回为完成条件。
2. 主代理认领前确认任务已 `raw_ready`，或属于有明确授权的返工；随后用上一事件序号写 `dispatched` 再通知执行者，记录 worker、可核实的 session_id、模型来源和用量基线。续派传 BATCH、TASK 与任务类型。执行者 prepare 前核对本次 `dispatched` 派工，或获准的 `retry` 返工身份及输入 SHA；若发现未就绪、输入不符或误领到其他执行者的任务，不改写其状态，也不以 `failed` 覆盖采集阶段，通知主代理恢复。确认宿主返回的会话和 `proof_started`。通知失败、会话退出或长期无进度时，先核对会话、最新事件及已有分窗产物。确认原执行者已停止写入后，追加 `retry` 释放，再认领给空闲执行者。
3. 执行者 prepare → stage 发出 `proof_started`、`staged`，完成实际读回并明确停止写入后交接。主代理收到交接才启动验收或只读复核，核对最新 `staged` 事件与实际文件摘要，直接从该事件取已审阅版本的摘要用于 commit，避免手抄错误；再通过独立 MCP verify，写 `committed`、`verified`。复核期间候选版本改变则停止旧复核，记录失效原因，待执行者停写后重新固定版本，不沿用混合版本的结论。当前任务验收或返工完成后再续派同一执行者。历史稿走 `verify-reuse`，在 `verified` 中同时记录复用和现行校验结果。报告以正式文件和当前验收摘要为依据。
4. 失败记录阶段、类别、原因、尝试和已保留产物。暂存校验失败且仍在 `proof_started` 时，可修正 edits 后再 stage。已有 `staged` 后补改须登记 `retry` 后重新进入 prepare。重开本批新增且已验收的稿件时，`retry` 的 detail 写 `stage: "proof"`、`reason` 和最后验收的 `replace_sha256`。正式写盘成功而事件缺失时用相同暂存件重跑 commit。已记 committed 时仅重试 verify。
5. 用 summary 和 task 恢复，按摘要核对音频、切块、原稿或加工稿，只补缺阶段。索引在工作区写锁内分配 ID，恢复跨文件写入时只接受相同来源、相同版本的产物。

## 时间与用量

- 音轨获取取 `audio_started → audio_ready`，等待转写取 `audio_ready → raw_started`，转写并入库取 `raw_started → raw_ready` 中实际转写的任务。采集总耗时从第一次实际采集开始到原稿读回。标记复用和外部字幕导入。
- 等待校对取 `raw_ready → 首次 proof_started`，首次校对到第一次 `staged`，含返工的校对到最终 `staged`，暂存后的验收取最终 `staged → verified`，加工总耗时取首次校对到最终读回。中断或返工的经过时间保留，缺少事件的区间标未知。
- 阶段汇总给出样本数、中位数、P90 和首项开始至末项结束的时间。阶段可以重叠，整批耗时按实际起止时刻计算。用最后一份新原稿就绪时尚未最终核对的数量及后续耗时识别交付瓶颈。实际并发按不同执行者的重叠工作区间统计。
- 用量优先宿主 usage，否则按一次派工或返工的起止快照取差，随 `staged` 或该次失败、重试事件记 `usage.scope: "attempt"`。同一尝试只记一处，重试可累加已明确归属的尝试。缓存输入已含在输入中。只有批次数据时保留批级值，逐期填“未取得”。

