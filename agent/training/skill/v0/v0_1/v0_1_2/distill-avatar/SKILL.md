---
name: distill-avatar
description: "v0.1.2 增量知识精炼与架构统稿规范：供单架构师（B1_TRAINER）以交集主干法融合上游高速异构提炼笔记（extraction_notes），依真实结构体检单（fat_rules / fat_timeline_windows / oversized_workflows）锁死适用前置域、闭合超长开放时间窗并杜绝双笔记无脑并集膨胀。"
---

# 数字人增量知识统稿规范 (`distill-avatar` · `v0.1.2`)

本规范供单架构师 **`B1_TRAINER`** 执行（上游只读提炼员 `B1_EXTRACTOR` 契约见 [references/extractor-contract.md](references/extractor-contract.md)；拆规则与新建中文子流程的标准范例见 [references/refactoring-examples.md](references/refactoring-examples.md)）。

## 1. 权限与物理时间锁边界

| 维度 | 唯一允许范围 | 绝对禁区 |
| --- | --- | --- |
| **状态机 MCP** (`valkyrie-training-v0-1`) | `get_training_info`、`commit_candidate_generation` | 禁止调用评测/裁判/管控工具 |
| **客观背景 MCP** (`valkyrie-dataset`) | 6 个时间锁背景/PDF 工具（`as_of <= as_of_cutoff`） | 禁止探测 `> as_of_cutoff` 的未来信息 |
| **本地目录读写** | **读写** `workspace_dir`；**只读**本 `distill-avatar/` | 禁止读 `provenance*.json`、`data/`、`dataset/`、`generations/` |
| **正文纯净红线** | 纯通用投研机制、前置作用域边界与可渲染 Mermaid 图 | **严禁具体公司名、股票代码、私账金额、行内 `[bilibili:...]` 串** |

## 2. 架构师“交集主干 + 作用域守卫”统稿 SOP 决策流

```mermaid
flowchart TD
    S0["1. 调 get_training_info<br/>获取当步正文 + extraction_notes + structural_health"] --> S1["2. 交集主干融合双路笔记<br/>两路共识立主干, 单路独有回查当步原文验真后精炼吸纳, 严禁同义并集拼接"]
    S1 --> S2{"3. 对每条候选知识点执行四选一<br/>(必须锁死适用资产/场景前置域)"}
    S2 -- "既有规则已全覆盖" --> A1["仅补溯源: provenance_patch.upserts 追加 new_sources + claim_note"]
    S2 -- "同源同构可精炼" --> A2["向上合并: 提炼并入原规则并去重压缩 (必要时 merges 合并冗余旧节点)"]
    S2 -- "窄场景例外且原规则例外 <= 2 条" --> A3["挂接嵌套例外: 在父规则下缩进写【局部例外 EXCEPT WHEN】并写明窄子域"]
    S2 -- "独立新机制 或 原规则已超 700 字" --> A4["新增原子 [R-*] 或用 splits 拆分胖规则, 同步补 Mermaid 菱形分叉"]
    A1 & A2 & A3 & A4 --> S3{"4. 核查 structural_health 三类软预警<br/>(fat_rules / fat_timeline_windows / oversized_workflows)"}
    S3 -- "命中胖规则/超长时间窗/超载子流程" --> S4["拆瘦胖规则、闭合超 900 字旧时间窗或按子域拆新中文文件 [W-*-02]"]
    S3 -- "结构健康" --> S5["5. 通过提交前 5 项布尔自检 -> 调 commit_candidate_generation"]
    S4 --> S5
```

## 3. 四条产物防膨胀与前向泛化铁律（软体检指引，非机械硬红线）

1. **交集立主干、严禁双笔记无脑并集拼接**：两路 `extraction_notes` 表达同一机制时，**只写一份凝练精准的判据**，严禁把两份笔记的同义解释与免责声明全部粘进同一条规则导致单条动辄 `1,000+` 字。
2. **显式前置作用域守卫（Scope Pre-condition）**：每条 L3 `[R-*]` 的「适用条件」必须锁死适用的商业模式/资产类别/周期阶段——**严禁把单一子行业的个案观察（例如“高趋同龙头同链条不分散”）写成无前置限制的跨行业死禁令**，防止在前向未见相邻行业（如单部爆款方差大的影视篮子）上误杀！
3. **时间窗快照与历史封存隔离（`fat_timeline_windows` 治理）**：`市场阶段与周期环境.md` 中每条 `[R-MKT-*]` 一般只覆盖 `2 ~ 3` 期且建议 **`<= 900` 字**；一旦市场阶段切换或触及 `fat_timeline_windows` 软预警，**立刻闭合旧窗口（只读封存、严禁往旧条目尾巴继续续写多期日记）**并新开精炼的当期生效窗口（`<= 500` 字核心攻守定调）；博主自述高集中度违规重仓（如重仓单一 ST）一律缩为单行反面警示，不混入普适主线建议。
4. **三层认知粒度软水位**：L1 `SKILL.md`（`2,000 ~ 4,500` 字）；L2 中文子流程（`5 ~ 12` 条规则 / `3,000 ~ 8,500` 字 / Mermaid `<= 15` 节点，自然分化出子域即拆新中文文件 `[W-*-02]`）；L3 原子规则（主干 `150 ~ 350` 字，总长建议 `<= 700` 字，同触发器 `【局部例外】<= 2` 条；纯数学公式组如双边除权倒算可豁免保留）。

## 4. 提交前 5 项布尔自检门（全过再调 `commit_candidate_generation`）

1. **去实体与零哈希**：所有 `.md` 无具体公司名、股票代码、单股绝对价与 `[bilibili:...]` 行内串。
2. **节点 1:1 对齐**：所有新增/改名/拆分/合并/删除的 `[F-*]` / `[W-*]` / `[R-*]` 均已在 `provenance_patch` 完整声明，每条 `new_sources.ref` 均为合法 `bilibili:<bvid>:<cid>` 并附 `<= 30` 字 `claim_note`。
3. **交集精炼与作用域清晰**：未对双路笔记做同义堆砌；新增/修改规则均已写明适用前置域与三轨解耦边界，未保留无前置限制的一刀切死禁令。
4. **响应三类软体检单**：已审视 `fat_rules`、`fat_timeline_windows` 与 `oversized_workflows`，对超长开放时间窗及时闭合，对明显臃肿胖规则做出精炼或 `splits` 拆分。
5. **Mermaid 语法合法**：`SKILL.md` 及各子流程 Mermaid 节点标签含括号/冒号均已加双引号，新增 `[W-*]` 已同步挂入 `[F-MASTER-01]` 与路由表。
