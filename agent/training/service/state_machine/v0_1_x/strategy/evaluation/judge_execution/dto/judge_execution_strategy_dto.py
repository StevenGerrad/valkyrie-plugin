"""定义 `0.1.x` A2/B3 独立裁判执行节点的策略编码、窄入参 DTO 与计划模型。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class JudgeExecutionStrategyCode(StrEnum):
    """`0.1.x` 独立裁判执行策略唯一编码枚举。"""

    #: 宿主单遍独立裁判。
    HOST_SUBAGENT_SINGLE = "host_subagent_single"
    #: 宿主双遍独立裁判 + 分歧仲裁。
    HOST_SUBAGENT_DOUBLE_CHECK = "host_subagent_double_check"
    #: 经 valkyrie-subagent 并发池执行单遍独立判分。
    SUBAGENT_API_T0_SINGLE = "subagent_api_t0_single"
    #: 推荐默认（v0.1.1+）：按答卷所属模型家族错位分派单裁判（1:1 零笛卡尔积，消除同家族自评偏好）。
    CROSS_FAMILY_SINGLE_JUDGE = "cross_family_single_judge"
    #: 多模型裁判团交叉校准。
    MULTI_JUDGE_PANEL = "multi_judge_panel"


@dataclass(frozen=True)
class PlanJudgePassesParam:
    """规划独立裁判遍次的窄业务入参。"""

    #: 外部裁判或裁判团配置的模型档案编码元组。
    judge_model_profiles: tuple[str, ...] = ("deepseek_v4_1_1214_flash_thinking",)
    #: 被评判答卷实际执行的作答模型档案编码（供 `cross_family_single_judge` 错位选裁判）。
    actor_model_profile: str = ""


@dataclass(frozen=True)
class JudgePassPlan:
    """独立裁判分片执行计划。"""

    #: 裁判遍次（1 基）。
    judge_pass_index: int
    #: 建议/绑定的裁判模型档案编码（空字符串表示宿主默认裁判）。
    model_profile: str
