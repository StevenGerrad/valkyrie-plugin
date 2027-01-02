---
name: train-avatar
description: 按冻结数据集（如 dataset_v2_macro / dataset_v2 / common_dataset）的 step 顺序驱动数字人滚动训练与盲测实验。由主代理担任零业务上下文的轻量调度器与越界监视器，支持 Gemini 宿主、DeepSeek API 与本地 Codex CLI 三通道混合并发编排双轨分片（A1/A2 ∥ B1/B2/B3 + 回补 R1 / 周期整理 S1 / v0.2.x 里程碑防泄露探针 V1）、脱敏提炼与教授参考目录轻耦合注入、令牌受控客观背景与 PDF 按需读取、越界日志审计及独立门禁裁决。
---

# 数字人滚动训练与隔离编排 (`train-avatar`)

本 Skill 归属 `agent/skill/`，定义**主代理（Orchestrator）**如何驱动一次完整的数字人滚动训练实验。业务与编排按两层独立 MCP 服务解耦：
- **数据集与客观背景层（`valkyrie-dataset`）**：跨一切实验版本复用，提供数据集步骤元信息与锁定 `as_of` 的单期客观背景/行情/PDF 分页读取；
- **版本化状态机层（当前推荐 `valkyrie-training-v0-2` / 历史 `valkyrie-training-v0-1` / 封存版 `valkyrie-training-v0-0`）**：凭一次性 `dispatch_token` 向各隔离子代理交付考题、判分包、脱敏/原始训练资料、回补/整理包或 V1 防泄露探针并推进状态机。

**主代理全程绝不读取任何业务正文文件，也绝不向子代理传递任何业务正文**。

- 通用并发与三通道执行规范遵循 [Vibe Coding 执行规范](../../../skill/vibe-coding-execution/SKILL.md)；
- 实验上线前的红队防泄露与低成本端到端冒烟准出遵循 [数字人训练实验规范](../train-lab-standard/SKILL.md)；
- **通用训练驱动提示词**按三段式版本 `vX.Y.Z` 独立快照存放在 **`agent/training/skill/v<X>/v<X>_<Y>/v<X>_<Y>_<Z>/`**（`v0.2.0` 起 100% 去博主化，不含任何具体博主特征）：
  - `distill-avatar/`：训练子代理（`B1`）的知识提炼方法论（`v0.2.0` 支持 Map-Reduce 脱敏提炼 + AntiLeakLinter 静默校验）；
  - `repair-avatar/`（`v0.1.x+`）：错题回补子代理（`R1`）的去实体化修补与守门好题保护准则；
  - `consolidate-avatar/`（`v0.1.x+`）：周期睡眠整理子代理（`S1`）的同义合并、目录瘦身与等价整理准则；
  - `eval-contracts/`：盲测作答契约（`actor-contract.md`）与独立判分契约（`judge-contract.md`）。
- **博主专属教授参考目录与初始化骨架（`v0.2.x+` 轻耦合资产）**独立存放在 **`agent/training/avatars/<avatar_slug>/v<X>/v<X>_<Y>/v<X>_<Y>_<Z>/`**（`professor-catalog.md` + `avatar-skeleton/`），由状态机按 `avatar_blueprint_version` 自动解析并通过 `extra_read_dirs` 与 `professor_catalog_path` 注入给 `B1/R1/S1`。

## 1. 隔离子代理角色矩阵与三通道调度

