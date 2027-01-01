"""实现 `single_trajectory` 候选演化策略：所有阶段均单路串行演化。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateBranchPlan,
    CandidateEvolutionStrategyCode,
    PlanCandidateBranchesParam,
)


class SingleTrajectoryEvolutionStrategy:
    """旧版基线：所有阶段均单路串行演化。"""

    def get_code(self) -> CandidateEvolutionStrategyCode:
        """返回策略编码 `single_trajectory`。"""
        return CandidateEvolutionStrategyCode.SINGLE_TRAJECTORY

    def plan_branches(
        self, param: PlanCandidateBranchesParam,
    ) -> list[CandidateBranchPlan]:
        """为当前阶段返回单条默认演化分支。"""
        cid = "main" if param.stage == "B1" else f"{param.stage.lower()}_main"
        if param.stage == "B1":
            prof = param.trainer_model_profile
        elif param.stage == "S1":
            prof = param.consolidator_model_profile
        else:
            prof = (
                param.repairer_model_profiles[0]
                if param.repairer_model_profiles
                else (param.eval_model_profiles[0] if param.eval_model_profiles else "")
            )
        return [CandidateBranchPlan(candidate_id=cid, operator="default", model_profile=prof)]
