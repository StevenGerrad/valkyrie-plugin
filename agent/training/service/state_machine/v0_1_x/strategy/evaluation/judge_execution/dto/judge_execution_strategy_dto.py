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
    #: 推荐默认：经 valkyrie-subagent 并发池执行 T=0 单遍秒判。
    SUBAGENT_API_T0_SINGLE = "subagent_api_t0_single"
    #: 多模型裁判团交叉校准。
    MULTI_JUDGE_PANEL = "multi_judge_panel"


@dataclass(frozen=True)
class PlanJudgePassesParam:
    """规划独立裁判遍次的窄业务入参。"""

    #: 外部裁判或裁判团配置的模型档案编码元组。
    judge_model_profiles: tuple[str, ...] = ("deepseek_chat_judge_t0",)


@dataclass(frozen=True)
class JudgePassPlan:
    """独立裁判分片执行计划。"""

    #: 裁判遍次（1 基）。
    judge_pass_index: int
    #: 建议/绑定的裁判模型档案编码（空字符串表示宿主默认裁判）。
    model_profile: str
