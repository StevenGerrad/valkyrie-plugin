"""验证 scenario.schema.adjustment 的等比复权计算、零泄露时间锁与周/月线聚合逻辑。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import unittest

from scenario.common.enums import (
    BarPeriod,
    CorporateActionType,
    PriceAdjustmentMode,
)
from scenario.common.errors import (
    InvalidTimeWindowError,
    ScenarioDataIntegrityError,
)
from scenario.schema.adjustment import (
    aggregate_price_bars,
    compute_adjusted_daily_bars,
)
from scenario.schema.entity.corporate_action_entity import CorporateActionEntity
from scenario.schema.entity.market_price_entity import MarketPriceBarEntity


def _bar(
    trade_date: date,
    open_p: str,
    high_p: str,
    low_p: str,
    close_p: str,
    volume: str = "1000",
    amount: str | None = "20000",
) -> MarketPriceBarEntity:
    """构造单日不复权测试行情实体的辅助函数。

    :param trade_date: 交易日。
    :param open_p: 开盘价字符串。
    :param high_p: 最高价字符串。
    :param low_p: 最低价字符串。
    :param close_p: 收盘价字符串。
    :param volume: 成交量（股）字符串。
    :param amount: 成交金额字符串，可为空。
    :returns: 测试用不复权日线实体。
    """
    return MarketPriceBarEntity(
        trade_date=trade_date,
        open=Decimal(open_p),
        high=Decimal(high_p),
        low=Decimal(low_p),
        close=Decimal(close_p),
        volume=Decimal(volume),
        amount=Decimal(amount) if amount is not None else None,
    )


class TestAdjustmentEngine(unittest.TestCase):
    """覆盖不复权、定点前复权、等比后复权、组合除权与周期聚合的全部关键场景。"""

    def test_none_mode_respects_as_of_cutoff(self) -> None:
        """验证不复权模式严格截断 `as_of` 之后的日线且保持复权因子恒为 1。"""
        bars = [
            _bar(date(2021, 7, 7), "19.8", "20.1", "19.7", "20.0"),
            _bar(date(2021, 7, 8), "19.3", "19.5", "19.1", "19.4"),
            _bar(date(2021, 7, 9), "19.4", "19.6", "19.2", "19.5"),
        ]
        result = compute_adjusted_daily_bars(
            bars,
            actions=[],
            as_of=date(2021, 7, 8),
            mode=PriceAdjustmentMode.NONE,
        )
        self.assertEqual([b.trade_date for b in result], [date(2021, 7, 7), date(2021, 7, 8)])
        self.assertEqual(result[0].close, Decimal("20.0"))
        self.assertEqual(result[1].close, Decimal("19.4"))
        self.assertTrue(all(b.adjustment_factor == Decimal("1") for b in result))

    def test_forward_as_of_cash_dividend_and_zero_future_leakage(self) -> None:
        """验证现金分红定点前复权精确折算，且 `as_of` 早于除权日时绝不泄露未来分红。"""
        bars = [
            _bar(date(2021, 7, 7), "19.8", "20.2", "19.6", "20.0"),
            _bar(date(2021, 7, 8), "19.3", "19.5", "19.1", "19.4"),
        ]
        actions = [
            CorporateActionEntity(
                event_type=CorporateActionType.CASH_DIVIDEND,
                ex_date=date(2021, 7, 8),
                cash_amount=Decimal("0.70"),
                source="eastmoney",
            ),
        ]

        # 时间锁落在除权日前一日：2021-07-08 分红尚未发生，因子必须为 1。
        before_ex = compute_adjusted_daily_bars(
            bars,
            actions,
            as_of=date(2021, 7, 7),
            mode=PriceAdjustmentMode.FORWARD_AS_OF,
        )
        self.assertEqual(len(before_ex), 1)
        self.assertEqual(before_ex[0].close, Decimal("20.0"))
        self.assertEqual(before_ex[0].adjustment_factor, Decimal("1"))

        # 时间锁落在除权日当天：前一日按 (20.0 - 0.7) / 20.0 = 0.965 折算，当日因子为 1。
        on_ex = compute_adjusted_daily_bars(
            bars,
            actions,
            as_of=date(2021, 7, 8),
            mode=PriceAdjustmentMode.FORWARD_AS_OF,
        )
        self.assertEqual(len(on_ex), 2)
        self.assertEqual(on_ex[0].adjustment_factor, Decimal("0.965"))
        self.assertEqual(on_ex[0].close, Decimal("19.300"))
        self.assertEqual(on_ex[1].adjustment_factor, Decimal("1"))
        self.assertEqual(on_ex[1].close, Decimal("19.4"))

    def test_split_forward_and_backward_like_tencent(self) -> None:
        """验证 1 拆 5（参照腾讯 2014-05-15 真实拆股）在定点前复权与等比后复权下完全互逆。"""
        bars = [
            _bar(date(2014, 5, 14), "505", "518", "502", "514"),
            _bar(date(2014, 5, 15), "105", "110", "104", "108.8"),
        ]
        actions = [
            CorporateActionEntity(
                event_type=CorporateActionType.SPLIT,
                ex_date=date(2014, 5, 15),
                split_from=Decimal("1"),
                split_to=Decimal("5"),
                source="yahoo_finance",
            ),
        ]

        fwd = compute_adjusted_daily_bars(
            bars,
            actions,
            as_of=date(2014, 5, 15),
            mode=PriceAdjustmentMode.FORWARD_AS_OF,
        )
        self.assertEqual(fwd[0].adjustment_factor, Decimal("0.2"))
        self.assertEqual(fwd[0].close, Decimal("102.8"))
        self.assertEqual(fwd[1].close, Decimal("108.8"))

        bwd = compute_adjusted_daily_bars(
            bars,
            actions,
            as_of=date(2014, 5, 15),
            mode=PriceAdjustmentMode.BACKWARD,
        )
        self.assertEqual(bwd[0].adjustment_factor, Decimal("1"))
        self.assertEqual(bwd[0].close, Decimal("514"))
        self.assertEqual(bwd[1].adjustment_factor, Decimal("5"))
        self.assertEqual(bwd[1].close, Decimal("544.0"))

    def test_combined_same_day_bonus_and_cash_dividend(self) -> None:
        """验证同日并存送股与派现（参照万科 1993-04-05）按交易所合并公式 `(P - D) / S` 计算。"""
        bars = [
            _bar(date(1993, 4, 2), "30", "31", "29", "30.06"),
            _bar(date(1993, 4, 5), "20", "21", "19.5", "20.5"),
        ]
        actions = [
            CorporateActionEntity(
                event_type=CorporateActionType.CASH_DIVIDEND,
                ex_date=date(1993, 4, 5),
                cash_amount=Decimal("0.06"),
                source="eastmoney",
            ),
            CorporateActionEntity(
                event_type=CorporateActionType.STOCK_DIVIDEND,
                ex_date=date(1993, 4, 5),
                split_from=Decimal("1"),
                split_to=Decimal("1.5"),
                source="eastmoney",
            ),
        ]

        # P_ex = (30.06 - 0.06) / 1.5 = 20.00，因此前一日收盘价折算后应严格等于 20.00。
        fwd = compute_adjusted_daily_bars(
            bars,
            actions,
            as_of=date(1993, 4, 5),
            mode=PriceAdjustmentMode.FORWARD_AS_OF,
        )
        self.assertEqual(fwd[0].close.quantize(Decimal("0.0001")), Decimal("20.0000"))

    def test_rights_issue_adjustment(self) -> None:
        """验证配股事件（10 配 3，配股价 10 元）按 `(P + R * P_r) / (1 + R)` 精确折算。"""
        bars = [
            _bar(date(2020, 3, 9), "20", "20.5", "19.5", "20"),
            _bar(date(2020, 3, 10), "17.7", "18.0", "17.5", "17.8"),
        ]
        actions = [
            CorporateActionEntity(
                event_type=CorporateActionType.RIGHTS_ISSUE,
                ex_date=date(2020, 3, 10),
                split_from=Decimal("1"),
                split_to=Decimal("1.3"),
                rights_price=Decimal("10"),
                source="eastmoney",
            ),
        ]
        # P_ex = (20 + 0.3 * 10) / 1.3 = 23 / 1.3
        expected_close = Decimal("23") / Decimal("1.3")
        fwd = compute_adjusted_daily_bars(
            bars,
            actions,
            as_of=date(2020, 3, 10),
            mode=PriceAdjustmentMode.FORWARD_AS_OF,
        )
        self.assertAlmostEqual(float(fwd[0].close), float(expected_close), places=10)

    def test_ex_date_suspension_boundary(self) -> None:
        """验证除权日恰逢停牌且 `as_of == ex_date` 时前复权仍能折算历史柱、后复权不越界。"""
        bars = [
            _bar(date(2021, 7, 7), "19.8", "20.1", "19.7", "20.0"),
        ]
        actions = [
            CorporateActionEntity(
                event_type=CorporateActionType.CASH_DIVIDEND,
                ex_date=date(2021, 7, 8),
                cash_amount=Decimal("0.70"),
                source="eastmoney",
            ),
        ]

        fwd = compute_adjusted_daily_bars(
            bars,
            actions,
            as_of=date(2021, 7, 8),
            mode=PriceAdjustmentMode.FORWARD_AS_OF,
        )
        self.assertEqual(fwd[0].close, Decimal("19.300"))

        bwd = compute_adjusted_daily_bars(
            bars,
            actions,
            as_of=date(2021, 7, 8),
            mode=PriceAdjustmentMode.BACKWARD,
        )
        self.assertEqual(bwd[0].adjustment_factor, Decimal("1"))
        self.assertEqual(bwd[0].close, Decimal("20.0"))

    def test_integrity_and_invalid_price_guards(self) -> None:
        """验证乱序日线、缺失除权金额与除权参考价非正均能及时抛出对应领域异常。"""
        unordered = [
            _bar(date(2021, 7, 8), "19", "20", "18", "19"),
            _bar(date(2021, 7, 7), "19", "20", "18", "19"),
        ]
        with self.assertRaises(ScenarioDataIntegrityError):
            compute_adjusted_daily_bars(
                unordered,
                actions=[],
                as_of=date(2021, 7, 9),
                mode=PriceAdjustmentMode.NONE,
            )

        valid_bars = [
            _bar(date(2021, 7, 7), "1", "1", "1", "1"),
            _bar(date(2021, 7, 8), "1", "1", "1", "1"),
        ]
        with self.assertRaises(ScenarioDataIntegrityError):
            compute_adjusted_daily_bars(
                valid_bars,
                actions=[
                    CorporateActionEntity(
                        event_type=CorporateActionType.CASH_DIVIDEND,
                        ex_date=date(2021, 7, 8),
                        cash_amount=None,
                    ),
                ],
                as_of=date(2021, 7, 8),
                mode=PriceAdjustmentMode.FORWARD_AS_OF,
            )

        with self.assertRaises(InvalidTimeWindowError):
            compute_adjusted_daily_bars(
                valid_bars,
                actions=[
                    CorporateActionEntity(
                        event_type=CorporateActionType.CASH_DIVIDEND,
                        ex_date=date(2021, 7, 8),
                        cash_amount=Decimal("1.5"),
                    ),
                ],
                as_of=date(2021, 7, 8),
                mode=PriceAdjustmentMode.FORWARD_AS_OF,
            )

    def test_weekly_and_monthly_aggregation(self) -> None:
        """验证自然周与自然月 K 线的 OHLC、成交量累加及缺失成交额向下传播规则。"""
        bars = [
            # 2021-05-27 (周四) 与 2021-05-28 (周五)：同属 2021 年第 21 周、5 月
            _bar(date(2021, 5, 27), "10", "12", "9", "11", "100", "1100"),
            _bar(date(2021, 5, 28), "11", "13", "10.5", "12.5", "200", "2400"),
            # 2021-05-31 (周一，5 月) 与 2021-06-01 (周二，6 月)：同属第 22 周，跨 5/6 月
            _bar(date(2021, 5, 31), "12.5", "14", "12", "13", "150", None),
            _bar(date(2021, 6, 1), "13", "13.5", "11.5", "12", "250", "3000"),
        ]
        daily = compute_adjusted_daily_bars(
            bars,
            actions=[],
            as_of=date(2021, 6, 1),
            mode=PriceAdjustmentMode.NONE,
        )

        weekly = aggregate_price_bars(daily, period=BarPeriod.WEEKLY)
        self.assertEqual(len(weekly), 2)
        self.assertEqual(weekly[0].period_start_date, date(2021, 5, 27))
        self.assertEqual(weekly[0].trade_date, date(2021, 5, 28))
        self.assertEqual(weekly[0].open, Decimal("10"))
        self.assertEqual(weekly[0].high, Decimal("13"))
        self.assertEqual(weekly[0].low, Decimal("9"))
        self.assertEqual(weekly[0].close, Decimal("12.5"))
        self.assertEqual(weekly[0].volume, Decimal("300"))
        self.assertEqual(weekly[0].amount, Decimal("3500"))
        # 第 22 周包含一条 amount=None 的日线，周线 amount 应为 None。
        self.assertEqual(weekly[1].period_start_date, date(2021, 5, 31))
        self.assertEqual(weekly[1].trade_date, date(2021, 6, 1))
        self.assertIsNone(weekly[1].amount)

        monthly = aggregate_price_bars(daily, period=BarPeriod.MONTHLY)
        self.assertEqual(len(monthly), 2)
        self.assertEqual(monthly[0].period_start_date, date(2021, 5, 27))
        self.assertEqual(monthly[0].trade_date, date(2021, 5, 31))
        self.assertEqual(monthly[0].volume, Decimal("450"))
        self.assertIsNone(monthly[0].amount)
        self.assertEqual(monthly[1].period_start_date, date(2021, 6, 1))
        self.assertEqual(monthly[1].trade_date, date(2021, 6, 1))
        self.assertEqual(monthly[1].amount, Decimal("3000"))


if __name__ == "__main__":
    unittest.main()
