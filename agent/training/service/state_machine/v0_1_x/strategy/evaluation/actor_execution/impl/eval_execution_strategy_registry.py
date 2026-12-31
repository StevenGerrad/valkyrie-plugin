"""提供 `0.1.x` 盲测作答执行策略集合构造与按编码路由解析器。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.dto.eval_execution_strategy_dto import (
    EvalExecutionStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.eval_execution_strategy import (
    EvalExecutionStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.impl.multi_model_cross_cover_strategy import (
    MultiModelCrossCoverStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.impl.multi_model_full_overlap_strategy import (
    MultiModelFullOverlapStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.impl.same_tier_adaptive_2_plus_1_strategy import (
    SameTierAdaptive2Plus1Strategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.impl.single_model_fixed_k_strategy import (
    SingleModelFixedKStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.impl.single_model_single_pass_strategy import (
    SingleModelSinglePassStrategy,
)


def build_default_eval_execution_strategies() -> dict[
    EvalExecutionStrategyCode, EvalExecutionStrategy
]:
    """构造全部内置 `0.1.x` 盲测作答执行策略映射表。"""
    items: tuple[EvalExecutionStrategy, ...] = (
        SingleModelSinglePassStrategy(),
        SingleModelFixedKStrategy(),
        MultiModelFullOverlapStrategy(),
        MultiModelCrossCoverStrategy(),
        SameTierAdaptive2Plus1Strategy(),
    )
    return {item.get_code(): item for item in items}


def index_eval_execution_strategies(
    strategies: Iterable[EvalExecutionStrategy],
) -> dict[EvalExecutionStrategyCode, EvalExecutionStrategy]:
    """按唯一编码校验去重并建立索引。"""
    registry: dict[EvalExecutionStrategyCode, EvalExecutionStrategy] = {}
    for strategy in strategies:
        code = strategy.get_code()
        if code in registry:
            raise ValueError(f"重复注册的盲测评测执行策略编码：{code.value}")
        registry[code] = strategy
    return registry


def resolve_eval_execution_strategy(
    code: EvalExecutionStrategyCode,
    registry: Mapping[EvalExecutionStrategyCode, EvalExecutionStrategy] | None = None,
) -> EvalExecutionStrategy:
    """按唯一编码解析盲测评测策略实现。"""
    active = registry if registry is not None else build_default_eval_execution_strategies()
    strategy = active.get(code)
    if strategy is None:
        raise LookupError(f"未注册的盲测评测执行策略编码：{code.value}")
    return strategy
