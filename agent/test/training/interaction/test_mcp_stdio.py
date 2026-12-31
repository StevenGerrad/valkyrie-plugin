"""通过独立 stdio 子进程端到端验证重构后的 valkyrie-training MCP 服务 11 个工具与隔离边界。"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

from mcp import Client, StdioServerParameters

from agent.test.fixture_builder import build_synthetic_workspace


class TrainingMcpStdioTest(unittest.IsolatedAsyncioTestCase):
    """使用官方 MCP Client 连接独立 stdio 服务端验证显式 dataset_id、极简回执与乐观锁全链路。"""

    async def test_stdio_end_to_end_and_avatar_scope_guard(self) -> None:
        """验证 11 个工具注册完整、跨进程热身+常规步推进成功，且 avatar-id 绑定隔离生效。"""
        with tempfile.TemporaryDirectory() as directory:
            workspace = build_synthetic_workspace(Path(directory))
            params = StdioServerParameters(
                command=sys.executable,
                args=[
                    "-B",
                    "-m",
                    "agent.training.interaction.mcp.server",
                    "--workspace",
                    str(workspace),
                    "--avatar-id",
                    "1",
                ],
            )
            async with Client(params) as client:
                tools = await client.list_tools()
                expected_tools = {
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
                    "get_background_overview",
                    "get_company_background",
                    "get_background_market_prices",
                    "get_background_pdf_info",
                    "search_background_pdf",
                    "read_background_pdf_pages",
                }
                self.assertEqual({t.name for t in tools.tools}, expected_tools)

                out_of_scope = await client.call_tool(
                    "get_experiment_status",
                    {"avatar_id": 2, "experiment_id": "exp-stdio"},
                )
                self.assertTrue(out_of_scope.is_error)
                self.assertIn("授权范围", out_of_scope.content[0].text)

                missing_exp = await client.call_tool(
                    "get_experiment_status",
                    {"avatar_id": 1, "experiment_id": "exp-missing"},
                )
                self.assertFalse(missing_exp.is_error)
                self.assertEqual(missing_exp.structured_content, {"result": None})

                # 1. 初始化 2 步实验（dataset_id 与 skill_version 必填）
                init_res = await client.call_tool(
                    "init_experiment",
                    {
                        "avatar_id": 1,
                        "dataset_id": "common_dataset",
                        "experiment_id": "exp-stdio",
                        "skill_version": "v0.0.2",
                        "warmup_end_step": 1,
                        "max_step": 2,
                        "actor_shard_size": 5,
                        "judge_shard_size": 3,
                        "general_window_cap": 45,
                    },
                )
                self.assertFalse(init_res.is_error)
                self.assertEqual(init_res.structured_content["state_machine_version"], "0.0.x")
                self.assertEqual(init_res.structured_content["skill_version"], "v0.0.2")
                policy = init_res.structured_content["gate_policy"]
                self.assertAlmostEqual(policy["forward_pass_score"], 0.10)
                self.assertAlmostEqual(policy["regression_min_score"], 0.20)
                self.assertEqual(policy["general_window_cap"], 45)
                rev = init_res.structured_content["revision"]

                # 2. Step 1 热身推进
                prep1 = await client.call_tool(
                    "prepare_step",
                    {"avatar_id": 1, "experiment_id": "exp-stdio", "expected_revision": rev},
                )
                self.assertFalse(prep1.is_error)
                b1_tok = prep1.structured_content["step_progress"]["active_tokens"][0]["dispatch_token"]

                t_info1 = await client.call_tool(
                    "get_training_info",
                    {"avatar_id": 1, "dispatch_token": b1_tok},
                )
                self.assertFalse(t_info1.is_error)
                self.assertEqual(len(t_info1.structured_content["units"]), 1)

                commit1 = await client.call_tool(
                    "commit_candidate_generation",
                    {
                        "avatar_id": 1,
                        "dispatch_token": b1_tok,
                        "change_summary": "stdio 热身步提交",
                    },
                )
                self.assertFalse(commit1.is_error)
                self.assertEqual(
                    set(commit1.structured_content.keys()),
                    {"step", "candidate_generation_id"},
                )

                st_after_w = await client.call_tool(
                    "get_experiment_status",
                    {"avatar_id": 1, "experiment_id": "exp-stdio"},
                )
                gate1 = await client.call_tool(
                    "evaluate_step_gate",
                    {
                        "avatar_id": 1,
                        "experiment_id": "exp-stdio",
                        "expected_revision": st_after_w.structured_content["result"]["revision"],
                    },
                )
                self.assertFalse(gate1.is_error)
                self.assertEqual(gate1.structured_content["decision"], "PROMOTE_WARMUP")
                self.assertEqual(gate1.structured_content["current_step"], 2)

                # 3. Step 2 常规双轨推进至 COMPLETED
                prep2 = await client.call_tool(
                    "prepare_step",
                    {
                        "avatar_id": 1,
                        "experiment_id": "exp-stdio",
                        "expected_revision": gate1.structured_content["revision"],
                    },
                )
                self.assertFalse(prep2.is_error)
                tokens_s2 = prep2.structured_content["step_progress"]["active_tokens"]
                a1_tok2 = next(
                    t["dispatch_token"] for t in tokens_s2 if t["role"] == "A1_FORWARD_ACTOR"
                )
                b1_tok2 = next(
                    t["dispatch_token"] for t in tokens_s2 if t["role"] == "B1_TRAINER"
                )

                illegal_call = await client.call_tool(
                    "get_training_info",
                    {"avatar_id": 1, "dispatch_token": a1_tok2},
                )
                self.assertTrue(illegal_call.is_error)
                self.assertIn("角色越权", illegal_call.content[0].text)

                await client.call_tool(
                    "commit_candidate_generation",
                    {
                        "avatar_id": 1,
                        "dispatch_token": b1_tok2,
                        "change_summary": "stdio Step 2 更新",
                    },
                )

                for actor_role, judge_role in (
                    ("A1_FORWARD_ACTOR", "A2_FORWARD_JUDGE"),
                    ("B2_REGRESSION_ACTOR", "B3_REGRESSION_JUDGE"),
                ):
                    st_cur = await client.call_tool(
                        "get_experiment_status",
                        {"avatar_id": 1, "experiment_id": "exp-stdio"},
                    )
                    act_list = [
                        t["dispatch_token"]
                        for t in st_cur.structured_content["result"]["step_progress"]["active_tokens"]
                        if t["role"] == actor_role
                    ]
                    for tk in act_list:
                        q_res = await client.call_tool(
                            "get_exam_questions",
                            {"avatar_id": 1, "dispatch_token": tk},
                        )
                        answers = [
                            {
                                "key": q["key"],
                                "answer": "持仓加仓",
                                "reasoning": "估值与回购支撑",
                                "cited_refs": ["SKILL.md"],
                            }
                            for q in q_res.structured_content["questions"]
                        ]
                        sub_p = await client.call_tool(
                            "submit_exam_predictions",
                            {"avatar_id": 1, "dispatch_token": tk, "answers": answers},
                        )
                        self.assertFalse(sub_p.is_error)

                    st_j = await client.call_tool(
                        "get_experiment_status",
                        {"avatar_id": 1, "experiment_id": "exp-stdio"},
                    )
                    jdg_list = [
                        t["dispatch_token"]
                        for t in st_j.structured_content["result"]["step_progress"]["active_tokens"]
                        if t["role"] == judge_role
                    ]
                    for jtk in jdg_list:
                        pkt = await client.call_tool(
                            "get_scoring_packet",
                            {"avatar_id": 1, "dispatch_token": jtk},
                        )
                        scores = [
                            {
                                "key": it["key"],
                                "point_scores": [
                                    {
                                        "point_index": pt["point_index"],
                                        "verdict": "hit",
                                        "rationale": "命中核心语义",
                                    }
                                    for pt in it["scoring_points"]
                                ],
                                "noise_flag": False,
                            }
                            for it in pkt.structured_content["items"]
                        ]
                        sub_s = await client.call_tool(
                            "submit_exam_scores",
                            {"avatar_id": 1, "dispatch_token": jtk, "scores": scores},
                        )
                        self.assertFalse(sub_s.is_error)

                st_final = await client.call_tool(
                    "get_experiment_status",
                    {"avatar_id": 1, "experiment_id": "exp-stdio"},
                )
                gate2 = await client.call_tool(
                    "evaluate_step_gate",
                    {
                        "avatar_id": 1,
                        "experiment_id": "exp-stdio",
                        "expected_revision": st_final.structured_content["result"]["revision"],
                    },
                )
                self.assertFalse(gate2.is_error)
                self.assertEqual(gate2.structured_content["decision"], "PROMOTE")
                self.assertEqual(gate2.structured_content["experiment_status"], "COMPLETED")


if __name__ == "__main__":
    unittest.main()
