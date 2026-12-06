"""加工稿列表与详情的参数和返回类型。"""

from datetime import datetime
from typing import Self, Literal

from pydantic import BaseModel, Field

from ingestion.entity.platform import Platform
from ingestion.entity.processed_material import BilibiliPart, ProcessedMaterialEntity, ProcessedMaterialEntry, SubtitleSegment


class ListProcessedMaterialParam(BaseModel, frozen=True):
    """指定索引游标和调用方允许返回的条数。"""

    #: 上一次已交付的资料 ID。
    after_id: int | None = Field(default=None, gt=0, strict=True)
    #: 单次返回目录项数。
    limit: int = Field(default=10, ge=1, le=20, strict=True)


class ProcessedMaterialInfo(BilibiliPart):
    """供宿主选取一期资料的简要信息。"""

    #: 本地资料 ID。
    material_id: int
    #: 平台标题。
    title: str | None

    @classmethod
    def from_entity(cls, entry: ProcessedMaterialEntry) -> Self:
        """提取目录展示字段。

        :param entry: 仓储索引项。
        :returns: 对外的精简目录项。
        """
        return cls(**entry.model_dump())


class ProcessedMaterialPage(BaseModel):
    """一页加工资料目录。"""

    #: 本页符合条件的条目。
    items: list[ProcessedMaterialInfo]
    #: 供下次请求使用的游标，最后一页为空。
    next_after_id: int | None


class ProcessedSubtitleInfo(BaseModel):
    """一期加工正文及全文关键词。"""

    #: 段落仅含时间与正文。
    segments: list[SubtitleSegment]
    #: 全文关键词。
    global_keywords: list[str]


class ProcessedMaterialDetail(BilibiliPart):
    """一期已加工资料的来源和正文，与 Avatar Agent 的加工详情字段一致。"""

    #: 资料的本地 ID。
    id: int
    #: 首次入库时间。
    created_at: datetime
    #: 最近修改时间。
    updated_at: datetime
    #: 数字人的本地 ID。
    author_id: int
    #: 发布平台。
    platform: Platform
    #: 来源 BV 号。
    source_key: str
    #: 内容类型。
    content_type: Literal["subtitle"] = "subtitle"
    #: 原标题。
    title: str | None
    #: 原视频链接。
    source_url: str | None
    #: 平台标注的发布时间。
    published_at: datetime | None
    #: 本期加工结果。
    processed_subtitle: ProcessedSubtitleInfo

    @classmethod
    def from_entity(cls, entity: ProcessedMaterialEntity) -> Self:
        """转换当前期的元信息和稿件。

        :param entity: 已核对归属的加工稿。
        :returns: 面向宿主的详情。
        """
        return cls(
            **entity.model_dump(include=set(BilibiliPart.model_fields)),
            id=entity.id, author_id=entity.author_id, platform=entity.platform,
            created_at=entity.created_at, updated_at=entity.updated_at,
            source_key=entity.source_key, source_url=entity.source_url,
            published_at=entity.published_at, title=entity.title,
            processed_subtitle=ProcessedSubtitleInfo(
                segments=entity.segments, global_keywords=entity.global_keywords,
            ),
        )
