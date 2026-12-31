"""验证可插拔回归抽样题数策略、无上限对数爬升、门禁 sigma_ceil 夹紧与多主体回归题池淘汰。"""

from __future__ import annotations

from datetime import datetime, timezone
import unittest
import warnings

from agent.common.index import QuestionCoord
from agent.training.entity.evaluation_entity import (
    ExperimentLedgerEntity,
    GateDecisionKind,
    StepGateDecisionEntity,
)
from agent.training.entity.experiment_entity import (
    GatePolicyEntity,
    RegressionGateStrategyCode,
    RegressionSampleSizeStrategyCode,
)
from agent.training.entity.regression_pool_entity import (
    PoolQuestionRefEntity,
    RegressionPoolEntity,
)
from agent.training.service.strategy.gate.regression_gate.dto.regression_gate_strategy_dto import (
    EvaluateRegressionGateParam,
)
from agent.training.service.strategy.gate.regression_gate.impl.gaussian_lcb_patience_gate_strategy import (
    GaussianLcbPatienceGateStrategy,
)
from agent.training.service.strategy.sampling.sample_size.dto.regression_sample_size_strategy_dto import (
    ComputeRegressionSampleSizeParam,
)
from agent.training.service.strategy.sampling.sample_size.impl.cochran_fpc_sample_size_strategy import (
    CochranFpcSampleSizeStrategy,
)
from agent.training.service.strategy.sampling.sample_size.impl.fixed_cap_sample_size_strategy import (
    FixedCapSampleSizeStrategy,
)
from agent.training.service.strategy.sampling.sample_size.impl.logarithmic_growth_sample_size_strategy import (
    LogarithmicGrowthSampleSizeStrategy,
)
from agent.training.service.strategy.sampling.sample_size.impl.sample_size_strategy_registry import (
    build_default_regression_sample_size_strategies,
    index_regression_sample_size_strategies,
    resolve_regression_sample_size_strategy,
)
from agent.training.service.state_machine.v0_0_x.dto.training_control_service_dto import (
    GatePolicySpec,
)

_V003_REAL_REG_SCORES_TO_STEP13 = (
    0.703125,
    0.6875,
    0.65625,
    0.859375,
    0.78125,
    0.625,
    0.703125,
    0.6875,
    0.890625,
    0.78125,
    0.921875,
    0.609375,
)


