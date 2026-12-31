# Codex 执行子流程

本文档定义在 Codex 宿主中执行[Vibe Coding 执行规范](../SKILL.md)时的模型参数、原生工具调用、并发容量核对与用量口径。

## 命名与会话复用

- 中文名沿用“执行〈任务类型〉任务子代理〈两位编号〉号”，例如“执行字幕校对任务子代理01号”。
- 原生 Codex 的 `task_name` 使用 `subtitle_proof_01` 等合法标识，在日志中登记其与中文名、宿主会话 ID 的对应关系；宿主支持显示标题时使用中文名。
- **跨任务优先复用空闲代理**：因 Codex 受限于会话线程席位，委派新任务时先查看现有代理及任务日志，优先通过 `followup_task` 复用同类型且实际模型匹配的空闲代理，避免按资料批量派生侧栏聊天。
- 首次派工给静态操作说明，续派只给批次 ID 和任务 ID，由执行者按冻结清单读取单项输入。同任务返工回到原会话并说明本项输入和目标。

## 创建与模型

| 主代理的派工选择 | 创建子代理时的 `spawn_agent` 参数 |
| --- | --- |
| 默认轻量档 | 选用宿主当前支持的最低档轻量模型。本项目在 Luna 档使用 `gpt-6-luna`，显式传 `fork_turns: "none", model: "gpt-6-luna"`。 |
| 显式指定其他模型 | 传 `fork_turns: "none"` 和指定的 `model`（例如 `gpt-6-sol`）。用户指定模型时，主代理按该选择派工。 |
| 显式要求继承主代理模型 | 传 `fork_turns: "all"` 并省略 `model`。 |

使用独立上下文时，在 `message` 中给足任务指令、工作目录和输入。若宿主拒绝请求的模型，记录原因，由主代理显式决定替代方案。

每次派工记录选择方式（默认轻量档、显式指定或显式继承）、目标模型及宿主实际模型。实际模型以宿主返回值或该会话运行元数据为准，无法核实填“未取得”。

## 调度与通信

| 时机 | Codex 原生操作 |
| --- | --- |
| 首次派工 | `spawn_agent` 的 `message` 携带任务说明。优先使用可复用的原生子代理。 |
| 运行中纠正、报告阻塞 | `send_message` 按代理路径投递。主代理可给执行者补充约束，子代理也可向 `/root` 报告异常。运行中的代理在可接收消息时处理。 |
| 空闲代理接下一项或返工 | `followup_task` 向原代理派工并唤醒它。用 `list_agents` 查状态，必要时用 `interrupt_agent` 中断当前工作。 |
| 子代理交接 | 子代理交回任务 ID、产物路径、输入摘要、校验结果、计时和用量。主代理收到完成消息后接手验收与归档，可用 `wait_agent` 等待通知。 |

## 容量与并发核对

- Codex 用户配置对应 `[agents]` 下的 `max_concurrent_threads_per_session`（兼容旧键 `max_threads`）。本批派工上限取项目默认上限 `10`、已知的配置上限及宿主子代理席位数中的最小值，并结合就绪任务数和已占席位决定本轮派工量。
- 开批时运行 [capacity.py](../scripts/capacity.py) 读取 Codex 用户配置（`$CODEX_HOME/config.toml` 或 `~/.codex/config.toml`）；有已加载的项目或托管覆盖时用 `--layer PATH` 按优先级传入；宿主明确公开含主代理的总席位时传 `--host-total N`（脚本自动减 1）。
- 在批级事件中分别记录配置上限、宿主本次公开的可用子席位、实际峰值三个独立值。配置值、未知值和历史峰值都不能充当实测容量。

## 用量核对

- 优先采用宿主直接返回的 usage。
- 仅能读取 Codex 会话累计快照时，在每次派工或返工前保留基线，在该次交回或失败时读取终值并按差值归属到本次尝试（`usage.scope: "attempt"`）；无法核实时如实记“未取得”。

## 作为外部被调子代理运行（非交互 `codex exec` 隔离调用规范）

当主代理运行在 Antigravity 等其他宿主中、需要借助本机已登录的 Codex Desktop 能力作为多模型执行通道（如经 `integration/subagent` 调度或开发冒烟测试）时，遵守以下实测验证过的调用规范：

1. **可执行程序定位（Windows）**：WindowsApps 目录禁止通配符枚举，优先从 `~/.codex/config.toml` 解析 `CODEX_CLI_PATH`（指向 `OpenAI.Codex_*\app\resources\codex.exe`），缺失时再回退 `PATH` 中的 `codex`。
2. **已核验模型与思考强度（`--model` + `--effort`）**：
   - 轻量高速档：`gpt-6-luna`（支持 `low` / `medium` / `high` / `xhigh` / `max`，上下文 `272k`）；
   - 均衡主力档：`gpt-6.2-sol`（支持 `low` / `medium` / `high` / `xhigh` / `max` / `ultra`，上下文 `500k`）；
   - 旗舰推理档：`gpt-6.3-astra`（支持 `low` ~ `ultra` / `persistent`，上下文 `272k`）。
3. **强制防污染与隔离启动参数（通过 `subprocess` 参数列表传递，避免 PowerShell 引号转义破坏 TOML 数组）**：
   - 隔离身份与防递归：`--ignore-user-config`（屏蔽宿主无关插件如 browser/computer-use/node_repl，仍自动复用 `~/.codex/auth.json` 登录态）、`--no-subagents`、`--no-read-memories`、`--ephemeral`、`--skip-git-repo-check`、`-c approval_policy="never"`；
   - 沙箱与目录：只读角色传 `-s read-only -C <唯一允许目录>`，可写角色传 `-s workspace-write -C <专属沙箱目录>`；
   - 结构化输出与续聊：加 `--json` 从标准输出解析 `thread_id`、`agent_message` 与精确 `turn.completed.usage`（含 `input_tokens`、`cached_input_tokens`、`output_tokens`、`reasoning_output_tokens`）；同会话续聊使用 `codex exec resume <thread_id>`；
   - 动态按需挂载单一 MCP：通过 `-c mcp_servers.<name>.command="..."`、`-c mcp_servers.<name>.args=[...]`、`-c mcp_servers.<name>.env.PYTHONPATH="..."` 仅挂载当前任务白名单 MCP。
