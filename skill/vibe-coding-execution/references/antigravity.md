# Antigravity（Gemini）执行子流程

本文档定义在 Antigravity（App / CLI / IDE）宿主中执行[Vibe Coding 执行规范](../SKILL.md)时的模型档位对照、子代理生命周期、原生工具调用、并发治理与用量核对口径。

## 模型策略与档位对照表

Antigravity 的 `invoke_subagent` 当前仅接受抽象档位枚举（`flash` / `pro` / `inherit` 等），不支持直接传入底层具体模型名。本项目在 Antigravity 侧遵循以下约定：

- **禁用 `flash_lite`**：本项目不使用 `flash_lite` 档位（包括辅助任务）。
- **默认轻量档**：派工时显式传入 `Model="flash"`，**禁止省略 `Model`**（省略会默认 `inherit`，可能意外继承高价主代理模型）。主代理本身也可切换为 Gemini 4 Hydrogen 运行批次。
- **显式指定或继承**：用户明确要求高阶模型时传 `Model="pro"`，明确要求与主代理同模型时传 `Model="inherit"`。

### 档位↔实际模型对照表

| `invoke_subagent` 档位 | 最近核验实际底层模型（来自 `transcript.jsonl`） | 核验日期 | 适用场景 |
| --- | --- | --- | --- |
| `flash` | Gemini 4 Hydrogen（`gemini-4-hydrogen-tiered-high`） | 2026-12-13 | 默认生产档（加工稿重整、场景稿整理、判断数据集制作等） |
| `pro` | 宿主高阶推理档（待按需实测） | — | 用户显式指定的复杂推理或疑难复核 |
| `inherit` | 与主代理当前所选模型一致 | — | 用户显式要求继承主代理模型时 |

### 被动验真与变更通知

- **不每次开批前主动发起探测子代理**：只要 `flash` 档位可用，直接按常规任务派工。
- **首单被动验真**：每批首个真实子代理交回后，主代理读取其 `logAbsoluteUri`（`transcript.jsonl`）中 `PLANNER_RESPONSE` 的 `model` 字段核对实际路由模型。
- **变更即通知、人工确认后切换**：若发现以下任一情况，主代理立即通知用户，待用户手动确认后再决定是否切换模型或更新对照表与规则：
  1. `flash` 实际路由到的底层模型与上表不一致（尤其是路由到高价模型时，立即停止扩容并按停批规则征询用户）；
  2. Antigravity 工具升级为支持像 Codex 一样显式指定具体模型名。

## 代理类型、工作区与生命周期

- **代理类型**：
  - 同一批次同类任务，优先先用 `define_subagent` 定义一个专用子代理类型，将本批公共静态规范和输出契约写入 `SystemPrompt`，并按需开启 `EnableWriteTools=true`（需读回 MCP 时再开 `EnableMCPTools=true`）；
  - 若任务无需定制提示词，可直接调用内置 `self`（继承主代理完整工具集）。
- **命名映射**：`invoke_subagent` 的 `Role` 使用 2–5 词英文角色名（如 `Dataset Worker 01`、`Scenario Worker 01`），在日志中登记其与中文名（如“执行数据集制作任务子代理01号”）、`conversationId` 和 `logAbsoluteUri` 的对应关系。
- **工作区固定为 `inherit`**：派工时必须保持 `Workspace="inherit"`（默认值），**禁止使用 `share` 或 `branch`**。本项目的 `logs/vibe-coding/`、`.tmp/`、`data/` 均为本地数据目录，使用隔离副本会导致写入无法被主代理验收且 `kill` 时丢失产物。并发隔离由每任务独立的 `.tmp/<批次ID>/<任务ID>/` 路径和主代理单点持写锁归档保障。
- **生命周期策略（一任务一新子代理 + 同任务返修复用）**：
  - Antigravity 子代理无法程序化执行 `/compact`，而单期字幕/场景稿体量远大于静态规则；跨多期强复用既会导致历史上下文膨胀，也会造成跨期公司名与观点串稿。
  - **跨不同分 P 的新任务**：默认采用**一任务一新子代理**，干净上下文执行；该期正式验收通过后，调用 `manage_subagents(Action="kill", ConversationIds=[...])` 及时回收。
  - **同一任务的返修或运行中纠偏**：必须用 `send_message` **复用原 `conversationId`**，保留当期上下文完成局部修正；返修验收结束或标记终止失败后再 `kill` 回收。

## 调度与通信

| 时机 | Antigravity 原生操作 |
| --- | --- |
| 定义本批执行角色（可选） | `define_subagent` 固化任务级 `SystemPrompt` 与所需工具权限。 |
| 首次派工（每份新任务） | `invoke_subagent(TypeName=..., Role=..., Model="flash", Workspace="inherit", Prompt=...)`，记录返回的 `conversationId` 与 `logAbsoluteUri`。 |
| 同任务返修、运行中纠正 | `send_message(Recipient=conversationId, Message=...)` 投递给原执行者。 |
| 等待子代理完成 | **原生响应式唤醒，无 `wait_agent`，严禁轮询或 shell sleep。** 派发或发消息后直接结束当前回合（不调用更多工具），系统在子代理回传消息时自动唤醒主代理。 |
| 查状态与回收 | `manage_subagents(Action="list")` 查看活跃子代理；任务验收完成后用 `manage_subagents(Action="kill", ...)` 清理（停批或全部收尾时可用 `kill_all`）。 |

服务重启导致在途子代理停止时，先通过 `manage_subagents(Action="list")`、批次事件与 `.tmp/` 暂存件核对实际进度，再按[批次状态协议](batches.md)补派未完成项，不重复造稿。

## 容量与并发治理

- Antigravity App 与 CLI（`~/.gemini/antigravity-cli/settings.json`）均未提供类似 Codex 的子代理并发席位配置，**不运行 `capacity.py`**。
- 本批派工上限默认取 `7`（或用户显式指定的上限）与就绪任务数的较小值。
- 采用保守起步（如先派 3–4 个）、运行稳定后逐步加至上限的节奏；遇到模型配额限制、限流报错或持续异常时，立即按主规范降并发并在 `@batch` 记录容量变化事件。

## 实际模型与用量核对

- 每次 `invoke_subagent` 返回的 `logAbsoluteUri` 指向该子代理的 `transcript.jsonl`，每条 `PLANNER_RESPONSE` 记录均包含精确的 `step_index`、`created_at`、`model`、`input_tokens`、`cache_read_tokens` 和 `output_tokens`。
- **单次新子代理**：任务交回或失败后，汇总该 `transcript.jsonl` 中全部 `PLANNER_RESPONSE` 的模型与 token（总输入按 `input_tokens` 计，缓存命中按 `cache_read_tokens` 单列，输出按 `output_tokens` 计）。
- **同任务返修复用**：发 `send_message` 前先记录当前最大 `step_index` 基线，返修交回或失败后仅累加大于基线的 `PLANNER_RESPONSE` 步骤，作为该次返修尝试的 `usage.scope: "attempt"`。
- 若日志不可读或缺少对应字段，如实记录“未取得”，不估算填数。
