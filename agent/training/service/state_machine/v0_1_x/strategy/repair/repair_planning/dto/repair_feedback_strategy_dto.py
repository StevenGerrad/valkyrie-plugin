"""定义 `0.1.x` R1 回归错题回补节点的策略编码与窄入参/结果 DTO。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from agent.common.index import QuestionCoord


class RepairFeedbackStrategyCode(StrEnum):
    """`0.1.x` 回归错题回补策略唯一编码枚举。"""

    #: 旧版基线：关闭回补，直接走门禁。
    DISABLED = "disabled"
    #: 单题失分即触发定向补丁。
    SINGLE_FAILURE_PATCH = "single_failure_patch"
    #: 推荐默认：小批同类错题 + 同轨守门好题联合约束回补。
    MINIBATCH_ANCHORED_PATCH = "minibatch_anchored_patch"


@dataclass(frozen=True)
class PlanRepairParam:
    """判定是否触发 R1 错题回补并选体的窄业务入参。"""

    #: 当步回归各题聚合得分映射。
    question_scores: dict[QuestionCoord, float]
    #: 单题回归得分低于该阈值时视为错题。
    repair_trigger_score: float = 0.50
    #: 单轮回补包最多纳入的错题条数。
    repair_max_failed_questions: int = 5
    #: 单轮回补包抽取的同轨守门好题数量。
    repair_anchor_count: int = 3


@dataclass(frozen=True)
class RepairPlanResult:
    """回归错题回补触发判定与回补包选体结果。"""

    #: 生效的回补策略编码。
    strategy_code: RepairFeedbackStrategyCode
    #: 是否需要触发 R1 回补节点。
    should_repair: bool
    #: 选入回补包的已学错题坐标元组（按得分从低到高排序）。
    failed_coords: tuple[QuestionCoord, ...]
    #: 选入回补包的同轨守门好题坐标元组（防止回补改坏原有强项）。
    anchor_coords: tuple[QuestionCoord, ...]
    #: 简短触发或跳过原因说明。
    reason: str