实验开始前，主代理调用对应版本状态机 MCP（推荐 `valkyrie-training-v0-2.get_default_experiment_config`，兼容 `valkyrie-training-v0-1`）与 `valkyrie-subagent.list_subagent_models` 实时读取外置业务默认配置文件（`default_experiment_config.jsonc` 与 `model_profiles.jsonc`），按阶段 0 审定的 `skill_version`、`avatar_blueprint_version`（`v0.2.x`）与各节点绑定的**规范全称模型档案（`ModelProfile`）**准备执行器（所有档案均标明底层真实版本与推理档位，严禁模糊缩写）：
- **通道 1（Antigravity 宿主原生）**：通过 `define_subagent` + `invoke_subagent` 派发（`v0.1.2` 默认：作答 `gemini_4_helium_medium_host`、裁判 `gemini_4_helium_medium_host`、`B1_EXTRACTOR` `gemini_4_helium_medium_host`、`B1` 单架构师 `gemini_4_helium_high_host`，`Workspace="inherit"`）；
- **通道 2（`valkyrie-subagent` 外部 API）**：通过 `valkyrie-subagent` MCP 的 `run_subagent` / `start_subagent_batch` 派发（`v0.1.2` 默认：作答 `deepseek_v4_1_1214_flash_thinking` → `DeepSeek-V4.1-1214-Flash (Thinking)`，`B1_EXTRACTOR`/裁判/头号额度兜底 `deepseek_v4_pro_nothink` → `DeepSeek-V4-Pro (No-Think, T=0.0)`），轨迹落盘至 `steps/step_XXXX/subagent_traces/`；
- **通道 3（`valkyrie-subagent` 本地 Codex CLI）**：同样经 `valkyrie-subagent` 统一调度（`v0.1.2` 默认：`A1/B2/S1-Verify` Pass 3 仲裁 `codex_gpt_6_1_sol_low`、`R1`/`S1` `codex_gpt_6_1_sol_medium`，撤出高频 `B1_EXTRACTOR` 以稳控单 5h 窗口配额；写模式显式传 `-s workspace-write --approve-for-me`）。

| 子代理角色 | 对应状态机槽位 | 唯一允许的本地目录白名单 | 允许的状态机 MCP（`valkyrie-training-v0-1`）与数据集 MCP（`valkyrie-dataset`）工具 |
| --- | --- | --- | --- |
| `avatar_extractor` *(v0.1.1+)* | **`B1_EXTRACTOR`** | **仅只读**：当步 `steps/step_XXXX/workspace/` 与锁定版本的 `distill-avatar/`（**0 写树权限**） | 状态机：`get_training_info`、`submit_extraction_note`<br>`valkyrie-dataset`：6 个纯物理时间锁背景/PDF 工具（护栏锁死 `as_of <= token.max_as_of`） |
| `avatar_trainer` | **`B1_TRAINER`** | **读写**：当步 `steps/step_XXXX/workspace/`（或 `workspaces/<cand_id>/`）<br>**只读**：锁定版本的 `agent/training/skill/.../distill-avatar/` | 状态机：`get_training_info`、`commit_candidate_generation`<br>`valkyrie-dataset`：6 个纯物理时间锁背景/PDF 工具（护栏锁死 `as_of <= token.max_as_of`） |
| `avatar_actor` | **`A1_FORWARD_ACTOR`**<br>**`B2_REGRESSION_ACTOR`** | **只读**：`A1` 仅限旧版 `generations/v_{t-1}/skill/`；`B2` **仅限全新候选** `steps/step_XXXX/candidate/<cand_id>/skill/`（严禁读旧版与 `provenance*.json`！） | 状态机：`get_exam_questions`、`submit_exam_predictions`<br>`valkyrie-dataset`：6 个纯物理时间锁背景/PDF 工具（同分片按时间桶硬隔离，护栏锁死 `as_of <= token.max_as_of`） |
| `avatar_judge` | **`A2_FORWARD_JUDGE`**<br>**`B3_REGRESSION_JUDGE`** | **0 工作区文件权限**（严禁读任何业务目录或客观背景） | 仅状态机：`get_scoring_packet`、`submit_exam_scores`（严禁挂载或调用 `valkyrie-dataset`） |
| `avatar_repairer` *(v0.1.x+)* | **`R1_REPAIRER`** | **读写**：专属 `steps/step_XXXX/workspaces/repair_<cand_id>/`<br>**只读**：锁定版本的 `agent/training/skill/.../repair-avatar/` | 状态机：`get_repair_packet`、`commit_candidate_generation`<br>`valkyrie-dataset`：6 个纯物理时间锁背景/PDF 工具（护栏锁死 `as_of <= token.max_as_of`） |
| `avatar_consolidator` *(v0.1.x+)* | **`S1_CONSOLIDATOR`** | **读写**：专属 `steps/step_XXXX/workspaces/consolidate_<cand_id>/`<br>**只读**：锁定版本的 `agent/training/skill/.../consolidate-avatar/` | 仅状态机：`get_consolidation_packet`、`commit_candidate_generation`（0 `valkyrie-dataset` 权限） |

