# 数字人模块约定 (`agent/`)

`agent/` 负责冻结数据集只读管理、纯物理时间锁客观背景代理、数字人多版本滚动训练状态机以及模块专属工作流 Skill。完整分层与接口契约见[数字人模块架构设计](docs/spec/模块架构设计.md)。

## 子模块布局与单向依赖铁律

跨模块与子模块依赖严格保持单向，严禁循环依赖：

```text
core / ingestion / scenario  ←  agent.common  ←  agent.dataset  ←  agent.training
```

- **`agent/common/`**：跨 `dataset` 与 `training` 复用的索引协议、枚举、异常、主题常量与东八区物理时间锁工具（`time_lock.py`）。
- **`agent/dataset/`**：独占只读访问工作区 `dataset/`，对外提供跨一切实验版本复用的 **`valkyrie-dataset` MCP**（对 `agent/training` 零导入，受 AST 单测硬守护）。
- **`agent/training/`**：独占管理工作区 `training/`，承载多版本状态机、策略族与版本化驱动 Skill，细则见 [agent/training/CLAUDE.md](training/CLAUDE.md)。
- **`agent/skill/`**：模块专属的无状态工作流与工程规范 Skill。
- **`agent/test/`**：与源码目录镜像对齐的单元测试树。

## 正交双锚与双 MCP 防泄露红线

1. **主观推进用单调 `seq` / `step`，客观世界用秒级 `as_of`**：
   - 冻结数据集的资料与题目推进由严格单调非递减的 `seq` / `step` 驱动（加载层强制校验 `published_at` 绝不倒挂）；
   - 客观行情、财报、公告与受控 PDF 一律由 `valkyrie-dataset` 凭东八区精确时间戳 `as_of` 直连 `data/scenario/` 实时提供（北京时间 15:00 前盘中观测自动回退 `T-1` 收盘；严格过滤同日盘后公告；透传 `as_of` 自动遮蔽未来更名、历史换号与未上市未来市场，并兼容拟上市空市场壳 `markets=[]`）。
2. **三通道强制边界**：
   - **DeepSeek API**：由 `integration/subagent` 的 `mcp_bridge` 在转发前硬拦截 `as_of <= max_as_of` 与文件沙箱；
   - **本地 Codex CLI**：自动向 `valkyrie-dataset` 子进程透传 `--max-as-of` 实现调用前物理硬拦截，叠加 JSONL 事后越界审计；
   - **Antigravity 宿主**：由 `agent/skill/train-avatar/scripts/audit_subagent.py --max-as-of` 逐个审计子代理日志；
   - **绝对禁区**：严禁向任何训练/盲测子代理开放 `data/scenario/`、`dataset/` 或 `references/provenance*.json` 的本地文件读权限。

## 模块内 Skill 入口导航

| 任务目标 | 入口 |
| --- | --- |
| 整理视频场景稿、制作 `dataset_v2` 判断数据集与生成 `scenario_background` 伴生背景索引 | [数据集整理](dataset/skill/organize-dataset/SKILL.md) |
| 驱动数字人多版本滚动训练、三通道并发盲测与越界监控 | [数字人滚动训练与隔离编排](skill/train-avatar/SKILL.md) |
| 对已完成或熔断的实验执行脚本量化复盘与下一代迭代规划 | [实验复盘与迭代规划](skill/review-experiment/SKILL.md) |
| 改造状态机/策略/背景 MCP 后的红队防泄露与低成本冒烟准出 | [数字人训练实验规范](skill/train-lab-standard/SKILL.md) |
