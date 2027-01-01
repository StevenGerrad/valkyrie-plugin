"""定义 `0.1.x` 跨厂商通用额度耗尽熔断与自动兜底策略的编码、入参 DTO 与真额度错误识别器。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import re

#: 匹配真额度耗尽/窗口限流/429 信号的正则模式（刻意排除 400、沙箱拒绝、超时与参数校验错误）。
_QUOTA_EXHAUSTION_RE = re.compile(
    r"(?:usage\s+limit|hit\s+your\s+usage\s+limit|insufficient_quota|quota\s+exceeded|"
    r"rate_limit_exceeded|too\s+many\s+requests|\b429\b|credit\s+balance|billing\s+hard\s+limit|"
    r"额度耗尽|额度不足|限额|达到使用上限|配额用尽)",
    re.IGNORECASE,
)
#: 明确属于非额度故障的红线错误模式（绝不允许走额度兜底，必须按正常越界或工程故障处理）。
_NON_QUOTA_DENY_RE = re.compile(
    r"(?:sandbox|permission\s+denied|越界|时间锁|max_as_of|400\s+bad\s+request|"
    r"invalid_request_error|jsondecodeerror|validation\s+error|schema)",
    re.IGNORECASE,
)


class QuotaFallbackStrategyCode(StrEnum):
    """`0.1.x` 跨厂商通用额度耗尽兜底策略唯一编码枚举。"""

    #: 命中额度耗尽立即报错停批，由人工介入。
    FAIL_FAST = "fail_fast"
    #: 推荐默认：按 `fallback_model_profiles` 优先级池依次挑选首个健康且尽量异构的备选模型无缝接管。
    FIXED_FALLBACK = "fixed_fallback"
    #: 从健康备选池按确定性哈希伪随机挑选备选模型。
    HEALTHY_POOL_RANDOM = "healthy_pool_random"


def is_quota_exhaustion_error(error_text: str) -> bool:
    """判断报错信息是否属于真实的厂商额度耗尽或限流故障（严禁误吞越界/400/参数错误）。

    :param error_text: 子代理或上游通道返回的原始报错文本。
    :returns: 确认为真额度/窗口限流故障时返回 True，否则返回 False。
    """
    cleaned = error_text.strip()
    if not cleaned:
        return False
    if _NON_QUOTA_DENY_RE.search(cleaned):
        return False
    return _QUOTA_EXHAUSTION_RE.search(cleaned) is not None


@dataclass(frozen=True)
class ResolveQuotaFallbackParam:
    """决策额度耗尽兜底替换模型的窄业务入参。"""

    #: 原本请求执行但触及限额的模型档案编码。
    requested_model_profile: str
    #: 实验配置的跨厂商优先级兜底模型档案元组。
    fallback_model_profiles: tuple[str, ...]
    #: 当前尚在熔断冷却期内的已耗尽模型档案集合。
    exhausted_profiles: frozenset[str] = frozenset()
    #: 同分片/同题其他并发遍次正在使用的模型档案元组（用于尽量保持多路异构）。
    peer_model_profiles: tuple[str, ...] = ()
    #: 确定性随机选型种子（供 `healthy_pool_random` 使用）。
    seed: str = ""


@dataclass(frozen=True)
class QuotaFallbackResult:
    """额度兜底策略决策结果 DTO。"""

    #: 是否允许自动切换兜底模型继续执行。
    should_fallback: bool
    #: 选中的健康兜底模型档案编码；不可兜底时为 None。
    selected_model_profile: str | None
    #: 供状态机留痕与复盘审计的结构化说明。
    reason: str
