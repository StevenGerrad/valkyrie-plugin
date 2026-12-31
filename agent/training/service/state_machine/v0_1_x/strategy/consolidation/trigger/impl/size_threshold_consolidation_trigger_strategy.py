"""实现 `size_threshold_triggered` 周期整理触发策略：正文字符数超阈值时自动整理。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.dto.consolidation_trigger_strategy_dto import (
    CheckConsolidationTriggerParam,
    ConsolidationTriggerDecision,
    ConsolidationTriggerStrategyCode,
)


class SizeThresholdConsolidationTriggerStrategy:
    """当知识库业务 Markdown 总字符数超过阈值时触发整理。"""

    def get_code(self) -> ConsolidationTriggerStrategyCode:
        """返回策略编码 `size_threshold_triggered`。"""
        return ConsolidationTriggerStrategyCode.SIZE_THRESHOLD_TRIGGERED

    def should_trigger(
        self, param: CheckConsolidationTriggerParam,
    ) -> ConsolidationTriggerDecision:
        """比较当前 Markdown 总字符数与阈值决定是否触发整理。"""
        threshold = max(1000, param.size_chars_threshold)
        hit = param.markdown_chars >= threshold
        return ConsolidationTriggerDecision(
            strategy_code=self.get_code(),
            should_consolidate=hit,
            reason=(
                f"知识库正文总字数 {param.markdown_chars} >= 阈值 {threshold}，触发 S1 瘦身整理"
                if hit
                else f"知识库正文总字数 {param.markdown_chars} < 阈值 {threshold}，暂无需整理"
            ),
        )
