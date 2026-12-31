"""定义 `0.1.x` S1 周期睡眠整理触发子节点的策略编码与窄入参/结果 DTO。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ConsolidationTriggerStrategyCode(StrEnum):
    """`0.1.x` 周期睡眠整理触发策略唯一编码枚举。"""

    #: 关闭周期整理。
    DISABLED = "disabled"
    #: 推荐默认：每隔固定步数触发一次周期睡眠整理。
    PERIODIC_SLEEP = "periodic_sleep"
    #: 知识库正文总字数突破阈值时自动触发整理。
    SIZE_THRESHOLD_TRIGGERED = "size_threshold_triggered"


@dataclass(frozen=True)
class CheckConsolidationTriggerParam:
    """判定当前步晋升后是否触发 S1 周期睡眠整理的窄业务入参。"""

    #: 当前刚完成晋升的 1 基训练步号。
    step: int
    #: 当前已晋升数字人知识库的业务 Markdown 总字符数。
    markdown_chars: int
    #: 周期睡眠整理的固定步数间隔。
    sleep_interval_steps: int = 6
    #: 字数阈值触发整理时的知识库正文总字符上限。
    size_chars_threshold: int = 45_000


@dataclass(frozen=True)
class ConsolidationTriggerDecision:
    """周期睡眠整理触发判定结果。"""

    #: 生效的触发策略编码。
    strategy_code: ConsolidationTriggerStrategyCode
    #: 是否在当前步晋升后触发 S1 整理。
    should_consolidate: bool
    #: 触发或跳过原因说明。
    reason: str
