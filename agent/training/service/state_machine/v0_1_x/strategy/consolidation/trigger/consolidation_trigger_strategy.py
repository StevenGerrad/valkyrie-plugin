"""定义 `0.1.x` S1 周期睡眠整理触发子节点的统一策略接口。"""

from __future__ import annotations

from typing import Protocol

from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.dto.consolidation_trigger_strategy_dto import (
    CheckConsolidationTriggerParam,
    ConsolidationTriggerDecision,
    ConsolidationTriggerStrategyCode,
)


class ConsolidationTriggerStrategy(Protocol):
    """可插拔的 `0.1.x` 周期睡眠整理触发策略接口。"""

    def get_code(self) -> ConsolidationTriggerStrategyCode:
        """返回触发策略唯一编码。"""
        ...

    def should_trigger(
        self, param: CheckConsolidationTriggerParam,
    ) -> ConsolidationTriggerDecision:
        """判断当前步晋升后是否应启动 S1 周期睡眠整理。"""
        ...
