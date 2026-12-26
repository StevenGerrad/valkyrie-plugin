"""定义可插拔训后历史回归门禁策略的业务入参与裁决结果 DTO。"""

from __future__ import annotations

from dataclasses import dataclass

from agent.training.entity.evaluation_entity import ExperimentLedgerEntity
from agent.training.entity.experiment_entity import (
    GatePolicyEntity,
    RegressionGateStrategyCode,
)


@dataclass(frozen=True)
class EvaluateRegressionGateParam:
    """执行单步训后历史回归门禁策略评估的完整业务入参。"""

    #: 当前待裁决或查询的 1 基训练步号。
    step: int
    #: 当前步已完结的有效历史回归均分；尚未完结或仅做账本快照查询时为空。
    current_regression_score: float | None
    #: 当前步参与回归计分的有效题数。
    current_effective_questions: int
    #: 实验冻结的门禁超参值对象。
    gate_policy: GatePolicyEntity
    #: 截至当前步之前的实验门禁历史账本实体。
    ledger: ExperimentLedgerEntity


@dataclass(frozen=True)
class RegressionGateVerdictResult:
    """回归门禁策略实时重放历史账本并对当前步给出的无副作用裁决与统计快照。"""

    #: 执行本次裁决的策略唯一编码。
    strategy_code: RegressionGateStrategyCode
    #: 当前步是否触发 FAILED_REGRESSION 熔断停批。
    should_halt: bool
    #: 实时计算出的当前生效参考基线（如 EWMA 稳态均值或历史最高分），样本不足时为空。
    reference_baseline: float | None
    #: 实时计算出的当前动态标准差（仅动态正态控制界策略返回有效值，其余策略为空）。
    reference_std: float | None
    #: 实时计算出的当前步动态相对合格下界阈值（热身未满时为空）。
    dynamic_threshold: float | None
    #: 计入当前步（若已完结）后的连续跌破动态回归下界步数。
    regression_breach_streak: int
    #: 触发熔断时的结构化可读原因说明；未熔断时为空。
    halt_reason: str | None
