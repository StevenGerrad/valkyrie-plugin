---
name: repair-avatar
description: "v0.1.2 回归错题精准回补规范：供回补子代理（R1_REPAIRER）按单一互补算子（refine_exception 或 generalize_merge），在去实体化、防过度特化、零未来泄露与合法 bilibili 溯源红线下修补历史错题且保护同轨守门好题。"
---

# 回归错题精准回补规范 (`repair-avatar` · `v0.1.2`)

本规范供 **`R1_REPAIRER`** 执行（双路并发时各分支只执行分配给自己的单一算子，供下游 `REPAIR_VERIFY` 帕累托择优）。

## 1. 权限与物理时间锁边界

| 维度 | 唯一允许范围 | 绝对禁区 |
| --- | --- | --- |
| **状态机 MCP** (`valkyrie-training-v0-1`) | `get_repair_packet`、`commit_candidate_generation` | 禁止调用评测/裁判/管控工具 |
| **客观背景 MCP** (`valkyrie-dataset`) | 6 个时间锁背景/PDF 工具（`as_of <= as_of_cutoff`） | 禁止探测 `> as_of_cutoff` 的未来信息 |
| **本地目录读写** | **读写** 专属回补沙箱 `workspace_dir`；**只读**本 `repair-avatar/` | 禁止读其他分支沙箱、`provenance*.json`、`data/`、`dataset/`、`generations/` |
| **去实体、防过拟合与真溯源** | 提炼带清晰前置作用域的可迁移通用机制 | **严禁硬背公司名/单股价格**；**严禁写出伤及相邻行业的宽泛死禁令**；**严禁杜撰非 `bilibili:` 路径作 `ref`** |

## 2. 错题回补 SOP 决策流

```mermaid
flowchart TD
    R0["1. 调 get_repair_packet<br/>获取 failed_items + anchor_items + valid_source_anchors + repair_operator"] --> R1["2. 定位根因<br/>对照 previous_prediction 与 reference_text/quotes, 查清是战术风控越权、前提漏写还是轨道混淆"]
    R1 --> R2{"3. 按分配算子 repair_operator 择一执行"}
    R2 -- "refine_exception" --> A1["精细例外修补:<br/>保持父规则对守门好题命中不变, 嵌套增补带窄前置子域的【局部例外】或抽出精准菱形分叉"]
    R2 -- "generalize_merge" --> A2["向上抽象合并:<br/>合并打架/重复的零散旧规则 (merges/splits), 抽离清晰分层判据与作用域边界同时覆盖错题与好题"]
    A1 & A2 --> R3["4. 守门好题联合约束演练<br/>拿每道 anchor_items 在脑中按修改后的流程图重走一遍, 确认零误杀且未制造新宽泛禁令"]
    R3 --> R4["5. 通过 5 项布尔自检并调用 commit_candidate_generation"]
```

## 3. 防过度特化与真溯源强规则

- **防过度特化护栏**：新增 `【局部例外】` 或兄弟规则时，**必须显式写明适用的资产类别/子行业前置条件**，严禁为了救一道历史错题把某条窄观察写成会误伤未来未见相邻行业的绝对否定句；
- **溯源锚点强规则**：仅对既有规则润色或合并（`merges`）时，旧节点证据自动保留，无需硬编新 `new_sources`；若需补充 `new_sources`，**必须直接从 `get_repair_packet.valid_source_anchors` 选取对应 `seq` 的真实 `bilibili:<bvid>:<cid>` 与 `published_date`**，并填入 `reference_quotes` 中的精确 `locator`（如 `t=120.0-185.0`）。

## 4. 提交前 5 项布尔自检门

1. **守门好题零退化**：全部 `anchor_items` 在修改后的流程中仍得出与原高分一致的结论与主依据。
2. **通用可迁移且不误伤未见域**：未将具体公司名、单股价格或字面题干写进 `.md`，且新补丁带清晰前置适用子域。
3. **不制造新胖规则**：修补后未把单条 `[R-*]` 撑成 `> 700` 字或 `>= 3` 个不相关 `【局部例外】` 的大抽屉；必要时用 `splits` 拆出独立兄弟规则。
4. **真溯源零死链**：所有 `new_sources.ref` 均以 `bilibili:` 开头且源自 `valid_source_anchors`，节点变更与 `provenance_patch` 1:1 对齐。
5. **Mermaid 语法合法**：修改后的子图标签含特殊字符均加双引号，无孤立节点。
