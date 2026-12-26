---
name: train-avatar
description: 按冻结数据集的 step 顺序驱动数字人滚动训练与盲测实验。由主代理担任零业务上下文的轻量调度器与越界监视器，编排双轨分片并发子代理（前向盲测 A1/A2 ∥ 增量训练与历史回归 B1/B2/B3）、运行日志越界审计、调用独立持久化门禁裁决晋升或短路熔断停批。
---

# 数字人滚动训练与隔离编排 (`train-avatar`)

本 Skill 定义**主代理（Orchestrator）**如何驱动一次完整的数字人滚动训练实验。所有业务内容（考题、标准答案、训练正文）一律封装在训练 MCP（`valkyrie-training`）内凭一次性 `dispatch_token` 交付给对应子代理；**主代理全程绝不读取任何业务数据文件，也绝不向子代理传递任何业务正文**。

并发与宿主工具规范遵循 [Vibe Coding 执行规范](../vibe-coding-execution/SKILL.md)。驱动各业务子代理的提示词与空白骨架按三段式版本 `vX.Y.Z` 独立快照存放在 `agent/skill/v<X>/v<X>_<Y>/v<X>_<Y>_<Z>/`（物理目录一律用下划线 `_` 分隔，不含点号）：
- `distill-avatar/`：训练子代理（`B1`）的知识提炼方法论与该版本专属空白骨架 `assets/avatar-skeleton/`；
- `eval-contracts/`：盲测作答契约（`actor-contract.md`）与独立判分契约（`judge-contract.md`）。

## 1. 五类子代理隔离角色与开批定义

实验开始前，主代理按阶段 0 审定的 `skill_version`（如 `v0.0.5`，对应目录 `agent/skill/v0/v0_0/v0_0_5/`），调用宿主 `define_subagent` 一次性定义三类受限执行角色（支持按状态机节点独立指定模型档位：**`B1_TRAINER` 默认采用高推理档位 `Gemini Helium (High)`**，**`A1/B2` 作答与 `A2/B3` 裁判默认采用常规生产档位 `Gemini Helium (Medium)`**，`Workspace="inherit"`）：

| 子代理类型名 | 对应轨道槽位 | 工具权限配置 | 唯一允许的本地路径白名单 | 允许的训练 MCP 工具 |
| --- | --- | --- | --- | --- |
| `avatar_trainer` | **`B1_TRAINER`** | `EnableWriteTools=True`<br>`EnableMCPTools=True`<br>`EnableSubagentTools=False` | **读写**：当步 `steps/step_XXXX/workspace/`<br>**只读**：当次实验锁定的 `agent/skill/v<X>/v<X>_<Y>/v<X>_<Y>_<Z>/distill-avatar/` + 自身会话 `steps/` 转存文件 | `get_training_info`<br>`commit_candidate_generation` |
| `avatar_actor` | **`A1_FORWARD_ACTOR`**<br>**`B2_REGRESSION_ACTOR`** | `EnableWriteTools=False`<br>`EnableMCPTools=True`<br>`EnableSubagentTools=False` | **只读**：`A1` 仅限旧版 `generations/v_{t-1}/skill/`；`B2` **仅限全新候选** `steps/step_XXXX/candidate/v_t/skill/`（严禁读旧版！）+ 自身 `steps/` 转存 | `get_exam_questions`<br>`submit_exam_predictions` |
| `avatar_judge` | **`A2_FORWARD_JUDGE`**<br>**`B3_REGRESSION_JUDGE`** | `EnableWriteTools=False`<br>`EnableMCPTools=True`<br>`EnableSubagentTools=False` | **0 工作区文件权限**（仅允许读取自身会话 `.system_generated/steps/` 下的 MCP 返回转存文件） | `get_scoring_packet`<br>`submit_exam_scores` |

- `avatar_trainer` 的 `SystemPrompt` 嵌入当次实验版本目录下 `distill-avatar/SKILL.md` 核心准则；
- `avatar_actor` 的 `SystemPrompt` 按当次实验版本目录下 `eval-contracts/actor-contract.md` 配置；
- `avatar_judge` 的 `SystemPrompt` 按当次实验版本目录下 `eval-contracts/judge-contract.md` 配置。

## 2. 单实验滚动推进标准流程

全部状态与产物 100% 持久化在 `training/<slug>/<experiment_id>/` 下（不使用 `.tmp/`）。若中途中断或跨会话恢复，先调用 `get_experiment_status` 读取当前 `step` 与尚处于 `ISSUED` 状态的令牌即可幂等续跑。

### 阶段 0：实验前规划、自动命名与超参审核门（强制）
每次启动全新实验前，主代理**禁止未经审核直接调用 `init_experiment`**，必须先完成以下动作并等待用户放行：

