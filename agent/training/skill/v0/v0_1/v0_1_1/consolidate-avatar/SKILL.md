---
name: consolidate-avatar
description: "v0.1.1 周期睡眠整理规范：供整理子代理（S1_CONSOLIDATOR）脱离新视频干扰，依据 structural_health（fat_rules 与 oversized_workflows）拆瘦胖规则、自然分裂超载中文子流程、精简首页 SKILL.md，并在已回归老题等价验收门下实现零退化重构。"
---

# 知识库周期睡眠整理规范 (`consolidate-avatar` · `v0.1.1`)

本规范供 **`S1_CONSOLIDATOR`** 执行。周期整理相当于代码架构重构：不引入新视频事实，专注消除胖规则抽屉、按业务子域拆分超载中文子流程与清理冲突冗余，使整棵知识树清爽紧凑且**通过关联已回归老题等价验收零退化**（拆规则与新建中文子流程的标准补丁示范见 [references/refactoring-examples.md](references/refactoring-examples.md)）。

## 1. 权限边界（0 背景权限、仅重构既有知识）

| 维度 | 唯一允许范围 | 绝对禁区 |
| --- | --- | --- |
| **状态机 MCP** (`valkyrie-training-v0-1`) | `get_consolidation_packet`、`commit_candidate_generation` | 禁止调用评测/裁判/管控工具 |
| **客观背景 MCP** (`valkyrie-dataset`) | **0 权限**（不挂载、不调用） | 严禁调用任何背景/行情/PDF 工具 |
| **本地目录读写** | **读写** 专属整理沙箱 `workspace_dir`；**只读**本 `consolidate-avatar/` | 禁止读 `provenance*.json`、`data/`、`dataset/`、`generations/` |

## 2. 睡眠整理 SOP 决策流

```mermaid
flowchart TD
    C0["1. 调 get_consolidation_packet<br/>读取 structural_health (fat_rules / oversized_workflows) 与节点摘要"] --> C1["2. 优先拆解 fat_rules (>700字或>=3局部段)<br/>用 splits 将混杂的多阶段机制拆为独立原子 [R-*] + Mermaid 菱形"]
    C1 --> C2{"3. 检查 oversized_workflows<br/>(>12条规则或>8500字且含>=2子域)"}
    C2 -- "是" --> C3["按业务子域新建直观中文子文件 [W-*-02]<br/>同步更新 SKILL.md 路由表与 [F-MASTER-01] derived_from"]
    C2 -- "否" --> C4["4. 合并同义冗余规则 (merges) + 瘦身 SKILL.md (<4500字)"]
    C3 --> C4
    C4 --> C5["5. 保真复核: 确认未删丢任何【局部例外】或关键因果门槛 -> 提交封存"]
```

## 3. 等价保真铁律（防验收门回滚）

1. **只改结构、不砍信号**：下游 `CONSOLIDATION_VERIFY` 会优先抽取引用过本次改动规则的已回归老题（默认 `8` 题）按 `B2` 同标尺复测，只要均分下降或新增失分题就会回滚整次整理。
2. **严禁删掉边界条件与次要因果**：合并或拆瘦时，**必须完整保留**决定正反极性的 `【局部例外 EXCEPT WHEN】`、`【豁免/不适用边界】` 与定量门槛（如时间窗口、换手率、估值安全垫）。
3. **纯数学公式组豁免**：高度内聚的纯数学推导（如双边除权倒算）不必为了字数机械切碎。
4. **审慎清理僵尸碎片**：仅对已被上位规则 100% 涵盖的重复口号使用 `merges` 或 `deleted_node_ids`；稀缺场景规则（如破产重整、极端宏观）一律保留。

## 4. 提交前 5 项布尔自检门

1. **实质结构改善**：已实质性处理体检单中的 `fat_rules` 或 `oversized_workflows`（非仅改几句首页简介）。
2. **保真无损**：每条拆分/合并后的规则仍完整保留原规则的核心前提、次要因果与豁免边界。
3. **补丁 1:1 完整**：所有 `splits`、`merges`、`deleted_node_ids` 及新建 `[W-*]` / 更新 `[F-MASTER-01]` 均已在 `provenance_patch` 完整声明（不需伪造 `new_sources`）。
4. **纯净合规**：零具名公司名、零单股价格、零 `[bilibili:...]` 行内串。
5. **Mermaid 合法**：`SKILL.md` 与全部子流程 Mermaid 节点双引号闭合、路由表与磁盘中文文件名 1:1 对应。
