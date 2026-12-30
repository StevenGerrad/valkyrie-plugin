"""测试历史工具输出无损折叠压缩器（Tier-1 Compaction）。"""

from __future__ import annotations

import copy
import unittest

from integration.subagent.compactor import (
    build_compacted_active_messages,
    estimate_messages_tokens,
    estimate_text_tokens,
)
from integration.subagent.models import ToolCompactionSpec


class TestToolCompactor(unittest.TestCase):
    """验证工具输出折叠阈值、最近轮次保护与原始消息无损性。"""

    def _make_conversation(self) -> list[dict]:
        """构造包含 3 轮工具调用的完整多轮消息列表。"""
        big_1 = "第一轮超大财报摘要正文：" + ("现金流与毛利率数据" * 260)
        big_2 = "第二轮超大公告正文：" + ("分红预案与股东大会决议" * 260)
        small_1 = '{"ok": true}'
        recent_big = "最新一轮读取的重点正文：" + ("核心结论与估值锚点" * 260)
        return [
            {"role": "system", "content": "你是测试子代理"},
            {"role": "user", "content": "请分析这份材料"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "sandbox_read_pdf_pages", "arguments": '{"path":"a.pdf","start_page":1,"end_page":5}'},
                    },
                    {
                        "id": "call_1b",
                        "type": "function",
                        "function": {"name": "sandbox_list_dir", "arguments": '{"path":"docs"}'},
                    },
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": big_1},
            {"role": "tool", "tool_call_id": "call_1b", "content": small_1},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_2",
                        "type": "function",
                        "function": {"name": "sandbox_read_pdf_pages", "arguments": '{"path":"a.pdf","start_page":6,"end_page":10}'},
                    },
                ],
            },
            {"role": "tool", "tool_call_id": "call_2", "content": big_2},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_3",
                        "type": "function",
                        "function": {"name": "sandbox_read_text_file", "arguments": '{"path":"note.md"}'},
                    },
                ],
            },
            {"role": "tool", "tool_call_id": "call_3", "content": recent_big},
        ]

    def test_no_compaction_when_under_threshold(self) -> None:
        """未达上下文阈值时返回原样副本，不触发任何折叠。"""
        messages = self._make_conversation()
        active, compacted, folded = build_compacted_active_messages(
            messages,
            context_limit_tokens=128_000,
            spec=ToolCompactionSpec(enabled=True, trigger_ratio=0.65, keep_recent_turns=1, min_tool_chars_to_fold=500),
        )
        self.assertFalse(compacted)
        self.assertEqual(folded, 0)
        self.assertEqual(active, messages)

    def test_folds_only_old_large_tool_outputs_losslessly(self) -> None:
        """超阈值时仅折叠早期超长工具输出，保护最近轮次且绝不破坏配对或篡改原列表。"""
        messages = self._make_conversation()
        snapshot = copy.deepcopy(messages)
        spec = ToolCompactionSpec(
            enabled=True,
            trigger_ratio=0.30,
            keep_recent_turns=1,
            min_tool_chars_to_fold=500,
        )
        active, compacted, folded = build_compacted_active_messages(
            messages,
            context_limit_tokens=4096,
            spec=spec,
        )
        # 原列表保持 100% 无损未变。
        self.assertEqual(messages, snapshot)
        self.assertTrue(compacted)
        # call_1 和 call_2 被折叠，call_1b 因过短未折叠，call_3 因属最近 1 轮受保护未折叠。
        self.assertEqual(folded, 2)
        self.assertEqual(len(active), len(messages))
        self.assertIn("[历史工具输出已折叠]", active[3]["content"])
        self.assertIn("sandbox_read_pdf_pages", active[3]["content"])
        self.assertEqual(active[4]["content"], '{"ok": true}')
        self.assertIn("[历史工具输出已折叠]", active[6]["content"])
        self.assertEqual(active[8]["content"], messages[8]["content"])
        # 验证折叠后活跃消息估算 Token 显著下降。
        self.assertLess(estimate_messages_tokens(active), estimate_messages_tokens(messages))

    def test_disabled_compaction_returns_unmodified(self) -> None:
        """显式关闭压缩时不折叠任何输出。"""
        messages = self._make_conversation()
        active, compacted, folded = build_compacted_active_messages(
            messages,
            context_limit_tokens=4096,
            spec=ToolCompactionSpec(enabled=False, trigger_ratio=0.2, keep_recent_turns=1, min_tool_chars_to_fold=200),
        )
        self.assertFalse(compacted)
        self.assertEqual(folded, 0)
        self.assertEqual(active, messages)

    def test_token_estimator_handles_empty_and_cjk(self) -> None:
        """空字符串估为 0，中英文混排返回正整数。"""
        self.assertEqual(estimate_text_tokens(""), 0)
        self.assertGreater(estimate_text_tokens("万科A 2020年营业收入 4191.1亿元"), 10)


if __name__ == "__main__":
    unittest.main()
