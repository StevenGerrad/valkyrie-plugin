"""采集索引中的目录项，以及可独立读取的一期加工稿。"""

from datetime import datetime
from typing import Self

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


# 既有字幕读取接口沿用原类型名。
ProcessedMaterialEntry = MaterialEntry
ProcessedMaterialEntity = SubtitleMaterial
