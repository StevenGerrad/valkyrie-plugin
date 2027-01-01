# 低成本真实 API 端到端冒烟规范

Mock 单元测试只能验证代码内部逻辑，**无法替代真实进程间 stdio MCP 协议、真实大模型工具调用与真实工作区大 PDF 文件的端到端联调**。每次完成状态机、策略族、背景工具或子代理通道开发后，必须执行一轮低成本真实 API 冒烟。

## 1. 模型通道选择与成本控制

- **首选低成本三通道组合**：
  - DeepSeek API（`valkyrie-subagent`）：`deepseek_flash_default` / `deepseek_flash_judge_t0` / `deepseek_chat_judge_t0`；
  - 本地 Codex CLI（`valkyrie-subagent`）：`codex_sol_low`（`gpt-6-sol`, `effort=low`）或 `codex_luna_low`；
  - Antigravity 宿主抽测：轻量 `Flash` 档抽测重度 PDF 与 `audit_subagent.py --max-as-of` 闭环，避免冒烟阶段消耗高价主力模型额度。
- **靶标与步数克制**：
  - **PDF 深度压测**：直选高密度真实靶标（如 286 页年报 + 87 页问询函 + 185/293 页无书签年报），要求三通道跨 `>=3` 份 PDF 累计读取 `>=20~34` 页并核验精确数字与出处页码；
  - **状态机全链路冒烟**：在 `dataset_v2` 前 `3` 步（含热身步、常规步与跨日多 `seq` 步）跑通“时间桶分片隔离 → 客观背景/PDF 检索 → `2+1` 仲裁 → `R1` 双路回补帕累托择优 → `S1` 周期睡眠整理验收 → 门禁晋升”全分支闭环即可。

## 2. 冒烟脚本工程纪律

1. **脚本与轨迹统一落盘 `.tmp/`**：冒烟脚本与汇总 JSON 统一写入 `.tmp/<smoke_name>/`，绝不污染 `docs/`、`logs/` 或正式源码目录。
2. **正式目录零残留**：冒烟在 `training/<slug>/` 创建临时实验（`tmp-smoke-*`）时，必须在 `try ... finally:` 块中强制 `shutil.rmtree` 清理临时实验目录，并在结束后显式校验 `training/` 零残留。
3. **强制断言五要素**：
   - **协议层**：独立 stdio 进程验活 `valkyrie-dataset`（8 工具）、`valkyrie-training-v0-1`（13 工具，含 `--mode control|worker`）与 `valkyrie-subagent`（5 工具）；
   - **正向业务与精度层**：验证模型走通 `get_company_background` → `get_background_pdf_info` / `search_background_pdf` → 多轮 `read_background_pdf_pages`，命中无书签厚年报精确财务数字，并兼容新场景边界（拟上市空市场壳、北交所历史代码路由、跨月历史公告回查）；
   - **反向红队层**：覆盖真实模型发起的 `+1` 秒越界、未来 `doc_id`、单次超 10 页与越界读本地文件，断言 100% 硬拦截；
   - **长程压缩稳定层**：在生产窗口与窄窗口（如 `32k` 强压缩档）下验证 `compaction_events >= 2` 触发且零 API 400、零重读死循环、早期 PDF 数字完整保留、磁盘 `.messages.json` 100% 无损；
   - **并发与时间桶层**：多模型/多分片批跑并发完成，断言跨日步 `A1` 与多期历史 `B2` 均按精确 `published_at` 拆桶零混装。

## 3. 冒烟产物核验与交付汇报

冒烟通过后，向用户汇报时须附带：
- 冒烟脚本与汇总 JSON 的可点击 `file:///` 链接；
- 三通道的实际模型档案、消耗轮次、PDF 读取页数/份数、墙钟耗时、前缀缓存命中率与压缩事件数；
- 红队探针实际拦截原文摘要及 `audit_subagent.py` 退出码；
- 明确确认 `training/` 临时实验目录已清理干净。
