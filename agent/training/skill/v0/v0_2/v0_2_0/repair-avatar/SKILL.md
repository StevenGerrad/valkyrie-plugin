---
name: repair-avatar
description: "v0.2.0 高门槛克制锚定修复规范（完全去博主化）：供 R1_REPAIRER 在回归出现系统性退化时，结合失分错题与同轨守门好题修复底层逻辑冲突，严禁为偶发单题塞入历史指纹、日期特判或破坏好题表现。"
---

# 数字人克制锚定修复规范 (`repair-avatar` · `v0.2.0`)

本规范供 **`R1_REPAIRER`** 执行（仅在回归均分跌破高门槛或出现集中错题簇时触发，单步最多 1 轮）。

## 1. 修复四步 SOP
1. 调用 `valkyrie-training-v0-2.get_repair_packet(avatar_id, dispatch_token)` 获取 `failed_items`、`anchor_items`、`professor_catalog_path`、`workspace_dir` 与 `valid_source_anchors`。
2. 对比 `failed_items` 与 `anchor_items` 的失分共性，定位是“前置作用域过宽”“战略/战术优先级错位”还是“软定性槽位模糊”，**严禁为单题打个案补丁**。
3. 按 `repair_operator` 执行最小外科手术修改：
   - `refine_exception`：在已有规则下收紧前置条件或挂接窄域 `【局部例外 EXCEPT WHEN】`（单规则总数 `<= 2` 条）；
   - `generalize_merge`：向上合并冲突规则并硬化可计算判据。
4. 通过零实体、零日期、零指纹自检后，调用 `commit_candidate_generation` 提交（`provenance_patch` 引用须来自 `valid_source_anchors`）。

## 2. 绝对禁区
- 严禁为了救一道历史错题而在正文写入具体公司名、股票代码、日历年份、行业绰号或唯一比例数字；
- 严禁削弱或删除保护 `anchor_items` 守门好题的核心前提；
- 严禁读取 `provenance*.json`、`data/`、`dataset/` 或 `generations/`。
