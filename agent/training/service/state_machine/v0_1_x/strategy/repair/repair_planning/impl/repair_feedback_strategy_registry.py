"""提供 `0.1.x` 回归错题回补策略集合构造与按编码路由解析器。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.dto.repair_feedback_strategy_dto import (
    RepairFeedbackStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.impl.disabled_repair_feedback_strategy import (
    DisabledRepairFeedbackStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.impl.minibatch_anchored_patch_strategy import (
    MinibatchAnchoredPatchStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.impl.single_failure_patch_strategy import (
    SingleFailurePatchStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.repair_feedback_strategy import (
    RepairFeedbackStrategy,
)


def build_default_repair_feedback_strategies() -> dict[
    RepairFeedbackStrategyCode, RepairFeedbackStrategy
]:
    """构造全部内置 `0.1.x` 回归错题回补策略映射表。"""
    items: tuple[RepairFeedbackStrategy, ...] = (
        DisabledRepairFeedbackStrategy(),
        SingleFailurePatchStrategy(),
        MinibatchAnchoredPatchStrategy(),
    )
    return {item.get_code(): item for item in items}


def index_repair_feedback_strategies(
    strategies: Iterable[RepairFeedbackStrategy],
) -> dict[RepairFeedbackStrategyCode, RepairFeedbackStrategy]:
    """按唯一编码校验去重并建立索引。"""
    registry: dict[RepairFeedbackStrategyCode, RepairFeedbackStrategy] = {}
    for strategy in strategies:
        code = strategy.get_code()
        if code in registry:
            raise ValueError(f"重复注册的回归错题回补策略编码：{code.value}")
        registry[code] = strategy
    return registry


def resolve_repair_feedback_strategy(
    code: RepairFeedbackStrategyCode,
    registry: Mapping[RepairFeedbackStrategyCode, RepairFeedbackStrategy] | None = None,
) -> RepairFeedbackStrategy:
    """按唯一编码解析回归错题回补策略实现。"""
    active = registry if registry is not None else build_default_repair_feedback_strategies()
    strategy = active.get(code)
    if strategy is None:
        raise LookupError(f"未注册的回归错题回补策略编码：{code.value}")
    return strategy
