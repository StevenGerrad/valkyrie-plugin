"""定义与状态机版本解耦的可插拔训后历史回归抽样题数计算策略协议。"""

from __future__ import annotations

from typing import Protocol

from agent.training.entity.experiment_entity import RegressionSampleSizeStrategyCode
from agent.training.service.strategy.sampling.sample_size.dto.regression_sample_size_strategy_dto import (
    ComputeRegressionSampleSizeParam,
    RegressionSampleSizeResult,
)


class RegressionSampleSizeStrategy(Protocol):
    """可插拔训后历史回归抽样题数动态计算策略接口，支持跨状态机版本复用。"""

    def get_code(self) -> RegressionSampleSizeStrategyCode:
        """返回当前回归抽样题数策略的全局唯一策略编码。

        :returns: 抽样题数策略编码枚举。
        """
        ...

    def compute_sample_size(
        self, param: ComputeRegressionSampleSizeParam,
    ) -> RegressionSampleSizeResult:
        """基于当前可用历史回归题池规模与策略超参，实时计算本步实际应抽取的回归题数。

        当可用题池总题数小于理论目标题数时，始终向上取满可用题池全量（即 `min(eligible_pool_size, target_size)`）。

        :param param: 回归抽样题数计算入参。
        :returns: 包含理论目标题数与受可用题池截断后实际抽样题数的计算结果。
        """
        ...
