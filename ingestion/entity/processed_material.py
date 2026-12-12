"""采集索引中的目录项，以及可独立读取的一期加工稿。"""

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, Field, FiniteFloat, model_validator

from .material import MaterialEntity, MaterialEntry


class SubtitleSegment(BaseModel, frozen=True):
    """保存同一媒体时间轴上的加工段落。"""

    #: 段落开始时间，以秒计。
    start_seconds: FiniteFloat = Field(ge=0)
    #: 段落结束时间，以秒计。
    end_seconds: FiniteFloat
    #: 已校对正文。
    text: str

    @model_validator(mode="after")
    def validate_interval(self) -> Self:
        """校验时间的先后顺序。

        :returns: 当前段落。
        :raises ValueError: 结束时间早于开始时间。
        """
        if self.end_seconds < self.start_seconds:
            raise ValueError("字幕结束时间早于开始时间")
        return self


type ReviewIssueType = Literal[
    "entity", "numeric", "date", "trade", "transcription", "claim", "coverage", "unspecified",
]


class SubtitleReviewIssue(BaseModel, frozen=True, extra="forbid"):
    """字幕校对疑点及其在同一分 P 时间轴上的定位。"""

    #: 疑点所在区间，使用整数毫秒。
    start_ms: int = Field(ge=0, strict=True)
    end_ms: int = Field(gt=0, strict=True)
    #: 同一疑点可归入多个类型。
    types: list[ReviewIssueType] = Field(min_length=1)
    #: 校对说明，独立于字幕正文。
    note: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_interval(self) -> Self:
        """校验疑点时间范围及可读说明。"""
        if self.end_ms <= self.start_ms or not self.note.strip():
            raise ValueError("字幕校对疑点的区间或说明无效")
        return self


class SubtitleMaterial(MaterialEntity):
    """从本地加工文件还原的字幕实体。"""

    #: 平台发布时间。
    published_at: datetime | None
    #: 资料首次入库时间。
    created_at: datetime
    #: 资料最后更新时间。
    updated_at: datetime
    #: 按稿件顺序保留的加工片段。
    segments: list[SubtitleSegment]
    #: 整期稿件的关键词。
    global_keywords: list[str]
    #: 仍待确认的校对疑点。
    review_issues: list[SubtitleReviewIssue] = Field(default_factory=list)


# 既有字幕读取接口沿用原类型名。
ProcessedMaterialEntry = MaterialEntry
ProcessedMaterialEntity = SubtitleMaterial
