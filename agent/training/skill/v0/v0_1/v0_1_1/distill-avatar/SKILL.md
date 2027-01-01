---
name: distill-avatar
description: "v0.1.1 增量知识提炼与架构统稿规范：供单架构师（B1_TRAINER）融合上游多路异构提炼笔记（extraction_notes）与三层软粒度体检单（structural_health），在专属沙箱内执行四选一更新、胖规则拆解与中文子流程自然分裂，并以冷热双层溯源原子封存。"
---

# 数字人增量知识统稿规范 (`distill-avatar` · `v0.1.1`)

本规范供单架构师 **`B1_TRAINER`** 执行（上游只读提炼员 `B1_EXTRACTOR` 契约见 [references/extractor-contract.md](references/extractor-contract.md)；拆规则与新建中文子流程的标准范例见 [references/refactoring-examples.md](references/refactoring-examples.md)）。

## 1. 权限与物理时间锁边界

| 维度 | 唯一允许范围 | 绝对禁区 |
| --- | --- | --- |
| **状态机 MCP** (`valkyrie-training-v0-1`) | `get_training_info`、`commit_candidate_generation` | 禁止调用评测/裁判/管控工具 |
| **客观背景 MCP** (`valkyrie-dataset`) | 6 个时间锁背景/PDF 工具（`as_of <= as_of_cutoff`） | 禁止探测 `> as_of_cutoff` 的未来信息 |
| **本地目录读写** | **读写** `workspace_dir`；**只读**本 `distill-avatar/` | 禁止读 `provenance*.json`、`data/`、`dataset/`、`generations/` |
| **正文纯净红线** | 纯通用投研机制、条件边界与可渲染 Mermaid 图 | **严禁具体公司名、股票代码、私账金额、行内 `[bilibili:...]` 串** |

## 2. 架构师统稿 SOP 决策流

```mermaid
flowchart TD
    S0["1. 调 get_training_info<br/>获取当步正文 + extraction_notes + structural_health"] --> S1["2. 交叉审阅多路提炼笔记<br/>重点吸收次要因果链与豁免前提, 按需查客观背景核实"]
    S1 --> S2{"3. 对每条候选知识点执行四选一<br/>(对照同轨既有规则)"}
    S2 -- "既有规则已全覆盖" --> A1["仅补溯源: provenance_patch.upserts 追加 new_sources + claim_note"]
    S2 -- "同源同构可精炼" --> A2["向上合并: 提炼并入原规则 (必要时 merges 合并冗余旧节点)"]
    S2 -- "窄场景例外且原规则例外 <= 2 条" --> A3["挂接嵌套例外: 在父规则下缩进写【局部例外 EXCEPT WHEN】"]
    S2 -- "独立新机制 或 原规则已臃肿" --> A4["新增原子 [R-*] 或用 splits 拆分胖规则, 同步补 Mermaid 菱形分叉"]
    A1 & A2 & A3 & A4 --> S3{"4. 检查 structural_health 软信号<br/>(fat_rules / oversized_workflows)"}
    S3 -- "命中胖规则或超载子流程" --> S4["按 refactoring-examples.md 拆瘦规则或拆出新中文子流程 [W-*-02]"]
    S3 -- "结构健康" --> S5["5. 执行提交前 5 项自检并调用 commit_candidate_generation"]
    S4 --> S5
```

## 3. 三层认知粒度软水位（结构健康指南，非机械硬红线）

1. **L1 总纲 `SKILL.md`（`2,000 ~ 4,500` 字）**：只保留跨周期哲学、主干三轨解耦图 `[F-MASTER-01]` 与**一级浅层**中文子流程路由表（不建深层子目录；随知识增长可自然裂变至 `8 ~ 20` 个直观中文子文件）。
2. **L2 中文子流程 `references/<中文子流程>.md`（`5 ~ 12` 条规则 / `3,000 ~ 8,500` 字 / Mermaid `<= 15` 节点）**：
   - 当 `structural_health.oversized_workflows` 高亮某非时间窗文件且已自然分化出 `>= 2` 个独立业务子域时，果断按业务语义拆出新中文文件并新建 `[W-*-02]`（引擎原生支持任意中文文件名，详见 [refactoring-examples.md](references/refactoring-examples.md)）；
   - 时间窗文件超 `10,000` 字时按起止日期分卷，绝不回溯篡改旧闭合时间窗。
3. **L3 原子规则 `[R-*]`（主干 `150 ~ 350` 字，总长建议 `<= 700` 字，同触发器下 `【局部例外】<= 2` 条）**：
   - 一事一节点，拒绝把不同阶段/指标机制全塞进同一条老规则的“备注抽屉”（高度内聚的纯数学公式组如双边除权倒算可豁免保留）；
   - 保持三轨（事件 `[W-EVT-*]` / 估值底仓 `[W-VAL-*]` / 短线形态 `[W-TRD-*]`）终点严格解耦，防守规则必写 `【豁免/不适用边界】`；纯常识口号无博主独特门槛时不单立新规则。

## 4. 提交前 5 项布尔自检门（全过再调 `commit_candidate_generation`）

1. **去实体与零哈希**：所有 `.md` 无具体公司名、股票代码、单股绝对价与 `[bilibili:...]` 行内串。
2. **节点 1:1 对齐**：所有新增/改名/拆分/合并/删除的 `[F-*]` / `[W-*]` / `[R-*]` 均已在 `provenance_patch` 完整声明，且每条 `new_sources.ref` 均为合法 `bilibili:<bvid>:<cid>` 并附 `<= 30` 字 `claim_note`。
3. **次要因果链留存**：对照上游 `extraction_notes.causal_chains`，确认博主强调的次要推理前提与边界豁免均已保留，未过度压缩丢失采分点。
4. **反胖规则抽屉**：本步未把 `>= 3` 个不相关子机制硬塞进同一条 `[R-*]`；已针对 `fat_rules` / `oversized_workflows` 做出合理拆解或确认暂不需拆。
5. **Mermaid 语法合法**：`SKILL.md` 及各子流程 Mermaid 图标签含括号/冒号均已加双引号，新增子流程 `[W-*]` 已同步挂入 `[F-MASTER-01]` 与路由表。
