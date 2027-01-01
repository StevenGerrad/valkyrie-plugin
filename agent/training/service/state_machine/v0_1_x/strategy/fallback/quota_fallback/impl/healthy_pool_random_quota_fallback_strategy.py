"""实现 `healthy_pool_random` 额度耗尽策略：从健康备选池按确定性哈希挑选替补模型。"""

from __future__ import annotations

import hashlib

from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.dto.quota_fallback_strategy_dto import (
    QuotaFallbackResult,
    QuotaFallbackStrategyCode,
    ResolveQuotaFallbackParam,
)


class HealthyPoolRandomQuotaFallbackStrategy:
    """按确定性哈希从全部未熔断备选模型中均衡抽取替补模型，避免单一兜底通道过载。"""

    def get_code(self) -> QuotaFallbackStrategyCode:
        """返回策略编码 `healthy_pool_random`。"""
        return QuotaFallbackStrategyCode.HEALTHY_POOL_RANDOM

    def resolve_fallback(self, param: ResolveQuotaFallbackParam) -> QuotaFallbackResult:
        """优先从异构健康候选中按种子哈希确定性抽选，否则从全量健康池抽选。"""
        blocked = set(param.exhausted_profiles) | {param.requested_model_profile}
        healthy = [p for p in param.fallback_model_profiles if p and p not in blocked]
        if not healthy:
            return QuotaFallbackResult(
                should_fallback=False,
                selected_model_profile=None,
                reason=(
                    f"模型 {param.requested_model_profile} 触及限额且健康池已空"
                ),
            )
        peers = set(param.peer_model_profiles)
        pool = [p for p in healthy if p not in peers] or healthy
        digest = hashlib.sha256(
            f"{param.seed}|{param.requested_model_profile}".encode("utf-8"),
        ).digest()
        chosen = pool[int.from_bytes(digest[:4], "big") % len(pool)]
        return QuotaFallbackResult(
            should_fallback=True,
            selected_model_profile=chosen,
            reason=f"healthy_pool_random: {param.requested_model_profile} -> {chosen}",
        )
