"""注册并按编码解析 `v0.2.x` 宏观步前向抽样策略实现。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_2_x.strategy.evaluation.forward_sampler.dto.forward_sampler_strategy_dto import (
    ForwardEvalSamplerStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.evaluation.forward_sampler.forward_sampler_strategy import (
    ForwardEvalSamplerStrategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.evaluation.forward_sampler.impl.stratified_clustered_unseen_first_sampler_strategy import (
    StratifiedClusteredUnseenFirstSamplerStrategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.evaluation.forward_sampler.impl.uniform_and_all_sampler_strategies import (
    AllInStepForwardSamplerStrategy,
    UniformRandomForwardSamplerStrategy,
)

_REGISTRY: dict[ForwardEvalSamplerStrategyCode, ForwardEvalSamplerStrategy] = {
    ForwardEvalSamplerStrategyCode.STRATIFIED_CLUSTERED_UNSEEN_FIRST: (
        StratifiedClusteredUnseenFirstSamplerStrategy()
    ),
    ForwardEvalSamplerStrategyCode.UNIFORM_RANDOM: UniformRandomForwardSamplerStrategy(),
    ForwardEvalSamplerStrategyCode.ALL_IN_STEP: AllInStepForwardSamplerStrategy(),
}


def resolve_forward_eval_sampler_strategy(
    code: ForwardEvalSamplerStrategyCode | str,
) -> ForwardEvalSamplerStrategy:
    """按编码解析宏观步前向盲测抽样策略实例。"""
    enum_code = (
        code
        if isinstance(code, ForwardEvalSamplerStrategyCode)
        else ForwardEvalSamplerStrategyCode(str(code))
    )
    strategy = _REGISTRY.get(enum_code)
    if strategy is None:
        raise ValueError(f"未注册的前向抽样策略：{code}")
    return strategy
