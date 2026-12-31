"""定义 `0.1.x` R1 回归错题回补节点的统一策略接口。"""

from __future__ import annotations

from typing import Protocol

from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.dto.repair_feedback_strategy_dto import (
    PlanRepairParam,
    RepairFeedbackStrategyCode,
    RepairPlanResult,
)


class RepairFeedbackStrategy(Protocol):
    """可插拔的 `0.1.x` 回归错题回补策略接口。"""

    def get_code(self) -> RepairFeedbackStrategyCode:
        """返回策略全局唯一编码。"""
        ...

    def plan_repair(self, param: PlanRepairParam) -> RepairPlanResult:
        """根据当步回归逐题聚合得分，决定是否触发 R1 回补并挑选错题与守门好题。"""
        ...
