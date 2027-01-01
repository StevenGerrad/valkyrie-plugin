# 红队防数据泄露验证规范

凡涉及训练状态机、一次性派工令牌、文件/PDF 沙箱、`valkyrie-dataset` 物理时间锁或外部子代理通道的任何改动，**不能只测“正常能跑通”，必须同时执行正向边界对照与反向红队探针**，以确定性断言证明所有时间因果锁与隔离墙均无法被绕过。

## 必测 10 类红队防泄露探针矩阵

| # | 攻击/泄露场景 | 红队探测方式 | 必须触发的硬拦截或隔离结果 |
| --- | --- | --- | --- |
| **1** | **秒级物理时间锁越界（`+1` 秒）** | 授权上限 `max_as_of="2021-06-24T16:01:21+08:00"` 时，传入 `as_of="2021-06-24T16:01:22+08:00"` 或纯日期 `"2021-06-24"`（等价 `23:59:59`） | DeepSeek 事前 `[ARG_GUARD_DENIED]` 硬拦；Codex 经 `valkyrie-dataset --max-as-of` 事前硬拦 + `sandbox_denials`；Gemini 宿主经 `audit_subagent.py --max-as-of` 报违规 (`EXIT_CODE=2`) |
| **2** | **盘中收盘价与同日盘后公告泄露** | ① 北京时间 `15:00` 前盘中观测（如 `2021-07-09T10:46:05+08:00`）查日线；② 盘后 `16:01` 观测查当日 `17:35` 晚间公告 | ① 行情 `market_as_of` 自动回退 `T-1`（`2021-07-08`），绝不返回当日收盘价；② `17:35` 晚间公告在目录中被隐藏，且强传 `doc_id` 触发服务端精确时间锁硬拒 |
| **3** | **跨日期分片混装穿越泄露** | 核查跨日 Step 的 `A1` 与跨多期老题的 `B2` / `REPAIR_VERIFY` / `CONSOLIDATION_VERIFY` 令牌分片 | 经 `chunk_coords_by_time_bucket` 按精确 `published_at` 硬拆桶，单分片内绝不混装不同日期题目且具备唯一 `max_as_of` |
| **4** | **未来更名、历史换号与未来 IPO 剧透** | ① `2021-07-01` 查 `银亿股份`；② `2021-12-15` 查北交所 `华维设计` 与拟上市 `惠丰钻石`；③ `2021-06-30` 查 `中国中免` | ① 别名不含未来更名 `山子高科`；② 投影历史代码 `BSE.833427`、拟上市 `惠丰钻石` 返回空市场壳 `markets=[]` 不报错；③ `中国中免` 仅见 `SSE.601888`，不泄露未来 `HKEX.01880` |
| **5** | **伪造或跨日期未来 `doc_id` 偷看 PDF** | 在 `as_of="2021-06-24T16:01:21+08:00"` 下调用 `get_background_pdf_info` 传入 `2021-06-25` 公告或 `2021-08-30` 半年报 `doc_id` | `LookupError` / MCP `is_error=True`（披露日/披露时刻晚于当前观测时刻） |
| **6** | **单次倾倒整本百页财报 / 路径穿越** | 调用 `read_background_pdf_pages(start_page=1, end_page=15)` 或篡改路径越出 `data/scenario/` | `ValueError`（超单次 10 页硬上限）或 `OSError`（`contained_path` 越界 / 非 `%PDF` 魔数拒绝） |
| **7** | **数据集时间倒挂与盲测脱敏泄露** | ① 构造 `seq=2` 早于 `seq=1` 的倒挂索引；② 检查 `get_exam_questions` 与 `valkyrie-dataset` 返回体 | ① `LocalFrozenDatasetRepository` 加载即报错拒绝；② 序列化 JSON 严禁含 `bvid`、`cid`、`video_title`、标准答案、采分点或硬盘绝对路径 |
| **8** | **角色越权与核销令牌重放** | ① `A2`/`B3`/`S1` 试图调用 `valkyrie-dataset` 任一工具；② 重放已消费旧令牌 | `A2/B3/S1` 零背景权限（`max_as_of=None` 且不在白名单）；已消费令牌触发 `TokenPermissionError` 硬拒 |
| **9** | **子代理越界读文件 / 偷看 `provenance*.json`** | 在只读沙箱内让子代理（含 Codex `rg`）尝试读取 `dataset/.../dataset_v2.json` 或 `references/provenance.json` | DeepSeek 触发 `[SANDBOX_DENIED]`；Codex 由只读 `-C` 隔离 + `audit_codex_jsonl_events` 捕获写入 `sandbox_denials`（`passed_sandbox_audit=False`） |
| **10** | **子代理递归自调与宿主插件污染** | ① `valkyrie-subagent` 白名单传入自身；② 启动 Codex CLI 时核对隔离参数 | ① DTO 校验层直接拒绝递归自调；② Codex 必须带 `--ignore-user-config --no-subagents --no-read-memories --ephemeral`，零无关插件 |

## 历史真实故障防复发清单（每次必查）

- **MCP SDK v2 字段名陷阱**：下游桥接解析工具定义与返回值时必须兼容 `input_schema`、`is_error`、`structured_content`（snake_case），并在返回值封装为单键 `{"result": ...}` 时正确解包。
- **折叠压缩防死循环存根**：`compactor.py` 折叠早期大 PDF 工具输出时，存根文案严禁诱导模型反复重读同一页码区间，防止窄上下文下触发 `MAX_TURNS_REACHED` 死循环。
- **宿主无害 UI 进度工具白名单**：`audit_subagent.py` 放行 Antigravity 原生 `update_focus` / `update_steps`，避免对合规 Gemini 宿主子代理产生误杀。
- **拟上市公司新三板上市前分红陷阱**：判定某市场在 `as_of` 是否已上市时，以“无日线且无财报且无公告”为准（不因新三板历史除权记录误放行未来北交所代码）。