class TestRegressionSampleSizeAndPoolUpdates(unittest.TestCase):
    """覆盖抽样题数多态策略、门禁标准差封顶及回归题池跨主体陈旧题淘汰测试。"""

    def test_deprecated_fixed_cap_and_registry_resolution(self) -> None:
        """验证 fixed_cap 携带 @deprecated 标注且三套内置抽样策略均可通过注册表唯一解析。"""
        self.assertTrue(hasattr(FixedCapSampleSizeStrategy, "__deprecated__"))
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", DeprecationWarning)
            legacy = FixedCapSampleSizeStrategy()
        self.assertTrue(any(issubclass(w.category, DeprecationWarning) for w in caught))
        self.assertEqual(legacy.get_code(), RegressionSampleSizeStrategyCode.FIXED_CAP)

        reg = build_default_regression_sample_size_strategies()
        self.assertEqual(
            set(reg.keys()),
            {
                RegressionSampleSizeStrategyCode.ALL_POOL,
                RegressionSampleSizeStrategyCode.FIXED_CAP,
                RegressionSampleSizeStrategyCode.LOGARITHMIC_GROWTH,
                RegressionSampleSizeStrategyCode.COCHRAN_FPC,
            },
        )
        self.assertIsInstance(
            resolve_regression_sample_size_strategy(
                RegressionSampleSizeStrategyCode.LOGARITHMIC_GROWTH, reg,
            ),
            LogarithmicGrowthSampleSizeStrategy,
        )
        with self.assertRaises(ValueError):
            index_regression_sample_size_strategies(
                [LogarithmicGrowthSampleSizeStrategy(), LogarithmicGrowthSampleSizeStrategy()],
            )

    def test_logarithmic_growth_small_pool_cap_and_unbounded_slow_climb(self) -> None:
        """验证对数增长在题池不足基数时全取可用题池，随题池扩大单调平缓爬升且无硬安全上限截断。"""
        pol = GatePolicySpec().to_entity()
        strat = LogarithmicGrowthSampleSizeStrategy()

        # 空池与小于起步基数 (7 < 12) 时必须全取可用题池
        res_zero = strat.compute_sample_size(
            ComputeRegressionSampleSizeParam(step=2, eligible_pool_size=0, gate_policy=pol),
        )
        self.assertEqual(res_zero.actual_sample_size, 0)

        res_seven = strat.compute_sample_size(
            ComputeRegressionSampleSizeParam(step=2, eligible_pool_size=7, gate_policy=pol),
        )
        self.assertEqual(res_seven.target_size, 12)
        self.assertEqual(res_seven.actual_sample_size, 7)

        # 验证在真实 357 步直至 5000 题超大规模下的无上限亚线性自阻尼曲线
        checkpoints = [12, 22, 54, 77, 212, 380, 677, 5000]
        actuals = [
            strat.compute_sample_size(
                ComputeRegressionSampleSizeParam(step=10, eligible_pool_size=m, gate_policy=pol),
            ).actual_sample_size
            for m in checkpoints
        ]
        self.assertEqual(actuals, [12, 16, 22, 24, 30, 33, 37, 49])
        for prev_n, next_n in zip(actuals, actuals[1:]):
            self.assertLess(prev_n, next_n)

    def test_cochran_fpc_convergence(self) -> None:
        """验证 Cochran 有限总体修正策略在小池全取、大池渐近收敛于 n_0。"""
        pol = GatePolicySpec(
            regression_sample_size_strategy=RegressionSampleSizeStrategyCode.COCHRAN_FPC,
            regression_cochran_target_size=36,
        ).to_entity()
        strat = CochranFpcSampleSizeStrategy()
        r_small = strat.compute_sample_size(
            ComputeRegressionSampleSizeParam(step=2, eligible_pool_size=7, gate_policy=pol),
        )
        self.assertLessEqual(r_small.actual_sample_size, 7)
        self.assertGreaterEqual(r_small.actual_sample_size, 6)

        r_large = strat.compute_sample_size(
            ComputeRegressionSampleSizeParam(step=200, eligible_pool_size=10000, gate_policy=pol),
        )
        self.assertEqual(r_large.actual_sample_size, 36)

    def test_sigma_ceil_prevents_step14_lcl_collapse_on_real_v003_ledger(self) -> None:
        """回放 v0.0.3 真实 Step 2..13 账本：验证 sigma_ceil=0.10 阻止 Step 14 动态下界跌至 0.4822。"""
        now = datetime.now(timezone.utc)
        entries = tuple(
            StepGateDecisionEntity(
                step=idx + 2,
                decision=GateDecisionKind.PROMOTE,
                generation_id=f"v{idx + 2:04d}",
                forward_score=0.70,
                forward_effective_questions=15,
                regression_score=sc,
                regression_effective_questions=8,
                reason=None,
                decided_at=now,
            )
            for idx, sc in enumerate(_V003_REAL_REG_SCORES_TO_STEP13)
        )
        ledger = ExperimentLedgerEntity(entries=entries)
        strat = GaussianLcbPatienceGateStrategy()

        pol_unbounded = GatePolicySpec(regression_sigma_ceil=0.50).to_entity()
        v_unbounded = strat.evaluate(
            EvaluateRegressionGateParam(
                step=14,
                current_regression_score=0.703125,
                current_effective_questions=8,
                gate_policy=pol_unbounded,
                ledger=ledger,
            ),
        )
        self.assertAlmostEqual(v_unbounded.reference_std or 0.0, 0.1498, places=3)
        self.assertAlmostEqual(v_unbounded.dynamic_threshold or 0.0, 0.4822, places=3)

        pol_clamped = GatePolicySpec(regression_sigma_ceil=0.10).to_entity()
        v_clamped = strat.evaluate(
            EvaluateRegressionGateParam(
                step=14,
                current_regression_score=0.703125,
                current_effective_questions=8,
                gate_policy=pol_clamped,
                ledger=ledger,
            ),
        )
        self.assertAlmostEqual(v_clamped.reference_std or 0.0, 0.10, places=6)
        self.assertGreater(v_clamped.dynamic_threshold or 0.0, 0.56)

        with self.assertRaises(ValueError):
            GatePolicySpec(regression_sigma_floor=0.12, regression_sigma_ceil=0.08)

    def test_multi_topic_overview_question_eviction_and_exclusion(self) -> None:
        """验证综合段落跨多公司考题（如韦尔+联创）在任一公司后续观点更新时被自动覆盖淘汰与当步豁免。"""
        t1 = datetime(2021, 6, 28, tzinfo=timezone.utc)
        t2 = datetime(2021, 7, 13, tzinfo=timezone.utc)
        pool = RegressionPoolEntity(company_slots={}, general_slots=(), updated_step=0)

        # Step 7 合入一道出自“其他内容”段落但关联 (联创电子, 韦尔股份) 的组合题 + 一道纯通用题
        combo_q = PoolQuestionRefEntity(
            coord=QuestionCoord(seq=15, sample_index=3),
            step=7,
            topic_key="其他内容",
            published_at=t1,
            related_topics=("联创电子", "韦尔股份"),
        )
        pure_gen_q = PoolQuestionRefEntity(
            coord=QuestionCoord(seq=15, sample_index=9),
            step=7,
            topic_key="其他内容",
            published_at=t1,
            related_topics=(),
        )
        pool.merge_promoted_step(7, [combo_q, pure_gen_q])

        # 当后续步训练资料涉及“韦尔股份”时，该组合题必须被当步豁免抽样，而纯通用题正常保留
        eligible_when_weier_updated = pool.eligible_questions({"韦尔股份"})
        self.assertEqual([q.coord for q in eligible_when_weier_updated], [pure_gen_q.coord])

        # 当 Step 12 仅晋升了“韦尔股份”最新考题时，关联了韦尔股份的 Step 7 陈旧组合题应被自动淘汰
        new_weier_q = PoolQuestionRefEntity(
            coord=QuestionCoord(seq=26, sample_index=2),
            step=12,
            topic_key="韦尔股份",
            published_at=t2,
            related_topics=("韦尔股份",),
        )
        pool.merge_promoted_step(12, [new_weier_q])
        remaining_coords = [q.coord for q in pool.eligible_questions(set())]
        self.assertIn(new_weier_q.coord, remaining_coords)
        self.assertIn(pure_gen_q.coord, remaining_coords)
        self.assertNotIn(combo_q.coord, remaining_coords)


if __name__ == "__main__":
    unittest.main()
