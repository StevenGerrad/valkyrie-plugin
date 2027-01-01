"""提供 `0.1.x` 独立裁判执行策略集合构造与按编码路由解析器。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.dto.judge_execution_strategy_dto import (
    JudgeExecutionStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.impl.cross_family_single_judge_strategy import (
    CrossFamilySingleJudgeStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.impl.host_subagent_double_check_judge_strategy import (
    HostSubagentDoubleCheckJudgeStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.impl.host_subagent_single_judge_strategy import (
    HostSubagentSingleJudgeStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.impl.multi_judge_panel_strategy import (
    MultiJudgePanelStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.impl.subagent_api_t0_single_judge_strategy import (
    SubagentApiT0SingleJudgeStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.judge_execution_strategy import (
    JudgeExecutionStrategy,
)


def build_default_judge_execution_strategies() -> dict[
    JudgeExecutionStrategyCode, JudgeExecutionStrategy
]:
    """构造全部内置 `0.1.x` 独立裁判执行策略映射表。"""
    items: tuple[JudgeExecutionStrategy, ...] = (
        HostSubagentSingleJudgeStrategy(),
        HostSubagentDoubleCheckJudgeStrategy(),
        SubagentApiT0SingleJudgeStrategy(),
        CrossFamilySingleJudgeStrategy(),
        MultiJudgePanelStrategy(),
    )
    return {item.get_code(): item for item in items}


def index_judge_execution_strategies(
    strategies: Iterable[JudgeExecutionStrategy],
) -> dict[JudgeExecutionStrategyCode, JudgeExecutionStrategy]:
    """按唯一编码校验去重并建立索引。"""
    registry: dict[JudgeExecutionStrategyCode, JudgeExecutionStrategy] = {}
    for strategy in strategies:
        code = strategy.get_code()
        if code in registry:
            raise ValueError(f"重复注册的独立裁判执行策略编码：{code.value}")
        registry[code] = strategy
    return registry


def resolve_judge_execution_strategy(
    code: JudgeExecutionStrategyCode,
    registry: Mapping[JudgeExecutionStrategyCode, JudgeExecutionStrategy] | None = None,
) -> JudgeExecutionStrategy:
    """按唯一编码解析独立裁判执行策略实现。"""
    active = registry if registry is not None else build_default_judge_execution_strategies()
    strategy = active.get(code)
    if strategy is None:
        raise LookupError(f"未注册的独立裁判执行策略编码：{code.value}")
    return strategy
