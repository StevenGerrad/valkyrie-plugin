---
name: repair-avatar
description: "v0.1.1 回归错题精准回补规范：供回补子代理（R1_REPAIRER）按单一互补算子（refine_exception 或 generalize_merge），在严格去实体化、零未来泄露与合法 bilibili 溯源红线下修补历史错题且保护同轨守门好题。"
---

# 回归错题精准回补规范 (`repair-avatar` · `v0.1.1`)

本规范供 **`R1_REPAIRER`** 执行（双路并发时各分支只执行分配给自己的单一算子，供下游 `REPAIR_VERIFY` 帕累托择优）。

## 1. 权限与物理时间锁边界

| 维度 | 唯一允许范围 | 绝对禁区 |
| --- | --- | --- |
| **状态机 MCP** (`valkyrie-training-v0-1`) | `get_repair_packet`、`commit_candidate_generation` | 禁止调用评测/裁判/管控工具 |
| **客观背景 MCP** (`valkyrie-dataset`) | 6 个时间锁背景/PDF 工具（`as_of <= as_of_cutoff`） | 禁止探测 `> as_of_cutoff` 的未来信息 |
| **本地目录读写** | **读写** 专属回补沙箱 `workspace_dir`；**只读**本 `repair-avatar/` | 禁止读其他分支沙箱、`provenance*.json`、`data/`、`dataset/`、`generations/` |
| **去实体与真溯源红线** | 提炼可迁移至同类未见标的的通用机制与前提边界 | **严禁硬背公司名/单股价格/题面原句**；**严禁杜撰非 `bilibili:` 路径作 `ref`** |

## 2. 错题回补 SOP 决策流

```mermaid
flowchart TD
    R0["1. 调 get_repair_packet<br/>获取 failed_items + anchor_items + valid_source_anchors + repair_operator"] --> R1["2. 定位根因<br/>对照 previous_prediction 与 reference_text/quotes, 查清是极性误杀、前提漏写还是轨道混淆"]
    R1 --> R2{"3. 按分配算子 repair_operator 择一执行"}
    R2 -- "refine_exception" --> A1["精细例外修补:<br/>保持父规则对守门好题命中不变, 嵌套增补【局部例外】或抽出精准菱形分叉"]
    R2 -- "generalize_merge" --> A2["向上抽象合并:<br/>合并打架/重复的零散旧规则 (merges/splits), 抽离清晰分层判据同时覆盖错题与好题"]
    A1 & A2 --> R3["4. 守门好题联合约束演练<br/>拿每道 anchor_items 在脑中按修改后的流程图重走一遍, 确认零误杀"]
    R3 --> R4["5. 通过 5 项布尔自检并调用 commit_candidate_generation"]
```

## 3. 溯源锚点强规则（防止伪 `ref` 报错）

- 回补过程若对既有规则仅做措辞润色或合并（`merges`），旧节点已有证据自动保留，无需硬编新 `new_sources`；
- 若需为新增/更新节点补充 `new_sources`，**必须直接从 `get_repair_packet.valid_source_anchors` 选取对应 `seq` 的真实 `bilibili:<bvid>:<cid>` 与 `published_date`**，并填入 `reference_quotes` 中的精确 `locator`（如 `t=120.0-185.0`）；任何分支名或自定义字符串都会被服务端直接拦截。

## 4. 提交前 5 项布尔自检门

1. **守门好题零退化**：全部 `anchor_items` 在修改后的流程中仍得出与原高分一致的结论与主依据。
2. **通用可迁移**：未将错题中的具体公司名、单股价格或字面题干写进任何 `.md`。
3. **不制造新胖规则**：修补后未把单条 `[R-*]` 撑成 `> 700` 字或 `>= 3` 个不相关 `【局部例外】` 的大抽屉；必要时用 `splits` 拆出独立兄弟规则。
4. **真溯源零死链**：所有 `new_sources.ref` 均以 `bilibili:` 开头且源自 `valid_source_anchors`，节点变更与 `provenance_patch` 1:1 对齐。
5. **Mermaid 语法合法**：修改后的子图标签含特殊字符均加双引号，无孤立节点。
