---
name: review-experiment
description: 对数字人滚动训练与盲测实验执行全链路独立量化复盘、跨版本硬对比、底层思考草稿与血缘溯源体检，并基于复盘病灶开展业界饱和调研与下一代版本迭代规划。适用于单次实验结束（COMPLETED 或熔断停批）后的深度分析归档，以及规划下一代 vX.Y.Z 迭代方案。
---

# 实验复盘与迭代规划 (`review-experiment`)

本 Skill 定义数字人实验闭环中**“实验结束之后 → 下一代开工之前”**的标准化研发方法论，采用无状态服务设计（不绑定特定博主、数据集或状态机小版本，跨 `0.0.x` / `0.1.x` / `1.0.x` 通用），内含两个既可独立调用又可端到端串联的子流程：

- **阶段 1 · 实验全链路复盘分析**（详见 [实验复盘细则](references/analysis-protocol.md)）：面向已完成或熔断的实验，以脚本硬统计 + 逐节点流程剖析 + 底层 `thinking` 思考草稿取证 + 溯源校验，按当次实验所属状态机版本归档至 `agent/training/docs/v<X>_<Y>_x/experiment/`（如 `v0_0_x`）。
- **阶段 2 · 业界调研与下一代迭代规划**（详见 [迭代规划细则](references/iteration-planning.md)）：以阶段 1 暴露的 Top 级病灶为靶点，先开展业界论文/开源方案饱和调研，再按三段式版本号与架构整洁规范产出可审阅规划文档，按目标发布版本归档至 `agent/training/docs/v<X>_<Y>_x/release/`（如规划 `v0.1.0` 时落盘至 `v0_1_x/release/`）。

## 1. 无状态入参与执行角色分工

调用本 Skill 时，从用户请求或工作区中确认以下参数（绝不将某次实验状态写入 `../../../skill`）：

| 参数 | 说明 |
| --- | --- |
| `avatar_slug` | 数字人目录名（如 `shi_shi_jiu_cai`） |
| `dataset_id` | 冻结数据集标识（如 `common_dataset`） |
| `experiment_id` | 待复盘的目标实验 ID（如 `exp-v0_0_5-s18-261226-200113`） |
| `baseline_experiment_id` | 可选，用于跨代同口径对照的上一代基线实验 ID |
| `target_version` | 阶段 2 规划的目标版本号（如 `v0.1.0`） |

- **上帝视角模型分工**：实验执行（`train-avatar`）使用可用生产档模型检验“普通可用模型能否驾驭知识”；而**本 Skill 的复盘分析与迭代规划应由当前最强的全局推理模型执行**，站在全局上帝视角审视整条链路。

## 2. 六条不可突破的硬红线

1. **脚本硬统计优先，严禁拍脑袋估占比**：任何得分均值、采分点命中率、知识增长斜率、抽样覆盖率、溯源对齐率与失分占比，必须先运行随附确定性脚本 `scripts/analyze_experiment.py` 取得可复现底表，再由模型逐类复核，严禁凭印象编造百分比。
2. **既独立体检，又跨代对照，且如实剥离混杂变量**：哪怕与上一代改动很小，也必须先独立做完当前实验的完整 6 节点体检，再做跨代硬对比；若本次实验并非单变量改动（例如同时调了提示词、升了模型档位、改了策略或加了正反示范），**必须显式拆开说明各因素贡献**，严禁把全部提分笼统归功于提示词。
3. **说人话 + 端到端真实 Case + 可点击链接**：禁止堆砌自造晦涩黑话；涉及专业统计/算法概念（如高斯下界、蒙特卡洛、对数扩样）时必须用大白话加直观算例解释；每个核心病灶必须给出至少 1 个**端到端真实 Case**（原始题面/语料 → 知识库正文 → 子代理真实 `thinking` 草稿 → 答卷与裁判扣分 `rationale`），且全部文件引用使用可点击 `file:///` 链接。
4. **工程状态机与提示词软流程并重**：不仅排查状态机工程节点（分片、抽样、门禁、持久化），必须同步排查各节点提示词内部驱动的“软流程”（蒸馏软流程、作答推演软流程、裁判软流程）。
5. **问题驱动的业界饱和调研（Research-First）**：进入阶段 2 规划前，针对核心瓶颈必须调用 `search_web` 调研业界论文、主流框架或开源项目实践，给出多方案对比与选型理由，拒绝闭门造车。
6. **规划与实施严格隔离（审批门与准出红线）**：阶段 2 只产出规划文档并归档至 `agent/training/docs/v<X>_<Y>_x/release/`；**未经用户明确批准，严禁动手改代码、新建 `agent/training/skill/` 版本目录或启动新实验**。代码落地后、启动正式实验前，须按 [数字人训练实验规范](../train-lab-standard/SKILL.md) 通过红队防泄露与低成本冒烟准出。

