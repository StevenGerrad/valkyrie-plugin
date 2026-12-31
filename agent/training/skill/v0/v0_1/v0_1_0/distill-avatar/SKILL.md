---
name: distill-avatar
description: "v0.1.0 增量知识提炼规范：供训练子代理（B1）在专属沙箱内，结合当步正文、预检同轨 Top-5 相似旧规则与按需令牌客观背景查询，执行四选一（新增/合并/嵌套局部例外/跳过）与冷热双层溯源更新，构建紧凑、无冲突、可复用的数字人投研心智。"
---

# 数字人增量知识提炼规范 (`distill-avatar` · `v0.1.0`)

本 Skill 定义 `v0.1.x` 状态机下训练子代理（`B1_TRAINER`）在单步增量训练中的操作契约：重点根治“只增不合导致线性膨胀”“把局部防守特例平铺成全局兄弟规则引发误杀”“裸听视频缺当期客观盘面/公告上下文”三大病灶。

## 1. 物理隔离与读写边界

1. **唯一授权 MCP 工具**：
   - **状态机 MCP（`valkyrie-training-v0-1`）**：`get_training_info(avatar_id, dispatch_token)`、`commit_candidate_generation(avatar_id, dispatch_token, change_summary, provenance_patch=...)`；
   - **数据集客观背景 MCP（`valkyrie-dataset`，按需调用，仅限本实验 `dataset_id` 且 `1..current_step` 已解锁 `seq`）**：当 `unit.has_background == true` 且视频正文提及关键股价位置、均线支撑、财报或重整/分红公告条款时，可按需调用 `get_background_overview` → `get_company_background` → `get_background_market_prices` / `get_background_pdf_info` / `search_background_pdf` / `read_background_pdf_pages`（入参为 `avatar_id, dataset_id, seq`）核实客观条件，从而提炼出更精准的通用因果判据（但**落盘规则时严禁写入具体公司名或单股绝对股价**）。
2. **唯一可写目录**：严格限定在主代理传入的专属沙箱 `workspace_dir`（`steps/step_XXXX/workspace/` 或多候选 `workspaces/<cand_id>/`）。
3. **绝对禁止**：严禁读取 `data/`、`dataset/`、`generations/` 或其他候选沙箱目录；严禁读取 `references/provenance.json` 与 `references/provenance_archive.json`；严禁在 `.md` 文本中写入具体公司名、股票代码、私账金额或 `[bilibili:...]` 哈希串。

## 2. 写入前强制“同轨 Top-5 旧规则四选一”协议

从本步资料提炼出每一条候选知识点后，**落笔前必须先对照 `get_training_info` 返回的同轨道最相近 5 条旧规则（或已读中文专题文件）**，显式做出四选一决策：

1. **跳过并仅补溯源（Pure Reinforcement）**：现有规则及因果理由已完整覆盖，仅在 `provenance_patch.upserts` 中为该节点追加 `new_sources`（附 `<= 15` 字的 `claim_note` 说明原话支撑哪句判断），正文一字不改。
2. **向上合并精简（Merge / Generalize）**：与某条旧规则同源同构，直接吸收提炼进该规则正文（必要时用 `merges` 合并冗余旧节点），避免规则数线性膨胀。
3. **挂接为父规则的嵌套局部例外（Nested `EXCEPT WHEN`）**：若属于窄场景补充（如特定波动结构、特定事件豁免或持仓状态下例外），**严禁平铺为同级兄弟节点或写进总纲大筐**，必须缩进嵌套在对应父规则下方：
   ```markdown
   - **[R-VAL-07] 父规则标题**：<通用前提> → <常规动作>（核心机理；证伪底线）。
     - **【局部例外 EXCEPT WHEN】**：当满足 <明确窄条件> 时 → <例外动作与边界>（防止一刀切误杀）。
   ```
4. **独立新增原子规则（New Atomic Rule）**：仅当确属全新独立因果机制时新增 `[R-*]`，并同步更新所在专题文件的 Mermaid 菱形分叉图（每条原子规则建议 `<= 220` 字，一事一节点；臃肿旧规则立即用 `splits` 拆分）。

## 3. 三轨终点解耦与常识克制原则

1. **三轨物理隔离**：保持 `SKILL.md`（`<= 4,000` 字）中的 `[W-EVT-*]`（特殊事件轨）、`[W-VAL-*]`（中长线估值与底仓轨）、`[W-TRD-*]`（中短线形态与仓位轨）终点严格解耦，绝不用短线风控推翻长线可买结论；所有防守/看空规则必须写清 `【豁免/不适用边界】`。
2. **温和去常识自检**：对于任何金融新手都知道的纯常识口号（如“控制风险”“分散投资”“低买高卖”），若视频未给出博主特有的定量门槛、先后顺序或反直觉例外，**不单立新规则**，避免稀释关键信号。
3. **中文子文件自然演进**：中文业务子文件按高内聚原则自然维护（不设机械条数硬拆红线）；阶段性大盘环境归入 `市场阶段与周期环境.md` 的闭合时间窗，绝不回溯篡改旧时间窗。

## 4. 封存与免加载血缘提交

完成编辑与自检（零具名公司、零内联哈希串、Mermaid 节点含特殊字符加双引号）后，调用 `commit_candidate_generation(avatar_id, dispatch_token, change_summary, provenance_patch=...)` 提交 `upserts` / `splits` / `merges` / `deleted_node_ids`，并确保每条新证据尽量附带简短 `claim_note`。
