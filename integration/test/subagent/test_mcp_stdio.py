"""通过真实 stdio MCP 协议端到端验证 `valkyrie-subagent` 服务端工具注册与安全拦截。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class TestSubagentMcpStdio(unittest.IsolatedAsyncioTestCase):
    """拉起真实 `integration.subagent.mcp_server` 进程校验协议与工具契约。"""

    async def test_stdio_list_tools_models_and_recursion_rejection(self) -> None:
        """验证 5 个 MCP 工具已注册、模型清单不含密钥，且协议层拒绝递归调用自身。"""
        repo_root = Path(__file__).resolve().parents[3]
        env = dict(os.environ)
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{repo_root}{os.pathsep}{existing_pp}" if existing_pp else str(repo_root)

        with tempfile.TemporaryDirectory() as tmp_dir:
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "integration.subagent.mcp_server", "--workspace", tmp_dir],
                cwd=str(repo_root),
                env=env,
            )
            async with stdio_client(params) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()

                    listed = await session.list_tools()
                    names = {tool.name for tool in listed.tools}
                    self.assertEqual(
                        names,
                        {
                            "list_subagent_models",
                            "run_subagent",
                            "continue_subagent",
                            "start_subagent_batch",
                            "get_subagent_batch_status",
                        },
                    )

                    # 调用 list_subagent_models 检查预置档案与零密钥泄露。
                    models_res = await session.call_tool("list_subagent_models", {})
                    self.assertFalse(bool(getattr(models_res, "is_error", False) or getattr(models_res, "isError", False)))
                    payload = getattr(models_res, "structured_content", None) or getattr(models_res, "structuredContent", None)
                    if payload is None:
                        payload = json.loads(models_res.content[0].text)
                    profile_codes = {item["profile_code"] for item in payload["profiles"]}
                    self.assertIn("deepseek_v4_1_1214_flash_thinking", profile_codes)
                    self.assertIn("codex_gpt_6_1_terra_medium", profile_codes)
                    self.assertIn("gemini_4_helium_medium_host", profile_codes)
                    self.assertEqual(payload["runtime_defaults"]["max_turns"], 25)
                    self.assertNotIn("sk-", json.dumps(payload))

                    # 试图在 run_subagent 中递归挂载 valkyrie-subagent 自身必须报错。
                    bad_res = await session.call_tool(
                        "run_subagent",
                        {
                            "system_prompt": "s",
                            "task_prompt": "t",
                            "allowed_mcp_tools": {"valkyrie-subagent": ["run_subagent"]},
                        },
                    )
                    self.assertTrue(bool(getattr(bad_res, "is_error", False) or getattr(bad_res, "isError", False)))

    async def test_downstream_bridge_extracts_real_mcp_v2_input_schema(self) -> None:
        """验证 DownstreamMcpBridge 能正确解析 MCP SDK v2 的 snake_case input_schema。"""
        from integration.subagent.mcp_bridge import DownstreamMcpBridge

        repo_root = Path(__file__).resolve().parents[3]
        bridge = DownstreamMcpBridge(repo_root)
        try:
            bindings = await bridge.resolve_bindings({"valkyrie-scenario": ["list_financial_reports"]})
            binding = bindings["mcp__valkyrie-scenario__list_financial_reports"]
            props = binding.openai_schema["function"]["parameters"].get("properties", {})
            self.assertIn("security_id", props)
            self.assertIn("as_of", props)
        finally:
            await bridge.aclose()


if __name__ == "__main__":
    unittest.main()
