"""提供 `0.1.x` 回归抽题策略集合构造与按编码路由解析器。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.regression_selector.dto.regression_selector_strategy_dto import (
    RegressionSelectorStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.regression_selector.impl.current_plus_impacted_plus_random_selector_strategy import (
    CurrentPlusImpactedPlusRandomSelectorStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.regression_selector.impl.current_plus_random_selector_strategy import (
    CurrentPlusRandomSelectorStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.regression_selector.impl.full_pool_all_selector_strategy import (
    FullPoolAllSelectorStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.regression_selector.impl.historical_random_only_selector_strategy import (
    HistoricalRandomOnlySelectorStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.regression_selector.regression_selector_strategy import (
    RegressionSelectorStrategy,
)


def build_default_regression_selector_strategies() -> dict[
    RegressionSelectorStrategyCode, RegressionSelectorStrategy
]:
    """构造全部内置 `0.1.x` 回归抽题策略映射表。"""
    items: tuple[RegressionSelectorStrategy, ...] = (
        FullPoolAllSelectorStrategy(),
        HistoricalRandomOnlySelectorStrategy(),
        CurrentPlusRandomSelectorStrategy(),
        CurrentPlusImpactedPlusRandomSelectorStrategy(),
    )
    return {item.get_code(): item for item in items}


def index_regression_selector_strategies(
    strategies: Iterable[RegressionSelectorStrategy],
) -> dict[RegressionSelectorStrategyCode, RegressionSelectorStrategy]:
    """按策略唯一编码校验去重并建立索引。"""
    registry: dict[RegressionSelectorStrategyCode, RegressionSelectorStrategy] = {}
    for strategy in strategies:
        code = strategy.get_code()
        if code in registry:
            raise ValueError(f"重复注册的回归抽题策略编码：{code.value}")
        registry[code] = strategy
    return registry


def resolve_regression_selector_strategy(
    code: RegressionSelectorStrategyCode,
    registry: Mapping[
        RegressionSelectorStrategyCode, RegressionSelectorStrategy
    ] | None = None,
) -> RegressionSelectorStrategy:
    """按唯一编码解析回归抽题策略实现。"""
    active = registry if registry is not None else build_default_regression_selector_strategies()
    strategy = active.get(code)
    if strategy is None:
        raise LookupError(f"未注册的回归抽题策略编码：{code.value}")
    return strategy
