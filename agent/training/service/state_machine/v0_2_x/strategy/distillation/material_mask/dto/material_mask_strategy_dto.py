"""定义 `v0.2.x` 提炼期语料脱敏策略族枚举、入参与脱敏结果 DTO。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class TrainingMaterialMaskStrategyCode(StrEnum):
    """提炼期语料脱敏策略唯一编码枚举。"""

    #: 默认推荐：将具名公司/代码替换为步内一致代号 `[标的_01]` 并将年份/日期相对化 `[当期T]`。
    ENTITY_AND_DATE_MASKED = "entity_and_date_masked"
    #: 折中对照：仅掩码所有日历年份与精确日期，保留行业与实体语义。
    DATE_ONLY_MASKED = "date_only_masked"
    #: 兼容基线：原稿直通不做掩码（供 A/B 单变量对照实验）。
    RAW_UNMASKED = "raw_unmasked"


@dataclass(frozen=True)
class MaskSectionInput:
    """待脱敏的单段场景切块输入。"""

    #: 切块主题标签（可能为具体公司名或通用主题）。
    topic_key: str
    #: 原始时间区间定位符（如 `t=10.0-45.2`）。
    locator: str
    #: 原始口语或整理正文内容。
    content: str


@dataclass(frozen=True)
class MaskUnitInput:
    """待脱敏的单期训练资料单元输入。"""

    #: 数据集连续资料序号。
    seq: int
    #: 视频来源标识 `bilibili:<bvid>:<cid>`。
    source_ref: str
    #: 视频标题。
    title: str
    #: 原始发布时间戳。
    published_at: datetime
    #: 本期包含的场景切块元组。
    sections: tuple[MaskSectionInput, ...]


@dataclass(frozen=True)
class ApplyMaterialMaskParam:
    """提炼期语料脱敏策略统一入参。"""

    #: 当前步（或分片）待脱敏的资料单元元组。
    units: tuple[MaskUnitInput, ...]
    #: 本步及历史已登记的具名实体词表（公司名/别名，不含通用主题词）。
    known_entities: frozenset[str] = field(default_factory=frozenset)
    #: 当前宏观步末条资料发布时刻（作为相对时间锚 `T`）。
    anchor_datetime: datetime | None = None


@dataclass(frozen=True)
class MaskedSectionResult:
    """脱敏后的单段场景切块输出。"""

    #: 脱敏后的主题标签。
    topic_key: str
    #: 时间定位符。
    locator: str
    #: 脱敏后的正文内容。
    content: str


@dataclass(frozen=True)
class MaskedUnitResult:
    """脱敏后的单期训练资料单元输出。"""

    #: 数据集连续资料序号。
    seq: int
    #: 视频来源标识（保持不透明哈希以便溯源提交）。
    source_ref: str
    #: 脱敏后的标题。
    title: str
    #: 脱敏/相对化后的发布时间展示文本（`raw_unmasked` 为原 ISO 串，脱敏模式为 `[T-Nd]`）。
    published_display: str
    #: 脱敏后的场景切块元组。
    sections: tuple[MaskedSectionResult, ...]


@dataclass(frozen=True)
class ApplyMaterialMaskResult:
    """提炼期语料脱敏策略输出结果。"""

    #: 实际生效的策略编码。
    strategy_code: TrainingMaterialMaskStrategyCode
    #: 脱敏后的资料单元元组。
    units: tuple[MaskedUnitResult, ...]
    #: 脱敏替换的实体数量统计（仅用于可观测审计，绝不暴露给提炼子代理）。
    masked_entity_count: int
    #: 是否禁止该子代理再调用外部具名背景工具（`entity_and_date_masked` 下为 True）。
    suppress_background_tools: bool
