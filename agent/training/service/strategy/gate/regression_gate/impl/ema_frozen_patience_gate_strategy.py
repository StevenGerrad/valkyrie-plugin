"""实现指数滑动均值 + 告警期基线冻结 + 连续耐心轮数的训后历史回归门禁策略。"""

from __future__ import annotations

from agent.training.entity.evaluation_entity import GateDecisionKind
from agent.training.entity.experiment_entity import RegressionGateStrategyCode
from agent.training.service.strategy.gate.regression_gate.dto.regression_gate_strategy_dto import (
    EvaluateRegressionGateParam,
    RegressionGateVerdictResult,
)


class EmaFrozenPatienceGateStrategy:
    """基于指数滑动均值（EMA）、告警期基线冻结与连续耐心容忍轮数的回归退化门禁策略。"""

    def get_code(self) -> RegressionGateStrategyCode:
        """返回冻结基线滑动均值策略编码。

        :returns: `RegressionGateStrategyCode.EMA_FROZEN_PATIENCE`。
        """
        return RegressionGateStrategyCode.EMA_FROZEN_PATIENCE

    def evaluate(
        self, param: EvaluateRegressionGateParam,
    ) -> RegressionGateVerdictResult:
        """按序重放历史已晋升回归步，维护告警期冻结的 EMA 基线并裁决当前步是否熔断。

        :param param: 回归门禁策略评估入参。
        :returns: 门禁裁决与统计快照结果。
        """
        pol = param.gate_policy
        alpha = pol.regression_ema_alpha
        warmup = pol.regression_drop_warmup_steps
        max_drop = pol.regression_max_drop

        history = [
            item.regression_score
            for item in param.ledger.entries
            if item.decision == GateDecisionKind.PROMOTE
            and item.regression_score is not None
            and item.regression_effective_questions >= pol.min_regression_questions
        ]

        mu: float | None = None
        streak = 0
        for idx, hist_score in enumerate(history):
            if idx < warmup or mu is None:
                mu = hist_score if mu is None else (1.0 - alpha) * mu + alpha * hist_score
                continue
            threshold = max(pol.regression_min_score, mu - max_drop)
            if hist_score < threshold:
                # 告警观察期冻结 mu，防止持续阴跌把基线与阈值一并拽低。
                streak += 1
            else:
                streak = 0
                mu = (1.0 - alpha) * mu + alpha * hist_score

        dynamic_threshold: float | None = None
        if len(history) >= warmup and mu is not None:
            dynamic_threshold = round(max(pol.regression_min_score, mu - max_drop), 6)

        score = param.current_regression_score
        if score is None or param.current_effective_questions < pol.min_regression_questions:
            return RegressionGateVerdictResult(
                strategy_code=self.get_code(),
                should_halt=False,
                reference_baseline=round(mu, 6) if mu is not None else None,
                reference_std=None,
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
                reference_std=None,
                dynamic_threshold=dynamic_threshold,
                regression_breach_streak=streak + 1,
                halt_reason=reason,
            )

        if dynamic_threshold is None or mu is None:
            return RegressionGateVerdictResult(
                strategy_code=self.get_code(),
                should_halt=False,
                reference_baseline=round(mu, 6) if mu is not None else None,
                reference_std=None,
                dynamic_threshold=None,
                regression_breach_streak=0,
                halt_reason=None,
            )

        if score < dynamic_threshold:
            next_streak = streak + 1
            if next_streak >= pol.regression_patience:
                reason = (
                    f"Step {param.step} 训后历史回归均分 {score:.4f} "
                    f"低于冻结 EMA 动态下界 {dynamic_threshold:.4f}"
                    f"（冻结基线均值 {mu:.4f}、允许回撤 {max_drop:.4f}），"
                    f"连续破界步数达到耐心上限 {next_streak}/{pol.regression_patience}"
                )
                return RegressionGateVerdictResult(
                    strategy_code=self.get_code(),
                    should_halt=True,
                    reference_baseline=round(mu, 6),
                    reference_std=None,
                    dynamic_threshold=dynamic_threshold,
                    regression_breach_streak=next_streak,
                    halt_reason=reason,
                )
            return RegressionGateVerdictResult(
                strategy_code=self.get_code(),
                should_halt=False,
                reference_baseline=round(mu, 6),
                reference_std=None,
                dynamic_threshold=dynamic_threshold,
                regression_breach_streak=next_streak,
                halt_reason=None,
            )

        return RegressionGateVerdictResult(
            strategy_code=self.get_code(),
            should_halt=False,
            reference_baseline=round(mu, 6),
            reference_std=None,
            dynamic_threshold=dynamic_threshold,
            regression_breach_streak=0,
            halt_reason=None,
        )
