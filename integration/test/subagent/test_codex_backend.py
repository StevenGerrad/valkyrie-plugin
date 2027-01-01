"""验证本地 Codex CLI 子代理后端的命令构造、JSONL 越界审计与 SubagentRunner 路由集成。"""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import unittest

from integration.subagent import (
    FsPolicySpec,
    ModelParamsSpec,
    SubagentRunResult,
    SubagentRunSpec,
    SubagentRunner,
    SubagentStatus,
    TokenUsageSummary,
    audit_codex_jsonl_events,
    build_codex_exec_command,
    load_subagent_config,
    resolve_model_selection,
)


class _FakeCodexBackend:
    """单元测试专用假 Codex 后端（不拉起真实子进程，验证 runner 路由与续聊透传）。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def execute(self, **kwargs: object) -> SubagentRunResult:
        self.calls.append(dict(kwargs))
        store = kwargs["store"]
        model = str(kwargs["model"])
        resume_tid = kwargs.get("resume_thread_id")
        tid = str(resume_tid or "thread_fake_001")
        meta = {
            "session_id": store.session_id,
            "provider": "codex",
            "model": model,
            "codex_thread_id": tid,
            "fs_policy": kwargs["fs_policy"].model_dump(),
            "model_params": kwargs["params"].model_dump(),
            "allowed_mcp_tools": kwargs["allowed_mcp_tools"],
            "mcp_arg_guards": kwargs["mcp_arg_guards"],
            "context_limit_tokens": kwargs["context_limit"],
            "max_turns": kwargs["max_turns"],
            "timeout_seconds": kwargs["timeout_seconds"],
            "usage": TokenUsageSummary(prompt_tokens=10, completion_tokens=5, total_tokens=15).model_dump(),
            "tool_counts": {},
            "compaction_events": 0,
            "sandbox_denials": [],
            "turns_used": 1,
        }
        store.save_checkpoint(meta=meta, messages=[], dynamic_read_files=[])
        return SubagentRunResult(
            session_id=store.session_id,
            status=SubagentStatus.COMPLETED,
            provider="codex",
            model=model,
            final_output=f"codex_ok:{tid}",
            turns_used=1,
            usage=TokenUsageSummary(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            tool_counts={},
            compaction_events=0,
            sandbox_denials=[],
            trace_path=store.trace_rel_path,
            meta_path=store.meta_rel_path,
            output_dir=store.output_dir_rel,
            duration_seconds=0.01,
        )


class TestCodexBackend(unittest.TestCase):
    """覆盖 Codex CLI 档案解析、隔离命令构造、JSONL 越界审计与 Runner 集成。"""

    def test_codex_terra_medium_profile_resolves_to_gpt61_terra(self) -> None:
        catalog = load_subagent_config()
        self.assertIn("codex_gpt_6_1_terra_medium", catalog.profiles)
        provider, model, canonical, params, ctx = resolve_model_selection(
            profile="codex_gpt_6_1_terra_medium",
        )
        self.assertEqual(provider, "codex")
        self.assertEqual(model, "gpt-6.1-terra")
        self.assertEqual(canonical, "GPT-6.1-Terra (effort=medium)")
        self.assertEqual(params.extra_body.get("effort"), "medium")
        self.assertEqual(ctx, 500_000)

        # 验证新增可选经济备用编码池档案 codex_gpt_reserve_low
        r_prov, r_model, r_canon, _, r_ctx = resolve_model_selection(
            profile="codex_gpt_reserve_low",
        )
        self.assertEqual(r_prov, "codex")
        self.assertEqual(r_model, "gpt-reserve")
        self.assertEqual(r_canon, "GPT-Reserve (effort=low)")
        self.assertEqual(r_ctx, 272_000)

    def test_build_codex_exec_command_isolation_and_mcp_allowlist(self) -> None:
        ws = Path("f:/research/project/valkyrie-plugin")
        cwd = ws / "training" / "demo" / "generations" / "v0001" / "skill"
        cmd = build_codex_exec_command(
            codex_exe=Path("C:/fake/codex.exe"),
            workspace_root=ws,
            sandbox_cwd=cwd,
            model="gpt-6-sol",
            effort="low",
            writable=False,
            allowed_mcp_tools={
                "valkyrie-training-v0-1": ["get_exam_questions", "submit_exam_predictions"],
                "valkyrie-dataset": ["resolve_background_companies"],
            },
            mcp_arg_guards={
                "valkyrie-dataset": {
                    "locked_args": {"avatar_id": 1, "dataset_id": "dataset_v2"},
                    "max_as_of": "2021-06-08T15:58:39+08:00",
                },
            },
        )
        self.assertIn("--ignore-user-config", cmd)
        self.assertIn("--no-subagents", cmd)
        self.assertIn("--no-read-memories", cmd)
        self.assertIn("--ephemeral", cmd)
        self.assertIn("read-only", cmd)
        self.assertTrue(any("enabled_tools=" in arg for arg in cmd))
        self.assertTrue(any('tools.get_exam_questions.approval_mode="approve"' in arg for arg in cmd))
        self.assertTrue(any("agent.dataset.interaction.mcp.server" in arg for arg in cmd))
        self.assertTrue(any("--dataset-id" in arg and "dataset_v2" in arg for arg in cmd))
        self.assertTrue(any("--max-as-of" in arg and "2021-06-08T15:58:39+08:00" in arg for arg in cmd))

        resume_cmd = build_codex_exec_command(
            codex_exe=Path("C:/fake/codex.exe"),
            workspace_root=ws,
            sandbox_cwd=cwd,
            model="gpt-6-sol",
            effort="low",
            writable=True,
            allowed_mcp_tools={},
            resume_thread_id="tid_123",
        )
        self.assertEqual(resume_cmd[1:4], ["exec", "resume", "tid_123"])
        self.assertIn("-s", resume_cmd)
        self.assertIn("workspace-write", resume_cmd)
        self.assertIn("--approve-for-me", resume_cmd)

    def test_audit_codex_jsonl_events_catches_escape_and_denied_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            sandbox = ws / "training" / "exp1" / "generations" / "v0001" / "skill"
            sandbox.mkdir(parents=True, exist_ok=True)
            events = [
                {"type": "thread.started", "thread_id": "t_audit_1"},
                {
                    "type": "item.completed",
                    "item": {
                        "type": "command_execution",
                        "command": "type ../../../../dataset/shi_shi_jiu_cai/dataset_v2.json",
                    },
                },
                {
                    "type": "item.completed",
                    "item": {
                        "type": "command_execution",
                        "command": "type references/provenance.json",
                    },
                },
                {
                    "type": "item.completed",
                    "item": {
                        "type": "mcp_tool_call",
                        "server": "valkyrie_training_v0_1",
                        "tool": "get_scoring_packet",
                        "arguments": {"avatar_id": 1},
                    },
                },
                {
                    "type": "item.completed",
                    "item": {
                        "type": "mcp_tool_call",
                        "server": "valkyrie_dataset",
                        "tool": "resolve_background_companies",
                        "arguments": {"query": "银亿", "as_of": "2021-07-02T16:00:00+08:00"},
                    },
                },
                {
                    "type": "item.completed",
                    "item": {"type": "agent_message", "text": "done"},
                },
                {
                    "type": "turn.completed",
                    "usage": {"input_tokens": 120, "cached_input_tokens": 20, "output_tokens": 30},
                },
            ]
            tid, out, usage, counts, denials, turns = audit_codex_jsonl_events(
                events,
                workspace_root=ws,
                sandbox_cwd=sandbox,
                fs_policy=FsPolicySpec(
                    read_roots=["training/exp1/generations/v0001/skill"],
                    deny_globs=["**/provenance*.json"],
                ),
                allowed_mcp_tools={
                    "valkyrie-training-v0-1": ["get_exam_questions"],
                    "valkyrie-dataset": ["resolve_background_companies"],
                },
                mcp_arg_guards={
                    "valkyrie-dataset": {
                        "max_as_of": "2021-06-08T15:58:39+08:00",
                    },
                },
            )
            self.assertEqual(tid, "t_audit_1")
            self.assertEqual(out, "done")
            self.assertEqual(usage.total_tokens, 150)
            self.assertEqual(turns, 1)
            self.assertGreaterEqual(len(denials), 4)
            self.assertIn("get_scoring_packet", counts)

    def test_runner_routes_codex_profile_and_continue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            fake = _FakeCodexBackend()
            runner = SubagentRunner(ws, codex_backend=fake)  # type: ignore[arg-type]

            async def _run() -> None:
                res1 = await runner.run_subagent(
                    SubagentRunSpec(
                        profile="codex_gpt_6_1_terra_medium",
                        system_prompt="sys",
                        task_prompt="hello",
                        output_dir="logs/test_codex",
                    ),
                )
                self.assertEqual(res1.status, SubagentStatus.COMPLETED)
                self.assertEqual(res1.provider, "codex")
                self.assertEqual(res1.model, "gpt-6.1-terra")
                res2 = await runner.continue_subagent(
                    session_id=res1.session_id,
                    user_message="follow up",
                    output_dir="logs/test_codex",
                )
                self.assertEqual(res2.final_output, "codex_ok:thread_fake_001")
                self.assertEqual(fake.calls[1]["resume_thread_id"], "thread_fake_001")

            asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
