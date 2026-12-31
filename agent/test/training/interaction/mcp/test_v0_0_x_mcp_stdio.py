"""通过独立 stdio 子进程验证历史封存版 `valkyrie-training-v0-0` MCP 服务 11 个工具与隔离边界。"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

from mcp import Client, StdioServerParameters

from agent.test.fixture_builder import build_synthetic_workspace


class V00xTrainingMcpStdioTest(unittest.IsolatedAsyncioTestCase):
    """验证 `valkyrie-training-v0-0` 的 11 工具注册、--mode worker 模式与双轨推进。"""

    async def test_v00x_stdio_end_to_end_and_worker_mode(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = build_synthetic_workspace(Path(directory))
            params = StdioServerParameters(
                command=sys.executable,
                args=[
                    "-B",
                    "-m",
                    "agent.training.interaction.mcp.v0_0_x.server",
                    "--workspace",
                    str(workspace),
                    "--avatar-id",
                    "1",
                ],
            )
            async with Client(params) as client:
                tools = await client.list_tools()
                self.assertEqual(
                    {t.name for t in tools.tools},
                    {
                        "init_experiment",
                        "get_experiment_status",
                        "prepare_step",
                        "report_subagent_violation",
                        "evaluate_step_gate",
                        "get_exam_questions",
                        "submit_exam_predictions",
                        "get_scoring_packet",
                        "submit_exam_scores",
                        "get_training_info",
                        "commit_candidate_generation",
                    },
                )

                init_res = await client.call_tool(
                    "init_experiment",
                    {
                        "avatar_id": 1,
                        "dataset_id": "common_dataset",
                        "experiment_id": "exp-v00-stdio",
                        "skill_version": "v0.0.2",
                        "warmup_end_step": 1,
                        "max_step": 1,
                        "gate_policy": {"actor_shard_size": 5, "general_window_cap": 45},
                    },
                )
                self.assertFalse(init_res.is_error)
                self.assertEqual(init_res.structured_content["state_machine_version"], "0.0.x")
                self.assertEqual(init_res.structured_content["gate_policy"]["general_window_cap"], 45)

            worker_params = StdioServerParameters(
                command=sys.executable,
                args=[
                    "-B",
                    "-m",
                    "agent.training.interaction.mcp.v0_0_x.server",
                    "--mode",
                    "worker",
                    "--workspace",
                    str(workspace),
                ],
            )
            async with Client(worker_params) as worker_client:
                wtools = await worker_client.list_tools()
                self.assertEqual(len(wtools.tools), 6)
                self.assertNotIn("init_experiment", {t.name for t in wtools.tools})


if __name__ == "__main__":
    unittest.main()
