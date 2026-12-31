"""定义 `0.1.x` A2/B3 独立裁判执行节点的统一策略接口。"""

from __future__ import annotations

from typing import Protocol

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.dto.judge_execution_strategy_dto import (
    JudgeExecutionStrategyCode,
    JudgePassPlan,
    PlanJudgePassesParam,
)


class JudgeExecutionStrategy(Protocol):
    """可插拔的 `0.1.x` 独立裁判执行策略接口。"""

    def get_code(self) -> JudgeExecutionStrategyCode:
        """返回策略全局唯一编码。"""
        ...

    def plan_judge_passes(self, param: PlanJudgePassesParam) -> list[JudgePassPlan]:
        """规划每个作答分片需派发的独立裁判遍次与模型档案。"""
        ...
