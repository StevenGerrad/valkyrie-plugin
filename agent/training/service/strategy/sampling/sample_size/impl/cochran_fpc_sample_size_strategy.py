"""实现基于 Cochran 有限总体修正公式的历史回归抽样题数策略。"""

from __future__ import annotations

import math

from agent.training.entity.experiment_entity import RegressionSampleSizeStrategyCode
from agent.training.service.strategy.sampling.sample_size.dto.regression_sample_size_strategy_dto import (
    ComputeRegressionSampleSizeParam,
    RegressionSampleSizeResult,
)


class CochranFpcSampleSizeStrategy:
    """基于统计学 Cochran 有限总体修正（`ceil(n_0 / (1 + (n_0 - 1) / M))`）的回归抽样策略。"""

    def get_code(self) -> RegressionSampleSizeStrategyCode:
        """返回 Cochran 有限总体抽样策略编码。

        :returns: `RegressionSampleSizeStrategyCode.COCHRAN_FPC`。
        """
        return RegressionSampleSizeStrategyCode.COCHRAN_FPC

    def compute_sample_size(
        self, param: ComputeRegressionSampleSizeParam,
    ) -> RegressionSampleSizeResult:
        """按预设无限总体目标样本量 `n_0` 与当前有限题池规模 `M` 计算修正后的样本量。

        :param param: 回归抽样题数计算入参。
        :returns: 抽样题数计算结果。
        """
        pool_n = max(0, param.eligible_pool_size)
        n0 = max(1, param.gate_policy.regression_cochran_target_size)
        if pool_n == 0:
            return RegressionSampleSizeResult(
                strategy_code=self.get_code(),
                target_size=n0,
                actual_sample_size=0,
            )
        fpc_val = n0 / (1.0 + (n0 - 1.0) / pool_n)
        target = math.ceil(fpc_val - 1e-12)
        return RegressionSampleSizeResult(
            strategy_code=self.get_code(),
            target_size=target,
            actual_sample_size=min(pool_n, target),
        )