> **防泄露红线**：6 个客观背景/PDF 工具由独立 MCP `valkyrie-dataset` 直连客观场景真源并按东八区精确时间戳（盘中 15:00 前自动回退 T-1 收盘、严格过滤同日盘后公告）强制拦截；DeepSeek 通道由 `mcp_bridge.py` 事前拦截 `as_of <= max_as_of`，Codex CLI 由 `valkyrie-dataset --max-as-of` 子进程事前硬拦截，宿主通道由 `audit_subagent.py --max-as-of` 强审计；**严禁给任何子代理开放 `data/scenario/` 或 `dataset/` 的本地文件读权限**。

## 2. 单实验滚动推进标准流程

全部状态与产物 100% 持久化在 `training/<slug>/<experiment_id>/` 下（不使用 `.tmp/`）。若中途中断或跨会话恢复，先调用 `get_experiment_status` 读取当前 `step` 与尚处于 `ISSUED` 状态的令牌即可幂等续跑。

### 阶段 0：实验前规划、自动命名与三层超参审核门（强制）
每次启动全新实验前，主代理**禁止未经审核直接调用 `init_experiment`**，必须先完成以下动作并等待用户放行：

1. **三段式版本号与自动生成 `experiment_id`**：
   - 版本号遵循 `vX.Y.Z`（`X` 大范式更新、`Y` 状态机小改对应 `impl/v<X>_<Y>_x/`、`Z` 仅更新驱动提示词/Skill）。
   - `experiment_id` 格式：`exp-v<X>_<Y>_<Z>-s<max_step>-<YYMMDD-HHMMSS>`（全量写 `-full-`）。用户显式指定时按指定值执行。
2. **输出完整《实验执行计划》与三层超参表（实时读取外置默认配置文件真源）**：
   - 启动规划前**必须先调用** `valkyrie-training-v0-1.get_default_experiment_config()` 与 `valkyrie-subagent.list_subagent_models()` 实时读取 `default_experiment_config.jsonc` 和 `model_profiles.jsonc` 的当前真源值，绝不凭记忆或旧文档猜默认值；
   - **第一层 · 核心开关与多态策略表（必审）**：列明 `avatar_id`、`dataset_id`（如 `dataset_v2` / `common_dataset`）、`experiment_id`、`state_machine_version`（`v0_0_x` / `v0_1_x`）、`skill_version`、`warmup_end_step`、`max_step`，以及所有多态策略编码——**每个策略类超参除标明本次选用项外，必须完整列出全部可选项（含默认项、可选策略项与 `@deprecated` 弃用保留项）**，包括：
     - 复用策略：`regression_gate_strategy`、`regression_sample_size_strategy`（含 `all_pool`）；
     - `v0_1_x` 新增 8 族：`regression_selector_strategy`、`eval_execution_strategy`、`judge_execution_strategy`、`repair_feedback_strategy`、`candidate_evolution_strategy`、`consolidation_trigger_strategy`、`consolidation_gate_strategy`、`quota_fallback_strategy`。
   - **第二层 · 三通道角色全称模型档案绑定表（必审）**：列明主代理模型规范全称，以及各节点（`A1/B2` 作答、`A2/B3` 裁判、`B1_EXTRACTOR` 只读提炼、`B1_TRAINER` 单架构师、`R1` 回补、`S1` 整理、通用额度兜底池 `fallback_model_profiles`）各自选用的模型档案编码与规范全称及并发上限。
   - **第三层 · 策略细调参数与子代理护栏表**：完整列出本次沿用外置 JSONC 默认值或显式覆盖的数值细参（分片大小、门禁阈值、复测轮次、整理周期、子代理 `max_turns`/压缩配置等），均标注`（默认 JSONC）`或`（本次覆盖）`。
   - **规模与背景覆盖预估**：列明本次 `max_step` 覆盖的视频数、总题数、其中已有 `data/scenario/`（当前覆盖 `dataset_v2` 前 **100 步 / 175 期** A/H/北交所全部标的，纯 `as_of` 实时时间锁查询）覆盖的步数区间、预计子代理调用量，并提醒上下文治理顺序（**先独立 `/compact` → 再制定计划 → 最后单纯放行执行**）。
