"""实现 `fail_fast` 额度耗尽策略：触及限额立即拒绝兜底并中断等待人工决策。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.dto.quota_fallback_strategy_dto import (
    QuotaFallbackResult,
    QuotaFallbackStrategyCode,
    ResolveQuotaFallbackParam,
)


class FailFastQuotaFallbackStrategy:
    """严格快速失败策略：禁止自动替换模型，保持原始实验模型口径绝对不变。"""

    def get_code(self) -> QuotaFallbackStrategyCode:
        """返回策略编码 `fail_fast`。"""
        return QuotaFallbackStrategyCode.FAIL_FAST

    def resolve_fallback(self, param: ResolveQuotaFallbackParam) -> QuotaFallbackResult:
        """始终拒绝自动切换兜底模型并返回快速失败原因。"""
        return QuotaFallbackResult(
            should_fallback=False,
            selected_model_profile=None,
            reason=(
                f"当前策略为 fail_fast，模型 {param.requested_model_profile} 触及额度上限后拒绝自动替换"
            ),
        )
