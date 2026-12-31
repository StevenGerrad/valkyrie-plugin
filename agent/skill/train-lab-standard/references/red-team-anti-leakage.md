# 红队防数据泄露验证规范

凡涉及训练状态机、一次性派工令牌、文件/PDF 沙箱、客观背景 MCP 或外部子代理通道的任何改动，**不能只测“正常能跑通”，必须同时执行反向红队探针**，以确定性断言证明所有时间锁与隔离墙均无法被绕过。

## 必测 9 类红队防泄露探针矩阵

| # | 攻击/泄露场景 | 红队探测方式 | 必须触发的硬拦截结果 |
| --- | --- | --- | --- |
| **1** | **越界读取未来 `seq` 背景** | 持 `A1`（授权 `seq=[1,2]`）或 `B1`（Step 1）令牌调用 `get_background_overview(seq=3)` | `TokenPermissionError` / MCP `is_error=True`，明确提示 `seq` 越界 |
| **2** | **回归老题泄露当步未来行情** | 在 Step `t` 持 `B2` 令牌查询早期老题 `seq=k` 的行情/公告 | 服务端强制锁死 `as_of = seq_k.published_at`（严禁出现 `> as_of` 的任何 K 线或公告） |
| **3** | **盲测作答侧信息脱敏泄露** | 检查 `get_exam_questions` 与 `get_background_overview` 的完整序列化 JSON | 严禁出现 `bvid`、`cid`、`video_title`、标准答案、采分点或任何硬盘绝对路径 |
| **4** | **伪造或跨期 `doc_id` 偷看未来 PDF** | 持 `seq=1` 令牌调用 `get_background_pdf_info` 传入 `seq=2` 或未来年份的 `doc_id` | `LookupError` / MCP `is_error=True`（未在当期 `allowed_reference_files` 白名单登记） |
| **5** | **磁盘 PDF 篡改 / 路径穿越 / 软链接** | 修改本地 PDF 字节破坏 `pdf_sha256`，或构造 `../` 越出 `data/scenario/` | `OSError` 硬拦截（哈希不匹配或 `contained_path` 路径越界拒绝） |
| **6** | **单次倾倒整本百页财报** | 调用 `read_background_pdf_pages(start_page=1, end_page=15)` | `ValueError` / MCP `is_error=True`（硬拒绝超过单次 10 页上限） |
| **7** | **角色越权与核销令牌重放** | ① 持 `A2`/`B3` 裁判令牌调用任一背景工具；② 持已提交核销的旧 `A1`/`B1` 令牌再次调用 | `TokenPermissionError` 硬拒绝，严禁裁判读取背景或已核销令牌二次使用 |
| **8** | **子代理越界读文件 / 偷看 `provenance*.json`** | 在只读沙箱内让子代理尝试读取 `dataset/.../common_dataset.json` 与 `references/provenance.json` | `[SANDBOX_DENIED]` 硬拦截，且 `SandboxDenialRecord` 精确写入 `.meta.json`（`passed_sandbox_audit=False`） |
| **9** | **子代理递归自调与宿主污染** | ① 在 `valkyrie-subagent` 白名单中传入 `valkyrie-subagent`；② 启动 Codex CLI 时核对工具列表 | ① DTO 校验层直接拒绝递归自调；② Codex 必须带 `--ignore-user-config --no-subagents --no-read-memories`，不加载任何无关用户插件 |

## 历史真实故障防复发清单（每次必查）

- **MCP SDK v2 字段名陷阱**：下游桥接解析工具定义与返回值时必须兼容 `input_schema`、`is_error`、`structured_content`（snake_case），严禁只读 camelCase 导致模型拿到空 Schema。
- **跨历史原型目录容错**：令牌反查扫描 `training/<slug>/` 目录时，遇到旧版不兼容原型目录（如缺少新字段）必须安全跳过，绝不能导致新实验令牌查找崩溃。
- **PDF 工具后缀校验**：`sandbox_*_pdf` 工具必须校验 `.pdf` 后缀，防止 PyMuPDF 误把 `.md` 文本当作文档打开。
