"""测试纯内存指标计算域（股本 As-Of Join 换手率/市值、指数周期聚合、估值分位/股债性价比与两市成交额）。"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import unittest

from scenario.common.enums import BarPeriod, Currency, Exchange, ValuationWindow
from scenario.common.errors import ScenarioDataIntegrityError
from scenario.common.index import SecurityCoord
from scenario.schema.entity.market_benchmark_entity import (
    MarketIndexBarEntity,
    MarketIndexValuationEntity,
)
from scenario.schema.entity.market_price_entity import MarketPriceBarEntity
from scenario.schema.entity.share_capital_entity import (
    ShareCapitalRecordEntity,
    ShareCapitalScheduleEntity,
)
from scenario.schema.metrics import (
    aggregate_index_bars,
    compute_cn_two_market_turnover,
    compute_index_valuation_summary,
    compute_security_daily_metrics,
)


class TestScenarioMetrics(unittest.TestCase):
    """验证 `scenario.schema.metrics` 全部纯内存领域计算函数与边界条件。"""

    def test_security_daily_metrics_as_of_join_and_time_lock(self) -> None:
        """验证股本 As-Of Join 精确按生效日切换、不泄露未来股本变动，并正确计算均价/换手率/市值。"""
        bars = [
            MarketPriceBarEntity(date(2024, 1, 2), Decimal("10"), Decimal("10.5"), Decimal("9.8"), Decimal("10"), Decimal("100"), Decimal("1020")),
            MarketPriceBarEntity(date(2024, 1, 3), Decimal("10"), Decimal("11"), Decimal("10"), Decimal("11"), Decimal("200"), Decimal("2100")),
            MarketPriceBarEntity(date(2024, 1, 5), Decimal("11"), Decimal("12"), Decimal("11"), Decimal("12"), Decimal("0"), Decimal("0")),
            MarketPriceBarEntity(date(2024, 1, 8), Decimal("12"), Decimal("12.5"), Decimal("12"), Decimal("12.5"), Decimal("300"), Decimal("3660")),
        ]
        schedule = ShareCapitalScheduleEntity(
            coord=SecurityCoord(Exchange.SSE, "600900"),
            updated_at=datetime(2024, 1, 10, tzinfo=timezone.utc),
            records=(
                ShareCapitalRecordEntity(date(2024, 1, 3), None, Decimal("10000"), Decimal("8000"), Decimal("2000"), "IPO", "em"),
                ShareCapitalRecordEntity(date(2024, 1, 8), None, Decimal("20000"), Decimal("16000"), Decimal("4000"), "增发", "em"),
            ),
        )

        # as_of = 2024-01-05：不包含 2024-01-08 的日线与增发股本
        res = compute_security_daily_metrics(bars, schedule, as_of=date(2024, 1, 5))
        self.assertEqual([r.trade_date for r in res], [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 5)])

        # 2024-01-02 早于首条股本记录：均价可算，股本与市值/换手率为 None
        self.assertEqual(res[0].vwap, Decimal("10.2"))
        self.assertIsNone(res[0].float_shares)
        self.assertIsNone(res[0].turnover_rate_pct)
        self.assertIsNone(res[0].total_market_cap)

        # 2024-01-03 命中首条股本记录
        self.assertEqual(res[1].vwap, Decimal("10.5"))
        self.assertEqual(res[1].turnover_rate_pct, Decimal("2.5"))  # 200 / 8000 * 100
        self.assertEqual(res[1].total_market_cap, Decimal("110000"))  # 11 * 10000
        self.assertEqual(res[1].float_market_cap, Decimal("88000"))  # 11 * 8000

        # 2024-01-05 零成交量：vwap 为 None，换手率为 0
        self.assertIsNone(res[2].vwap)
        self.assertEqual(res[2].turnover_rate_pct, Decimal("0"))

        # as_of = 2024-01-08：当日生效新股本 20000 / 16000
        res2 = compute_security_daily_metrics(bars, schedule, as_of=date(2024, 1, 8))
        self.assertEqual(len(res2), 4)
        self.assertEqual(res2[-1].total_shares, Decimal("20000"))
        self.assertEqual(res2[-1].total_market_cap, Decimal("250000"))

    def test_aggregate_index_bars_weekly_and_monthly(self) -> None:
        """验证宽基指数日线聚合为自然周线与月线，并校验缺失成交额传播规则。"""
        bars = [
            MarketIndexBarEntity(date(2024, 1, 2), Decimal("3400"), Decimal("3450"), Decimal("3380"), Decimal("3410"), Decimal("100"), Decimal("1000")),
            MarketIndexBarEntity(date(2024, 1, 5), Decimal("3410"), Decimal("3480"), Decimal("3390"), Decimal("3460"), Decimal("150"), Decimal("1500")),
            MarketIndexBarEntity(date(2024, 1, 8), Decimal("3460"), Decimal("3500"), Decimal("3440"), Decimal("3490"), Decimal("200"), None),
        ]
        weekly = aggregate_index_bars(bars, period=BarPeriod.WEEKLY)
        self.assertEqual(len(weekly), 2)
        self.assertEqual(weekly[0].period_start_date, date(2024, 1, 2))
        self.assertEqual(weekly[0].trade_date, date(2024, 1, 5))
        self.assertEqual(weekly[0].high, Decimal("3480"))
        self.assertEqual(weekly[0].low, Decimal("3380"))
        self.assertEqual(weekly[0].amount, Decimal("2500"))
        self.assertIsNone(weekly[1].amount)

        monthly = aggregate_index_bars(bars, period=BarPeriod.MONTHLY)
        self.assertEqual(len(monthly), 1)
        self.assertEqual(monthly[0].volume, Decimal("450"))
        self.assertIsNone(monthly[0].amount)

    def test_index_valuation_summary_percentiles_and_erp(self) -> None:
        """验证估值分位严格按 `as_of` 截断计算且联动中债 10Y 准确算出股债性价比。"""
        vals = [
            MarketIndexValuationEntity(date(2018, 1, 2), Decimal("15"), None, None, "csindex"),
            MarketIndexValuationEntity(date(2022, 1, 4), Decimal("10"), None, None, "csindex"),
            MarketIndexValuationEntity(date(2023, 6, 1), Decimal("12"), None, None, "csindex"),
            MarketIndexValuationEntity(date(2024, 6, 1), Decimal("12.5"), None, None, "csindex"),
            # 未来日期，在 as_of=2024-06-01 时必须被彻底截断
            MarketIndexValuationEntity(date(2025, 6, 1), Decimal("30"), None, None, "csindex"),
        ]
        summary = compute_index_valuation_summary(
            vals,
            as_of=date(2024, 6, 1),
            cn_10y_yield_pct=Decimal("2.30"),
            cn_10y_yield_date=date(2024, 5, 31),
        )
        assert summary is not None
        self.assertEqual(summary.latest_trade_date, date(2024, 6, 1))
        self.assertEqual(summary.latest_pe_ttm, Decimal("12.5"))
        # 3y 窗口（>= 2021-06-01）含 10, 12, 12.5 共 3 条 -> 12.5 为 100% 分位
        self.assertEqual(summary.windows[ValuationWindow.YEARS_3].sample_count, 3)
        self.assertEqual(summary.windows[ValuationWindow.YEARS_3].percentile_pct, Decimal("100"))
        # all 窗口含 10, 12, 12.5, 15 共 4 条 -> <=12.5 有 3 条 -> 75% 分位
        self.assertEqual(summary.windows[ValuationWindow.ALL].sample_count, 4)
        self.assertEqual(summary.windows[ValuationWindow.ALL].percentile_pct, Decimal("75"))
        # 股债性价比 = 100 / 12.5 - 2.30 = 8.0 - 2.30 = 5.70%
        self.assertEqual(summary.equity_risk_premium_pct, Decimal("5.70"))

    def test_cn_two_market_turnover_and_bad_order(self) -> None:
        """验证沪深两市总成交额内连接合算与日期乱序防线。"""
        sse = [
            MarketIndexBarEntity(date(2024, 10, 8), Decimal("3600"), Decimal("3674"), Decimal("3372"), Decimal("3489"), Decimal("100"), Decimal("1510500000000")),
            MarketIndexBarEntity(date(2024, 10, 9), Decimal("3400"), Decimal("3450"), Decimal("3250"), Decimal("3258"), Decimal("90"), Decimal("1200000000000")),
        ]
        szse = [
            MarketIndexBarEntity(date(2024, 10, 8), Decimal("11800"), Decimal("11864"), Decimal("10834"), Decimal("11495"), Decimal("120"), Decimal("1941400000000")),
        ]
        out = compute_cn_two_market_turnover(sse, szse, as_of=date(2024, 10, 8))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].currency, Currency.CNY)
        self.assertEqual(out[0].total_amount, Decimal("3451900000000"))

        with self.assertRaises(ScenarioDataIntegrityError):
            aggregate_index_bars([sse[1], sse[0]], period=BarPeriod.DAILY)


if __name__ == "__main__":
    unittest.main()
