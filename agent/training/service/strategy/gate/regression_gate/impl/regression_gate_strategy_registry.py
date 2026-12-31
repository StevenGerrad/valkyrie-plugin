"""提供内置训后历史回归门禁策略集合构造与按唯一编码路由解析工具。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import warnings

from agent.training.entity.experiment_entity import RegressionGateStrategyCode
from agent.training.service.strategy.gate.regression_gate.impl.ema_frozen_patience_gate_strategy import (
    EmaFrozenPatienceGateStrategy,
)
from agent.training.service.strategy.gate.regression_gate.impl.gaussian_lcb_patience_gate_strategy import (
    GaussianLcbPatienceGateStrategy,
)
from agent.training.service.strategy.gate.regression_gate.impl.legacy_max_drop_gate_strategy import (
    LegacyMaxDropGateStrategy,
)
from agent.training.service.strategy.gate.regression_gate.regression_gate_strategy import (
    RegressionGateStrategy,
)


def build_default_regression_gate_strategies() -> dict[
    RegressionGateStrategyCode, RegressionGateStrategy
]:
    """构造全部内置回归门禁策略实例并按各自 `get_code()` 建立唯一映射表。

    :returns: 策略编码到策略实例的字典映射。
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        legacy = LegacyMaxDropGateStrategy()
    strategies: tuple[RegressionGateStrategy, ...] = (
        legacy,
        EmaFrozenPatienceGateStrategy(),
        GaussianLcbPatienceGateStrategy(),
    )
    return {item.get_code(): item for item in strategies}


def index_regression_gate_strategies(
    strategies: Iterable[RegressionGateStrategy],
) -> dict[RegressionGateStrategyCode, RegressionGateStrategy]:
    """将自定义或内置回归门禁策略集合按 `get_code()` 校验去重并建立索引。

    :param strategies: 回归门禁策略实例集合。
    :returns: 策略编码到策略实例的字典映射。
    :raises ValueError: 存在重复策略编码时抛出。
    """
    registry: dict[RegressionGateStrategyCode, RegressionGateStrategy] = {}
    for strategy in strategies:
        code = strategy.get_code()
        if code in registry:
            raise ValueError(f"重复注册的回归门禁策略编码: {code.value}")
        registry[code] = strategy
    return registry


def resolve_regression_gate_strategy(
    code: RegressionGateStrategyCode,
    registry: Mapping[RegressionGateStrategyCode, RegressionGateStrategy] | None = None,
) -> RegressionGateStrategy:
    """按唯一策略编码从映射表中解析对应的回归门禁策略实例。

    :param code: 目标门禁策略编码枚举。
    :param registry: 可选策略注册表；未传入时使用内置默认策略表。
    :returns: 匹配的回归门禁策略实现。
    :raises LookupError: 指定策略编码未注册时抛出。
    """
    active_registry = (
        registry if registry is not None else build_default_regression_gate_strategies()
    )
    strategy = active_registry.get(code)
    if strategy is None:
        raise LookupError(f"未注册的回归门禁策略编码: {code.value}")
    return strategy
