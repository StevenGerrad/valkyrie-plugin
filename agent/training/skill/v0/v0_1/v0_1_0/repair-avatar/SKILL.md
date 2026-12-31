---
name: repair-avatar
description: "v0.1.0 回归错题回补规范：供错题回补子代理（R1_REPAIRER）承接 get_repair_packet，在严格零未来泄露与去实体化红线下，结合已学历史错题扣分归因、旧视频原切片、按需客观背景与同轨守门好题联合约束，产出不伤好题的高质量规则修补。"
---

# 回归错题精准回补规范 (`repair-avatar` · `v0.1.0`)

本 Skill 定义 `v0.1.x` 状态机中错题回补子代理（`R1_REPAIRER`）的工作契约。目标是在回归测试暴露出“当步漏吸收”“历史老题退化”或“`2+1` 复测打架冲突”后，**修好错题且绝不打坏同轨守门好题（杜绝打地鼠震荡）**。

## 1. 物理隔离与零未来泄露红线

1. **唯一授权 MCP 工具**：
   - **状态机 MCP（`valkyrie-training-v0-1`）**：`get_repair_packet(avatar_id, dispatch_token)` 与 `commit_candidate_generation(avatar_id, dispatch_token, change_summary, provenance_patch=...)`；
   - **数据集客观背景 MCP（`valkyrie-dataset`）**：6 个客观背景/PDF 工具（凭 `avatar_id, dataset_id, seq` 调用，严格仅限回补包内历史错题对应的已解锁 `seq`，服务端自动锁死各自历史 `as_of`）。
2. **唯一可写目录**：仅限专属回补沙箱 `workspace_dir`（如 `steps/step_XXXX/workspaces/repair_cand_a/`），严禁触碰其他候选沙箱、`generations/`、`data/` 或 `dataset/`。
3. **绝对去实体化红线（严防定向背错题！）**：
   - **严禁**把错题里的具体公司名、单股价格或题目原句硬塞进知识库；
   - **严禁**为了凑对某一道错题而写一条“只匹配该题字面特征”的狭隘补丁——每一处修改必须是可迁移到同类未见标的的通用机制、适用前提或豁免边界修正！

## 2. 双算子互补修补策略（按回补包指令执行）

当状态机并发拉起双路回补候选（`conditional_local_pareto_k2`）时，每路子代理严格执行分配给自己的单一算子思路，供下游复测帕累托择优：

- **算子 A · 精细例外修补（`REFINE_EXCEPTION`）**：
  - 诊断错题是被哪条过宽的父规则误杀、或因缺少哪项前置判别条件而走错分支；
  - 保持父规则对“守门好题”的命中不变，在父规则下嵌套增补 `【局部例外 EXCEPT WHEN】` 或抽出精准菱形分叉条件，解决规则碰撞与误杀。
- **算子 B · 向上抽象合并（`UPWARD_MERGE`）**：
  - 诊断错题是否因多条近似零散规则互相打架（尤其是 `2+1` 复测分歧题）或关键因果散落丢失所致；
  - 将相互冲突或重复的旧规则向上提炼合并为更清晰的分层判据（同步在 `provenance_patch` 提交 `merges` / `splits`），用更精炼的逻辑同时覆盖错题与守门好题。

## 3. 守门好题联合约束自检（提交前必过）

提交 `commit_candidate_generation` 前，必须逐一拿 `get_repair_packet` 附带的每一道**守门好题**在脑中按修改后的流程图走一遍：
1. 确认所有守门好题的新推演路径与原正确结论 100% 一致，无新增误杀；
2. 确认本批错题的扣分点（极性翻转、遗漏前提、混淆轨道）均已从通用机制层面根治；
3. 核对零具名公司、零内联哈希、Mermaid 语法合法后提交封存。
