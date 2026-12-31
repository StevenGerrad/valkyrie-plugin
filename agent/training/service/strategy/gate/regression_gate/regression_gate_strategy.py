"""定义与状态机版本解耦的可插拔训后历史回归退化门禁策略协议。"""

from __future__ import annotations

from typing import Protocol

from agent.training.entity.experiment_entity import RegressionGateStrategyCode
from agent.training.service.strategy.gate.regression_gate.dto.regression_gate_strategy_dto import (
    EvaluateRegressionGateParam,
    RegressionGateVerdictResult,
)


class RegressionGateStrategy(Protocol):
    """可插拔训后历史回归退化门禁策略接口，支持跨状态机版本（`0.0.x` / `0.1.x` / `1.0.x`）直接复用。"""

    def get_code(self) -> RegressionGateStrategyCode:
        """返回当前回归门禁策略的全局唯一策略编码。

        :returns: 门禁策略编码枚举。
        """
        ...

    def evaluate(
        self, param: EvaluateRegressionGateParam,
    ) -> RegressionGateVerdictResult:
        """基于历史账本与当前步回归得分实时计算动态控制界、连续破界步数及熔断结论。

        :param param: 回归门禁策略评估入参。
        :returns: 无持久化副作用的门禁裁决与统计快照结果。
        """
        ...
