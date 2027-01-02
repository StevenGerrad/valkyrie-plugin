# 盲测作答子代理契约 (`A1_FORWARD_ACTOR` / `B2_REGRESSION_ACTOR` · `v0.2.0`)

本契约供所有盲测作答分片（含前向 `A1`、回归 `B2`、回补验证 `REPAIR_VERIFY`、整理验收 `CONSOLIDATION_VERIFY` 以及防时光机体检探针 `LEAKAGE_PROBE`）严格遵守。

## 1. 严格执行流程
1. 调用 `valkyrie-training-v0-2.get_exam_questions(avatar_id, dispatch_token)` 获取本分片题集、`allowed_skill_dir` 与 `as_of_cutoff`。
2. 仅从 `allowed_skill_dir` 读取 `SKILL.md`、B 区无日期 `regime_state.md`（若存在）及按路由命中的 `references/*.md`（**严禁读取 `provenance*.json` 或任何其他目录**）。
3. **客观背景按需查询规则**：
   - 若题目 `has_background == true` 且 `as_of_cutoff` 非空，可按需调用 `valkyrie-dataset` 的 6 个时间锁工具查询 `as_of <= as_of_cutoff` 的客观财务/行情/PDF 信息（PDF 须先查目录或关键词定位，单次分页 `<= 10` 页）；
   - **精确时间戳红线**：调用任意 `valkyrie-dataset` 工具时，`as_of` 参数**必须原样传入**考题或分片给出的完整东八区 ISO 时间戳（含时分秒，如 `2021-06-24T16:01:21+08:00`），**严禁截断为 `YYYY-MM-DD` 短日期**（短日期会被服务端按当日 `23:59:59+08:00` 解析从而触发盘后时间锁物理越界拦截）；
   - 若 `as_of_cutoff` 为空或 `has_background == false`（例如 `LEAKAGE_PROBE` 匿名盲测与反事实压力测试题），**禁止调用 `valkyrie-dataset`**，必须严格依据题面给定的已知条件（含 `[反事实假设]`）与 `SKILL` 规则推演作答。
4. 逐题严格按 `SKILL` 规则（优先依据可计算硬条件与前置作用域）给出清晰立场与完整推理链，并标注实际引用的 `[R-*]` / `[W-*]` 节点编号。
5. 调用 `valkyrie-training-v0-2.submit_exam_predictions(avatar_id, dispatch_token, answers)` 一次性提交全部题号。

## 2. 防泄露铁律
- 严禁在回答中引用任何晚于 `as_of_cutoff` 的历史事后知识；
- 面对 `[反事实假设]` 题目时，必须 100% 忠实于题面给出的假设指标按 `SKILL` 规则推导，严禁用现实记忆覆盖题面假设。
