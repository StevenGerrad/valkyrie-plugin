"""测试 ScenarioReadServiceImpl 新增的 7 个 Phase 1C-1 只读查询方法与强制 as_of 零泄露。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest

from scenario.common.enums import BarPeriod, HsgtChannel, RateSeriesType, ValuationWindow
from scenario.common.errors import MarketIndexNotFoundError
from scenario.common.index import MarketIndexId, SecurityCoord
from scenario.knowledge.service.scenario_read.dto.market_macro_dto import (
    GetIndexPricesParam,
    GetIndexValuationParam,
    GetMacroFxParam,
    GetMacroRatesParam,
    GetMarketFlowsParam,
    GetSecurityCapitalMetricsParam,
)
from scenario.knowledge.service.scenario_read.impl.scenario_read_service_impl import (
    ScenarioReadServiceImpl,
)
from scenario.knowledge.storage.impl.local_file.announcement_repository_impl import (
    LocalAnnouncementRepository,
)
from scenario.knowledge.storage.impl.local_file.company_repository_impl import (
    LocalCompanyRepository,
)
from scenario.knowledge.storage.impl.local_file.financial_report_repository_impl import (
    LocalFinancialReportRepository,
)
from scenario.knowledge.storage.impl.local_file.macro_data_repository_impl import (
    LocalMacroDataRepository,
)
from scenario.knowledge.storage.impl.local_file.market_benchmark_repository_impl import (
    LocalMarketBenchmarkRepository,
)
from scenario.knowledge.storage.impl.local_file.market_data_repository_impl import (
    LocalMarketDataRepository,
)


class TestMarketMacroReadService(unittest.IsolatedAsyncioTestCase):
    """在隔离工作区端到端测试 7 个新服务方法的时间锁与计算逻辑。"""

    def _build_fixture_service(self, workspace: Path) -> ScenarioReadServiceImpl:
        """构造包含公司股本、宽基指数、资金面与宏观利率/汇率的完整隔离工作区并装配服务。

        :param workspace: 临时工作区根目录。
        :returns: 已装配的场景只读服务实现。
        """
        root = workspace / "data" / "scenario"
        mdir = root / "companies" / "0001_chang_jiang_dian_li" / "markets" / "SSE.600900"
        mdir.mkdir(parents=True)
        (root / "companies.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "next_company_id": 2,
                    "updated_at": "2027-01-01T00:00:00+00:00",
                    "records": {
                        "1": {
                            "company_id": 1,
                            "dir_name": "0001_chang_jiang_dian_li",
                            "canonical_name": "长江电力",
                            "aliases": [],
                            "securities": [
                                {
                                    "security_id": "SSE.600900",
                                    "exchange": "SSE",
                                    "code": "600900",
                                    "issuer_name": "中国长江电力股份有限公司",
                                    "currency": "CNY",
                                },
                            ],
                        },
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (mdir / "daily_bars.jsonl").write_text(
            "\n".join(
                [
                    json.dumps({"trade_date": "2024-08-16", "open": "30", "high": "30.5", "low": "29.5", "close": "30", "volume": "1000", "amount": "30100"}),
                    json.dumps({"trade_date": "2024-08-19", "open": "30", "high": "31", "low": "30", "close": "31", "volume": "2000", "amount": "61000"}),
                ],
            ) + "\n",
            encoding="utf-8",
        )
        (mdir / "share_capital.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "security_id": "SSE.600900",
                    "updated_at": "2027-01-01T00:00:00+00:00",
                    "records": [
                        {"effective_date": "2024-01-01", "announced_at": None, "total_shares": "100000", "float_shares": "80000", "restricted_shares": "20000", "change_reason": "初始", "source": "em"},
                        {"effective_date": "2024-08-19", "announced_at": None, "total_shares": "120000", "float_shares": "100000", "restricted_shares": "20000", "change_reason": "增发", "source": "em"},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # 市场基准夹具
        (root / "market").mkdir(parents=True, exist_ok=True)
        (root / "market" / "indices.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "updated_at": "2027-01-02T00:00:00+00:00",
                    "indices": {
                        "SSE.000001": {"index_id": "SSE.000001", "code": "000001", "name": "上证综指", "market": "CN", "currency": "CNY", "provider": "csindex", "has_official_valuation": True},
                        "SZSE.399001": {"index_id": "SZSE.399001", "code": "399001", "name": "深证成指", "market": "CN", "currency": "CNY", "provider": "szse", "has_official_valuation": False},
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        for iid, amt in (("SSE.000001", "400000000000"), ("SZSE.399001", "600000000000")):
            d = root / "market" / "indices" / iid
            d.mkdir(parents=True)
            (d / "daily_bars.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps({"trade_date": "2024-08-16", "open": "2870", "high": "2890", "low": "2860", "close": "2880", "volume": "100", "amount": amt}),
                        json.dumps({"trade_date": "2024-08-19", "open": "2880", "high": "2900", "low": "2875", "close": "2895", "volume": "120", "amount": amt}),
                    ],
                ) + "\n",
                encoding="utf-8",
            )
        (root / "market" / "indices" / "SSE.000001" / "daily_valuation.jsonl").write_text(
            "\n".join(
                [
                    json.dumps({"trade_date": "2023-08-16", "pe_ttm": "10", "pb": None, "dividend_yield": None, "source": "csindex"}),
                    json.dumps({"trade_date": "2024-08-16", "pe_ttm": "12.5", "pb": None, "dividend_yield": None, "source": "csindex"}),
                    json.dumps({"trade_date": "2024-08-19", "pe_ttm": "20", "pb": None, "dividend_yield": None, "source": "csindex"}),
                ],
            ) + "\n",
            encoding="utf-8",
        )
        flows_dir = root / "market" / "flows"
        flows_dir.mkdir(parents=True)
        (flows_dir / "cn_margin_daily.jsonl").write_text(
            json.dumps({"trade_date": "2024-08-16", "margin_balance": "1400", "short_balance": "100", "total_balance": "1500", "float_market_cap": "70000", "currency": "CNY"}) + "\n",
            encoding="utf-8",
        )
        (flows_dir / "hsgt_daily.jsonl").write_text(
            "\n".join(
                [
                    json.dumps({"trade_date": "2024-08-16", "channel": "northbound_sh", "currency": "CNY", "buy_amount": "30", "sell_amount": "20", "total_turnover": "50", "net_buy_amount": "10"}),
                    json.dumps({"trade_date": "2024-08-19", "channel": "northbound_sh", "currency": "CNY", "buy_amount": None, "sell_amount": None, "total_turnover": "60", "net_buy_amount": None}),
                ],
            ) + "\n",
            encoding="utf-8",
        )

        # 宏观利率/汇率夹具
        rates_dir = root / "macro" / "rates"
        fx_dir = root / "macro" / "fx"
        rates_dir.mkdir(parents=True)
        fx_dir.mkdir(parents=True)
        (rates_dir / "cn_lpr.jsonl").write_text(
            "\n".join(
                [
                    json.dumps({"effective_date": "2024-07-22", "lpr_1y": "3.35", "lpr_5y": "3.85"}),
                    json.dumps({"effective_date": "2024-10-21", "lpr_1y": "3.1", "lpr_5y": "3.6"}),
                ],
            ) + "\n",
            encoding="utf-8",
        )
        (rates_dir / "cn_gov_bond_yield.jsonl").write_text(
            json.dumps({"trade_date": "2024-08-16", "y2": "1.6", "y5": "1.9", "y10": "2.2", "y30": "2.4"}) + "\n",
            encoding="utf-8",
        )
        (rates_dir / "us_fed_effr.jsonl").write_text(
            json.dumps({"effective_date": "2024-08-16", "effr": "5.33", "target_rate_lower": "5.25", "target_rate_upper": "5.5"}) + "\n",
            encoding="utf-8",
        )
        (rates_dir / "us_treasury_yield.jsonl").write_text(
            json.dumps({"trade_date": "2024-08-16", "m3": "5.3", "y2": "4.05", "y5": "3.77", "y10": "3.89", "y30": "4.15"}) + "\n",
            encoding="utf-8",
        )
        (fx_dir / "fx_rates_daily.jsonl").write_text(
            json.dumps({"trade_date": "2024-08-16", "usd_cny": "7.176", "usd_hkd": "7.8", "eur_usd": "1.099", "usd_jpy": "148.0", "source": "frankfurter_ecb"}) + "\n",
            encoding="utf-8",
        )
        (fx_dir / "dxy_daily.jsonl").write_text(
            json.dumps({"trade_date": "2024-08-16", "open": "102.9", "high": "103.1", "low": "102.3", "close": "102.46"}) + "\n",
            encoding="utf-8",
        )

        return ScenarioReadServiceImpl(
            LocalCompanyRepository(root),
            LocalMarketDataRepository(root),
            LocalFinancialReportRepository(root),
            LocalAnnouncementRepository(root),
            workspace_root=workspace,
            benchmark_repo=LocalMarketBenchmarkRepository(root),
            macro_repo=LocalMacroDataRepository(root),
        )

    async def test_all_seven_new_service_methods(self) -> None:
        """验证 7 个新增方法在 `as_of` 时间锁下的零泄露查询、实时计算与错误边界。"""
        with tempfile.TemporaryDirectory() as tmp:
            svc = self._build_fixture_service(Path(tmp))

            # 1. 股本与实时换手率/市值（as_of=2024-08-16 不得泄露 2024-08-19 增发）
            cap = await svc.get_security_capital_and_metrics(
                SecurityCoord.parse("SSE.600900"),
                GetSecurityCapitalMetricsParam(as_of=date(2024, 8, 16)),
            )
            self.assertEqual(len(cap.capital_events), 1)
            self.assertEqual(len(cap.daily_metrics), 1)
            self.assertEqual(cap.daily_metrics[0].turnover_rate_pct, Decimal("1.2500"))
            self.assertEqual(cap.daily_metrics[0].total_market_cap, Decimal("3000000.00"))

            # 2. 指数列表与行情周期聚合
            indices = await svc.list_market_indices()
            self.assertEqual({i.index_id for i in indices}, {"SSE.000001", "SZSE.399001"})
            px = await svc.get_index_prices(
                MarketIndexId("SSE.000001"),
                GetIndexPricesParam(as_of=date(2024, 8, 19), period=BarPeriod.MONTHLY),
            )
            self.assertEqual(len(px.bars), 1)
            self.assertEqual(px.bars[0].amount, Decimal("800000000000"))

            with self.assertRaises(MarketIndexNotFoundError):
                await svc.get_index_prices(
                    MarketIndexId("CSI.999999"),
                    GetIndexPricesParam(as_of=date(2024, 8, 19)),
                )

            # 3. 指数估值分位与股债性价比（as_of=2024-08-16 截断 2024-08-19 的 PE=20）
            val = await svc.get_index_valuation(
                MarketIndexId("SSE.000001"),
                GetIndexValuationParam(as_of=date(2024, 8, 16)),
            )
            assert val.summary is not None
            self.assertEqual(val.summary.latest_pe_ttm, Decimal("12.5"))
            self.assertEqual(val.summary.windows[ValuationWindow.ALL].sample_count, 2)
            # 100 / 12.5 - 2.2 = 5.8
            self.assertEqual(val.summary.equity_risk_premium_pct, Decimal("5.8000"))

            # 4. 全市场资金面（含 2024-08-19 北向停披边界与两市总成交额）
            flows = await svc.get_market_flows(
                GetMarketFlowsParam(
                    as_of=date(2024, 8, 19),
                    hsgt_channels=[HsgtChannel.NORTHBOUND_SH],
                ),
            )
            self.assertEqual(flows.cn_margin[0].leverage_ratio_pct, Decimal("2.0000"))
            self.assertEqual(len(flows.hsgt_flows), 2)
            self.assertEqual(flows.hsgt_flows[0].net_buy_amount, Decimal("10"))
            self.assertIsNone(flows.hsgt_flows[1].net_buy_amount)
            self.assertEqual(flows.cn_two_market_turnover[-1].total_amount, Decimal("1000000000000"))

            # 5. 宏观利率（latest_only + 时间锁截断 2024-10-21 LPR）
            rates = await svc.get_macro_rates(
                GetMacroRatesParam(
                    as_of=date(2024, 8, 16),
                    series=[RateSeriesType.CN_LPR, RateSeriesType.US_TREASURY],
                    latest_only=True,
                ),
            )
            self.assertEqual(len(rates.cn_lpr), 1)
            self.assertEqual(rates.cn_lpr[0].lpr_5y, Decimal("3.85"))
            self.assertEqual(len(rates.us_treasury), 1)
            self.assertEqual(rates.cn_gov_bond, [])

            # 6. 宏观汇率（含实时 hkd_cny）与 DXY
            fx = await svc.get_macro_fx(GetMacroFxParam(as_of=date(2024, 8, 16), latest_only=True))
            self.assertEqual(fx.fx_rates[0].hkd_cny, Decimal("0.920000"))
            self.assertEqual(fx.dxy_bars[0].close, Decimal("102.4600"))


if __name__ == "__main__":
    unittest.main()
