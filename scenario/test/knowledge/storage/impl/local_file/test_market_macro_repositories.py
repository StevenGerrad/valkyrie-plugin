"""测试本地文件版股本变动表、市场基准与宏观金融只读仓储实现。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest

from scenario.common.enums import Currency, Exchange, HsgtChannel, MarketRegion
from scenario.common.errors import ScenarioDataIntegrityError
from scenario.common.index import MarketIndexId, SecurityCoord
from scenario.knowledge.storage.impl.local_file.macro_data_repository_impl import (
    LocalMacroDataRepository,
)
from scenario.knowledge.storage.impl.local_file.market_benchmark_repository_impl import (
    LocalMarketBenchmarkRepository,
)
from scenario.knowledge.storage.impl.local_file.market_data_repository_impl import (
    LocalMarketDataRepository,
)


class _DummyCompanyIndex:
    """测试用最小 `ResolvedCompanyIndex` 桩。"""

    def __init__(self, company_id: int, dir_name: str) -> None:
        """初始化公司 ID 与目录名。

        :param company_id: 公司整数 ID。
        :param dir_name: 公司物理目录名。
        """
        #: 公司整数 ID。
        self._id = company_id
        #: 公司物理目录名。
        self._dir = dir_name

    def get_company_index(self) -> int:
        """返回公司整数 ID。"""
        return self._id

    def get_company_dir_name(self) -> str:
        """返回公司物理目录名。"""
        return self._dir


class TestMarketMacroRepositories(unittest.TestCase):
    """验证股本表、市场基准与宏观仓储的读取、过滤及数据完整性报错。"""

    def test_share_capital_read_and_anchor_mismatch(self) -> None:
        """验证 `get_share_capital` 正常读回、缺失返 None 及锚点错位报错。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = LocalMarketDataRepository(root)
            comp = _DummyCompanyIndex(1, "0001_test_co")
            coord = SecurityCoord(Exchange.SSE, "600900")
            self.assertIsNone(repo.get_share_capital(comp, coord))

            mdir = root / "companies" / "0001_test_co" / "markets" / "SSE.600900"
            mdir.mkdir(parents=True)
            (mdir / "share_capital.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "security_id": "SSE.600900",
                        "updated_at": "2027-01-01T15:00:00+00:00",
                        "records": [
                            {
                                "effective_date": "2020-01-01",
                                "announced_at": None,
                                "total_shares": "1000",
                                "float_shares": "800",
                                "restricted_shares": "200",
                                "change_reason": "IPO",
                                "source": "eastmoney_datacenter",
                            },
                            {
                                "effective_date": "2021-01-01",
                                "announced_at": None,
                                "total_shares": "1200",
                                "float_shares": "1200",
                                "restricted_shares": "0",
                                "change_reason": "解禁",
                                "source": "eastmoney_datacenter",
                            },
                        ],
                    },
                ),
                encoding="utf-8",
            )
            sched = repo.get_share_capital(comp, coord)
            assert sched is not None
            self.assertEqual(len(sched.records), 2)
            self.assertEqual(sched.active_record_on(date(2020, 6, 1)).total_shares, Decimal("1000"))

            # 破坏 security_id 锚点必须抛出完整性异常
            (mdir / "share_capital.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "security_id": "SSE.600000",
                        "updated_at": "2027-01-01T15:00:00+00:00",
                        "records": [],
                    },
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ScenarioDataIntegrityError):
                repo.get_share_capital(comp, coord)

    def test_market_benchmark_and_macro_repositories(self) -> None:
        """验证指数、估值、两融、沪深港通及利率/汇率/DXY 仓储读回与过滤。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. 写入市场基准夹具
            idx_dir = root / "market" / "indices" / "CSI.000300"
            flows_dir = root / "market" / "flows"
            idx_dir.mkdir(parents=True)
            flows_dir.mkdir(parents=True)
            (root / "market" / "indices.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "updated_at": "2027-01-02T00:00:00+00:00",
                        "indices": {
                            "CSI.000300": {
                                "index_id": "CSI.000300",
                                "code": "000300",
                                "name": "沪深300",
                                "market": "CN",
                                "currency": "CNY",
                                "provider": "csindex",
                                "has_official_valuation": True,
                            },
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (idx_dir / "daily_bars.jsonl").write_text(
                json.dumps({"trade_date": "2024-01-02", "open": "3426", "high": "3426", "low": "3386", "close": "3386", "volume": "100", "amount": "184000000000"}) + "\n",
                encoding="utf-8",
            )
            (idx_dir / "daily_valuation.jsonl").write_text(
                json.dumps({"trade_date": "2024-01-02", "pe_ttm": "10.57", "pb": None, "dividend_yield": None, "source": "csindex"}) + "\n",
                encoding="utf-8",
            )
            (flows_dir / "cn_margin_daily.jsonl").write_text(
                json.dumps({"trade_date": "2024-01-02", "margin_balance": "1500", "short_balance": "100", "total_balance": "1600", "float_market_cap": "60000", "currency": "CNY"}) + "\n",
                encoding="utf-8",
            )
            (flows_dir / "hsgt_daily.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps({"trade_date": "2024-08-19", "channel": "northbound_sh", "currency": "CNY", "buy_amount": None, "sell_amount": None, "total_turnover": "50000000000", "net_buy_amount": None}),
                        json.dumps({"trade_date": "2024-08-19", "channel": "southbound_sh", "currency": "HKD", "buy_amount": "100", "sell_amount": "60", "total_turnover": "160", "net_buy_amount": "40"}),
                    ],
                ) + "\n",
                encoding="utf-8",
            )

            bm_repo = LocalMarketBenchmarkRepository(root)
            indices = bm_repo.list_indices()
            self.assertEqual(len(indices), 1)
            self.assertEqual(indices[0].market, MarketRegion.CN)
            self.assertEqual(len(bm_repo.list_index_daily_bars(MarketIndexId("CSI.000300"))), 1)
            self.assertEqual(bm_repo.list_index_valuations(MarketIndexId("CSI.000300"))[0].pe_ttm, Decimal("10.57"))
            margins = bm_repo.list_cn_margin_records()
            self.assertEqual(margins[0].leverage_ratio_pct(), Decimal("2.5"))
            sb_only = bm_repo.list_hsgt_flow_records(channels={HsgtChannel.SOUTHBOUND_SH})
            self.assertEqual(len(sb_only), 1)
            self.assertEqual(sb_only[0].currency, Currency.HKD)

            # 2. 写入宏观金融夹具
            rates_dir = root / "macro" / "rates"
            fx_dir = root / "macro" / "fx"
            rates_dir.mkdir(parents=True)
            fx_dir.mkdir(parents=True)
            (rates_dir / "cn_lpr.jsonl").write_text(json.dumps({"effective_date": "2024-07-22", "lpr_1y": "3.35", "lpr_5y": "3.85"}) + "\n", encoding="utf-8")
            (rates_dir / "cn_gov_bond_yield.jsonl").write_text(json.dumps({"trade_date": "2024-07-22", "y2": "1.5", "y5": "1.9", "y10": "2.25", "y30": "2.45"}) + "\n", encoding="utf-8")
            (rates_dir / "us_fed_effr.jsonl").write_text(json.dumps({"effective_date": "2024-07-22", "effr": "5.33", "target_rate_lower": "5.25", "target_rate_upper": "5.5"}) + "\n", encoding="utf-8")
            (rates_dir / "us_treasury_yield.jsonl").write_text(json.dumps({"trade_date": "2024-07-22", "m3": "5.4", "y2": "4.5", "y5": "4.2", "y10": "4.25", "y30": "4.45"}) + "\n", encoding="utf-8")
            (fx_dir / "fx_rates_daily.jsonl").write_text(json.dumps({"trade_date": "2024-07-22", "usd_cny": "7.27", "usd_hkd": "7.80", "eur_usd": "1.089", "usd_jpy": "157.0", "source": "frankfurter_ecb"}) + "\n", encoding="utf-8")
            (fx_dir / "dxy_daily.jsonl").write_text(json.dumps({"trade_date": "2024-07-22", "open": "104.1", "high": "104.5", "low": "104.0", "close": "104.3"}) + "\n", encoding="utf-8")

            macro_repo = LocalMacroDataRepository(root)
            self.assertEqual(macro_repo.list_cn_lpr()[0].lpr_5y, Decimal("3.85"))
            self.assertEqual(macro_repo.list_cn_gov_bond_yields()[0].y10, Decimal("2.25"))
            self.assertEqual(macro_repo.list_us_fed_effr()[0].effr, Decimal("5.33"))
            self.assertEqual(macro_repo.list_us_treasury_yields()[0].y10, Decimal("4.25"))
            fx = macro_repo.list_fx_rates()[0]
            self.assertIsNotNone(fx.hkd_cny())
            self.assertEqual(macro_repo.list_dxy_bars()[0].close, Decimal("104.3"))


if __name__ == "__main__":
    unittest.main()
