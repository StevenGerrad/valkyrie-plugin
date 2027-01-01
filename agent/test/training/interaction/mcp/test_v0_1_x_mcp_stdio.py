"""通过独立 stdio 子进程验证 `valkyrie-training-v0-1` MCP 服务的 13 个工具、分组超参与 `--mode worker` 隔离。"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

from mcp import Client, StdioServerParameters

from agent.test.fixture_builder import build_synthetic_workspace


class V01xTrainingMcpStdioTest(unittest.IsolatedAsyncioTestCase):
    """验证 `valkyrie-training-v0-1` 的 13 工具注册、嵌套分组参数、dataset_id 传递与 worker 隔离模式。"""

    async def test_v01x_stdio_tools_grouped_config_and_worker_mode(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = build_synthetic_workspace(Path(directory))
            # 为 v0.1.1 与 v0.1.0 准备合成空白骨架目录
            for ver_dir in ("v0_1_0", "v0_1_1", "v0_1_2"):
                sk_dir = workspace / "agent" / "training" / "skill" / "v0" / "v0_1" / ver_dir / "distill-avatar" / "assets" / "avatar-skeleton"
                sk_dir.mkdir(parents=True, exist_ok=True)
                (sk_dir / "SKILL.md").write_text(f"# {ver_dir} Skeleton\n", encoding="utf-8")

            params = StdioServerParameters(
                command=sys.executable,
                args=[
                    "-B",
                    "-m",
                    "agent.training.interaction.mcp.v0_1_x.server",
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
                        "get_default_experiment_config",
                        "init_experiment",
                        "get_experiment_status",
                        "prepare_step",
                        "report_subagent_violation",
                        "rebind_quota_fallback_token",
                        "evaluate_step_gate",
                        "get_exam_questions",
                        "submit_exam_predictions",
                        "get_scoring_packet",
                        "submit_exam_scores",
                        "get_training_info",
                        "submit_extraction_note",
                        "get_repair_packet",
                        "get_consolidation_packet",
                        "commit_candidate_generation",
                    },
                )

                def_res = await client.call_tool("get_default_experiment_config", {})
                self.assertFalse(def_res.is_error)
                self.assertEqual(def_res.structured_content["core_policy"]["actor_shard_size"], 8)
                self.assertEqual(
                    def_res.structured_content["v01_policy"]["trainer_model_profile"],
                    "gemini_4_helium_high_host",
                )
                self.assertEqual(
                    def_res.structured_content["v01_policy"]["judge_execution_strategy"],
                    "cross_family_single_judge",
                )

                init_res = await client.call_tool(
                    "init_experiment",
                    {
                        "avatar_id": 1,
                        "dataset_id": "common_dataset",
                        "experiment_id": "exp-v01-stdio",
                        "skill_version": "v0.1.0",
                        "warmup_end_step": 1,
                        "max_step": 1,
                        "core_policy": {"actor_shard_size": 6},
                        "v01_policy": {"sleep_interval_steps": 4, "repair_trigger_score": 0.65},
                    },
                )
                self.assertFalse(init_res.is_error)
                self.assertEqual(init_res.structured_content["state_machine_version"], "0.1.x")
                self.assertEqual(init_res.structured_content["core_policy"]["actor_shard_size"], 6)
                self.assertEqual(init_res.structured_content["v01_policy"]["sleep_interval_steps"], 4)
                cfg_path = init_res.structured_content["experiment_config_path"]
                self.assertTrue(Path(cfg_path).exists())
                self.assertIn(
                    "deepseek_v4_1_1214_flash_thinking",
                    init_res.structured_content["resolved_model_snapshots"],
                )

                prep = await client.call_tool(
                    "prepare_step",
                    {
                        "avatar_id": 1,
                        "experiment_id": "exp-v01-stdio",
                        "expected_revision": init_res.structured_content["revision"],
                    },
                )
                self.assertFalse(prep.is_error)
                b1_tok = prep.structured_content["step_progress"]["active_tokens"][0]["dispatch_token"]
                t_info = await client.call_tool(
                    "get_training_info",
                    {"avatar_id": 1, "dispatch_token": b1_tok},
                )
                self.assertFalse(t_info.is_error)
                self.assertEqual(t_info.structured_content["dataset_id"], "common_dataset")

            # 验证 --mode worker 仅暴露 9 个子代理工具，物理屏蔽主代理管控工具
            worker_params = StdioServerParameters(
                command=sys.executable,
                args=[
                    "-B",
                    "-m",
                    "agent.training.interaction.mcp.v0_1_x.server",
                    "--mode",
                    "worker",
                    "--workspace",
                    str(workspace),
                ],
            )
            async with Client(worker_params) as worker_client:
                wtools = await worker_client.list_tools()
                self.assertEqual(len(wtools.tools), 9)
                self.assertNotIn("init_experiment", {t.name for t in wtools.tools})
                self.assertNotIn("rebind_quota_fallback_token", {t.name for t in wtools.tools})
                self.assertIn("submit_extraction_note", {t.name for t in wtools.tools})
                self.assertIn("get_repair_packet", {t.name for t in wtools.tools})
                self.assertIn("get_consolidation_packet", {t.name for t in wtools.tools})


if __name__ == "__main__":
    unittest.main()
