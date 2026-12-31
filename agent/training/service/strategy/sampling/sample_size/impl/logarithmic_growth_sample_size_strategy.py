"""实现无人工安全上限的自然对数增长历史回归抽样题数策略。"""

from __future__ import annotations

import math

from agent.training.entity.experiment_entity import RegressionSampleSizeStrategyCode
from agent.training.service.strategy.sampling.sample_size.dto.regression_sample_size_strategy_dto import (
    ComputeRegressionSampleSizeParam,
    RegressionSampleSizeResult,
)


class LogarithmicGrowthSampleSizeStrategy:
    """随可用历史题池扩大按自然对数平缓爬升的默认回归抽样策略（天然自阻尼，不设人工封顶上限）。"""

    def get_code(self) -> RegressionSampleSizeStrategyCode:
        """返回对数增长抽样策略编码。

        :returns: `RegressionSampleSizeStrategyCode.LOGARITHMIC_GROWTH`。
        """
        return RegressionSampleSizeStrategyCode.LOGARITHMIC_GROWTH

    def compute_sample_size(
        self, param: ComputeRegressionSampleSizeParam,
    ) -> RegressionSampleSizeResult:
        """按 `ceil(N_base + k * ln(1 + max(0, M - N_base) / N_base))` 计算理论题数并与可用题池取小。

        :param param: 回归抽样题数计算入参。
        :returns: 抽样题数计算结果。
        """
        pool_n = max(0, param.eligible_pool_size)
        base_n = max(1, param.gate_policy.regression_base_sample_size)
        factor_k = max(0.0, param.gate_policy.regression_log_growth_factor)

        excess = max(0, pool_n - base_n)
        raw_target = base_n + factor_k * math.log1p(excess / base_n)
        target = math.ceil(raw_target - 1e-12)
        return RegressionSampleSizeResult(
            strategy_code=self.get_code(),
            target_size=target,
            actual_sample_size=min(pool_n, target),
        )
