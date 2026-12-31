"""定义 `0.1.x` 盲测作答执行节点（A1/B2）的策略编码、窄入参 DTO、计划模型与多遍聚合器。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from statistics import median

from agent.common.index import QuestionCoord


class EvalExecutionStrategyCode(StrEnum):
    """`0.1.x` 盲测评测并发与多模型执行策略唯一编码枚举。"""

    #: 旧版基线：单模型单遍作答。
    SINGLE_MODEL_SINGLE_PASS = "single_model_single_pass"
    #: 单模型固定重复 k 遍（按中位数/均值聚合）。
    SINGLE_MODEL_FIXED_K = "single_model_fixed_k"
    #: 多通道异构模型全重叠并行评测。
    MULTI_MODEL_FULL_OVERLAP = "multi_model_full_overlap"
    #: 多模型轮转交叉覆盖。
    MULTI_MODEL_CROSS_COVER = "multi_model_cross_cover"
    #: 推荐默认：同档先并发跑 2 遍，仅对分歧超阈值的题自动补签第 3 遍仲裁。
    SAME_TIER_ADAPTIVE_2_PLUS_1 = "same_tier_adaptive_2_plus_1"


@dataclass(frozen=True)
class EvalPassPlan:
    """单个评测遍次的派发计划。"""

    #: 1 基评测遍次编号。
    pass_index: int
    #: 建议/绑定的模型档案编码（空字符串表示由编排器按默认通道执行）。
    model_profile: str
    #: 本遍负责评测的有序题目坐标元组。
    coords: tuple[QuestionCoord, ...]


@dataclass(frozen=True)
class PlanInitialEvalPassesParam:
    """规划盲测初始并行遍次的窄入参。"""

    #: 待评测的有序题目坐标元组。
    coords: tuple[QuestionCoord, ...]
    #: 参与作答的模型档案编码元组。
    eval_model_profiles: tuple[str, ...] = ()
    #: 单模型固定重复遍次（供 `single_model_fixed_k` 使用）。
    eval_repeat_k: int = 2


@dataclass(frozen=True)
class PlanArbitrationPassesParam:
    """规划分歧题第 3 遍仲裁补签的窄入参。"""

    #: 各题已收齐的多次评测得分列表映射。
    scores_by_coord: dict[QuestionCoord, list[float]]
    #: 触发第 3 遍仲裁的单题分差阈值。
    disagreement_threshold: float = 0.25
    #: 可选仲裁模型档案编码元组（优先取最后一项）。
    eval_model_profiles: tuple[str, ...] = ()


def aggregate_multi_pass_scores(
    scores_by_coord: dict[QuestionCoord, list[float]],
) -> dict[QuestionCoord, float]:
    """将每道题的多遍/多模型有效得分稳健聚合为单题最终得分（>=3 遍取中位数，1~2 遍取均值）。

    :param scores_by_coord: `QuestionCoord -> 多遍得分列表` 映射。
    :returns: 聚合后的单题最终得分映射。
    """
    aggregated: dict[QuestionCoord, float] = {}
    for coord, vals in scores_by_coord.items():
        if not vals:
            continue
        if len(vals) >= 3:
            aggregated[coord] = float(median(vals))
        else:
            aggregated[coord] = float(sum(vals) / len(vals))
    return aggregated
