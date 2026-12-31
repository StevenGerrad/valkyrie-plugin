"""定义 `0.1.x` A1/B2 盲测作答执行节点的统一策略接口。"""

from __future__ import annotations

from typing import Protocol

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.dto.eval_execution_strategy_dto import (
    EvalExecutionStrategyCode,
    EvalPassPlan,
    PlanArbitrationPassesParam,
    PlanInitialEvalPassesParam,
)


class EvalExecutionStrategy(Protocol):
    """可插拔的 `0.1.x` 盲测评测并发与多模型执行策略接口。"""

    def get_code(self) -> EvalExecutionStrategyCode:
        """返回策略全局唯一编码。"""
        ...

    def plan_initial_passes(
        self, param: PlanInitialEvalPassesParam,
    ) -> list[EvalPassPlan]:
        """规划初始并行发射的作答遍次与对应模型档案。"""
        ...

    def plan_arbitration_passes(
        self, param: PlanArbitrationPassesParam,
    ) -> list[EvalPassPlan]:
        """在初始遍次判分收齐后，判断是否仅对分歧题补签仲裁遍次。"""
        ...
