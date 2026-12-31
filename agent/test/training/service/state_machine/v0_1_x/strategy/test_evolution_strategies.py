"""验证 `0.1.x` 候选分支演化节点策略与帕累托择优器。"""

from __future__ import annotations

import unittest

from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateEvolutionStrategyCode,
    CandidateScorecard,
    PlanCandidateBranchesParam,
    select_pareto_winner,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.impl.candidate_evolution_strategy_registry import (
    resolve_candidate_evolution_strategy,
)


class TestV01EvolutionStrategies(unittest.TestCase):
    """覆盖 `v0_1_x/strategy/evolution/candidate_branching/` 策略接口与实现。"""

    def test_conditional_pareto_k2_and_winner_selection(self) -> None:
        strategy = resolve_candidate_evolution_strategy(
            CandidateEvolutionStrategyCode.CONDITIONAL_LOCAL_PARETO_K2,
        )
        b1 = strategy.plan_branches(PlanCandidateBranchesParam(stage="B1"))
        self.assertEqual(len(b1), 1)
        r1 = strategy.plan_branches(
            PlanCandidateBranchesParam(
                stage="R1",
                eval_model_profiles=("deepseek_flash_default", "codex_sol_low"),
            ),
        )
        self.assertEqual(len(r1), 2)
        winner = select_pareto_winner(
            [
                CandidateScorecard("repair_a", 0.9, 1.0, 5000),
                CandidateScorecard("repair_b", 0.9, 1.0, 3200),
            ],
            baseline_score=0.5,
        )
        self.assertIsNotNone(winner)
        self.assertEqual(winner.candidate_id, "repair_b")  # type: ignore[union-attr]


if __name__ == "__main__":
    unittest.main()
