"""实现 `always_parallel_best_of_k` 候选演化策略：B1 与 R1 始终并发演化 K 份候选择优。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateBranchPlan,
    CandidateEvolutionStrategyCode,
    PlanCandidateBranchesParam,
)


class AlwaysParallelBestOfKEvolutionStrategy:
    """每步 B1 与 R1 均并行演化 K 份候选并择优。"""

    def get_code(self) -> CandidateEvolutionStrategyCode:
        """返回策略编码 `always_parallel_best_of_k`。"""
        return CandidateEvolutionStrategyCode.ALWAYS_PARALLEL_BEST_OF_K

    def plan_branches(
        self, param: PlanCandidateBranchesParam,
    ) -> list[CandidateBranchPlan]:
        """为 B1/R1 规划 K 条互补算子候选分支，S1 保持单路整理。"""
        if param.stage == "S1":
            return [
                CandidateBranchPlan(
                    candidate_id="consolidate",
                    operator="consolidate",
                    model_profile=param.consolidator_model_profile,
                ),
            ]
        k = max(2, min(4, param.candidate_parallel_k))
        ops = ("refine_exception", "generalize_merge", "restructure_flow", "conservative_patch")
        prefix = "cand" if param.stage == "B1" else "repair"
        if param.stage == "B1":
            profiles = (
                (param.trainer_model_profile,)
                if param.trainer_model_profile
                else param.eval_model_profiles
            )
        else:
            profiles = param.repairer_model_profiles or param.eval_model_profiles
        out: list[CandidateBranchPlan] = []
        for idx in range(k):
            suffix = chr(ord("a") + idx)
            prof = profiles[idx % len(profiles)] if profiles else ""
            out.append(
                CandidateBranchPlan(
                    candidate_id=f"{prefix}_{suffix}",
                    operator=ops[idx % len(ops)],
                    model_profile=prof,
                ),
            )
        return out
