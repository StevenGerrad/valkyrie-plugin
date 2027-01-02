"""定义 `v0.2.x` 宏观步前向盲测抽样策略接口（`Protocol`）。"""

from __future__ import annotations

from typing import Protocol

from agent.training.service.state_machine.v0_2_x.strategy.evaluation.forward_sampler.dto.forward_sampler_strategy_dto import (
    ForwardEvalSamplerStrategyCode,
    SampleForwardQuestionsParam,
    SampleForwardQuestionsResult,
)


class ForwardEvalSamplerStrategy(Protocol):
    """宏观步前向盲测抽样策略统一接口。"""

    def get_code(self) -> ForwardEvalSamplerStrategyCode:
        """返回该抽样策略的唯一编码枚举。"""
        ...

    def sample_questions(
        self, param: SampleForwardQuestionsParam,
    ) -> SampleForwardQuestionsResult:
        """从当前宏观步全量候选前向题中确定性抽取待盲测题集。

        :param param: 候选题与抽样参数。
        :returns: 选中坐标与覆盖摘要。
        """
        ...
