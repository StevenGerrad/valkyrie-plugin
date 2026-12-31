"""定义 `0.1.x` 候选知识分支演化节点的统一策略接口。"""

from __future__ import annotations

from typing import Protocol

from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateBranchPlan,
    CandidateEvolutionStrategyCode,
    PlanCandidateBranchesParam,
)


class CandidateEvolutionStrategy(Protocol):
    """可插拔的 `0.1.x` 候选知识并行演化策略接口。"""

    def get_code(self) -> CandidateEvolutionStrategyCode:
        """返回策略全局唯一编码。"""
        ...

    def plan_branches(
        self, param: PlanCandidateBranchesParam,
    ) -> list[CandidateBranchPlan]:
        """为指定演化阶段规划并行候选沙箱数量与互补算子。"""
        ...
