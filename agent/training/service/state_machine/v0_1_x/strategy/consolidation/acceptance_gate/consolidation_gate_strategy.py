"""定义 `0.1.x` S1 周期睡眠整理等价验收门禁子节点的统一策略接口。"""

from __future__ import annotations

from typing import Protocol

from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.dto.consolidation_gate_strategy_dto import (
    ConsolidationGateDecision,
    ConsolidationGateStrategyCode,
    EvaluateConsolidationGateParam,
)


class ConsolidationGateStrategy(Protocol):
    """可插拔的 `0.1.x` 周期睡眠整理等价性验收门禁策略接口。"""

    def get_code(self) -> ConsolidationGateStrategyCode:
        """返回验收门禁策略唯一编码。"""
        ...

    def evaluate_consolidation(
        self, param: EvaluateConsolidationGateParam,
    ) -> ConsolidationGateDecision:
        """对比整理前后在验收集上的表现，裁决接受精简版还是自动回滚。"""
        ...
