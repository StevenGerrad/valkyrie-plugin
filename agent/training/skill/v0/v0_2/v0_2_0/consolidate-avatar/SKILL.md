---
name: consolidate-avatar
description: "v0.2.0 周期睡眠整理与软槽位硬化复核规范（完全去博主化）：供 S1_CONSOLIDATOR 脱离新资料，对照教授参考目录对已晋升知识树执行同义合并、瘦身剪枝、软定性槽位硬化与 A/B 双区体检。"
---

# 数字人周期睡眠整理与硬化复核规范 (`consolidate-avatar` · `v0.2.0`)

本规范供 **`S1_CONSOLIDATOR`** 执行（零 `valkyrie-dataset` 权限，仅读/写本步 `workspace_dir` 并只读 `professor_catalog_path`）。

## 1. 睡眠整理四项核心任务
1. 调用 `valkyrie-training-v0-2.get_consolidation_packet(avatar_id, dispatch_token)` 获取 `workspace_dir`、`professor_catalog_path`、`current_markdown_chars`、`existing_rule_summaries` 与 `structural_health`。
2. **目录与教授菜单对齐**：核查 `references/*.md` 是否存在同义重叠文件或臃肿文件；优先归并至 `professor_catalog_path` 推荐的标准模块名，确保 `SKILL.md` 路由表与 `[F-MASTER-01]` 1:1 同步。
3. **规则瘦身与软槽位硬化**：合并跨步积累的同义/重复条款，压缩 `>700` 字胖规则；将残留的模糊定性判断词改写为可核验条件，且严禁丢失有效量化阈值与例外边界（防止等价验收掉分）。
4. **A/B 双区与零泄露清扫**：确保 A 区无任何 `YYYY-MM-DD`、年份、公司名或个股指纹；确保 B 区 `regime_state.md` 仅留当期无日期状态向量。完成后提交 `commit_candidate_generation`（用 `merges` / `splits` / `upserts` 完整过户节点血缘）。
