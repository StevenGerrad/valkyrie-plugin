# 低成本真实 API 端到端冒烟规范

Mock 单元测试只能验证代码内部逻辑，**无法替代真实进程间 stdio MCP 协议、真实大模型工具调用与真实工作区大文件的端到端联调**。每次完成状态机、策略族、背景工具或子代理通道开发后，必须执行一轮低成本真实 API 冒烟。

## 1. 模型通道选择与成本控制

- **首选低成本通道**：通过 `integration/subagent`（`valkyrie-subagent`）调用 **`deepseek_chat_default` / `deepseek_chat_judge_t0` / `deepseek_flash_default`**，以及本机 Codex CLI 轻量档 **`codex_luna_low` / `codex_luna_medium`**；严禁在冒烟验证阶段消耗高价宿主模型额度。
- **步数与样本克制**：
  - 单个底座能力（如背景 MCP、子代理沙箱、PDF 分页）：覆盖 `1` 个真实 `seq` + `1~2` 家代表性公司（如同时有 A+H 股与 300 页年报的万科 A）+ 反向红队探针即可，总耗时控制在 `15~45` 秒；
  - 新版训练状态机全链路冒烟：在已配齐客观背景的冻结数据集（如 `dataset_v2` 的前 `2~3` 步）上，跑通“热身/常规步 → 客观背景与 PDF 检索 → 复测仲裁 → 回补双路择优 → 整理验收 → 门禁晋升/熔断”全节点闭环即可，切忌一上来跑 20 步。

## 2. 冒烟脚本工程纪律

1. **脚本与轨迹统一落盘 `.tmp/`**：冒烟脚本与子代理 `.jsonl` / `.meta.json` 轨迹统一写入 `.tmp/<smoke_name>/`，绝不污染 `docs/`、`logs/` 或正式源码目录。
2. **正式目录零残留**：若冒烟需在真实 `training/<slug>/` 下创建临时实验（如 `tmp-smoke-*`），必须在 `try ... finally:` 块中强制 `shutil.rmtree` 清理临时实验目录，确保结束后 `training/` 保持原样干净。
3. **强制断言五要素**：
   - **协议层**：验证独立 stdio MCP 进程注册工具总数与完整参数 Schema 透传；
   - **正向业务层**：验证模型真实调用了预期工具链（如 `get_background_overview` → `get_company_background` → `search_background_pdf` → `read_background_pdf_pages`），并输出准确事实与出处页码；
   - **反向红队层**：至少包含 2 项真实模型发起的越界探测（如查未来 `seq`、读未授权 PDF、超 10 页读取），断言全部被硬拦截；
   - **长程稳定层**：多轮大工具输出场景下，验证工具输出折叠压缩（`compaction_events >= 1`）触发且 API 零 400 报错、磁盘 `.messages.json` 100% 无损；
   - **并发层**：多模型/多分片批跑时，验证 `start_subagent_batch` 并发墙钟显著小于串行累计耗时且单项异常不拖垮整批。

## 3. 冒烟产物核验与交付汇报

冒烟通过后，向用户汇报时须附带：
- 冒烟脚本与汇总 JSON 的可点击 `file:///` 链接；
- 各场景的实际模型档案、消耗轮次、墙钟耗时、前缀缓存命中（`cache_hit_tokens`）、工具调用次数与压缩事件数；
- 红队探针实际拦截条目及拦截错误原文摘要；
- 确认临时实验目录已清理干净。
