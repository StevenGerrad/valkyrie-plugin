# valkyrie-plugin

Personal, lightweight digital avatar plugin/harness designed to be operated by local AI coding tools (e.g., Claude Code, Gemini CLI, Cursor, Antigravity).

## 运行本地资料 MCP

在项目根目录用 Python 3.12 和 uv 安装锁定依赖，启动 stdio 服务。

```powershell
uv sync --locked --python 3.12
uv run --locked valkyrie-mcp --workspace . --avatar-id 1
```

宿主启动配置示例（按本机安装位置调整路径）。`--directory` 定位插件，`--workspace` 定位包含 `data/` 的用户工作区。宿主通过标准输入输出与该子进程通信。

```json
{
  "mcpServers": {
    "valkyrie-ingestion": {
      "command": "uv",
      "args": ["--directory", "F:/research/project/valkyrie-plugin", "run", "--locked", "valkyrie-mcp", "--workspace", "F:/research/project/valkyrie-plugin", "--avatar-id", "1"]
    }
  }
}
```

从 `data/avatar.json` 取得 `avatar_id`，选择来源渠道 `platform` 和正文类型 `content_type`。史诗级韭菜使用 `1 / bilibili / subtitle`，ETF 拯救世界使用 `2 / youzhiyouxing / article`。为单博主使用时，将启动命令中的 `--avatar-id` 设为对应 ID。

| 工具 | 额外参数和返回值 |
|---|---|
| `list_materials` | 按发布时间列出该博主、渠道和资料类型下的平铺目录。 |
| `list_series_materials` | 要求传入 `series_id`。史诗级韭菜的每日投资记录为 `custom-daily-investment`，无实质内容（无投资知识内容的视频）为 `custom-entertainment`，龟龟投资组合理论为 `season-5488551`。ETF 拯救世界的有知有行合集为 `ezone`，按官网目录顺序展开。 |
| `get_material` | 传入 `material_id`。结构化输出的 `result` 为字幕或图文详情。文章的图片链接相对 `asset_base` 所指的工作区内目录。 |

两个目录工具默认每页 10 条，上限 20 条。请求下一页时将 `next_cursor` 作为 `cursor` 传回，沿用相同的博主、渠道、类型和系列。原有字幕工具 `list_processed_materials`、`list_series_processed_materials` 和 `get_processed_material` 继续可用。

## 通用能力接入

网页采集与 Markdown 转换可单独安装，运行 `uv sync --locked --inexact --extra webpage`。来源网站的标记规则见[媒体渲染](skill/render-media/SKILL.md)。

在插件根目录运行 `uv sync --locked --all-extras --python 3.12` 在项目根环境安装 B 站、SeACo CPU、Whisper 和模型 API 依赖。

- B 站会话保存在当前工作区的 `.sessions/bilibili.json`。用项目 Python 执行 `-m integration.fetcher.bilibili.session status` 检查登录，执行同一入口的 `login` 子命令扫码续登。
- 模型接入使用 `integration.llm.create_configured_chat_backend(project_root=...)`。在项目根目录的 `.env` 或运行环境中设置所用渠道的 `DEEPSEEK_API_KEY` 或 `TOKENHUB_API_KEY`；用 `VALKYRIE_LLM_PROVIDER` 选择默认渠道，模型目录见 [integration/config.toml](integration/config.toml)。
- 本地 CPU 转写默认使用 SeACo 和当前博主的转写词表，显式使用 Whisper 的参数见[转写说明](ingestion/skill/collect-bilibili-info/references/transcription.md)。

## 项目内 skill

| Skill | 何时使用 |
|---|---|
| [维护数字人](skill/maintain-avatar/SKILL.md) | 登记博主并维护全局 ID 和目录名。 |
| [采集 Bilibili 信息](ingestion/skill/collect-bilibili-info/SKILL.md) | 按 BV 号或链接查询投稿信息，按需采集字幕、下载音频并转写。原稿入库后返回资料 ID。 |
| [采集网页](skill/collect-webpage/SKILL.md) | 采集单篇网页或合集，保存 Markdown、图片与来源信息。 |
| [媒体渲染](skill/render-media/SKILL.md) | 按来源识别导读、重点等标记，也可修复已有图文的标记。 |
| [加工材料](ingestion/skill/process-material/SKILL.md) | 按资料 ID 校对已有原稿，写入加工 JSON，并通过 MCP 读回。 |

原稿及加工文件随工作区保存。各层运行日志在 `logs/ingestion/`，通过同一 `run_id` 关联一次 MCP 调用。[采集模块架构设计](ingestion/docs/spec/模块架构设计.md)

每个分 P 以 BV + CID 唯一定位并沿用在该博主 B 站渠道中的 `material_id`。目录按发布时间从新到旧、同一投稿内按 `page` 升序。`--avatar-id` 将 MCP 实例绑定到指定博主。正式原稿和加工稿保存在 `data/<slug>/bilibili/video_subtitle/materials/<BV>/<CID>/`，其文件指针相对渠道目录保存在 `data/<slug>/bilibili/material.json`。
