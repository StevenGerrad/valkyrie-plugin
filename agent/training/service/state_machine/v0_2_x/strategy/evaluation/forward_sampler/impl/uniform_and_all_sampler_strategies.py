"""实现 `uniform_random` 与 `all_in_step` 宏观步前向抽样对照策略。"""

from __future__ import annotations

import hashlib
import random

from agent.training.service.state_machine.v0_2_x.strategy.evaluation.forward_sampler.dto.forward_sampler_strategy_dto import (
    ForwardEvalSamplerStrategyCode,
    SampleForwardQuestionsParam,
    SampleForwardQuestionsResult,
)
from agent.training.service.state_machine.v0_2_x.strategy.evaluation.forward_sampler.impl.stratified_clustered_unseen_first_sampler_strategy import (
    _is_unseen_company,
)


class UniformRandomForwardSamplerStrategy:
    """确定性种子均匀随机抽样策略。"""

    def get_code(self) -> ForwardEvalSamplerStrategyCode:
        """返回策略唯一编码 `uniform_random`。"""
        return ForwardEvalSamplerStrategyCode.UNIFORM_RANDOM

    def sample_questions(
        self, param: SampleForwardQuestionsParam,
    ) -> SampleForwardQuestionsResult:
        """按确定性随机种子均匀抽取目标题数。"""
        candidates = list(param.candidates)
        target = max(1, param.target_sample_size)
        if len(candidates) > target:
            rng = random.Random(
                int(hashlib.sha256(param.seed.encode("utf-8")).hexdigest()[:16], 16),
            )
            candidates = rng.sample(candidates, target)
        candidates.sort(key=lambda c: (c.coord.seq, c.coord.sample_index))
        return SampleForwardQuestionsResult(
            strategy_code=self.get_code(),
            selected_coords=tuple(c.coord for c in candidates),
            unseen_company_count=sum(
                1 for c in candidates if _is_unseen_company(c, param.seen_named_topics)
            ),
            distinct_seq_count=len({c.coord.seq for c in candidates}),
        )


class AllInStepForwardSamplerStrategy:
    """不抽样，保留当步全部前向题目的兼容策略。"""

    def get_code(self) -> ForwardEvalSamplerStrategyCode:
        """返回策略唯一编码 `all_in_step`。"""
        return ForwardEvalSamplerStrategyCode.ALL_IN_STEP

    def sample_questions(
        self, param: SampleForwardQuestionsParam,
    ) -> SampleForwardQuestionsResult:
        """返回当步全量前向题目。"""
        candidates = list(param.candidates)
        return SampleForwardQuestionsResult(
            strategy_code=self.get_code(),
            selected_coords=tuple(c.coord for c in candidates),
            unseen_company_count=sum(
                1 for c in candidates if _is_unseen_company(c, param.seen_named_topics)
            ),
            distinct_seq_count=len({c.coord.seq for c in candidates}),
        )
