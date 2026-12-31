"""实现动态正态分布下控制界（EWMA 均值与标准差）+ 告警期基线冻结 + 连续耐心轮数回归门禁策略。"""

from __future__ import annotations

import math

from agent.training.entity.evaluation_entity import GateDecisionKind
from agent.training.entity.experiment_entity import RegressionGateStrategyCode
from agent.training.service.strategy.gate.regression_gate.dto.regression_gate_strategy_dto import (
    EvaluateRegressionGateParam,
    RegressionGateVerdictResult,
)


class GaussianLcbPatienceGateStrategy:
    """基于动态正态下控制界（mu - z * sigma）、告警期参数冻结与连续耐心容忍的默认回归门禁策略。"""

    def get_code(self) -> RegressionGateStrategyCode:
        """返回动态正态下控制界策略编码。

        :returns: `RegressionGateStrategyCode.GAUSSIAN_LCB_PATIENCE`。
        """
        return RegressionGateStrategyCode.GAUSSIAN_LCB_PATIENCE

    def evaluate(
        self, param: EvaluateRegressionGateParam,
    ) -> RegressionGateVerdictResult:
        """按序重放历史已晋升回归步，实时估计 EWMA 正态控制界并裁决当前步是否熔断。

        在受控健康态下同步平滑更新稳态均值与方差；一旦跌破动态下界进入告警观察期，
        立即冻结均值与方差更新，防止持续缓步退化把动态下界一并拽低（温水煮青蛙效应）。

        :param param: 回归门禁策略评估入参。
        :returns: 门禁裁决与统计快照结果。
        """
        pol = param.gate_policy
        alpha = pol.regression_ema_alpha
        z = pol.regression_z_multiplier
        sigma_floor = pol.regression_sigma_floor
        sigma_ceil = max(sigma_floor, pol.regression_sigma_ceil)
        warmup = pol.regression_drop_warmup_steps

        history = [
            item.regression_score
            for item in param.ledger.entries
            if item.decision == GateDecisionKind.PROMOTE
            and item.regression_score is not None
            and item.regression_effective_questions >= pol.min_regression_questions
        ]

        mu: float | None = None
        var = sigma_floor ** 2
        streak = 0
        for idx, hist_score in enumerate(history):
            if idx < warmup or mu is None:
                if mu is None:
                    mu = hist_score
                else:
                    diff = hist_score - mu
                    mu = (1.0 - alpha) * mu + alpha * hist_score
                    var = (1.0 - alpha) * var + alpha * (diff ** 2)
                continue

            sigma = min(max(math.sqrt(var), sigma_floor), sigma_ceil)
            lcl = max(pol.regression_min_score, mu - z * sigma)
            if hist_score < lcl:
                # 告警观察期冻结 (mu, var)，迫使后续步必须重返退化前的健康控制界上方。
                streak += 1
            else:
                streak = 0
                diff = hist_score - mu
                mu = (1.0 - alpha) * mu + alpha * hist_score
                var = (1.0 - alpha) * var + alpha * (diff ** 2)

        sigma_curr: float | None = (
            min(max(math.sqrt(var), sigma_floor), sigma_ceil)
            if mu is not None
            else None
        )
        dynamic_threshold: float | None = None
        if len(history) >= warmup and mu is not None and sigma_curr is not None:
            dynamic_threshold = round(
                max(pol.regression_min_score, mu - z * sigma_curr),
                6,
            )

        score = param.current_regression_score
        if score is None or param.current_effective_questions < pol.min_regression_questions:
            return RegressionGateVerdictResult(
                strategy_code=self.get_code(),
                should_halt=False,
                reference_baseline=round(mu, 6) if mu is not None else None,
                reference_std=round(sigma_curr, 6) if sigma_curr is not None else None,
                dynamic_threshold=dynamic_threshold,
                regression_breach_streak=streak,
                halt_reason=None,
            )

        if score < pol.regression_min_score:
            reason = (
                f"Step {param.step} 训后历史回归均分 {score:.4f} "
                f"低于绝对最低合格线 {pol.regression_min_score:.4f}"
            )
            return RegressionGateVerdictResult(
                strategy_code=self.get_code(),
                should_halt=True,
                reference_baseline=round(mu, 6) if mu is not None else None,
                reference_std=round(sigma_curr, 6) if sigma_curr is not None else None,
                dynamic_threshold=dynamic_threshold,
                regression_breach_streak=streak + 1,
                halt_reason=reason,
            )

        if dynamic_threshold is None or mu is None or sigma_curr is None:
            return RegressionGateVerdictResult(
                strategy_code=self.get_code(),
                should_halt=False,
                reference_baseline=round(mu, 6) if mu is not None else None,
                reference_std=round(sigma_curr, 6) if sigma_curr is not None else None,
                dynamic_threshold=None,
                regression_breach_streak=0,
                halt_reason=None,
            )

        if score < dynamic_threshold:
            next_streak = streak + 1
            if next_streak >= pol.regression_patience:
                reason = (
                    f"Step {param.step} 训后历史回归均分 {score:.4f} "
                    f"低于动态正态下控制界 {dynamic_threshold:.4f}"
                    f"（冻结稳态均值 {mu:.4f}、标准差 {sigma_curr:.4f}、z={z:.2f}），"
                    f"连续破界步数达到耐心上限 {next_streak}/{pol.regression_patience}"
                )
                return RegressionGateVerdictResult(
                    strategy_code=self.get_code(),
                    should_halt=True,
                    reference_baseline=round(mu, 6),
                    reference_std=round(sigma_curr, 6),
                    dynamic_threshold=dynamic_threshold,
                    regression_breach_streak=next_streak,
                    halt_reason=reason,
                )
            return RegressionGateVerdictResult(
                strategy_code=self.get_code(),
                should_halt=False,
                reference_baseline=round(mu, 6),
                reference_std=round(sigma_curr, 6),
                dynamic_threshold=dynamic_threshold,
                regression_breach_streak=next_streak,
                halt_reason=None,
            )

        return RegressionGateVerdictResult(
            strategy_code=self.get_code(),
            should_halt=False,
            reference_baseline=round(mu, 6),
            reference_std=round(sigma_curr, 6),
            dynamic_threshold=dynamic_threshold,
            regression_breach_streak=0,
            halt_reason=None,
        )
