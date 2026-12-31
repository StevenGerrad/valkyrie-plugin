"""实现 `mean_non_degrading_zero_new_miss` 整理验收门禁策略：均分不降且零新增失分题。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.dto.consolidation_gate_strategy_dto import (
    ConsolidationGateDecision,
    ConsolidationGateStrategyCode,
    EvaluateConsolidationGateParam,
)


class MeanNonDegradingZeroNewMissGateStrategy:
    """推荐默认：整理后均分不降（容差 0.01）且新增错题数不超过上限。"""

    def get_code(self) -> ConsolidationGateStrategyCode:
        """返回策略编码 `mean_non_degrading_zero_new_miss`。"""
        return ConsolidationGateStrategyCode.MEAN_NON_DEGRADING_ZERO_NEW_MISS

    def evaluate_consolidation(
        self, param: EvaluateConsolidationGateParam,
    ) -> ConsolidationGateDecision:
        """在共同对照题上检验整理后均分未显著下降且未引入超限新增错题。"""
        common = sorted(set(param.before_scores.keys()) & set(param.after_scores.keys()))
        if not common:
            a_mean = (
                sum(param.after_scores.values()) / len(param.after_scores)
                if param.after_scores
                else None
            )
            return ConsolidationGateDecision(
                strategy_code=self.get_code(),
                accepted=True,
                before_mean=None,
                after_mean=a_mean,
                new_miss_count=0,
                reason="无历史基线对照题，默认放行整理结果",
            )
        b_mean = sum(param.before_scores[c] for c in common) / len(common)
        a_mean = sum(param.after_scores[c] for c in common) / len(common)
        new_misses = sum(
            1 for c in common if param.before_scores[c] >= 0.5 and param.after_scores[c] < 0.5
        )
        ok = (a_mean + 0.01 >= b_mean) and (new_misses <= param.max_new_misses)
        return ConsolidationGateDecision(
            strategy_code=self.get_code(),
            accepted=ok,
            before_mean=b_mean,
            after_mean=a_mean,
            new_miss_count=new_misses,
            reason=(
                f"整理等价验收通过（均分 {b_mean:.4f} -> {a_mean:.4f}，新增错题 {new_misses}）"
                if ok
                else f"整理等价验收未通过（均分 {b_mean:.4f} -> {a_mean:.4f}，新增错题 {new_misses}），自动回滚保留原版"
            ),
        )
