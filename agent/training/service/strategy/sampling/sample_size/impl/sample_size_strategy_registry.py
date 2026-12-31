"""提供内置训后历史回归抽样题数策略集合构造与按唯一编码路由解析工具。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import warnings

from agent.training.entity.experiment_entity import RegressionSampleSizeStrategyCode
from agent.training.service.strategy.sampling.sample_size.impl.all_pool_sample_size_strategy import (
    AllPoolSampleSizeStrategy,
)
from agent.training.service.strategy.sampling.sample_size.impl.cochran_fpc_sample_size_strategy import (
    CochranFpcSampleSizeStrategy,
)
from agent.training.service.strategy.sampling.sample_size.impl.fixed_cap_sample_size_strategy import (
    FixedCapSampleSizeStrategy,
)
from agent.training.service.strategy.sampling.sample_size.impl.logarithmic_growth_sample_size_strategy import (
    LogarithmicGrowthSampleSizeStrategy,
)
from agent.training.service.strategy.sampling.sample_size.regression_sample_size_strategy import (
    RegressionSampleSizeStrategy,
)


def build_default_regression_sample_size_strategies() -> dict[
    RegressionSampleSizeStrategyCode, RegressionSampleSizeStrategy
]:
    """构造全部内置回归抽样题数策略实例并按各自 `get_code()` 建立唯一映射表。

    :returns: 策略编码到策略实例的字典映射。
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        legacy_fixed = FixedCapSampleSizeStrategy()
    strategies: tuple[RegressionSampleSizeStrategy, ...] = (
        AllPoolSampleSizeStrategy(),
        legacy_fixed,
        LogarithmicGrowthSampleSizeStrategy(),
        CochranFpcSampleSizeStrategy(),
    )
    return {item.get_code(): item for item in strategies}


def index_regression_sample_size_strategies(
    strategies: Iterable[RegressionSampleSizeStrategy],
) -> dict[RegressionSampleSizeStrategyCode, RegressionSampleSizeStrategy]:
    """将自定义或内置回归抽样题数策略集合按 `get_code()` 校验去重并建立索引。

    :param strategies: 回归抽样题数策略实例集合。
    :returns: 策略编码到策略实例的字典映射。
    :raises ValueError: 存在重复策略编码时抛出。
    """
    registry: dict[RegressionSampleSizeStrategyCode, RegressionSampleSizeStrategy] = {}
    for strategy in strategies:
        code = strategy.get_code()
        if code in registry:
            raise ValueError(f"重复注册的回归抽样题数策略编码: {code.value}")
        registry[code] = strategy
    return registry


def resolve_regression_sample_size_strategy(
    code: RegressionSampleSizeStrategyCode,
    registry: Mapping[
        RegressionSampleSizeStrategyCode, RegressionSampleSizeStrategy
    ] | None = None,
) -> RegressionSampleSizeStrategy:
    """按唯一策略编码从映射表中解析对应的回归抽样题数策略实例。

    :param code: 目标抽样题数策略编码枚举。
    :param registry: 可选策略注册表；未传入时使用内置默认策略表。
    :returns: 匹配的回归抽样题数策略实现。
    :raises LookupError: 指定策略编码未注册时抛出。
    """
    active_registry = (
        registry
        if registry is not None
        else build_default_regression_sample_size_strategies()
    )
    strategy = active_registry.get(code)
    if strategy is None:
        raise LookupError(f"未注册的回归抽样题数策略编码: {code.value}")
    return strategy
