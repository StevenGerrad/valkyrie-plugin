"""实现 `multi_extractor_single_architect` 候选演化策略：B1 双路异构只读提炼 + 单架构师统稿写树，R1 双路帕累托择优。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateBranchPlan,
    CandidateEvolutionStrategyCode,
    PlanCandidateBranchesParam,
)


class MultiExtractorSingleArchitectEvolutionStrategy:
    """推荐默认（v0.1.1+）：B1 先派发多路异构只读提炼员，收齐笔记后交由单架构师统一写树；R1 并发双路互补择优。"""

    def get_code(self) -> CandidateEvolutionStrategyCode:
        """返回策略编码 `multi_extractor_single_architect`。"""
        return CandidateEvolutionStrategyCode.MULTI_EXTRACTOR_SINGLE_ARCHITECT

    def plan_branches(
        self, param: PlanCandidateBranchesParam,
    ) -> list[CandidateBranchPlan]:
        """按阶段规划分支：`B1_EXTRACTOR` 多路只读提炼、`B1` 单架构师、`R1` 双路互补、`S1` 单路整理。"""
        if param.stage == "B1_EXTRACTOR":
            profiles = tuple(p for p in param.extractor_model_profiles if p)
            if not profiles:
                profiles = (param.trainer_model_profile,) if param.trainer_model_profile else ("",)
            return [
                CandidateBranchPlan(
                    candidate_id="main",
                    operator=f"extract_{idx:02d}",
                    model_profile=prof,
                )
                for idx, prof in enumerate(profiles, 1)
            ]
        if param.stage == "B1":
            return [
                CandidateBranchPlan(
                    candidate_id="main",
                    operator="architect_synthesize",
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
