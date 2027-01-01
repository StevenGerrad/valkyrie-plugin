"""定义 `0.1.x` 候选知识分支演化节点（B1/R1/S1）的策略编码、窄入参 DTO、择优模型与帕累托选择器。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class CandidateEvolutionStrategyCode(StrEnum):
    """`0.1.x` 候选知识并行演化策略唯一编码枚举。"""

    #: 旧版基线：单路串行演化。
    SINGLE_TRAJECTORY = "single_trajectory"
    #: 每步始终并发演化 K 份候选并择优。
    ALWAYS_PARALLEL_BEST_OF_K = "always_parallel_best_of_k"
    #: 常规单路，触发 R1 时并发双路互补（细化例外 ∥ 向上合并）并帕累托择优。
    CONDITIONAL_LOCAL_PARETO_K2 = "conditional_local_pareto_k2"
    #: 推荐默认（v0.1.1+）：B1 多路异构只读提炼（B1_EXTRACTOR）+ 单架构师统稿写树（B1_TRAINER），R1 延续双路帕累托择优。
    MULTI_EXTRACTOR_SINGLE_ARCHITECT = "multi_extractor_single_architect"


@dataclass(frozen=True)
class PlanCandidateBranchesParam:
    """规划候选知识演化分支的窄业务入参。"""

    #: 当前演化阶段标识（`"B1"` / `"R1"` / `"S1"`）。
    stage: str
    #: 多候选并发演化时的目标分支路数 K。
    candidate_parallel_k: int = 2
    #: B1 增量训练单架构师专属模型档案编码。
    trainer_model_profile: str = ""
    #: B1_EXTRACTOR 多路异构只读提炼员模型档案编码元组（供 `multi_extractor_single_architect` 使用）。
    extractor_model_profiles: tuple[str, ...] = ()
    #: R1 错题回补专属多路模型档案编码元组。
    repairer_model_profiles: tuple[str, ...] = ()
    #: S1 周期睡眠整理专属模型档案编码。
    consolidator_model_profile: str = ""
    #: 可选兜底评测模型档案元组（供单测或旧调用兼容）。
    eval_model_profiles: tuple[str, ...] = ()


@dataclass(frozen=True)
class CandidateBranchPlan:
    """单条待并行演化的候选沙箱规格。"""

    #: 候选沙箱唯一标识（单路为 `"main"`，双路为 `"repair_a"` / `"repair_b"` 等）。
    candidate_id: str
    #: 候选演化算子提示（如 `"refine_exception"` / `"generalize_merge"`）。
    operator: str
    #: 建议执行的模型档案编码（为空时沿用默认）。
    model_profile: str


@dataclass(frozen=True)
class CandidateScorecard:
    """单个候选版本在复测集上的得分与紧凑度指标（用于帕累托择优）。"""

    #: 候选沙箱标识。
    candidate_id: str
    #: 复测有效均分（越高越好）。
    verify_score: float
    #: 守门好题未发生退化的均分（越高越好）。
    anchor_score: float
    #: 知识库业务 Markdown 总字符数（同分时越紧凑越好）。
    markdown_chars: int


def select_pareto_winner(
    scorecards: list[CandidateScorecard],
    *,
    baseline_score: float | None = None,
) -> CandidateScorecard | None:
    """按“主复测均分最高 → 守门好题不退化 → 文本更紧凑”执行帕累托择优。

    若传入 `baseline_score` 且所有候选均严格劣于原候选，返回 None 表示保留原候选。

    :param scorecards: 各候选分支的评分卡列表。
    :param baseline_score: 可选的修补前原候选基线均分。
    :returns: 胜出候选评分卡；无优于基线者时返回 None。
    """
    if not scorecards:
        return None
    ranked = sorted(
        scorecards,
        key=lambda c: (
            -round(c.verify_score, 4),
            -round(c.anchor_score, 4),
            c.markdown_chars,
            c.candidate_id,
        ),
    )
    winner = ranked[0]
    if baseline_score is not None and winner.verify_score + 1e-6 < baseline_score:
        return None
    return winner
