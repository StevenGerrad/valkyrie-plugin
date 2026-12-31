---
name: consolidate-avatar
description: "v0.1.0 周期睡眠整理规范：供周期整理子代理（S1_CONSOLIDATOR）承接 get_consolidation_packet，脱离新视频干扰执行全库同义合并、僵尸规则清理、长文件自然拆中文专题与 SKILL.md 首页瘦身，确保知识库长程不膨胀且经关联老题等价验收零退化。"
---

# 知识库周期睡眠整理规范 (`consolidate-avatar` · `v0.1.0`)

本 Skill 定义 `v0.1.x` 状态机中周期整理子代理（`S1_CONSOLIDATOR`）的工作契约。当实验每推进若干步（默认每 6 步）或知识库体量触及阈值时，脱离新视频增量压力，像做软件架构重构一样对整套知识库做一次**等价保真瘦身**。

## 1. 物理隔离与读写边界

1. **唯一授权 MCP 工具**：仅调用 `get_consolidation_packet(avatar_id, dispatch_token)` 获取全库健康体检单，重构完成后调用 `commit_candidate_generation(avatar_id, dispatch_token, change_summary, provenance_patch=...)` 提交进入关联老题等价验收门。
2. **0 客观背景权限、唯一可写沙箱**：整理只重构既有知识结构与血缘，不引入任何新视频事实或外部客观背景；仅可读写分配给自己的 `workspace_dir`（严禁读取 `provenance*.json`、`data/`、`dataset/` 或 `generations/`）。

## 2. 四项核心整理动作（以体检单硬指标驱动）

依据 `get_consolidation_packet` 给出的各文件字数、规则引用频次分布（高频规则 vs 零引用僵尸规则）及 `2+1` 复测抓出的冲突规则对清单，依次执行：

1. **首页 `SKILL.md` 轻目录瘦身（硬目标 `< 5,000` 字）**：
   - 将漂浮在 `SKILL.md` 中的冗长细节下沉回对应中文专题文件；
   - 保持 `SKILL.md` 仅留顶层哲学、简洁的三轨主干 Mermaid 路由图与清晰的中文专题目录表，让作答子代理一眼选出 1~2 个目标子文件。
2. **消解高频冲突规则对与同义冗余合并**：
   - 优先处理 `2+1` 复测清单中反复“打架”的规则对：明确二者前置适用条件边界，或把重复表达用 `provenance_patch.merges` 合并为一条表述清晰、层次分明的规则；
   - **保真铁律**：合并时**绝不能随手删掉决定边界成败的 `【局部例外 EXCEPT WHEN】` 与具体结构/因果门槛**（下游等价门禁会重考所有被改动规则关联的历史老题，一旦掉分或新增 `miss` 会直接回滚本次整理！）。
3. **长文件自然拆分中文子专题**：
   - 若某中文专题文件已自然分化出两个以上高内聚子领域且篇幅臃肿（如单文件超过约 `15,000` 字），按业务语义拆出直观的中文子文件，并同步更新 `SKILL.md` 路由表与各子图引用（引擎会自动同步 `doc_path`）。
4. **审慎清理低价值僵尸碎片**：
   - 对长期零引用且已被上位规则完全涵盖的重复口号，通过 `deleted_node_ids` 显式清理或通过 `merges` 归并；对虽未抽中但属于稀缺独立场景（如罕见重整/极端宏观）的高价值规则予以保留。

## 3. 提交前自检

核对所有中文 `.md` 保持零具名公司、零内联哈希串、Mermaid 合法、`provenance_patch` 完整记录全部 `merges`/`splits`/`deleted_node_ids`/`upserts`，然后调用 `commit_candidate_generation` 封存验收。
