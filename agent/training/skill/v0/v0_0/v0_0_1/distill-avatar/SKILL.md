---
name: distill-avatar
description: 从单步训练资料中提炼并增量迭代数字人本体 Skill 包（SKILL.md 与 references/）。供训练子代理（B1）在受控的 steps/step_XXXX/workspace/ 沙箱内构建首版数字人或按时间顺序做条目级增量更新、记录观点演变与原始出处锚点。
---

# 数字人构建与增量迭代 (`distill-avatar`)

本 Skill 定义训练子代理（`B1_TRAINER`）在单步训练中，如何根据 `get_training_info` 返回的当步资料，在 `steps/step_<XXXX>/workspace/` 内构建或增量更新数字人本体 Skill 包。本 Skill 本身完全无状态，适用于任意领域与博主。

## 隔离与读写边界（硬红线）

1. **唯一数据入口**：只能通过训练 MCP 的 `get_training_info(avatar_id, dispatch_token)` 读取当步已解锁的训练资料，完成后调用 `commit_candidate_generation(avatar_id, dispatch_token, change_summary)` 提交封存。
2. **唯一可写目录**：所有文件写入与修改严格限定在主代理传入的 `workspace_dir`（即 `training/<slug>/<experiment_id>/steps/step_<XXXX>/workspace/`）。
3. **只读方法论白名单**：除 `workspace_dir` 与宿主自身的 `.system_generated/steps/` 转存文件外，仅允许只读查阅 `skill/distill-avatar/` 下的规范文档。**严禁**调用 `run_command`、`grep_search`、`find_by_name`、`search_web` 或任何外部 MCP，**严禁**读取 `../../../../../../../data`、`dataset/` 或历史 `generations/`。

## 数字人本体的标准目录结构

首步热身时，`prepare_step` 已将 [assets/avatar-skeleton](assets/avatar-skeleton) 拷入 `workspace_dir`；后续常规步已将上一代 `generations/v_{t-1}/skill/` 拷入 `workspace_dir`。**严禁随意自造顶层杂项文件名**，固定维持以下两级渐进披露结构：

```text
workspace/
├── SKILL.md                           # 常驻决策主干（严格控制在 350 行以内）
└── references/
    ├── methodology.md                 # 通用分析 SOP、估值/风控细则与正反案例
    ├── macro-and-market.md            # 宏观周期、政策流动性与市场阶段应对框架
    └── companies/
        ├── _README.md                 # 主体卡片命名与时态修订约定
        └── <标准主体名>.md             # 按 topic_key 独立建卡（如 腾讯控股.md、百胜中国.md）
```

- **容量硬预算**：`SKILL.md` 只放跨标的通用的投资/决策哲学、核心检查步骤、估值与仓位纪律、明确禁区及指向 `references` 的导航索引，**严禁超过 350 行**。单一标的的财务细节、阶段操作与跟踪脉络一律下沉到 `references/companies/<标准主体名>.md`。

## 单步增量迭代四步流程

详细编写规范见 [增量提炼与时态演变细则](references/distillation-rules.md)。每次执行按以下 4 步闭环：

1. **先读现有版本，建立基线认知**
   - 先用 `read_file` 阅读 `workspace_dir/SKILL.md` 及与当步 `topic_key` 相关的 `references` 文件，掌握当前已沉淀的原则和历史观点。
2. **拉取当步资料，区分知识层级**
   - 调用 `get_training_info` 获取本步 `units -> sections`。逐段辨析三类信息（纯寒暄、无观点纯事实播报或归属不清的传闻直接跳过）：
     - **稳定方法/纪律**：可跨标的复用的分析逻辑、估值锚、仓位与止损/止盈原则 → 沉淀或补强至 `SKILL.md` 或 `references/methodology.md`；
     - **宏观/市场阶段判断**：利率、汇率、社融、地产周期与指数仓位策略 → 更新至 `references/macro-and-market.md`；
     - **具体标的/主体跟踪**：对具体公司商业模式、估值区间、买卖条件或财报评价 → 写入或增量修订 `references/companies/<topic_key>.md`（并在 `SKILL.md` 导航索引登记）。
3. **ACE 条目级增量编辑与时态逻辑失效（禁整篇重写洗掉旧知识）**
   - 优先使用 `edit_file` 做局部条目新增与修订，**禁止**为了省事整篇重写 `SKILL.md` 或 `methodology.md` 导致早期低频关键反例丢失。
   - **观点演变与改判不静默删除**：当博主因时间推进、价格变化或基本面证伪推翻此前观点时，保留原条目简述并标记 `[已修订于 <YYYY-MM-DD>, 依据 <source_id>@<locator>]`，同时在上方写明最新有效判断与改判触发条件。
   - **强制溯源锚点**：每条判断、规则与修订记录末尾必须附带至少 1 个真实出处标签，格式统一为 `[<source_id>@<locator> | <YYYY-MM-DD>]`（直接取自 `get_training_info` 的字段，严禁编造）。
4. **自检结构并提交封存**
   - 确认 `workspace_dir/SKILL.md` 非空、行数 `<= 350`、引用的 `references` 相对路径全部真实存在；
   - 调用 `commit_candidate_generation` 传入简明准确的 `change_summary`（列出本步新增/修订/改判的核心条目），完成后直接输出简短汇报结束回合。
