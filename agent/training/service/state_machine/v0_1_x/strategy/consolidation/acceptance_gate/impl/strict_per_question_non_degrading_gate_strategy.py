"""实现 `strict_per_question_non_degrading` 整理验收门禁策略：任意对照题均不得掉分。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.dto.consolidation_gate_strategy_dto import (
    ConsolidationGateDecision,
    ConsolidationGateStrategyCode,
    EvaluateConsolidationGateParam,
)


class StrictPerQuestionNonDegradingGateStrategy:
    """最严格门禁：任意一道对照题均不得发生掉分。"""

    def get_code(self) -> ConsolidationGateStrategyCode:
        """返回策略编码 `strict_per_question_non_degrading`。"""
        return ConsolidationGateStrategyCode.STRICT_PER_QUESTION_NON_DEGRADING

    def evaluate_consolidation(
        self, param: EvaluateConsolidationGateParam,
    ) -> ConsolidationGateDecision:
        """逐题对比整理前后得分，发现任意掉分即回滚保留原版。"""
        common = sorted(set(param.before_scores.keys()) & set(param.after_scores.keys()))
        if not common:
            return ConsolidationGateDecision(
                strategy_code=self.get_code(),
                accepted=True,
                before_mean=None,
                after_mean=None,
                new_miss_count=0,
                reason="无对照题，默认放行",
            )
        b_mean = sum(param.before_scores[c] for c in common) / len(common)
        a_mean = sum(param.after_scores[c] for c in common) / len(common)
        degraded = [c for c in common if param.after_scores[c] + 1e-6 < param.before_scores[c]]
        new_misses = sum(
            1 for c in common if param.before_scores[c] >= 0.5 and param.after_scores[c] < 0.5
        )
        ok = len(degraded) == 0
        return ConsolidationGateDecision(
            strategy_code=self.get_code(),
            accepted=ok,
            before_mean=b_mean,
            after_mean=a_mean,
            new_miss_count=new_misses,
            reason=(
                f"严格逐题验收通过（{len(common)} 题零掉分）"
                if ok
                else f"严格逐题验收未通过（{len(degraded)} 题掉分），自动回滚保留原版"
            ),
        )
