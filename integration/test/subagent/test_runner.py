"""测试沙箱子代理引擎的单轮直答、多轮工具循环、压缩触发、续聊恢复、并发批跑与安全拦截。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from typing import Any

from pydantic import ValidationError

from integration.llm.tool_client import ToolCallInfo, ToolTurnResponse, ToolTurnUsage
from integration.subagent.mcp_bridge import DownstreamMcpBridge, extract_local_file_paths
from integration.subagent.models import (
    BatchStatus,
    FsPolicySpec,
    SubagentRunSpec,
    SubagentStatus,
    ToolCompactionSpec,
)
from integration.subagent.runner import SubagentRunner


class _FakeToolBackend:
    """可编程的假异步模型后端，用于确定性测试子代理循环与压缩行为。"""

    def __init__(
        self,
        responses: list[ToolTurnResponse],
        *,
        provider: str = "deepseek",
        model: str = "deepseek-flash",
        delay_seconds: float = 0.0,
        fail_on_call: bool = False,
    ) -> None:
        self._responses = list(responses)
        self.provider = provider
        self.model = model
        self._delay = delay_seconds
        self._fail = fail_on_call
        self.received_messages: list[list[dict[str, Any]]] = []
        self.received_tools: list[list[dict[str, Any]] | None] = []
        self.closed = False

    async def complete_turn(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        max_tokens: int | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> ToolTurnResponse:
        if self._delay > 0:
            await asyncio.sleep(self._delay)
        if self._fail:
            raise RuntimeError("模拟上游接口异常")
        self.received_messages.append([dict(m) for m in messages])
        self.received_tools.append(tools)
        return self._responses.pop(0)

    async def aclose(self) -> None:
        self.closed = True


class TestSubagentRunner(unittest.IsolatedAsyncioTestCase):
    """覆盖 SubagentRunner 全部核心路径与安全红线。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name).resolve()
        (self.ws / "skill").mkdir(parents=True)
        (self.ws / "skill" / "SKILL.md").write_text("# 测试知识\n原则：重视现金流。\n", encoding="utf-8")
        (self.ws / "skill" / "big.md").write_text("长文本内容：" + ("核心财务指标分析" * 400), encoding="utf-8")
        (self.ws / "secret").mkdir(parents=True)
        (self.ws / "secret" / "gold.json").write_text('{"gold": "do_not_leak"}', encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_reject_recursive_subagent_in_spec(self) -> None:
        """试图在白名单中挂载 valkyrie-subagent 自身时，DTO 校验层立即拦截。"""
        with self.assertRaises(ValidationError):
            SubagentRunSpec(
                system_prompt="s",
                task_prompt="t",
                allowed_mcp_tools={"valkyrie-subagent": ["run_subagent"]},
            )

    def test_arg_guards_and_file_path_extraction(self) -> None:
        """验证下游 MCP 时间锁护栏与返回体本地文件路径递归提取。"""
        bridge = DownstreamMcpBridge(self.ws)
        guards = {"valkyrie-scenario": {"max_as_of": "2021-07-15"}}
        self.assertIsNone(bridge.check_arg_guards("valkyrie-scenario", {"as_of": "2021-07-15"}, guards))
        self.assertIsNotNone(bridge.check_arg_guards("valkyrie-scenario", {"as_of": "2021-07-16"}, guards))
        self.assertIsNotNone(bridge.check_arg_guards("valkyrie-scenario", {"end_date": "2022-01-01"}, guards))
        self.assertIsNotNone(bridge.check_arg_guards("valkyrie-scenario", {"as_of": "not-a-date"}, guards))

        paths = extract_local_file_paths({
            "items": [
                {"local_pdf_path": "data/scenario/a.pdf"},
                {"nested": {"pdf_path": "data/scenario/b.pdf"}},
                {"local_pdf_path": "data/scenario/a.pdf"},
            ],
        })
        self.assertEqual(paths, ["data/scenario/a.pdf", "data/scenario/b.pdf"])

    async def test_single_turn_judge_and_custom_output_dir(self) -> None:
        """单轮直答模式不暴露任何工具，完整落盘到指定 output_dir。"""
        backend = _FakeToolBackend([
            ToolTurnResponse(
                content='{"score": 0.9, "reason": "一致"}',
                usage=ToolTurnUsage(prompt_tokens=100, completion_tokens=20, total_tokens=120, cache_hit_tokens=64),
            ),
        ])
        runner = SubagentRunner(self.ws, backend_factory=lambda p, m, t: backend)
        spec = SubagentRunSpec(
            session_id="judge_case_1",
            profile="deepseek_v4_1_1214_flash_thinking",
            system_prompt="你是裁判",
            task_prompt="请评分",
            output_dir="traces/step_0001",
            max_turns=1,
        )
        res = await runner.run_subagent(spec)
        await runner.aclose()

        self.assertEqual(res.status, SubagentStatus.COMPLETED)
        self.assertEqual(res.canonical_model_name, "DeepSeek-V4.1-1214-Flash (Thinking)")
        self.assertEqual(res.turns_used, 1)
        self.assertEqual(res.usage.cache_hit_tokens, 64)
        self.assertIsNone(backend.received_tools[0])
        self.assertTrue((self.ws / res.trace_path).exists())
        self.assertTrue((self.ws / res.meta_path).exists())
        self.assertEqual(res.output_dir, "traces/step_0001")

    async def test_multiturn_sandbox_denial_and_continue_session(self) -> None:
        """多轮工具调用拦截越界读取并记录审计，续聊时完整保留上下文与历史统计。"""
        first_backend = _FakeToolBackend([
            ToolTurnResponse(
                content="",
                tool_calls=[
                    ToolCallInfo(id="c1", name="sandbox_read_text_file", arguments='{"path": "secret/gold.json"}'),
                    ToolCallInfo(id="c2", name="sandbox_read_text_file", arguments='{"path": "skill/SKILL.md"}'),
                ],
                usage=ToolTurnUsage(prompt_tokens=200, completion_tokens=30, total_tokens=230),
            ),
            ToolTurnResponse(
                content="基于 SKILL.md，我重视现金流。",
                usage=ToolTurnUsage(prompt_tokens=350, completion_tokens=25, total_tokens=375, cache_hit_tokens=128),
            ),
        ])
        second_backend = _FakeToolBackend([
            ToolTurnResponse(
                content="收到追问，已补充说明。",
                usage=ToolTurnUsage(prompt_tokens=400, completion_tokens=20, total_tokens=420, cache_hit_tokens=300),
            ),
        ])
        backends = [first_backend, second_backend]
        runner = SubagentRunner(self.ws, backend_factory=lambda p, m, t: backends.pop(0))

        spec = SubagentRunSpec(
            session_id="actor_case_1",
            profile="deepseek_v4_1_1214_flash_thinking",
            system_prompt="你是只读演员",
            task_prompt="先看知识再作答",
            output_dir="traces/step_0002",
            fs_policy=FsPolicySpec(read_roots=["skill"]),
            max_turns=5,
        )
        res1 = await runner.run_subagent(spec)
        self.assertEqual(res1.status, SubagentStatus.COMPLETED)
        self.assertEqual(res1.turns_used, 2)
        self.assertEqual(len(res1.sandbox_denials), 1)
        self.assertEqual(res1.sandbox_denials[0].target, "secret/gold.json")
        self.assertEqual(res1.tool_counts.get("sandbox_read_text_file"), 1)

        meta1 = json.loads((self.ws / res1.meta_path).read_text(encoding="utf-8"))
        self.assertFalse(meta1["passed_sandbox_audit"])

        # 续聊验证：复用同一 session_id 与 output_dir。
        res2 = await runner.continue_subagent(
            session_id="actor_case_1",
            user_message="请补充一句话",
            output_dir="traces/step_0002",
        )
        await runner.aclose()

        self.assertEqual(res2.status, SubagentStatus.COMPLETED)
        self.assertEqual(res2.turns_used, 3)
        self.assertEqual(res2.final_output, "收到追问，已补充说明。")
        self.assertEqual(len(res2.sandbox_denials), 1)
        self.assertEqual(res2.usage.cache_hit_tokens, 428)
        # 续聊时发送给模型的消息包含了前面完整历史及本轮追问。
        self.assertEqual(second_backend.received_messages[0][-1]["content"], "请补充一句话")

    async def test_compaction_triggers_while_disk_messages_stay_lossless(self) -> None:
        """长工具输出在多轮内触发折叠压缩，但磁盘 .messages.json 保留 100% 原始长文本。"""
        backend = _FakeToolBackend([
            ToolTurnResponse(
                content="",
                tool_calls=[ToolCallInfo(id="t1", name="sandbox_read_text_file", arguments='{"path": "skill/big.md"}')],
                usage=ToolTurnUsage(prompt_tokens=100, completion_tokens=20, total_tokens=120),
            ),
            ToolTurnResponse(
                content="",
                tool_calls=[ToolCallInfo(id="t2", name="sandbox_read_text_file", arguments='{"path": "skill/SKILL.md"}')],
                usage=ToolTurnUsage(prompt_tokens=3000, completion_tokens=20, total_tokens=3020),
            ),
            ToolTurnResponse(
                content="压缩后依然顺利完成总结。",
                usage=ToolTurnUsage(prompt_tokens=600, completion_tokens=20, total_tokens=620),
            ),
        ])
        runner = SubagentRunner(self.ws, backend_factory=lambda p, m, t: backend)
        spec = SubagentRunSpec(
            session_id="compact_case_1",
            profile="deepseek_v4_1_1214_flash_thinking",
            system_prompt="s",
            task_prompt="连续读取两份文件",
            output_dir="traces/compact",
            fs_policy=FsPolicySpec(read_roots=["skill"]),
            context_limit_tokens=4096,
            compaction=ToolCompactionSpec(
                enabled=True,
                trigger_ratio=0.30,
                keep_recent_turns=1,
                min_tool_chars_to_fold=300,
            ),
            max_turns=5,
        )
        res = await runner.run_subagent(spec)
        await runner.aclose()

        self.assertEqual(res.status, SubagentStatus.COMPLETED)
        self.assertGreaterEqual(res.compaction_events, 1)
        # 第 3 轮发给模型的历史 t1 工具输出已被折叠。
        turn3_tool1 = backend.received_messages[2][3]["content"]
        self.assertIn("[历史工具输出已折叠]", turn3_tool1)
        # 但磁盘 .messages.json 中 t1 依然完整无损。
        saved_state = json.loads((self.ws / "traces/compact/compact_case_1.messages.json").read_text(encoding="utf-8"))
        self.assertNotIn("[历史工具输出已折叠]", saved_state["messages"][3]["content"])
        self.assertGreater(len(saved_state["messages"][3]["content"]), 2000)

    async def test_batch_concurrency_and_partial_failure_isolation(self) -> None:
        """并发批跑遵守信号量，单项异常不中断其他子代理。"""
        counter = {"idx": 0}

        def _factory(provider: str | None, model: str | None, timeout: float | None) -> _FakeToolBackend:
            cur = counter["idx"]
            counter["idx"] += 1
            if cur == 1:
                return _FakeToolBackend([], fail_on_call=True)
            return _FakeToolBackend(
                [ToolTurnResponse(content=f"ok-{cur}", usage=ToolTurnUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15))],
                delay_seconds=0.05,
            )

        runner = SubagentRunner(self.ws, backend_factory=_factory)
        tasks = [
            SubagentRunSpec(
                session_id=f"batch_t{i}",
                profile="deepseek_v4_1_1214_flash_nothink",
                system_prompt="s",
                task_prompt=f"task {i}",
                output_dir="traces/batch",
                max_turns=1,
            )
            for i in range(3)
        ]
        detail = await runner.start_subagent_batch(tasks, max_concurrency=2, wait_seconds=5.0)
        polled = runner.get_batch_status(detail.batch_id)
        await runner.aclose()

        self.assertEqual(detail.status, BatchStatus.COMPLETED)
        self.assertEqual(polled.total, 3)
        self.assertEqual(polled.completed, 3)
        self.assertEqual(polled.failed, 1)
        self.assertEqual(polled.results[0].status, SubagentStatus.COMPLETED)
        self.assertEqual(polled.results[1].status, SubagentStatus.FAILED)
        self.assertEqual(polled.results[2].status, SubagentStatus.COMPLETED)

    async def test_timeout_and_max_turns(self) -> None:
        """总超时返回 FAILED，达到 max_turns 返回 MAX_TURNS_REACHED 且不泄露原始工具 JSON。"""
        slow_backend = _FakeToolBackend(
            [ToolTurnResponse(content="late")],
            delay_seconds=3.0,
        )
        runner1 = SubagentRunner(self.ws, backend_factory=lambda p, m, t: slow_backend)
        res_to = await runner1.run_subagent(
            SubagentRunSpec(
                session_id="timeout_1",
                profile="deepseek_v4_1_1214_flash_thinking",
                system_prompt="s",
                task_prompt="t",
                output_dir="traces/to",
                max_turns=1,
                timeout_seconds=1.1,
            ),
        )
        await runner1.aclose()
        self.assertEqual(res_to.status, SubagentStatus.FAILED)
        self.assertIn("超时", res_to.error or "")

        loop_backend = _FakeToolBackend([
            ToolTurnResponse(
                content="正在查看文件",
                tool_calls=[ToolCallInfo(id="x1", name="sandbox_list_dir", arguments='{"path": "skill"}')],
            ),
        ])
        runner2 = SubagentRunner(self.ws, backend_factory=lambda p, m, t: loop_backend)
        res_max = await runner2.run_subagent(
            SubagentRunSpec(
                session_id="maxturn_1",
                profile="deepseek_v4_1_1214_flash_thinking",
                system_prompt="s",
                task_prompt="t",
                output_dir="traces/mt",
                fs_policy=FsPolicySpec(read_roots=["skill"]),
                max_turns=1,
            ),
        )
        await runner2.aclose()
        self.assertEqual(res_max.status, SubagentStatus.MAX_TURNS_REACHED)
        self.assertEqual(res_max.final_output, "正在查看文件")


if __name__ == "__main__":
    unittest.main()
