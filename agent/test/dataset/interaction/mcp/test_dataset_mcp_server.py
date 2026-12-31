"""验证 `DatasetReadService` 与 `valkyrie-dataset` stdio MCP 服务的 8 个工具及零 training 依赖。"""

from __future__ import annotations

import ast
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import Client, StdioServerParameters

from agent.test.fixture_builder import build_synthetic_workspace


class DatasetMcpStdioTest(unittest.IsolatedAsyncioTestCase):
    """验证 `valkyrie-dataset` MCP 8 个只读工具注册、步骤查询与无反向依赖红线。"""

    def test_dataset_module_has_zero_training_imports(self) -> None:
        """静态 AST 校验整个 `agent/dataset/` 源码树绝不反向 import `agent.training`。"""
        dataset_root = Path("f:/research/project/valkyrie-plugin/agent/dataset")
        for py_file in dataset_root.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(
                            alias.name.startswith("agent.training"),
                            f"{py_file} 违规反向导入 {alias.name}",
                        )
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    self.assertFalse(
                        mod.startswith("agent.training"),
                        f"{py_file} 违规反向导入 {mod}",
                    )

    async def test_valkyrie_dataset_stdio_server(self) -> None:
        """通过独立 stdio 子进程验证 `valkyrie-dataset` 8 个工具及脱敏概览与背景降级。"""
        with tempfile.TemporaryDirectory() as directory:
            workspace = build_synthetic_workspace(Path(directory))
            params = StdioServerParameters(
                command=sys.executable,
                args=[
                    "-B",
                    "-m",
                    "agent.dataset.interaction.mcp.server",
                    "--workspace",
                    str(workspace),
                    "--avatar-id",
                    "1",
                ],
            )
            async with Client(params) as client:
                tools = await client.list_tools()
                expected = {
                    "get_dataset_overview",
                    "list_dataset_steps",
                    "get_background_overview",
                    "get_company_background",
                    "get_background_market_prices",
                    "get_background_pdf_info",
                    "search_background_pdf",
                    "read_background_pdf_pages",
                }
                self.assertEqual({t.name for t in tools.tools}, expected)

                ov = await client.call_tool(
                    "get_dataset_overview",
                    {"avatar_id": 1, "dataset_id": "common_dataset"},
                )
                self.assertFalse(ov.is_error)
                self.assertEqual(ov.structured_content["dataset_id"], "common_dataset")
                self.assertGreaterEqual(ov.structured_content["total_steps"], 2)

                steps_res = await client.call_tool(
                    "list_dataset_steps",
                    {"avatar_id": 1, "dataset_id": "common_dataset", "start_step": 1, "end_step": 2},
                )
                self.assertFalse(steps_res.is_error)
                self.assertEqual(len(steps_res.structured_content["steps"]), 2)

                # 无背景快照时优雅返回 available=False（不抛异常）
                bg_ov = await client.call_tool(
                    "get_background_overview",
                    {"avatar_id": 1, "dataset_id": "common_dataset", "seq": 1},
                )
                self.assertFalse(bg_ov.is_error)
                self.assertFalse(bg_ov.structured_content["available"])

                # 越界 avatar_id 被拒
                denied = await client.call_tool(
                    "get_dataset_overview",
                    {"avatar_id": 2, "dataset_id": "common_dataset"},
                )
                self.assertTrue(denied.is_error)

    async def test_valkyrie_dataset_cli_scope_hard_guards(self) -> None:
        """验证 `--dataset-id`、`--allowed-seqs` 与 `--max-seq` 启动参数在调用前硬拦截越界请求。"""
        with tempfile.TemporaryDirectory() as directory:
            workspace = build_synthetic_workspace(Path(directory))
            params = StdioServerParameters(
                command=sys.executable,
                args=[
                    "-B",
                    "-m",
                    "agent.dataset.interaction.mcp.server",
                    "--workspace",
                    str(workspace),
                    "--avatar-id",
                    "1",
                    "--dataset-id",
                    "common_dataset",
                    "--allowed-seqs",
                    "1",
                    "--max-seq",
                    "1",
                ],
            )
            async with Client(params) as client:
                ok_ov = await client.call_tool(
                    "get_background_overview",
                    {"avatar_id": 1, "dataset_id": "common_dataset", "seq": 1},
                )
                self.assertFalse(ok_ov.is_error)

                # 越界 dataset_id 被物理拦截
                bad_ds = await client.call_tool(
                    "get_dataset_overview",
                    {"avatar_id": 1, "dataset_id": "dataset_v2"},
                )
                self.assertTrue(bad_ds.is_error)

                # 越界未来 seq 被物理拦截（不触达仓储）
                bad_seq = await client.call_tool(
                    "get_background_overview",
                    {"avatar_id": 1, "dataset_id": "common_dataset", "seq": 2},
                )
                self.assertTrue(bad_seq.is_error)


if __name__ == "__main__":
    unittest.main()
