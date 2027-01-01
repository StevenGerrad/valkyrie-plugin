"""实现 `fixed_fallback` 额度耗尽策略：按优先级池顺序挑选首个健康且尽量异构的兜底模型。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.dto.quota_fallback_strategy_dto import (
    QuotaFallbackResult,
    QuotaFallbackStrategyCode,
    ResolveQuotaFallbackParam,
)


class FixedQuotaFallbackStrategy:
    """推荐默认：按 `fallback_model_profiles` 顺序挑选首个未熔断且尽量不与同题兄弟遍次重复的模型。"""

    def get_code(self) -> QuotaFallbackStrategyCode:
        """返回策略编码 `fixed_fallback`。"""
        return QuotaFallbackStrategyCode.FIXED_FALLBACK

    def resolve_fallback(self, param: ResolveQuotaFallbackParam) -> QuotaFallbackResult:
        """先寻找健康且异构的最高优先级候选，若均与兄弟遍次重叠则退而取首个健康候选。"""
        blocked = set(param.exhausted_profiles) | {param.requested_model_profile}
        healthy = [p for p in param.fallback_model_profiles if p and p not in blocked]
        if not healthy:
            return QuotaFallbackResult(
                should_fallback=False,
                selected_model_profile=None,
                reason=(
                    f"模型 {param.requested_model_profile} 触及限额且兜底池内无可用健康模型"
                ),
            )
        peers = set(param.peer_model_profiles)
        heterogeneous = [p for p in healthy if p not in peers]
        chosen = heterogeneous[0] if heterogeneous else healthy[0]
        return QuotaFallbackResult(
            should_fallback=True,
            selected_model_profile=chosen,
            reason=(
                f"fixed_fallback: {param.requested_model_profile} -> {chosen}"
                + ("（保持异构）" if heterogeneous else "（健康池顺延兜底）")
            ),
        )
