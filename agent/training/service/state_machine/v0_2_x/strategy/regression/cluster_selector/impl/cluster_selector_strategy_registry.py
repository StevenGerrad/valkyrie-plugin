"""注册并按编码解析 `v0.2.x` 回归聚簇选体策略实现。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_2_x.strategy.regression.cluster_selector.cluster_selector_strategy import (
    ClusteredRegressionSelectorStrategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.regression.cluster_selector.dto.cluster_selector_strategy_dto import (
    ClusteredRegressionSelectorStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.regression.cluster_selector.impl.clustered_regression_selector_strategies import (
    ClusteredCurrentImpactedRandomSelectorStrategy,
    ScatteredV01CompatSelectorStrategy,
)

_REGISTRY: dict[ClusteredRegressionSelectorStrategyCode, ClusteredRegressionSelectorStrategy] = {
    ClusteredRegressionSelectorStrategyCode.CLUSTERED_CURRENT_IMPACTED_RANDOM: (
        ClusteredCurrentImpactedRandomSelectorStrategy()
    ),
    ClusteredRegressionSelectorStrategyCode.SCATTERED_V01_COMPAT: (
        ScatteredV01CompatSelectorStrategy()
    ),
}


def resolve_clustered_regression_selector_strategy(
    code: ClusteredRegressionSelectorStrategyCode | str,
) -> ClusteredRegressionSelectorStrategy:
    """按编码解析回归聚簇选体策略实例。"""
    enum_code = (
        code
        if isinstance(code, ClusteredRegressionSelectorStrategyCode)
        else ClusteredRegressionSelectorStrategyCode(str(code))
    )
    strategy = _REGISTRY.get(enum_code)
    if strategy is None:
        raise ValueError(f"未注册的回归聚簇选体策略：{code}")
    return strategy
