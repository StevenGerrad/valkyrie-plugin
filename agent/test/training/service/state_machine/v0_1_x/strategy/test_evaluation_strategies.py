"""验证 `0.1.x` 盲测评测节点群下的 3 族策略（回归抽题、作答执行与仲裁、独立裁判执行）。"""

from __future__ import annotations

from datetime import datetime, timezone
import unittest

from agent.common.index import QuestionCoord
from agent.training.entity.regression_pool_entity import PoolQuestionRefEntity
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.dto.eval_execution_strategy_dto import (
    EvalExecutionStrategyCode,
    PlanArbitrationPassesParam,
    PlanInitialEvalPassesParam,
    aggregate_multi_pass_scores,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.impl.eval_execution_strategy_registry import (
    resolve_eval_execution_strategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.dto.judge_execution_strategy_dto import (
    JudgeExecutionStrategyCode,
    PlanJudgePassesParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.impl.judge_execution_strategy_registry import (
    resolve_judge_execution_strategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.regression_selector.dto.regression_selector_strategy_dto import (
    RegressionSelectorStrategyCode,
    SelectRegressionQuestionsParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.regression_selector.impl.regression_selector_strategy_registry import (
    resolve_regression_selector_strategy,
)


class TestV01EvaluationStrategies(unittest.TestCase):
    """覆盖 `v0_1_x/strategy/evaluation/` 下 3 个策略接口及其全部实现。"""

    def test_regression_selector_tri_slot_strategy(self) -> None:
        dt = datetime(2021, 6, 7, tzinfo=timezone.utc)
        c1 = PoolQuestionRefEntity(QuestionCoord(1, 1), 1, "公司A", dt, ("公司A",), ("R-VAL-01",), 0.9)
        c2 = PoolQuestionRefEntity(QuestionCoord(2, 1), 2, "公司B", dt, ("公司B",), (), 0.8)
        cur = PoolQuestionRefEntity(QuestionCoord(3, 1), 3, "公司C", dt, ("公司C",), (), None)
        sel = resolve_regression_selector_strategy(
            RegressionSelectorStrategyCode.CURRENT_PLUS_IMPACTED_PLUS_RANDOM,
        ).select_questions(
            SelectRegressionQuestionsParam("exp1", 3, (c1, c2), (cur,), frozenset({"R-VAL-01"}), 3),
        )
        self.assertIn(QuestionCoord(1, 1), sel.impacted_coords)
        self.assertIn(QuestionCoord(3, 1), sel.current_coords)

    def test_eval_execution_2plus1_and_median_aggregation(self) -> None:
        ev = resolve_eval_execution_strategy(EvalExecutionStrategyCode.SAME_TIER_ADAPTIVE_2_PLUS_1)
        init_passes = ev.plan_initial_passes(
            PlanInitialEvalPassesParam(
                coords=(QuestionCoord(1, 1),),
                eval_model_profiles=("deepseek_flash_default", "codex_sol_low"),
            ),
        )
        self.assertEqual(len(init_passes), 2)
        arb = ev.plan_arbitration_passes(
            PlanArbitrationPassesParam(
                scores_by_coord={QuestionCoord(1, 1): [1.0, 0.0]},
                disagreement_threshold=0.25,
                eval_model_profiles=("deepseek_flash_default", "codex_sol_low"),
            ),
        )
        self.assertEqual(len(arb), 1)
        self.assertEqual(arb[0].pass_index, 3)
        self.assertEqual(
            aggregate_multi_pass_scores({QuestionCoord(1, 1): [1.0, 0.0, 1.0]})[QuestionCoord(1, 1)],
            1.0,
        )

    def test_judge_execution_strategies(self) -> None:
        single = resolve_judge_execution_strategy(
            JudgeExecutionStrategyCode.SUBAGENT_API_T0_SINGLE,
        ).plan_judge_passes(PlanJudgePassesParam(judge_model_profiles=("deepseek_chat_judge_t0",)))
        self.assertEqual(len(single), 1)
        self.assertEqual(single[0].model_profile, "deepseek_chat_judge_t0")

        panel = resolve_judge_execution_strategy(
            JudgeExecutionStrategyCode.MULTI_JUDGE_PANEL,
        ).plan_judge_passes(
            PlanJudgePassesParam(judge_model_profiles=("deepseek_chat_judge_t0", "codex_sol_low")),
        )
        self.assertEqual(len(panel), 2)


if __name__ == "__main__":
    unittest.main()
