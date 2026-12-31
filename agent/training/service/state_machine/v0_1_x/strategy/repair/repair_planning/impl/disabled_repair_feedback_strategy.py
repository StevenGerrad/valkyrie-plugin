"""实现 `disabled` 回归错题回补策略：关闭回补，直接进入门禁裁决。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.dto.repair_feedback_strategy_dto import (
    PlanRepairParam,
    RepairFeedbackStrategyCode,
    RepairPlanResult,
)


class DisabledRepairFeedbackStrategy:
    """旧版基线：关闭错题回补，直接进入门禁裁决。"""

    def get_code(self) -> RepairFeedbackStrategyCode:
        """返回策略编码 `disabled`。"""
        return RepairFeedbackStrategyCode.DISABLED

    def plan_repair(self, param: PlanRepairParam) -> RepairPlanResult:
        """始终跳过 R1 回补。"""
        return RepairPlanResult(
            strategy_code=self.get_code(),
            should_repair=False,
            failed_coords=(),
            anchor_coords=(),
            reason="回补策略已关闭（disabled）",
        )
