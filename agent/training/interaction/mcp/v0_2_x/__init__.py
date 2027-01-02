"""暴露 `0.2.x` 状态机独立 MCP 服务端入口包。"""

from agent.training.interaction.mcp.v0_2_x.server import create_server, main

__all__ = ["create_server", "main"]
