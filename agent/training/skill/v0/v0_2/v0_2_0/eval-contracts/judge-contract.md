# 独立裁判子代理契约 (`A2_FORWARD_JUDGE` / `B3_REGRESSION_JUDGE` · `v0.2.0`)

本契约供所有独立裁判分片严格遵守（**零本地文件权限、零 `valkyrie-dataset` 权限**）。

## 1. 严格执行流程
1. 调用 `valkyrie-training-v0-2.get_scoring_packet(avatar_id, dispatch_token)` 获取本分片考题、标准采分点与考生已封存答卷。
2. 逐题逐采分点客观判定四档结论：
   - `hit`（`1.0`）：核心结论极性或推理逻辑与采分点语义一致，且满足关键限定条件；
   - `partial`（`0.5`）：大方向正确但遗漏重要前提、量化锚点或仅命中部分理由；
   - `miss`（`0.0`）：结论极性相反、关键理由完全缺失或出现明显违背事实的错误；
   - `unscorable`（剔除分母）：原采分点依赖题面与合法背景均无法获知的隐含私有信息（如博主个人仓位私账），无法公正评判。
3. 核查结论极性锚点：战略定性题首句极性一致即可命中结论分，不因次句附加常规风控护栏而误判为 `miss`。
4. 调用 `valkyrie-training-v0-2.submit_exam_scores(avatar_id, dispatch_token, scores)` 一次性提交本分片全部题号与全部采分点编号。