## 3. 两阶段标准执行工作流

### 阶段 1：实验全链路复盘分析
1. **一键运行确定性统计脚本**（只读，不修改任何实验产物）：
   ```powershell
   .venv\Scripts\python.exe -B agent/skill/review-experiment/scripts/analyze_experiment.py `
     --avatar-slug <slug> `
     --dataset-id <dataset_id> `
     --experiment-id <experiment_id> `
     [--baseline-experiment-id <baseline_experiment_id>] `
     [--top-cases 15] `
     [--check-thinking]
   ```
2. **按 [实验复盘细则](references/analysis-protocol.md) 完成 6 节点深度体检**：
   - 核查成绩单含金量（老标的 vs 全新未见标的泛化、同题学前 vs 学后修复率与反向污染率）；
   - 读取最终代际 `SKILL.md` 及专题文件抽查知识结构健康度（是否线性膨胀、是否只增不合、是否存在假分层大筐）；
   - 通过 `subagent_audit.jsonl` 定位代表性正反 Case 对应的 `transcript_full.jsonl`，提取真实 `thinking` 思考片段；
   - 完成全量失分点互斥归因与冷热溯源 100% 校验。
3. **归档复盘报告**：按当次实验所属状态机版本（下划线目录 `v<X>_<Y>_x`）写入 `agent/training/docs/v<X>_<Y>_x/experiment/<YYMMDD>_<简洁中文主题含vX.Y.Z>.md`，并在对话中给出简洁清晰的核心结论摘要与可点击文件链接。

### 阶段 2：业界调研与下一代迭代规划
1. **锁定 Top 级改造靶点**：直接承接阶段 1 复盘报告中的量化失分占比与架构硬墙，明确“本次要打掉哪几个靶点、明确不管哪几个边界外问题”。
2. **按 [迭代规划细则](references/iteration-planning.md) 开展调研与方案设计**：
   - 对核心问题做业界方案调研并列出 2~3 套备选方案对比；
   - 确定 `vX.Y.Z` 版本定级、物理目录（下划线 `_`）与代码多态留存位置（`impl/v<X>_<Y>_x/`）；
   - 过一遍五项设计必查清单（靶点闭环、不滥设机械硬红线、超参可配置化、范围划界、`dev-standard` 契约对齐）。
3. **归档规划并等待审批**：按目标发布版本（下划线目录 `v<X>_<Y>_x`）写入 `agent/training/docs/v<X>_<Y>_x/release/<YYMMDD>_<简洁中文主题含vX.Y.Z>.md`，等待用户审阅确认后再进入工程实现与 `train-avatar` 阶段 0 实验计划。

## 4. 跨 Skill 交接协议

- **上游输入**：承接 [数字人滚动训练与隔离编排](../train-avatar/SKILL.md) 产出的持久化实验目录 `training/<slug>/<experiment_id>/` 与 [场景稿与判断数据集制作](../../../ingestion/skill/organize-dataset/SKILL.md) 冻结的 `dataset/<slug>/<dataset_id>.json`。
- **下游输出**：
  - 复盘报告按实验版本落盘 `agent/training/docs/v<X>_<Y>_x/experiment/`，作为历史实验经验底座；
  - 经用户批准的迭代规划按目标版本落盘 `agent/training/docs/v<X>_<Y>_x/release/`；涉及代码改造时联动个人代码规范 `dev-standard`，完成后交回 [train-avatar](../train-avatar/SKILL.md) 执行阶段 0 超参审核与下一轮实验。
