"""加工稿列表与详情的参数和返回类型。"""

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field

from ingestion.entity.bilibili_part import BilibiliPartEntity, BilibiliPartEntry
from ingestion.entity.platform import Platform
from ingestion.entity.processed_material import (
    ProcessedMaterialEntity, ProcessedMaterialEntry, SubtitleReviewIssue, SubtitleSegment,
)


class ListProcessedMaterialParam(BaseModel, frozen=True):
    """指定索引游标和调用方允许返回的条数。"""

    #: 上一次已交付的资料 ID。
    after_id: int | None = Field(default=None, gt=0, strict=True)
    #: 单次返回目录项数。
    limit: int = Field(default=10, ge=1, le=20, strict=True)


type SeriesId = Annotated[str, Field(pattern=r"^(?:(?:season|series)-[1-9][0-9]*|custom-[a-z0-9]+(?:-[a-z0-9]+)*)$", max_length=128)]


class ListSeriesMaterialParam(ListProcessedMaterialParam, frozen=True):
    """指定一个博主的平台或自定义系列，以及结果页。"""

    series_id: SeriesId


class _BilibiliPartInfo(BaseModel, frozen=True):
    """目录和详情对外公开的分 P 字段。"""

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


class ProcessedMaterialInfo(_BilibiliPartInfo):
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
        :raises ValueError: 目录项缺少当前输出所需的 Bilibili 来源信息。
        """
        if not isinstance(entry, BilibiliPartEntry):
            raise ValueError("加工目录项缺少 Bilibili 来源信息")
        part = entry.part
        return cls(
            material_id=entry.material_id, title=entry.title,
            bvid=part.bvid, cid=part.cid, page=part.page,
            part_title=part.part_title, duration_seconds=part.duration_seconds,
        )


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
    #: 独立于正文的待审核事项。
    review_issues: list[SubtitleReviewIssue] = Field(default_factory=list)


class ProcessedMaterialDetail(_BilibiliPartInfo):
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
        :raises ValueError: 加工稿缺少当前输出所需的 Bilibili 来源信息。
        """
        if not isinstance(entity, BilibiliPartEntity):
            raise ValueError("加工稿缺少 Bilibili 来源信息")
        part = entity.part
        return cls(
            bvid=part.bvid, cid=part.cid, page=part.page,
            part_title=part.part_title, duration_seconds=part.duration_seconds,
            id=entity.id, author_id=entity.author_id, platform=entity.platform,
            created_at=entity.created_at, updated_at=entity.updated_at,
            source_key=entity.source_key, source_url=entity.source_url,
            published_at=entity.published_at, title=entity.title,
            processed_subtitle=ProcessedSubtitleInfo(
                segments=entity.segments, global_keywords=entity.global_keywords, review_issues=entity.review_issues,
            ),
        )
