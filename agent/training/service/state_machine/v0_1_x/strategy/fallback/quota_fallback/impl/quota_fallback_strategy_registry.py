"""提供 `0.1.x` 跨厂商额度耗尽兜底策略集合构造与按编码路由解析器。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.dto.quota_fallback_strategy_dto import (
    QuotaFallbackStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.impl.fail_fast_quota_fallback_strategy import (
    FailFastQuotaFallbackStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.impl.fixed_quota_fallback_strategy import (
    FixedQuotaFallbackStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.impl.healthy_pool_random_quota_fallback_strategy import (
    HealthyPoolRandomQuotaFallbackStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.quota_fallback_strategy import (
    QuotaFallbackStrategy,
)


def build_default_quota_fallback_strategies() -> dict[
    QuotaFallbackStrategyCode, QuotaFallbackStrategy
]:
    """构造全部内置 `0.1.x` 额度耗尽兜底策略映射表。"""
    items: tuple[QuotaFallbackStrategy, ...] = (
        FailFastQuotaFallbackStrategy(),
        FixedQuotaFallbackStrategy(),
        HealthyPoolRandomQuotaFallbackStrategy(),
    )
    return {item.get_code(): item for item in items}


def index_quota_fallback_strategies(
    strategies: Iterable[QuotaFallbackStrategy],
) -> dict[QuotaFallbackStrategyCode, QuotaFallbackStrategy]:
    """按唯一编码校验去重并建立索引。"""
    registry: dict[QuotaFallbackStrategyCode, QuotaFallbackStrategy] = {}
    for strategy in strategies:
        code = strategy.get_code()
        if code in registry:
            raise ValueError(f"重复注册的额度兜底策略编码：{code.value}")
        registry[code] = strategy
    return registry


def resolve_quota_fallback_strategy(
    code: QuotaFallbackStrategyCode,
    registry: Mapping[QuotaFallbackStrategyCode, QuotaFallbackStrategy] | None = None,
) -> QuotaFallbackStrategy:
    """按唯一编码解析额度耗尽兜底策略实现。"""
    active = registry if registry is not None else build_default_quota_fallback_strategies()
    strategy = active.get(code)
    if strategy is None:
        raise LookupError(f"未注册的额度兜底策略编码：{code.value}")
    return strategy
