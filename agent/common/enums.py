"""定义跨 dataset 与 training 子模块共用的基础领域枚举。"""

from enum import StrEnum


class ScoringPointType(StrEnum):
    """评测题结构化采分点的语义类别枚举。"""

    #: 核心判断结论采分点（占单题 50% 权重；无理由点时占 100%）。
    CONCLUSION = "conclusion"
    #: 支撑结论的推理依据与条件采分点（有效理由均分占单题 50% 权重）。
    REASON = "reason"
