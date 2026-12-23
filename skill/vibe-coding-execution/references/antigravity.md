# Antigravity（Gemini）执行子流程

本文档定义在 Antigravity（App / CLI / IDE）宿主中执行[Vibe Coding 执行规范](../SKILL.md)时的模型档位对照、子代理生命周期、原生工具调用、并发治理与用量核对口径。

## 模型策略与档位对照表

Antigravity 的 `invoke_subagent` 现已支持显式指定具体底层模型名与思考档位（同时保留对旧抽象档位 `flash` / `pro` / `inherit` 的兼容）。本项目在 Antigravity 侧遵循以下约定：

- **禁用 `flash_lite`**：本项目不使用 `flash_lite` 档位（包括辅助任务）。
- **默认生产档**：派工时显式传入 `Model="Gemini Helium (Medium)"`，**禁止省略 `Model`**（省略会默认 `inherit`，可能意外继承高价主代理模型）。质量优先，先以中档跑实测并观察真实 token 消耗，不以牺牲数据质量换取微弱省费。主代理本身也可切换为 Gemini 4 Hydrogen 或 Gemini Helium 运行批次。
- **分层可选项**：
  - **极简短视频可选项**：`Model="Gemini Helium (Low)"`，仅适用于**单份加工稿/场景稿少于 3,000 字且单话题、低歧义**的轻量任务（如短实盘错字校对或简单切分）。该档位智商相对中档有明显回落，若触发校验返工反而不划算，因此不作为默认项；
  - **默认不按字数机械升档**：所有常规篇幅（含 1.5–2 小时超长直播/周报）默认均使用 `Gemini Helium (Medium)`；仅在首次校验失败需要返修，或存在复杂多股/高歧义疑难复核时，才按需选用 `Model="Gemini Helium (High)"`；
  - **显式指定或继承**：用户明确要求其他模型时按用户指定传入，明确要求与主代理同模型时传 `Model="inherit"`。

### 模型与档位对照表

| `invoke_subagent` 的 `Model` 参数 | 定位 | 最近核验实际底层模型（来自 `transcript.jsonl`） | 核验日期 | 适用场景 |
| --- | --- | --- | --- | --- |
| `Gemini Helium (Medium)` | **默认生产档** | `gemini-helium-medium` | 2026-12-20 | 绝大多数批量生产任务（加工稿重整、场景稿整理、判断数据集制作等） |
| `Gemini Helium (Low)` | 极简可选项 | 待按需首单验真 | — | < 3,000 字且单话题、低歧义的极简短视频（注意智商回落，防返工） |
| `Gemini Helium (High)` | 高阶可选项 | 待按需首单验真 | — | 首次校验失败返修、复杂多股对比或高歧义疑难复核（不按字数机械升档） |
| `flash`（旧抽象档） | 历史兼容/回退 | `gemini-4-hydrogen-tiered-high` | 2026-12-20 | 历史基线，已不再作为默认档（实测偏贵且锁在 High 思考档） |
| `inherit` | 显式继承 | 与主代理当前所选模型一致 | — | 用户显式要求继承主代理模型时 |

### 被动验真、模型演进与变更通知

