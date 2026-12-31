"""实现最简全量基线抽样题数策略（`all_pool`）：不抽样，直接取全部可用题池。"""

from __future__ import annotations

from agent.training.entity.experiment_entity import RegressionSampleSizeStrategyCode
from agent.training.service.strategy.sampling.sample_size.dto.regression_sample_size_strategy_dto import (
    ComputeRegressionSampleSizeParam,
    RegressionSampleSizeResult,
)


class AllPoolSampleSizeStrategy:
    """最简全量基线策略：每步直接评测可用历史回归题池内的全部题目。"""

    def get_code(self) -> RegressionSampleSizeStrategyCode:
        """返回全量基线抽样策略唯一编码。"""
        return RegressionSampleSizeStrategyCode.ALL_POOL

    def compute_sample_size(
        self, param: ComputeRegressionSampleSizeParam,
    ) -> RegressionSampleSizeResult:
        """直接返回全部可用题池规模作为目标与实际抽样题数。"""
        pool_size = max(0, param.eligible_pool_size)
        return RegressionSampleSizeResult(
            strategy_code=self.get_code(),
            target_size=pool_size,
            actual_sample_size=pool_size,
        )
