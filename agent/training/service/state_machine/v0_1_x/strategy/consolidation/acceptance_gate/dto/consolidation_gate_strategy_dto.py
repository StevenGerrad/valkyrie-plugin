"""定义 `0.1.x` S1 周期睡眠整理等价验收门禁子节点的策略编码与窄入参/结果 DTO。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from agent.common.index import QuestionCoord


class ConsolidationGateStrategyCode(StrEnum):
    """`0.1.x` 周期睡眠整理等价验收门禁策略唯一编码枚举。"""

    #: 无门禁，整理结果直接生效。
    NO_GATE = "no_gate"
    #: 推荐默认：整理后回归均分不降且不引入新的错题。
    MEAN_NON_DEGRADING_ZERO_NEW_MISS = "mean_non_degrading_zero_new_miss"
    #: 严格逐题不掉分门禁。
    STRICT_PER_QUESTION_NON_DEGRADING = "strict_per_question_non_degrading"


@dataclass(frozen=True)
class EvaluateConsolidationGateParam:
    """裁决 S1 整理前后等价性验收的窄业务入参。"""

    #: 整理前原版本在对照题上的得分映射。
    before_scores: dict[QuestionCoord, float]
    #: 整理后精简版本在对照题上的得分映射。
    after_scores: dict[QuestionCoord, float]
    #: 验收允许的最大新增失分题数量（原 >=0.5 而整理后 <0.5）。
    max_new_misses: int = 0


@dataclass(frozen=True)
class ConsolidationGateDecision:
    """周期睡眠整理等价性验收门禁裁决结果。"""

    #: 生效的整理验收门禁编码。
    strategy_code: ConsolidationGateStrategyCode
    #: 是否通过验收（True=合入精简版，False=自动回滚保留原晋升版）。
    accepted: bool
    #: 整理前对照均分。
    before_mean: float | None
    #: 整理后验收均分。
    after_mean: float | None
    #: 新增失分题数量（原 >=0.5 而整理后 <0.5）。
    new_miss_count: int
    #: 详细裁决说明。
    reason: str
