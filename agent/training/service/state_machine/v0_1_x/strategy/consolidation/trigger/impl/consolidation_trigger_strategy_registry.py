"""提供 `0.1.x` 周期整理触发策略集合构造与按编码路由解析器。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.consolidation_trigger_strategy import (
    ConsolidationTriggerStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.dto.consolidation_trigger_strategy_dto import (
    ConsolidationTriggerStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.impl.disabled_consolidation_trigger_strategy import (
    DisabledConsolidationTriggerStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.impl.periodic_sleep_consolidation_trigger_strategy import (
    PeriodicSleepConsolidationTriggerStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.impl.size_threshold_consolidation_trigger_strategy import (
    SizeThresholdConsolidationTriggerStrategy,
)


def build_default_consolidation_trigger_strategies() -> dict[
    ConsolidationTriggerStrategyCode, ConsolidationTriggerStrategy
]:
    """构造全部内置 `0.1.x` 周期整理触发策略映射表。"""
    items: tuple[ConsolidationTriggerStrategy, ...] = (
        DisabledConsolidationTriggerStrategy(),
        PeriodicSleepConsolidationTriggerStrategy(),
        SizeThresholdConsolidationTriggerStrategy(),
    )
    return {item.get_code(): item for item in items}


def index_consolidation_trigger_strategies(
    strategies: Iterable[ConsolidationTriggerStrategy],
) -> dict[ConsolidationTriggerStrategyCode, ConsolidationTriggerStrategy]:
    """按唯一编码校验去重并建立索引。"""
    registry: dict[ConsolidationTriggerStrategyCode, ConsolidationTriggerStrategy] = {}
    for strategy in strategies:
        code = strategy.get_code()
        if code in registry:
            raise ValueError(f"重复注册的周期整理触发策略编码：{code.value}")
        registry[code] = strategy
    return registry


def resolve_consolidation_trigger_strategy(
    code: ConsolidationTriggerStrategyCode,
    registry: Mapping[
        ConsolidationTriggerStrategyCode, ConsolidationTriggerStrategy
    ] | None = None,
) -> ConsolidationTriggerStrategy:
    """按唯一编码解析周期整理触发策略实现。"""
    active = registry if registry is not None else build_default_consolidation_trigger_strategies()
    strategy = active.get(code)
    if strategy is None:
        raise LookupError(f"未注册的周期整理触发策略编码：{code.value}")
    return strategy
