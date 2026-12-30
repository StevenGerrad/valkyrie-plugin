"""验证 LocalMarketDataRepository 的日线 JSONL 与 ISO 20022 除权 JSON 读取及校验。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest

from scenario.common.enums import CorporateActionType, Currency, Exchange
from scenario.common.errors import ScenarioDataIntegrityError
from scenario.common.index import SecurityCoord
from scenario.knowledge.storage.impl.local_file.market_data_repository_impl import (
    LocalMarketDataRepository,
)


@dataclass(frozen=True)
class _ResolvedCompanyRef:
    """测试用已核验公司身份索引。"""

    #: 公司 ID。
    company_id: int
    #: 冻结目录名。
    dir_name: str

    def get_company_index(self) -> int:
        """读取公司整数 ID。

        :returns: 公司 ID。
        """
        return self.company_id

    def get_company_dir_name(self) -> str:
        """读取物理目录名。

        :returns: 目录名。
        """
        return self.dir_name


class TestLocalMarketDataRepository(unittest.TestCase):
    """覆盖日线区段过滤、日期乱序拦截与除权事件锚点/必填字段核验。"""

    def test_read_bars_and_corporate_actions(self) -> None:
        """验证正常日线切片与标准除权事件的完整读回。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            company = _ResolvedCompanyRef(1, "0001_chang_jiang_dian_li")
            sec = SecurityCoord(Exchange.SSE, "600900")
            market_dir = root / "companies" / company.dir_name / "markets" / sec.get_security_id()
            market_dir.mkdir(parents=True)

            bars = [
                {"trade_date": "2021-06-08", "open": "20.1", "high": "20.4", "low": "20.0", "close": "20.2", "volume": "1000", "amount": "20200"},
                {"trade_date": "2021-06-09", "open": "20.2", "high": "20.5", "low": "20.1", "close": "20.3", "volume": "2000", "amount": None},
                {"trade_date": "2021-06-10", "open": "20.3", "high": "20.6", "low": "20.2", "close": "20.32", "volume": "3000", "amount": "60960"},
            ]
            (market_dir / "daily_bars.jsonl").write_text(
                "\n".join(json.dumps(r) for r in bars) + "\n",
                encoding="utf-8",
            )
            (market_dir / "corporate_actions.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "security_id": "SSE.600900",
                        "currency": "CNY",
                        "updated_at": "2026-12-29T15:00:00+00:00",
                        "events": [
                            {
                                "event_type": "cash_dividend",
                                "ex_date": "2021-07-08",
                                "cash_amount": "0.7",
                                "source": "eastmoney",
                            },
                        ],
                    },
                ),
                encoding="utf-8",
            )

            repo = LocalMarketDataRepository(root)
            sliced = repo.list_daily_bars(
                company,
                sec,
                start_date=date(2021, 6, 9),
                end_date=date(2021, 6, 10),
            )
            self.assertEqual([b.trade_date for b in sliced], [date(2021, 6, 9), date(2021, 6, 10)])
            self.assertIsNone(sliced[0].amount)
            self.assertEqual(sliced[1].close, Decimal("20.32"))

            schedule = repo.get_corporate_actions(company, sec)
            self.assertIsNotNone(schedule)
            assert schedule is not None
            self.assertEqual(schedule.currency, Currency.CNY)
            self.assertEqual(schedule.events[0].event_type, CorporateActionType.CASH_DIVIDEND)
            self.assertEqual(schedule.events[0].cash_amount, Decimal("0.7"))

    def test_unordered_bars_and_mismatched_anchor_raise(self) -> None:
        """验证日线日期重复及除权文件 `security_id` 锚点错位均立即抛出完整性异常。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            company = _ResolvedCompanyRef(1, "0001_chang_jiang_dian_li")
            sec = SecurityCoord(Exchange.SSE, "600900")
            market_dir = root / "companies" / company.dir_name / "markets" / sec.get_security_id()
            market_dir.mkdir(parents=True)

            dup_bars = [
                {"trade_date": "2021-06-10", "open": "20", "high": "20", "low": "20", "close": "20", "volume": "100", "amount": "2000"},
                {"trade_date": "2021-06-10", "open": "20", "high": "20", "low": "20", "close": "20", "volume": "100", "amount": "2000"},
            ]
            (market_dir / "daily_bars.jsonl").write_text(
                "\n".join(json.dumps(r) for r in dup_bars),
                encoding="utf-8",
            )
            (market_dir / "corporate_actions.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "security_id": "SZSE.000002",
                        "currency": "CNY",
                        "updated_at": "2026-12-29T15:00:00+00:00",
                        "events": [],
                    },
                ),
                encoding="utf-8",
            )

            repo = LocalMarketDataRepository(root)
            with self.assertRaises(ScenarioDataIntegrityError):
                repo.list_daily_bars(company, sec)
            with self.assertRaises(ScenarioDataIntegrityError):
                repo.get_corporate_actions(company, sec)


if __name__ == "__main__":
    unittest.main()
