"""定义可插拔训后历史回归抽样题数策略的业务入参与计算结果 DTO。"""

from __future__ import annotations

from dataclasses import dataclass

from agent.training.entity.experiment_entity import (
    GatePolicyEntity,
    RegressionSampleSizeStrategyCode,
)


@dataclass(frozen=True)
class ComputeRegressionSampleSizeParam:
    """计算单步训后历史回归抽样题数的业务入参。"""

    #: 当前待执行回归抽样的 1 基训练步号。
    step: int
    #: 当前回归题池扣除当步豁免主题后实际可抽样的候选总题数。
    eligible_pool_size: int
    #: 实验创建时冻结的门禁与抽样超参值对象。
    gate_policy: GatePolicyEntity


@dataclass(frozen=True)
class RegressionSampleSizeResult:
    """回归抽样题数策略给出的无持久化副作用计算结果。"""

    #: 执行本次计算的抽样策略唯一编码。
    strategy_code: RegressionSampleSizeStrategyCode
    #: 未经题池容量上限截断的策略理论目标题数。
    target_size: int
    #: 受 `min(eligible_pool_size, target_size)` 自然约束后的实际抽样题数。
    actual_sample_size: int
