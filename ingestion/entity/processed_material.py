"""采集索引中的目录项，以及可独立读取的一期加工稿。"""

from datetime import datetime

from pydantic import BaseModel, Field, FiniteFloat, model_validator
from typing import Self

from .platform import Platform


class BilibiliPart(BaseModel, frozen=True):
    """资料来源分 P，旧索引中未知的字段为空。"""

    #: 投稿的 BV 号。
    bvid: str
    #: 分 P 的内容编号。
    cid: int | None = Field(default=None, gt=0)
    #: 从 1 开始的分 P 顺序。
    page: int | None = Field(default=None, gt=0)
    #: 平台分 P 标题。
    part_title: str | None = None
    #: 分 P 时长（秒）。
    duration_seconds: int | None = Field(default=None, ge=0)


class ProcessedMaterialEntry(BilibiliPart):
    """目录查询需要的一条已加工资料记录。"""

    #: 资料在工作区内的全局 ID。
    material_id: int
    #: 视频标题，来源未提供时为空。
    title: str | None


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


class ProcessedMaterialEntity(BilibiliPart):
    """从本地索引与单期加工文件还原的实体。"""

    #: 资料的全局 ID。
    id: int
    #: 本地数字人 ID。
    author_id: int
    #: 稿件来源平台。
    platform: Platform
    #: 来源内容标识，Bilibili 使用 BV 号。
    source_key: str
    #: 原视频标题。
    title: str | None
    #: 可回查的来源地址。
    source_url: str | None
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

    def get_material_index(self) -> int:
        """读取资料身份。

        :returns: 本地资料 ID。
        """
        return self.id