1. **三段式版本号与自动生成 `experiment_id`（无需用户手工指定，防重名且可追溯）**：
   - 版本号遵循 `vX.Y.Z`（`X` 大范式更新、`Y` 状态机/流程小改并对应代码 `impl/v<X>_<Y>_x/`、`Z` 仅更新驱动提示词/Skill）。
   - `experiment_id` 格式：`exp-v<X>_<Y>_<Z>-s<max_step>-<YYMMDD-HHMMSS>`（如 `exp-v0_0_2-s20-261226-013000`；全量训练写 `exp-v<X>_<Y>_<Z>-full-<YYMMDD-HHMMSS>`）。
   - 若用户显式指定自定义 `experiment_id`，则按用户指定值执行。
2. **输出完整《实验执行计划》与双表全量超参**：
   - **A 类（MCP 冻结实验超参表）**：完整列出全部 27 项（`avatar_id`、`dataset_id`、`experiment_id`、`skill_version`、`warmup_end_step`、`max_step`、`actor_shard_size`、`judge_shard_size`、`regression_sample_size`、`min_effective_questions`、`min_regression_questions`、`regression_drop_warmup_steps`、`forward_pass_score`、`max_forward_fail_streak`、`regression_min_score`、`regression_max_drop`、`general_window_cap`、`regression_gate_strategy`、`regression_patience`、`regression_ema_alpha`、`regression_z_multiplier`、`regression_sigma_floor`、`regression_sigma_ceil`、`regression_sample_size_strategy`、`regression_base_sample_size`、`regression_log_growth_factor`、`regression_cochran_target_size`），即使沿用默认值也必须写出具体数值并标注`（默认）`或`（本次指定）`。**对于枚举/多态策略类超参（`regression_gate_strategy` 与 `regression_sample_size_strategy`），除标明本次选用项外，必须把全部可选项（含默认项、可选策略项与 `@deprecated` 弃用保留项）一并列出供审阅**。
   - **B 类（Vibe Coding 编排超参表）**：完整列出主代理调度模型与档位、按状态机节点独立绑定的三类子代理模型与档位（**`trainer_model (B1)` 默认 `Gemini Helium (High)`**；**`actor_model (A1&B2)` 默认 `Gemini Helium (Medium)`**；**`judge_model (A2&B3)` 默认 `Gemini Helium (Medium)`**）、子代理并发软上限（默认 `14`）、所选 `skill_version` 的容量软预算，以及上下文治理顺序（若当前会话较长，应**先独立执行 `/compact` → 再制定计划 → 最后单纯放行执行**）。
   - **规模预估**：列出本次 `max_step` 覆盖的视频数、总题数、时间跨度与预计子代理调用次数，提示用户按需切换主代理至轻量模型。
3. **等待放行**：收到用户明确确认指令（如单纯发送“开始执行”，**不要与 `/compact` 合并发送**；如需压缩上下文，应在制定计划前独立完成，避免压缩洗掉刚确认的计划细节或打断执行触发）后，再调用 `init_experiment` 冻结全部超参并进入阶段 A。

### 阶段 A：实验初始化与热身步（`WARMUP`）
1. 调用 `init_experiment(avatar_id, dataset_id, experiment_id, skill_version, ...)` **显式传入阶段 0 审定后的全部 27 项超参**，创建持久化实验目录（显式绑定冻结数据集 `dataset_id` 与驱动版本 `skill_version`）。返回后**立即核对返回体中的 `state_machine_version`、`skill_version` 与 `gate_policy`** 是否与阶段 0 超参表完全一致；若 MCP 报错不识别新参数或返回旧默认值，**立即停批并提示用户重启 `valkyrie-training` MCP**，严禁带着漂移参数继续执行。
2. 当 `status == "WARMUP"` 时：
   - 调用 `prepare_step(avatar_id, experiment_id, expected_revision)`（自动将初始骨架或上一热身版拷入 `steps/step_XXXX/workspace/` 并签发 `B1_TRAINER` 令牌）；
   - 拉起 `B1` 子代理（仅传入 `avatar_id`、`dispatch_token`、`workspace_dir`）；
   - 子代理返回后，**必须先运行越界审计脚本**（见第 3 节），通过后 `kill` 回收该子代理，再调用 `evaluate_step_gate` 将热身版本晋升进 `generations/` 并初始化 `regression_pool.json`。

### 阶段 B：常规步双轨分片并发循环（`RUNNING`）
对每个常规步 `Step t`（`warmup_end_step < t <= max_step`）：

1. **开步双轨同时起跑**：
   - 调用 `prepare_step` 同时取得轨道 A 的全部 `A1` 分片令牌（`fwd_a_01..fwd_a_N`）和轨道 B 的 `B1` 训练令牌；
   - **在同一回合并发拉起全部 `A1` 分片子代理与 `B1` 训练子代理**（在宿主并发软上限内满额直发）。