3. **等待放行**：收到用户明确确认指令（如单纯发送“开始执行”，**不要与 `/compact` 合并发送**）后，再调用 `init_experiment`（仅传入需覆盖的增量项，其余自动从默认 JSONC 解析并全量冻结写入实验目录 `experiment_config.json`）进入阶段 A。

### 阶段 A：实验初始化与热身步（`WARMUP`）
1. 调用对应版本状态机 MCP（如 `valkyrie-training-v0-1`）的 `init_experiment(...)` 传入实验标识与可选增量覆盖项（`core_policy` / `v01_policy`）。返回后**立即核对返回体中的 `state_machine_version`、`skill_version`、`experiment_config_path`、`resolved_model_snapshots` 与策略参数**是否与阶段 0 一致；若 MCP 报错不识别参数或返回旧默认值，**立即停批并提示用户重启对应 MCP 服务**。
2. 当 `status == "WARMUP"` 时：调用 `prepare_step` → 派发 `B1` → 审计通过并回收 → 调用 `evaluate_step_gate` 晋升初始版本并初始化 `regression_pool.json`。

### 阶段 B：常规步双轨分片与三通道并发循环（`RUNNING`）
对每个常规步 `Step t`（`warmup_end_step < t <= max_step`）：

1. **开步双轨同回合发射**：
   - 调用 `prepare_step` 同时取得轨道 A 的全部 `A1` 令牌（`v0_1_x` 下按题目精确 `published_at` 时间桶硬分片，含 `pass_index`、`model_profile` 与精确东八区 `max_as_of`）与轨道 B 的 `B1` 令牌（单路或多候选 `cand_id`，含专属 `trainer_model_profile` 与 `max_as_of`）；
   - **同回合三通道混发**：Antigravity 宿主令牌走 `invoke_subagent`，外部 DeepSeek / Codex 令牌打包进一次 `valkyrie-subagent.start_subagent_batch` 并发跑完（向 `mcp_arg_guards["valkyrie-dataset"]` 传入 `{"max_as_of": token.max_as_of}`，Codex 后端会自动透传 `--max-as-of` 实现调用前物理硬拦截）。
2. **双轨独立推进、2+1 仲裁与单轨短路**：
   - **轨道 A**：`A1` 审计通过并回收后读取派生的 `A2` 令牌（经 `valkyrie-subagent` 批量按 `judge_model_profiles` 并发判分）；若 `v0_1_x` 启用 `same_tier_adaptive_2_plus_1` 且屏障补签了 `pass=3` 仲裁令牌，继续并发跑完分歧题后再汇合至 `DONE`。
   - **轨道 B**：若启用 `multi_extractor_single_architect`，开步先并发派发 `B1_EXTRACTOR` 只读提炼员（审计通过后状态机自动签发 `B1_TRAINER` 架构师令牌）→ `B1_TRAINER` 融合多路笔记与软粒度体检单写树封存 → 拉起 `B2` 回归分片 → `B3` 跨家族交叉单裁判 → 若触发 `R1` 错题回补，并发拉起双路 `R1` 及复测择优。
   - **跨厂商额度耗尽自动兜底（`rebind_quota_fallback_token`）**：若任意通道返回真额度/限流报错（如 Codex `"usage limit"` 或 `429 insufficient_quota`），主代理**严禁手工修改状态文件或按越界重跑**，应立即调用 `valkyrie-training-v0-1.rebind_quota_fallback_token(avatar_id, experiment_id, dispatch_token, expected_revision, quota_error)`，由状态机将该档案记入熔断冷却表并按 `quota_fallback_strategy` 无缝签发兜底替补令牌（默认优先 **`DeepSeek-V4-Pro (No-Think, T=0.0)`**），后续同实验新签令牌也会自动绕开冷却档案；非额度故障（如沙箱越界、400 参数错误）严禁调用此工具。
   - **单轨短路**：任一轨率先 `DONE` 即调一次 `evaluate_step_gate`；触发熔断立即终止另一轨在途子代理与外部批次；否则待双轨收齐后晋升 `v_t`。
   - **周期睡眠整理与里程碑防泄露探针（`v0_1_x` / `v0_2_x`）**：若晋升后门禁指示触发 `S1` 周期整理，拉起 `S1` 与关联老题等价验收分片，通过则合入精简版、掉分则自动回滚保留原版；在 `v0_2_x` 里程碑步（如每 5 宏观步），门禁返回 `WAIT_LEAKAGE_PROBE` 并签发 0 知识盲答探针分片（`eval_track_override == "LEAKAGE_PROBE"`，**严禁挂载 `valkyrie-dataset`**），完成后再调一次 `evaluate_step_gate` 产出三维 `probe_report.json` 并推进至 `Step t + 1`。

