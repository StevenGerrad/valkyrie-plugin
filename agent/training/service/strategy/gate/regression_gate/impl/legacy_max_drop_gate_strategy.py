"""实现已弃用的单向历史峰值回撤回归门禁策略（仅保留用于 v0.0.1/v0.0.2 历史复现）。"""

from __future__ import annotations

from typing_extensions import deprecated

from agent.training.entity.experiment_entity import RegressionGateStrategyCode
from agent.training.service.strategy.gate.regression_gate.dto.regression_gate_strategy_dto import (
    EvaluateRegressionGateParam,
    RegressionGateVerdictResult,
)


@deprecated(
    "单向历史最高分峰值棘轮（max Ratchet）在非配对小样本随机回归下误熔断率过高，"
    "仅保留用于 v0.0.1/v0.0.2 历史实验复现，请改用 GaussianLcbPatienceGateStrategy。",
)
class LegacyMaxDropGateStrategy:
    """【已弃用】基于历史最高有效回归均分的单步最大回撤熔断策略。"""

    def get_code(self) -> RegressionGateStrategyCode:
        """返回旧版单向峰值策略编码。

        :returns: `RegressionGateStrategyCode.LEGACY_MAX_DROP`。
        """
        return RegressionGateStrategyCode.LEGACY_MAX_DROP

    def evaluate(
        self, param: EvaluateRegressionGateParam,
    ) -> RegressionGateVerdictResult:
        """按历史最高有效回归均分与单步回撤上限执行传统单步熔断判定。

        :param param: 回归门禁策略评估入参。
        :returns: 门禁裁决与统计快照结果。
        """
        pol = param.gate_policy
        completed_reg = param.ledger.completed_regression_steps(pol)
        best_reg = param.ledger.best_regression_score(pol)
        dynamic_threshold: float | None = None
        if completed_reg >= pol.regression_drop_warmup_steps and best_reg is not None:
            dynamic_threshold = round(
                max(pol.regression_min_score, best_reg - pol.regression_max_drop),
                6,
            )

        score = param.current_regression_score
        if score is None or param.current_effective_questions < pol.min_regression_questions:
            return RegressionGateVerdictResult(
                strategy_code=self.get_code(),
                should_halt=False,
                reference_baseline=round(best_reg, 6) if best_reg is not None else None,
                reference_std=None,
                dynamic_threshold=dynamic_threshold,
                regression_breach_streak=0,
                halt_reason=None,
            )

        if score < pol.regression_min_score:
            reason = (
                f"Step {param.step} 训后历史回归均分 {score:.4f} "
                f"低于最低合格线 {pol.regression_min_score:.4f}"
            )
            return RegressionGateVerdictResult(
                strategy_code=self.get_code(),
                should_halt=True,
                reference_baseline=round(best_reg, 6) if best_reg is not None else None,
                reference_std=None,
                dynamic_threshold=dynamic_threshold,
                regression_breach_streak=1,
                halt_reason=reason,
            )

        if (
            completed_reg >= pol.regression_drop_warmup_steps
            and best_reg is not None
            and (best_reg - score) > pol.regression_max_drop
        ):
            drop = best_reg - score
            reason = (
                f"Step {param.step} 训后历史回归均分 {score:.4f} "
                f"相对历史最佳 {best_reg:.4f} 回撤 {drop:.4f}，"
                f"超过允许上限 {pol.regression_max_drop:.4f}"
            )
            return RegressionGateVerdictResult(
                strategy_code=self.get_code(),
                should_halt=True,
                reference_baseline=round(best_reg, 6),
                reference_std=None,
                dynamic_threshold=dynamic_threshold,
                regression_breach_streak=1,
                halt_reason=reason,
            )

        return RegressionGateVerdictResult(
            strategy_code=self.get_code(),
            should_halt=False,
            reference_baseline=round(best_reg, 6) if best_reg is not None else None,
            reference_std=None,
            dynamic_threshold=dynamic_threshold,
            regression_breach_streak=0,
            halt_reason=None,
        )
