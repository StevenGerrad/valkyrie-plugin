"""实现已弃用的固定常数上限回归抽样题数策略（仅保留用于 v0.0.1~v0.0.3 历史复现）。"""

from __future__ import annotations

from typing_extensions import deprecated

from agent.training.entity.experiment_entity import RegressionSampleSizeStrategyCode
from agent.training.service.strategy.sampling.sample_size.dto.regression_sample_size_strategy_dto import (
    ComputeRegressionSampleSizeParam,
    RegressionSampleSizeResult,
)


@deprecated(
    "固定常数回归抽样（默认 8 题）在中后期长程实验中单题权重过大、抽题难度方差占比超 80%，"
    "仅保留用于 v0.0.1~v0.0.3 历史实验复现，请改用 LogarithmicGrowthSampleSizeStrategy。",
)
class FixedCapSampleSizeStrategy:
    """【已弃用】始终按固定常数 `regression_sample_size` 封顶抽取历史回归题的旧版策略。"""

    def get_code(self) -> RegressionSampleSizeStrategyCode:
        """返回旧版固定常数抽样策略编码。

        :returns: `RegressionSampleSizeStrategyCode.FIXED_CAP`。
        """
        return RegressionSampleSizeStrategyCode.FIXED_CAP

    def compute_sample_size(
        self, param: ComputeRegressionSampleSizeParam,
    ) -> RegressionSampleSizeResult:
        """按固定常数上限与当前可用题池规模的较小值确定实际抽样题数。

        :param param: 回归抽样题数计算入参。
        :returns: 抽样题数计算结果。
        """
        pool_n = max(0, param.eligible_pool_size)
        target = max(1, param.gate_policy.regression_sample_size)
        return RegressionSampleSizeResult(
            strategy_code=self.get_code(),
            target_size=target,
            actual_sample_size=min(pool_n, target),
        )
