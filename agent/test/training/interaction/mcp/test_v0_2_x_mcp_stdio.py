"""通过独立 stdio 子进程验证 `valkyrie-training-v0-2` MCP 服务的 16 工具、`--mode control/worker` 隔离与下游桥接注册。"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import Client, StdioServerParameters

from agent.test.fixture_builder import build_synthetic_workspace
from integration.subagent.codex_backend import _build_mcp_server_overrides
from integration.subagent.mcp_bridge import BUILTIN_DOWNSTREAM_SERVERS


class V02xTrainingMcpStdioTest(unittest.IsolatedAsyncioTestCase):
    """验证 `valkyrie-training-v0-2` 的 16 工具注册、蓝图参数透传、模式隔离及桥接登记。"""

    def test_downstream_bridge_and_codex_backend_registered_v02(self) -> None:
        self.assertIn("valkyrie-training-v0-2", BUILTIN_DOWNSTREAM_SERVERS)
        overrides = _build_mcp_server_overrides(
            Path("f:/research/project/valkyrie-plugin"),
            {"valkyrie-training-v0-2": ["get_exam_questions", "submit_exam_predictions"]},
        )
        joined = " ".join(overrides)
        self.assertIn("valkyrie_training_v0_2", joined)
        self.assertIn("agent.training.interaction.mcp.v0_2_x.server", joined)

    async def test_v02x_stdio_tools_and_mode_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = build_synthetic_workspace(Path(directory))
            bp_dir = (
                workspace / "agent" / "training" / "avatars" / "test_blogger"
                / "v0" / "v0_2" / "v0_2_0"
            )
            sk_dir = bp_dir / "avatar-skeleton"
            (sk_dir / "references").mkdir(parents=True, exist_ok=True)
            (bp_dir / "professor-catalog.md").write_text("# 教授参考目录\n", encoding="utf-8")
            (sk_dir / "SKILL.md").write_text("# v0.2.0 Skeleton\n", encoding="utf-8")
            (sk_dir / "references" / "provenance.json").write_text(
                json.dumps({"schema_version": 2, "nodes": {}}), encoding="utf-8",
            )
            skill_dir = (
                workspace / "agent" / "training" / "skill" / "v0" / "v0_2" / "v0_2_0" / "distill-avatar"
            )
            skill_dir.mkdir(parents=True, exist_ok=True)
            (skill_dir / "SKILL.md").write_text("# distill\n", encoding="utf-8")

            # 1. --mode all: 7 管控 + 9 工作者 = 16 工具
            all_params = StdioServerParameters(
                command=sys.executable,
                args=[
                    "-B",
                    "-m",
                    "agent.training.interaction.mcp.v0_2_x.server",
                    "--workspace",
                    str(workspace),
                    "--avatar-id",
                    "1",
                ],
            )
            async with Client(all_params) as client:
                tools = await client.list_tools()
                self.assertEqual(len(tools.tools), 16)
                def_res = await client.call_tool("get_default_experiment_config", {})
                self.assertFalse(def_res.is_error)
                self.assertEqual(def_res.structured_content["skill_version"], "v0.2.0")
                self.assertEqual(def_res.structured_content["avatar_blueprint_version"], "v0.2.0")
                self.assertEqual(
                    def_res.structured_content["v02_policy"]["training_material_mask_strategy"],
                    "entity_and_date_masked",
                )

                init_res = await client.call_tool(
                    "init_experiment",
                    {
                        "avatar_id": 1,
                        "dataset_id": "common_dataset",
                        "experiment_id": "exp-v02-stdio",
                        "warmup_end_step": 1,
                        "max_step": 1,
                    },
                )
                self.assertFalse(init_res.is_error)
                self.assertEqual(init_res.structured_content["state_machine_version"], "0.2.x")
                self.assertEqual(init_res.structured_content["avatar_blueprint_version"], "v0.2.0")
                self.assertTrue(Path(init_res.structured_content["professor_catalog_path"]).exists())

                prep_res = await client.call_tool(
                    "prepare_step",
                    {
                        "avatar_id": 1,
                        "experiment_id": "exp-v02-stdio",
                        "expected_revision": init_res.structured_content["revision"],
                    },
                )
                self.assertFalse(prep_res.is_error)
                tok = prep_res.structured_content["active_tokens"][0]["token"]
                t_info = await client.call_tool(
                    "get_training_info",
                    {"avatar_id": 1, "dispatch_token": tok},
                )
                self.assertFalse(t_info.is_error)
                self.assertEqual(
                    t_info.structured_content["material_mask_strategy"],
                    "entity_and_date_masked",
                )

            # 2. --mode control: 仅 7 个管控工具
            ctrl_params = StdioServerParameters(
                command=sys.executable,
                args=[
                    "-B",
                    "-m",
                    "agent.training.interaction.mcp.v0_2_x.server",
                    "--mode",
                    "control",
                    "--workspace",
                    str(workspace),
                ],
            )
            async with Client(ctrl_params) as ctrl_client:
                ctools = {t.name for t in (await ctrl_client.list_tools()).tools}
                self.assertEqual(len(ctools), 7)
                self.assertIn("init_experiment", ctools)
                self.assertNotIn("get_training_info", ctools)

            # 3. --mode worker: 仅 9 个子代理工具
            worker_params = StdioServerParameters(
                command=sys.executable,
                args=[
                    "-B",
                    "-m",
                    "agent.training.interaction.mcp.v0_2_x.server",
                    "--mode",
                    "worker",
                    "--workspace",
                    str(workspace),
                ],
            )
            async with Client(worker_params) as worker_client:
                wtools = {t.name for t in (await worker_client.list_tools()).tools}
                self.assertEqual(len(wtools), 9)
                self.assertNotIn("init_experiment", wtools)
                self.assertIn("submit_extraction_note", wtools)
                self.assertIn("commit_candidate_generation", wtools)


if __name__ == "__main__":
    unittest.main()
