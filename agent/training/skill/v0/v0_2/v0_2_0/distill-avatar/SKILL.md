---
name: distill-avatar
description: "v0.2.0 通用宏观步脱敏蒸馏与架构统稿规范（完全去博主化）：供单架构师（B1_TRAINER）结合博主专属教授参考目录（professor_catalog_path）与分片 Map-Reduce 提炼笔记，按需点亮标准模块、分离 A/B 双区、将软定性槽位硬化为可计算条件，并通过准标识符与日期戳防泄露门禁。"
---

# 数字人通用宏观步蒸馏与架构统稿规范 (`distill-avatar` · `v0.2.0`)

本规范供单架构师 **`B1_TRAINER`** 执行，完全独立于具体博主与行业（上游只读分片提炼员 `B1_EXTRACTOR` 契约见 [references/extractor-contract.md](references/extractor-contract.md)；拆合与硬阈值改写范例见 [references/refactoring-examples.md](references/refactoring-examples.md)）。

## 1. 权限与物理防泄露边界

| 维度 | 唯一允许范围 | 绝对禁区 |
| --- | --- | --- |
| **状态机 MCP** (`valkyrie-training-v0-2`) | `get_training_info`、`commit_candidate_generation` | 禁止调用评测/裁判/管控工具 |
| **客观背景 MCP** (`valkyrie-dataset`) | 仅当令牌下发有效 `as_of_cutoff` 时可用（`as_of <= as_of_cutoff`） | `as_of_cutoff` 为空（脱敏模式）时禁止调用；严禁越界查询未来 |
| **本地目录读写** | **读写** `workspace_dir`；**只读**本 `distill-avatar/` 与 `professor_catalog_path` | 禁止读 `provenance*.json`、`data/`、`dataset/`、`generations/` |
| **正文防泄露红线** | 纯跨周期通用机制、硬可计算条件与可渲染 Mermaid 图 | **严禁具体实体/公司名、代码、任何日历年份或 `YYYY-MM-DD` 日期戳、行内 `[bilibili:...]` 串及个股唯一准标识符指纹** |

## 2. 架构师“教授菜单点亮 + 脱敏交集统稿” SOP 决策流

```mermaid
flowchart TD
    S0["1. 调 get_training_info 获取当步分片提炼笔记 extraction_notes、professor_catalog_path 与 structural_health"] --> S1["2. 只读 professor_catalog_path，掌握一级院系轨与按需点亮二级专业菜单"]
    S1 --> S2["3. 交集主干融合各分片笔记：高频共性机制立主干，偶发单期碎话不入库"]
    S2 --> S3{"4. 按 A/B 双区与菜单归口"}
    S3 -- "当期环境状态更新" --> BZONE["覆写 B 区 regime_state.md (严格无日期、仅留最新 1 份状态向量)"]
    S3 -- "通用规则归入已有文件" --> A1["向上合并或挂接局部例外 (同规则 EXCEPT WHEN <= 2 层)"]
    S3 -- "命中教授菜单未激活专业" --> A2["按教授菜单标准文件名一键点亮新建 .md，并同步挂入 SKILL.md 与主干图"]
    S3 -- "连续 >=2 宏观步超纲独特机制" --> A3["行使 15%-20% 弹性自治权，说明排他边界后新建独立中文模块"]
    BZONE & A1 & A2 & A3 --> S4["5. 硬阈值化自检 + 零日期/零指纹自检 -> 调 commit_candidate_generation"]
```

## 3. 五条核心质量与防泄露硬化铁律

1. **零空模板冷启动与轻耦合遵循教授参考菜单（按需点亮，严禁空文件）**：冷启动首步（`workspace_dir` 初始仅含空 `references/provenance*.json`，无任何预置 `.md`）时，先读 `professor_catalog_path` 掌握目标产物总架构与推荐专业模块目录，从零创建顶层 `SKILL.md`（含 YAML frontmatter、主干 Mermaid `flowchart TD` `[F-MASTER-01]`、已激活模块路由表与跨轨裁决优先级）、B 区无日期 `regime_state.md`，以及**仅限本步确实提炼出有效规则的 `references/<标准模块名>.md`**（严禁预先创建尚无规则支撑的空占位 `.md`）；后续步骤命中未激活模块时直接按标准名一键新建点亮，仅在确实超纲时行使 `15%~20%` 自治扩展权。
2. **A/B 双区严格物理隔离**：跨周期通用心法（A 区 `SKILL.md` + `references/*.md`）严禁出现任何日历年份与日期；当期环境状态（B 区 `regime_state.md`）每步覆写最新无日期客观状态向量，严禁堆积历史日期日记。
3. **软定性槽位必须尽量硬化为可核验条件**：杜绝“基本面是否实质恶化”“政策是否动摇根基”等任由执行期底座记忆自由发挥的橡皮泥词；尽量绑定可观测的量化区间、比例门槛或显式逐项核验清单。
4. **反过拟合复杂度预算**：单条 L3 原子规则建议 `150 ~ 350` 字（软预警 `700` 字），同触发器 `【局部例外 EXCEPT WHEN】<= 2` 条；遵循交集精炼，绝不为单条偶发特例堆叠冗长补丁树。
5. **脱敏模式下的溯源登记**：当 `get_training_info` 启用了脱敏策略（`published_at` 显示为相对锚如 `[当期T]`）时，在 `provenance_patch` 中直接填写资料单元提供的合法 `bilibili:<bvid>:<cid>` 引用即可，`date` 可填相对锚或留空，**服务端会在落盘 `provenance.json` 时自动回填真实规范日期**，切勿猜测历史日历年份。

## 4. 提交前 5 项布尔自检门（全过再调 `commit_candidate_generation`）

1. **零实体、零日期、零指纹**：全文无具体公司/实体名、无 5/6 位证券代码、无 `20XX` 年份或 `YYYY-MM-DD`、无独有绰号或唯一奇异比例指纹、无行内 `[bilibili:...]` 串。
2. **节点 1:1 对齐与方括号标题格式**：所有新增/拆分/合并/删除的 `[F-*]` / `[W-*]` / `[R-*]` 必须在 Markdown 标题中以**英文方括号**显式定义（如 `## [F-MASTER-01] ...`、`# [W-VAL-01] ...`、`### [R-VAL-01] ...`），在 `provenance_patch` 中完整声明 `F -> W -> R -> new_sources` 血缘链且每条 `new_sources.ref` 均为合法 `bilibili:<bvid>:<cid>`；严禁手工编辑 `references/provenance*.json`。
3. **菜单对齐与 A/B 隔离**：新增子文件已同步挂入 `SKILL.md` 路由表与 `[F-MASTER-01]`；`regime_state.md` 仅含当期无日期状态向量。
4. **硬条件与粒度健康**：关键分流判据已尽量量化或清单化；已响应 `structural_health` 软预警。
5. **Mermaid 语法合法**：所有含括号/冒号的节点标签均已加双引号。