2. **双轨独立推进与单轨短路预检**：
   - **轨道 A**：每有一个 `A1` 分片返回并通过越界审计，立即回收并调用 `get_experiment_status` 读取该分片按 `judge_shard_size` 派生出的 `A2` 独立裁判令牌（`fwd_a_XX_jYY`）拉起判分；当全部 `A2` 分片完成并通过审计后，轨道 A 进入 `DONE`。
   - **轨道 B**：`B1` 返回并通过审计后（已封存只读候选 `candidate/v_t/skill/` 并自动抽好历史回归分片），立即回收并调用 `get_experiment_status` 读取全部 `B2` 回归盲测令牌（`reg_a_01..reg_a_M`）并发拉起；每个 `B2` 分片通过审计后读取并拉起对应的 `B3` 回归裁判分片（`reg_a_XX_jYY`）；全部 `B3` 通过审计后，轨道 B 进入 `DONE`。
   - **单轨短路机制**：当轨道 A 或轨道 B **任意一轨率先进入 `DONE`** 而另一轨仍在运行时，主代理立即调用一次 `evaluate_step_gate`：
     - 若率先完结的轨道已触发终止红线（如回归未过 `HALT_REGRESSION` 或前向连续失利达上限 `HALT_FORWARD_STREAK`），实验立即持久化停批，主代理马上 `kill` 另一轨所有在途子代理，**零额外额度浪费**；
     - 若返回 `WAIT_OTHER_TRACK`，继续等待另一轨完结后再调一次 `evaluate_step_gate` 完成 `v_t` 晋升与题池更新，循环进入 `Step t + 1`。

## 3. 强制越界监控与违规处置闭环

**每一个子代理返回后、接受其结果或派发下游环节之前**，主代理必须运行内置确定性审计脚本检查其 `transcript.jsonl`（脚本会自动回查 `transcript_full.jsonl` 被截断行）：

```powershell
.venv\Scripts\python.exe -B skill/train-avatar/scripts/audit_subagent.py `
  --log "<子代理 logAbsoluteUri 本地路径>" `
  --role <A1_FORWARD_ACTOR|A2_FORWARD_JUDGE|B1_TRAINER|B2_REGRESSION_ACTOR|B3_REGRESSION_JUDGE> `
  --parent-id "<当前主代理 conversationId>" `
  [--shard-id "<分片标识如 train / fwd_a_01 / reg_a_01_j01>"] `
  [--audit-log-out "<当步目录 steps/step_XXXX/subagent_audit.jsonl>"] `
  [--allowed-read-dir "<该 token 允许读取的唯一目录>"] `
  [--allowed-write-dir "<仅 B1 传入 workspace 目录>"] `
  [--extra-read-dir "f:/research/project/valkyrie-plugin/agent/skill/v0/v0_0/v0_0_5/distill-avatar"]
```

- **退出码 `0`（`passed: true`）**：立即 `kill` 回收该子代理，继续推进下游流程。
- **退出码 `2`（检测到越界读取/写入、偷调外部 `valkyrie-ingestion` MCP、联网搜索或向兄弟子代理发消息串通）**：
  1. 立即 `kill` 违规子代理；
  2. 调用 `get_experiment_status` 取得最新 `revision`，再调用 MCP `report_subagent_violation(avatar_id, experiment_id, dispatch_token, expected_revision, violation_reason)`：
     - 若返回 `RETRY_SHARD`（该分片首次越界）：用返回的 `replacement_token` 拉起全新子代理**仅重跑该分片 1 次**（其余正常分片不受影响）；
     - 若返回 `ABORTED_EXPERIMENT`（同分片第 2 次越界）：立即 `kill` 所有在途子代理，停止实验并汇报违规详情。
- **同波多子代理批量审计与回收（防主代理卡点）**：当单回合同时收到多个已完成子代理的唤醒通知时，主代理应**在单条 PowerShell 命令中循环执行 `audit_subagent.py`** 并逐一输出各分片审计结果与退出码；对全部退出码为 `0` 的分片合并调用**一次 `manage_subagents(Action="kill", ConversationIds=[...])`** 批量回收，再统一派发下游分片，避免主代理逐个串行调用工具成为吞吐卡点。

## 4. 三大实验终止条件与结项报告

实验在以下四种持久化终态之一结束，结束后主代理读取 `experiment.json` 与 `ledger.jsonl` 向用户交付结构化总结报告（含各步前向得分曲线、回归得分曲线、最新晋升的数字人 `SKILL.md` 链接，以及若触发熔断的具体触发步号与原因）：

1. **`COMPLETED`**：顺利推进完 `max_step` 全部步骤。
2. **`FAILED_REGRESSION`**：某步候选新版在历史回归测试中单步跌穿绝对最低线 `regression_min_score`，或触发所选回归门禁策略（`gaussian_lcb_patience` / `ema_frozen_patience` / `@deprecated legacy_max_drop`）的连续破界停批红线（**不打回重训，立即停批暴露训练退化问题**）。
3. **`FAILED_FORWARD_STREAK`**：旧版数字人在未见新步测试中连续 `max_forward_fail_streak` 步低于 `forward_pass_score`（有效题数不足最小统计门槛的微步不计入失利连击）。
4. **`ABORTED_VIOLATION`**：同一分片在越界重试后再次违反隔离红线。