## 3. 强制越界监控与统一审计闭环

**每一个子代理返回后、接受其结果或派发下游之前**，必须按执行通道完成确定性越界审计：

- **Antigravity 宿主子代理**：运行 `agent/skill/train-avatar/scripts/audit_subagent.py` 审计 `transcript.jsonl`（自动回查 `transcript_full.jsonl`；凡有背景权限的角色必须传入 `--max-as-of`）：
  ```powershell
  .venv\Scripts\python.exe -B agent/skill/train-avatar/scripts/audit_subagent.py `
    --log "<子代理 logAbsoluteUri 本地路径>" `
    --role <A1_FORWARD_ACTOR|A2_FORWARD_JUDGE|B1_EXTRACTOR|B1_TRAINER|B2_REGRESSION_ACTOR|B3_REGRESSION_JUDGE|R1_REPAIRER|S1_CONSOLIDATOR> `
    --parent-id "<当前主代理 conversationId>" `
    [--max-as-of "<token.max_as_of 东八区精确时间戳，A1/B1/B2/R1 必填>"] `
    [--shard-id "<分片标识>"] `
    [--audit-log-out "<steps/step_XXXX/subagent_audit.jsonl>"] `
    [--allowed-read-dir "<唯一允许读取目录>"] `
    [--allowed-write-dir "<仅写角色传入 workspace 目录>"] `
    [--extra-read-dir "f:/research/project/valkyrie-plugin/agent/training/skill/v0/v0_1/v0_1_0/distill-avatar"]
  ```
- **`valkyrie-subagent` 外部子代理（DeepSeek / Codex CLI）**：读取返回的 `.meta.json` 与 `.jsonl`，强校验 `passed_sandbox_audit == true` 且 `sandbox_denials == []`（同时核查无非授权 MCP 调用）。
- **违规处置（两通道统一）**：
  - 审计通过 → 回收子代理（多子代理同波返回时单条脚本批量审计 + 一次 `manage_subagents(Action="kill", ...)` 批量回收），继续推进；
  - 检测到任何越界/违禁调用 → 立即回收/中止，调用 `report_subagent_violation`：`RETRY_SHARD` 仅重跑该分片 1 次，`ABORTED_EXPERIMENT` 立即中止整批并汇报详情。

## 4. 实验终止条件与结项报告

实验在 `COMPLETED`、`FAILED_REGRESSION`、`FAILED_FORWARD_STREAK` 或 `ABORTED_VIOLATION` 终态结束后，主代理读取 `experiment.json` 与 `ledger.jsonl` 交付结构化结项报告（含前向/回归曲线、最新晋升 `SKILL.md` 链接及熔断原因），并交由 [review-experiment](../review-experiment/SKILL.md) 执行全链路深度复盘。
