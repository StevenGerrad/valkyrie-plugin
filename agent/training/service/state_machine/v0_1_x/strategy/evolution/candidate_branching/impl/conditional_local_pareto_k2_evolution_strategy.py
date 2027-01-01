"""实现 `conditional_local_pareto_k2` 候选演化策略：B1 常规单路，R1 并发双路互补择优。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateBranchPlan,
    CandidateEvolutionStrategyCode,
    PlanCandidateBranchesParam,
)


class ConditionalLocalParetoK2EvolutionStrategy:
    """推荐默认：B1 常规单路省流；触发 R1 回补时并发双路互补（细化例外 ∥ 向上合并）并帕累托择优。"""

    def get_code(self) -> CandidateEvolutionStrategyCode:
        """返回策略编码 `conditional_local_pareto_k2`。"""
        return CandidateEvolutionStrategyCode.CONDITIONAL_LOCAL_PARETO_K2

    def plan_branches(
        self, param: PlanCandidateBranchesParam,
    ) -> list[CandidateBranchPlan]:
        """B1 与 S1 单路运行，R1 派生 `repair_a` 与 `repair_b` 双路互补分支。"""
        if param.stage == "B1":
            return [
                CandidateBranchPlan(
                    candidate_id="main",
                    operator="default",
                    model_profile=param.trainer_model_profile,
                ),
            ]
        if param.stage == "S1":
            return [
                CandidateBranchPlan(
                    candidate_id="consolidate",
                    operator="consolidate",
                    model_profile=param.consolidator_model_profile,
                ),
            ]
        profiles = param.repairer_model_profiles or param.eval_model_profiles
        p_a = profiles[0] if len(profiles) >= 1 else ""
        p_b = profiles[1] if len(profiles) >= 2 else p_a
        return [
            CandidateBranchPlan(
                candidate_id="repair_a",
                operator="refine_exception",
                model_profile=p_a,
            ),
            CandidateBranchPlan(
                candidate_id="repair_b",
                operator="generalize_merge",
                model_profile=p_b,
            ),
        ]
