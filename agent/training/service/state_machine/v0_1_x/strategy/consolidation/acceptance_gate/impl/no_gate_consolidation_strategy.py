"""实现 `no_gate` 整理验收门禁策略：整理结果无门禁直接合入。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.dto.consolidation_gate_strategy_dto import (
    ConsolidationGateDecision,
    ConsolidationGateStrategyCode,
    EvaluateConsolidationGateParam,
)


class NoGateConsolidationStrategy:
    """无验收门禁：整理结果直接生效。"""

    def get_code(self) -> ConsolidationGateStrategyCode:
        """返回策略编码 `no_gate`。"""
        return ConsolidationGateStrategyCode.NO_GATE

    def evaluate_consolidation(
        self, param: EvaluateConsolidationGateParam,
    ) -> ConsolidationGateDecision:
        """无条件放行整理结果并记录前后均值参考。"""
        b_mean = (
            sum(param.before_scores.values()) / len(param.before_scores)
            if param.before_scores
            else None
        )
        a_mean = (
            sum(param.after_scores.values()) / len(param.after_scores)
            if param.after_scores
            else None
        )
        return ConsolidationGateDecision(
            strategy_code=self.get_code(),
            accepted=True,
            before_mean=b_mean,
            after_mean=a_mean,
            new_miss_count=0,
            reason="无门禁策略（no_gate），整理精简版直接合入",
        )