- **声明时效性**：宿主模型迭代速度很快，当前选定的 `Gemini Helium (Medium)` **不保证长期保持最高性价比**，后续可能很快出现 token 消耗更少或速度更快的生产档位。
- **不每次开批前主动发起探测子代理**：只要当前默认生产档可用，直接按常规任务派工。
- **首单被动验真**：新启用某显式模型档位后的首个真实子代理交回时，主代理读取其 `logAbsoluteUri`（`transcript.jsonl`）中 `PLANNER_RESPONSE` 的 `model` 与 token 字段核对实际路由模型与消耗，回填上表并与旧 `flash`（`Hydrogen High`）实测账单对比。
- **变更即评估、人工确认后切换**：无论是主代理发现以下情况，还是用户看到新模型后主动发起调研评估，均须先完成对比评估，待用户手动确认后再切换默认档并更新对照表与规则：
  1. `invoke_subagent` 新增更低消耗或更高性价比的新模型/档位；
  2. 当前默认模型名下线、被宿主拒绝，或实际路由到的底层模型与上表不一致（尤其是路由到高价模型时，立即停止扩容并按停批规则征询用户）。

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
| 首次派工（每份新任务） | `invoke_subagent(TypeName=..., Role=..., Model="Gemini Helium (Medium)", Workspace="inherit", Prompt=...)`，记录返回的 `conversationId` 与 `logAbsoluteUri`。 |
| 完成交回 / 中途求助 | 子代理完成自检后**直接输出简短结项汇报并结束回合**（系统在子代理 idle 时自动推送最终回复唤醒主代理），**不要再调 `send_message` 抄写父 ID**；仅任务中途遇阻塞需要求助时，才使用 `send_message` 联系主代理。 |
| 同任务返修、运行中纠正 | `send_message(Recipient=conversationId, Message=...)` 投递给原执行者。 |
| 等待子代理完成 | **原生响应式唤醒，无 `wait_agent`，严禁轮询或 shell sleep。** 派发或发消息后直接结束当前回合（不调用更多工具），系统在子代理回传消息时自动唤醒主代理。 |
| 查状态与回收 | `manage_subagents(Action="list")` 查看活跃子代理；任务验收完成后用 `manage_subagents(Action="kill", ...)` 清理（停批或全部收尾时可用 `kill_all`）。 |

服务重启导致在途子代理停止时，先通过 `manage_subagents(Action="list")`、批次事件与 `.tmp/` 暂存件核对实际进度，再按[批次状态协议](batches.md)补派未完成项，不重复造稿。

## 容量与并发治理

- Antigravity App 与 CLI（`~/.gemini/antigravity-cli/settings.json`）均未提供类似 Codex 的子代理并发席位配置，**不运行 `capacity.py`**。平台硬性限制为 **10 层嵌套深度**，横向子代理并发无客户端硬性上限，实际受服务端 RPM/TPM、HTTP 429 与配额窗口动态制约。
- 本批派工默认软上限取 `14` 与就绪任务数的较小值；该上限为非强制默认边界，**以具体批次计划为准**（若用户授权在特定测试批次探测高于 14 的并发，遇 429 或报错时按规则自动逐级降并发）。
- 在已验证稳定的并发上限（`≤ 14`）内，首波可直接按长稿优先满额派发（无需每批再从 3–4 个保守试探）；仅探测高于历史实测峰值的新上限时再分步加量。遇到官方限流（HTTP 429）、模型配额限制或启动报错时，**先暂停报错任务并退回就绪队列，让未报错的在途任务继续跑完**，同时自动逐级下调本批并发上限（如 14→12→10→9→8→7），待在途任务完成、席位与额度释放后再按降低后的上限重新派发，并在 `@batch` 记录容量变化事件。
- **大批量调度的主代理上下文治理**：主代理在长会话中每次唤醒都会读取全量历史缓存（`cache_read`）。当主代理上下文已较长（如 >150k tokens）且即将规划中大批量调度（如 ≥15–20 份）时，提醒用户遵循 **先独立运行 `/compact` → 再制定新批次/实验计划 → 最后单纯发送“开始执行”** 的顺序（仅用户可触发 `/compact`），**禁止把 `/compact` 与“开始执行”合并在同一条消息，也不要在计划刚确认后、执行前才临时 `/compact`**，以免压缩洗掉刚确认的计划细节或打断执行触发；这样既能显著压缩主代理 `cache_read` 开销，又能保留跨批次复盘记忆，无需为省费频繁另开空白会话。

## 实际模型与用量核对

- 每次 `invoke_subagent` 返回的 `logAbsoluteUri` 指向该子代理的 `transcript.jsonl`，每条 `PLANNER_RESPONSE` 记录均包含 `step_index`、`created_at`、`model`、`input_tokens`、`cache_read_tokens` 和 `output_tokens`。其中 **`input_tokens` 为未命中缓存的净输入**，总输入 = `input_tokens + cache_read_tokens`。
- 账号额度感知为主时，不强求主代理每批耗费额外步骤做重度 token 手算；需要精确核算时，用脚本汇总 `transcript.jsonl` 中对应 `PLANNER_RESPONSE` 的字段（同任务返修复用仅累加大于基线 `step_index` 的步骤）。若日志不可读或缺少对应字段，如实记录“未取得”，不估算填数。
