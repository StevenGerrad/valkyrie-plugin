"""验证 `0.1.x` S1 周期睡眠整理节点群（整理触发 + 等价验收门禁）策略。"""

from __future__ import annotations

import unittest

from agent.common.index import QuestionCoord
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.dto.consolidation_gate_strategy_dto import (
    ConsolidationGateStrategyCode,
    EvaluateConsolidationGateParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.impl.consolidation_gate_strategy_registry import (
    resolve_consolidation_gate_strategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.dto.consolidation_trigger_strategy_dto import (
    CheckConsolidationTriggerParam,
    ConsolidationTriggerStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.impl.consolidation_trigger_strategy_registry import (
    resolve_consolidation_trigger_strategy,
)


class TestV01ConsolidationStrategies(unittest.TestCase):
    """覆盖 `v0_1_x/strategy/consolidation/` 下触发与验收门禁两套策略接口与实现。"""

    def test_trigger_and_acceptance_gate(self) -> None:
        trig = resolve_consolidation_trigger_strategy(
            ConsolidationTriggerStrategyCode.PERIODIC_SLEEP,
        ).should_trigger(
            CheckConsolidationTriggerParam(step=6, markdown_chars=1000, sleep_interval_steps=6),
        )
        self.assertTrue(trig.should_consolidate)

        gate = resolve_consolidation_gate_strategy(
            ConsolidationGateStrategyCode.MEAN_NON_DEGRADING_ZERO_NEW_MISS,
        ).evaluate_consolidation(
            EvaluateConsolidationGateParam(
                before_scores={QuestionCoord(1, 1): 1.0},
                after_scores={QuestionCoord(1, 1): 0.0},
                max_new_misses=0,
            ),
        )
        self.assertFalse(gate.accepted)
        self.assertEqual(gate.new_miss_count, 1)


if __name__ == "__main__":
    unittest.main()
