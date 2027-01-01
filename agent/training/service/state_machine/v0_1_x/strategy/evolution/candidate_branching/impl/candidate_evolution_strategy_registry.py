"""提供 `0.1.x` 候选知识并行演化策略集合构造与按编码路由解析器。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.candidate_evolution_strategy import (
    CandidateEvolutionStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateEvolutionStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.impl.always_parallel_best_of_k_evolution_strategy import (
    AlwaysParallelBestOfKEvolutionStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.impl.conditional_local_pareto_k2_evolution_strategy import (
    ConditionalLocalParetoK2EvolutionStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.impl.multi_extractor_single_architect_evolution_strategy import (
    MultiExtractorSingleArchitectEvolutionStrategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.impl.single_trajectory_evolution_strategy import (
    SingleTrajectoryEvolutionStrategy,
)


def build_default_candidate_evolution_strategies() -> dict[
    CandidateEvolutionStrategyCode, CandidateEvolutionStrategy
]:
    """构造全部内置 `0.1.x` 候选演化策略映射表。"""
    items: tuple[CandidateEvolutionStrategy, ...] = (
        SingleTrajectoryEvolutionStrategy(),
        AlwaysParallelBestOfKEvolutionStrategy(),
        ConditionalLocalParetoK2EvolutionStrategy(),
        MultiExtractorSingleArchitectEvolutionStrategy(),
    )
    return {item.get_code(): item for item in items}


def index_candidate_evolution_strategies(
    strategies: Iterable[CandidateEvolutionStrategy],
) -> dict[CandidateEvolutionStrategyCode, CandidateEvolutionStrategy]:
    """按唯一编码校验去重并建立索引。"""
    registry: dict[CandidateEvolutionStrategyCode, CandidateEvolutionStrategy] = {}
    for strategy in strategies:
        code = strategy.get_code()
        if code in registry:
            raise ValueError(f"重复注册的候选演化策略编码：{code.value}")
        registry[code] = strategy
    return registry


def resolve_candidate_evolution_strategy(
    code: CandidateEvolutionStrategyCode,
    registry: Mapping[CandidateEvolutionStrategyCode, CandidateEvolutionStrategy] | None = None,
) -> CandidateEvolutionStrategy:
    """按唯一编码解析候选演化策略实现。"""
    active = registry if registry is not None else build_default_candidate_evolution_strategies()
    strategy = active.get(code)
    if strategy is None:
        raise LookupError(f"未注册的候选演化策略编码：{code.value}")
    return strategy
