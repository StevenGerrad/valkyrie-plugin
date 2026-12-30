"""验证 scenario.common.index 中证券坐标解析、排序与异常约束。"""

from __future__ import annotations

import unittest

from scenario.common.enums import Exchange
from scenario.common.errors import ScenarioError, SecurityNotFoundError
from scenario.common.index import SecurityCoord


class TestSecurityCoord(unittest.TestCase):
    """测试 `SecurityCoord` 值对象的解析、格式化、排序与非法输入拦截。"""

    def test_parse_valid_securities(self) -> None:
        """验证标准与小写交易所前缀均可解析并保留证券代码前导零。"""
        sse = SecurityCoord.parse("sse.600900")
        hkex = SecurityCoord.parse("  HKEX.00700  ")

        self.assertEqual(sse.exchange, Exchange.SSE)
        self.assertEqual(sse.code, "600900")
        self.assertEqual(sse.get_security_id(), "SSE.600900")
        self.assertEqual(sse.get_security_coord(), sse)

        self.assertEqual(hkex.exchange, Exchange.HKEX)
        self.assertEqual(hkex.code, "00700")
        self.assertEqual(hkex.get_security_id(), "HKEX.00700")
        self.assertLess(hkex, sse)

    def test_parse_invalid_securities_raises(self) -> None:
        """验证缺分隔符、未知交易所与越界字符均抛出 `SecurityNotFoundError`。"""
        invalid_inputs = [
            "",
            "600900",
            "SSE.600900.EXTRA",
            "NASDAQ.AAPL",
            "SSE.",
            "SSE.../etc",
            "SZSE.000002/evil",
        ]
        for raw in invalid_inputs:
            with self.subTest(raw=raw):
                with self.assertRaises(SecurityNotFoundError) as ctx:
                    SecurityCoord.parse(raw)
                self.assertIsInstance(ctx.exception, ScenarioError)
                self.assertIsInstance(ctx.exception, LookupError)


if __name__ == "__main__":
    unittest.main()
