# 数字人滚动训练子模块约定 (`agent/training/`)

`agent/training/` 承载数字人滚动训练状态机、多态策略体系、版本化驱动 Skill 与实验复盘/规划档案，独占管理工作区 `training/` 目录（全程不依赖 `.tmp/`）。模块级总览见 [agent/CLAUDE.md](../CLAUDE.md) 与[数字人模块架构设计](../docs/spec/模块架构设计.md)。

## 三段式版本演进与物理隔离规范 (`vX.Y.Z`)

- **`X`（大范式）/ `Y`（状态机小版本）**：按次版本目录物理留存独立状态机实现与独立 MCP，严禁混用路由或破坏历史版本可复现性：
  - `service/state_machine/v0_0_x/` + `interaction/mcp/v0_0_x/`（`valkyrie-training-v0-0-mcp`）：历史封存版，不再做大重构；
  - `service/state_machine/v0_1_x/` + `interaction/mcp/v0_1_x/`（`valkyrie-training-v0-1-mcp`）：现行七角色多态状态机，支持 `--mode all|control|worker`（外部子代理一律以 `--mode worker` 启动，物理屏蔽主代理管控工具）。
- **`Z`（驱动提示词小版本）**：版本化驱动 Skill 与空白骨架统一按**下划线路径**存放在 `agent/training/skill/v<X>/v<X>_<Y>/v<X>_<Y>_<Z>/`（如 `v0/v0_1/v0_1_0/` 下的 `distill-avatar/`、`repair-avatar/`、`consolidate-avatar/`、`eval-contracts/`）。
- **实验与规划文档归档**：按状态机版本目录存放在 `agent/training/docs/v<X>_<Y>_x/` 下的 `experiment/`（实验复盘）、`release/`（迭代规划）、`relatedwork/`（业界调研）与 `spec/`（架构定稿规格）。

## 策略分层约定

- **跨版本已实证复用策略**：存放在 `service/strategy/`（当前含 `sampling/sample_size/` 与 `gate/regression_gate/`），仅在确认跨状态机版本复用后上提。
- **版本专属节点策略**：留在对应版本下（如 `service/state_machine/v0_1_x/strategy/` 按 `evaluation/`、`evolution/`、`repair/`、`consolidation/` 四大节点域细分）。
- **统一代码形态**：每个策略切面均严格拆分为 `Protocol 接口 + dto/ 窄入参 + impl/（一类一文件 + registry）`，实现类均提供唯一编码 `get_code()`，弃用策略保留代码并标注 `@deprecated`。

## 七角色隔离、时间桶分片与持久化铁律

1. **时间桶无泄露分片**：`v0_1_x` 对 `A1`、`B2`、`2+1` 仲裁、`REPAIR_VERIFY`、`CONSOLIDATION_VERIFY` 均按题目精确 `published_at` 分桶切分分片（绝不跨日混装），并为每个活跃令牌生成唯一合法的东八区物理时间锁 `max_as_of`（同步下发给作答/训练/回补子代理的 `as_of_cutoff`）。
2. **角色最小权限**：
   - `A1/B2` 仅只读目标代际/候选 `skill/` 且禁读 `provenance*.json`，按 `max_as_of` 受控调用 `valkyrie-dataset`；
   - `B1/R1` 仅读写专属隔离沙箱 `workspaces/<cand_id>/`，按 `max_as_of` 受控调用 `valkyrie-dataset`，严禁写入具名公司、绝对股价或内联 `[bilibili:...]` 哈希串；
   - `A2/B3`（裁判）与 `S1`（周期整理）均为 **0 客观背景权限**（严禁挂载或调用 `valkyrie-dataset`）。
3. **业务配置外置、两级解析与零代码兜底铁律（`v0.1.x+`）**：
   - **服务端基础配置用 TOML、实验业务默认配置用带中文注释的 JSONC**：`v0_1_x` 默认实验参数统一外置在 `service/state_machine/v0_1_x/config/default_experiment_config.jsonc`，全通道规范全称模型档案与子代理运行护栏统一外置在 `integration/subagent/model_profiles.jsonc`；
   - **严格两级解析 + 零代码兜底**：实验初始化时将合并校验后的全量生效配置与规范模型全称快照原子冻结至 `training/<slug>/<experiment_id>/experiment_config.json`；运行时优先读取实验目录 `experiment_config.json`、缺项回退默认 JSONC，**Python 代码内不保留任何业务默认值兜底**，两处皆缺或引用未登记模型档案立即抛出 `ConfigurationError`；
   - **持久化与向后兼容**：状态更新统一经 `ReentrantFileLock` 与原子 JSON 写落盘，仓储反序列化保持对 `v0.0.1~v0.0.5` 历史封存实验目录的 100% 透明兼容。
