"""验证 `0.1.x` R1 回归错题回补节点策略。"""

from __future__ import annotations

import unittest

from agent.common.index import QuestionCoord
from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.dto.repair_feedback_strategy_dto import (
    PlanRepairParam,
    RepairFeedbackStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.impl.repair_feedback_strategy_registry import (
    resolve_repair_feedback_strategy,
)


class TestV01RepairStrategies(unittest.TestCase):
    """覆盖 `v0_1_x/strategy/repair/repair_planning/` 策略接口与实现。"""

    def test_minibatch_anchored_patch_strategy(self) -> None:
        plan = resolve_repair_feedback_strategy(
            RepairFeedbackStrategyCode.MINIBATCH_ANCHORED_PATCH,
        ).plan_repair(
            PlanRepairParam(
                question_scores={QuestionCoord(1, 1): 0.0, QuestionCoord(2, 1): 1.0},
                repair_trigger_score=0.50,
                repair_max_failed_questions=5,
                repair_anchor_count=3,
            ),
        )
        self.assertTrue(plan.should_repair)
        self.assertEqual(plan.failed_coords, (QuestionCoord(1, 1),))
        self.assertEqual(plan.anchor_coords, (QuestionCoord(2, 1),))


if __name__ == "__main__":
    unittest.main()
