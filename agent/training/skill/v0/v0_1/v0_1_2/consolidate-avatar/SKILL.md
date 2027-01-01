---
name: consolidate-avatar
description: "v0.1.2 周期睡眠整理规范：供整理子代理（S1_CONSOLIDATOR）脱离新视频干扰，针对 structural_health 真实检出的 fat_rules（>700字）、fat_timeline_windows（>900字）与 oversized_workflows 执行实质性去重瘦身与原子拆解，并在 2+1 同标尺已回归老题验收门下实现零退化重构。"
---

# 知识库周期睡眠整理规范 (`consolidate-avatar` · `v0.1.2`)

本规范供 **`S1_CONSOLIDATOR`** 执行。周期整理相当于代码架构重构：不引入新视频事实，专注实质性压缩双路并集残留冗余、拆瘦超标胖规则、闭合超长开放时间窗与拆分超载中文子流程，使整棵知识树清爽紧凑且**通过 `2+1` 同标尺已回归老题等价验收零退化**（标准补丁示范见 [references/refactoring-examples.md](references/refactoring-examples.md)）。

## 1. 权限边界（0 背景权限、仅重构既有知识）

| 维度 | 唯一允许范围 | 绝对禁区 |
| --- | --- | --- |
| **状态机 MCP** (`valkyrie-training-v0-1`) | `get_consolidation_packet`、`commit_candidate_generation` | 禁止调用评测/裁判/管控工具 |
| **客观背景 MCP** (`valkyrie-dataset`) | **0 权限**（不挂载、不调用） | 严禁调用任何背景/行情/PDF 工具 |
| **本地目录读写** | **读写** 专属整理沙箱 `workspace_dir`；**只读**本 `consolidate-avatar/` | 禁止读 `provenance*.json`、`data/`、`dataset/`、`generations/` |

## 2. 睡眠整理 SOP 决策流

```mermaid
flowchart TD
    C0["1. 调 get_consolidation_packet<br/>读取 structural_health (fat_rules / fat_timeline_windows / oversized_workflows)"] --> C1["2. 优先实质处理 fat_rules (>700字或>=3局部段)<br/>删除同义重复话术或用 splits 拆为职责单一原子 [R-*] (目标单条瘦身 >=25%)"]
    C1 --> C2["3. 处理 fat_timeline_windows (>900字时间窗)<br/>提炼精简冗余日记与个人反面流水账, 确保闭合旧窗与当期快照清晰隔离"]
    C2 --> C3{"4. 检查 oversized_workflows<br/>(>12条规则或>8500字且含>=2子域)"}
    C3 -- "是" --> C4["按业务子域新建直观中文子文件 [W-*-02]<br/>同步更新 SKILL.md 路由表与 [F-MASTER-01] derived_from"]
    C3 -- "否" --> C5["5. 合并同义冗余规则 (merges) + 瘦身 SKILL.md (<4500字)"]
    C4 --> C5
    C5 --> C6["6. 保真复核: 确认未删丢任何定量门槛、前置作用域或【局部例外】 -> 提交封存"]
```

## 3. 实质减重与等价保真铁律

1. **必须实质处理体检单中的超标项**：当 `fat_rules` 或 `fat_timeline_windows` 非空时，严禁只修几处措辞或只改 1 条悬空引用交差——必须对 Top 超标胖规则执行**去同义冗余压缩**或 **`splits` 原子拆解**（目标将超标规则字数压降或拆分至健康带，压缩幅度建议 `>= 25%`）。
2. **只砍废话、绝不砍信号**：下游 `CONSOLIDATION_VERIFY` 会抽取优先命中本次改动规则的已回归老题（默认 `8` 题）按 **`B2` 完全相同的 `2+1` 标尺**复测，只要均分下降或新增失分题就会回滚整次整理；合并或拆瘦时，**必须 100% 完整保留**决定正反极性的「适用前置域」、`【局部例外 EXCEPT WHEN】`、`【豁免/不适用边界】` 与定量门槛。
3. **纯数学公式组豁免**：高度内聚的纯数学推导（如双边除权倒算）不必为了字数机械切碎。
4. **审慎清理僵尸碎片**：仅对已被上位规则 100% 涵盖的重复口号使用 `merges` 或 `deleted_node_ids`；稀缺场景规则（如破产重整、极端宏观）一律保留。

## 4. 提交前 5 项布尔自检门

1. **实质结构瘦身**：已实质性处理体检单中列出的 Top `fat_rules` / `fat_timeline_windows` / `oversized_workflows`，整库总字数净减少或胖规则数量明显下降。
2. **保真无损**：每条拆分/压缩后的规则仍完整保留原规则的适用前置域、核心前提、次要因果与豁免边界。
3. **补丁 1:1 完整**：所有 `splits`、`merges`、`deleted_node_ids` 及新建 `[W-*]` / 更新 `[F-MASTER-01]` 均已在 `provenance_patch` 完整声明（不需伪造 `new_sources`）。
4. **纯净合规**：零具名公司名、零单股价格、零 `[bilibili:...]` 行内串。
5. **Mermaid 合法**：`SKILL.md` 与全部子流程 Mermaid 节点双引号闭合、路由表与磁盘中文文件名 1:1 对应。
