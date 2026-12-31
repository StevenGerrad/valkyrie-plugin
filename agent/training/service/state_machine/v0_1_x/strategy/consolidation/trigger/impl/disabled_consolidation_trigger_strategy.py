"""实现 `disabled` 周期整理触发策略：关闭周期睡眠整理。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.dto.consolidation_trigger_strategy_dto import (
    CheckConsolidationTriggerParam,
    ConsolidationTriggerDecision,
    ConsolidationTriggerStrategyCode,
)


class DisabledConsolidationTriggerStrategy:
    """关闭周期睡眠整理。"""

    def get_code(self) -> ConsolidationTriggerStrategyCode:
        """返回策略编码 `disabled`。"""
        return ConsolidationTriggerStrategyCode.DISABLED

    def should_trigger(
        self, param: CheckConsolidationTriggerParam,
    ) -> ConsolidationTriggerDecision:
        """始终返回不触发。"""
        return ConsolidationTriggerDecision(
            strategy_code=self.get_code(),
            should_consolidate=False,
            reason="周期整理已关闭（disabled）",
        )
