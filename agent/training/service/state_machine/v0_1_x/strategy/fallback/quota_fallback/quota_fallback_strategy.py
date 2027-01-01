"""定义 `0.1.x` 跨厂商通用额度耗尽熔断与自动兜底策略统一接口。"""

from __future__ import annotations

from typing import Protocol

from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.dto.quota_fallback_strategy_dto import (
    QuotaFallbackResult,
    QuotaFallbackStrategyCode,
    ResolveQuotaFallbackParam,
)


class QuotaFallbackStrategy(Protocol):
    """可插拔的 `0.1.x` 额度耗尽熔断兜底策略协议。"""

    def get_code(self) -> QuotaFallbackStrategyCode:
        """返回策略全局唯一编码。"""
        ...

    def resolve_fallback(self, param: ResolveQuotaFallbackParam) -> QuotaFallbackResult:
        """依据已耗尽熔断表与兜底优先级池选出下一个健康替换模型或决定快速失败。"""
        ...
