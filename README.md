# valkyrie-plugin

Personal, lightweight digital avatar plugin/harness designed to be operated by local AI coding tools (e.g., Claude Code, Gemini CLI, Cursor, Antigravity).

## 运行加工资料 MCP

在项目根目录用 Python 3.12 和 uv 安装锁定依赖，启动 stdio 服务。

```powershell
uv sync --locked --python 3.12
uv run --locked valkyrie-mcp --workspace .
```

宿主启动配置示例（按本机安装位置调整路径）。`--directory` 定位插件，`--workspace` 定位包含 `data/` 的用户工作区。宿主通过标准输入输出与该子进程通信。

```json
{
  "mcpServers": {
    "valkyrie-ingestion": {
      "command": "uv",
      "args": ["--directory", "F:/research/project/valkyrie-plugin", "run", "--locked", "valkyrie-mcp", "--workspace", "F:/research/project/valkyrie-plugin"]
    }
  }
}
```

从 `data/avatar.json` 取得 `avatar_id` 后，调用 `list_processed_materials` 取得资料 ID 和标题，按 `next_after_id` 翻页。用 `get_processed_material` 提交 `avatar_id` 与 `material_id` 读取一期加工稿。目录的默认页大小为 10，上限为 20。SDK 的结构化输出中，详情的可空返回值位于 `result` 字段。

本地数字人的登记、字幕采集与整理分别由 [维护数字人](skill/maintain-avatar/SKILL.md) 和 [采集 Bilibili 字幕](skill/collect-bilibili-subtitle/SKILL.md) 两份 skill 描述。原稿及加工文件随工作区保存。各层运行日志在 `logs/ingestion/`，通过同一 `run_id` 关联一次 MCP 调用。[采集模块架构设计](ingestion/docs/spec/模块架构设计.md)
