# 批次状态维护协议

从工作区根目录执行。下文 PY 是项目虚拟环境解释器，B 是执行 Skill 的[批次命令入口](../scripts/batch.py)。清单和事件的事务读写统一由 [core.execution.batch](../../../core/execution/batch.py) 提供。每批显式指定 BATCH，不同输入快照或意图用不同 ID。B 站字幕的正式资料身份和路径以该博主的 `bilibili/material.json` 为准。历史清单保留开批时的目录，重跑时由字幕入口按冻结的博主、UID、BV 和 CID 解析当前路径。

## 存放与归属

- `logs/vibe-coding/BATCH/batch.sqlite3` 保存冻结清单与带序号的事件；正式资料 ID、原稿摘要、计时、进度都从实际事件取得。采集入口调用 initialize 创建清单。同批一名主调度者，多个执行者只领取各自任务。对于单阶段一次性短批次（如纯场景稿或纯数据集制作），允许在 `logs/vibe-coding/BATCH/` 使用 `manifest.json` + `summary.json` 轻台账（记录并发峰值、异常/降并发事件、模型与用量摘要），无需强绑 `batch.sqlite3`。
- `logs/vibe-coding/BATCH/TASK/` 保存任务事件、摘要、耗时和错误；稿件正文、历史备份及可恢复的转写缓存保存到项目根目录 `.tmp/BATCH/TASK/`。Skill 目录只存静态方法。运行事件不含凭据、签名下载 URL 或字幕全文。换模型或重启时打开同一 BATCH，避免按最新投稿顺序重新选期。
- 纯查询无需创建批次。运行文件由调用者的工作区持有；报告默认仅打印在本窗口。
- 补充批次沿用主批次的作者、快照时间和投稿序号，明确关联主批次。每个 BV + CID 同一时刻由一个批次推进。完成后通过 `report.py BATCH --include-batch SUPPLEMENT` 合并冻结清单和逐项事件，再读正式索引核对。

## 调度命令

| 目的 | 命令与约定 |
|---|---|
| 开批确认容量 | 按当前宿主子流程核对容量（Codex 运行 [capacity.py](../scripts/capacity.py)，宿主明确公开含主代理的总席位才传 `--host-total N`，有已加载的项目配置时传 `--layer PATH`；Antigravity 无本地席位配置，按[Antigravity 子流程](antigravity.md#容量与并发治理)登记默认上限；WorkBuddy 无本地席位配置，不运行 `capacity.py`，按[WorkBuddy 子流程](workbuddy.md#容量与并发治理)取默认上限 10、用户指定上限与就绪任务数的最小值）。来源不可见填未知。把配置上限、宿主上限、模型选择、下载和转写并发写入批级事件。|
| 看摘要与新增事件 | `PY -B B BATCH summary` 返回各阶段计数和最新游标。`PY -B B BATCH events --since CURSOR` 仅返回游标后的事件，首次从 0 开始。收到阶段完成通知再读取，避免轮询切块目录。|
| 查看自己的任务 | `PY -B B BATCH task TASK` 返回单项输入和事件；raw_ready 含 material_id、原稿摘要、段数。|
| 派工或登记异常 | `PY -B B BATCH event TASK PREVIOUS KIND --detail-file FILE`。PREVIOUS 是**该任务**的上一事件序号，首次为 0。程序记录 UTC 时刻，在数据库事务中比较前置版本；冲突时重新读取。detail 是短 JSON，放在批次目录。|
| 全批事件 | 同一命令把 TASK 换成 `"@batch"`，用该批级事件流自己的前置序号。分别记录开批、容量变化、收尾（实际峰值、模型/用量来源）。|
| 窗口交付 | 运行 [report.py](../../../ingestion/skill/process-material/scripts/report.py)，只需原稿时加 `--raw-only`。|

## 阶段和恢复

1. 先读批级事件、冻结输入和任务最新游标。已停批时不得自动派工或提交。按业务 Skill 核对恢复条件，不能通过重建批次重置任务历史。
2. 用 summary 和 task 定位缺失阶段，核对暂存件、正式产物和索引摘要。中断和返工的经过时间保留，缺少事件的区间标未知。中断后从可确认的最近阶段恢复，已经提交的任务只补读回。交接后旧执行者停写。
3. 阶段名称、异常分类、返修和接手规则由对应流程定义。见[字幕采集](../../../ingestion/skill/collect-bilibili-info/references/collection-workflow.md)、[常规加工](../../../ingestion/skill/process-material/references/processing.md#整期校字与全局分段)和[区间重整](../../../ingestion/skill/process-material/references/realign-to-raw-cues.md#校验一次返修和停批)。

## 时间与用量

- 音轨获取取 `audio_started → audio_ready`，等待转写取 `audio_ready → raw_started`，转写并入库取 `raw_started → raw_ready` 中实际转写的任务。采集总耗时从第一次实际采集开始到原稿读回。标记复用和外部字幕导入。
- 加工阶段计时由[常规加工](../../../ingestion/skill/process-material/references/processing.md#逐期计时和-token)和[区间重整](../../../ingestion/skill/process-material/references/realign-to-raw-cues.md#正式替换和读回)分别定义。
- 阶段汇总给出样本数、中位数、P90 和首项开始至末项结束的时间。阶段可以重叠，整批耗时按实际起止时刻计算。用最后一份新原稿就绪时尚未最终核对的数量及后续耗时识别交付瓶颈。实际并发按不同执行者的重叠工作区间统计。
- 用量优先宿主 usage（如 Antigravity 直接汇总 `transcript.jsonl` 中对应步骤的 `input_tokens`、`cache_read_tokens`、`output_tokens`），否则按一次派工或返工的起止快照取差，随 `staged` 或该次失败、重试事件记 `usage.scope: "attempt"`。同一尝试只记一处，重试可累加已明确归属的尝试。缓存输入是否已含在输入中因宿主而异，以对应宿主子流程口径为准。只有批次数据时保留批级值，逐期填“未取得”。
- 场景稿沿用上述用量归属和批次耗时口径，逐份计时及记录路径见[场景稿整理](../../../agent/dataset/skill/organize-dataset/references/scenario.md#逐份耗时和-token)。

