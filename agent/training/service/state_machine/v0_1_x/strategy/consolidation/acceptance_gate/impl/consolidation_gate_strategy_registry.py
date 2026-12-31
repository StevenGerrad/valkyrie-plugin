"""提供 `0.1.x` 周期整理等价验收门禁策略集合构造与按编码路由解析器。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.consolidation_gate_strategy import (
    ConsolidationGateStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.dto.consolidation_gate_strategy_dto import (
    ConsolidationGateStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.impl.mean_non_degrading_zero_new_miss_gate_strategy import (
    MeanNonDegradingZeroNewMissGateStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.impl.no_gate_consolidation_strategy import (
    NoGateConsolidationStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.impl.strict_per_question_non_degrading_gate_strategy import (
    StrictPerQuestionNonDegradingGateStrategy,
)


def build_default_consolidation_gate_strategies() -> dict[
    ConsolidationGateStrategyCode, ConsolidationGateStrategy
]:
    """构造全部内置 `0.1.x` 周期整理验收门禁策略映射表。"""
    items: tuple[ConsolidationGateStrategy, ...] = (
        NoGateConsolidationStrategy(),
        MeanNonDegradingZeroNewMissGateStrategy(),
        StrictPerQuestionNonDegradingGateStrategy(),
    )
    return {item.get_code(): item for item in items}


def index_consolidation_gate_strategies(
    strategies: Iterable[ConsolidationGateStrategy],
) -> dict[ConsolidationGateStrategyCode, ConsolidationGateStrategy]:
    """按唯一编码校验去重并建立索引。"""
    registry: dict[ConsolidationGateStrategyCode, ConsolidationGateStrategy] = {}
    for strategy in strategies:
        code = strategy.get_code()
        if code in registry:
            raise ValueError(f"重复注册的周期整理验收门禁策略编码：{code.value}")
        registry[code] = strategy
    return registry


def resolve_consolidation_gate_strategy(
    code: ConsolidationGateStrategyCode,
    registry: Mapping[
        ConsolidationGateStrategyCode, ConsolidationGateStrategy
    ] | None = None,
) -> ConsolidationGateStrategy:
    """按唯一编码解析周期整理验收门禁策略实现。"""
    active = registry if registry is not None else build_default_consolidation_gate_strategies()
    strategy = active.get(code)
    if strategy is None:
        raise LookupError(f"未注册的周期整理验收门禁策略编码：{code.value}")
    return strategy
