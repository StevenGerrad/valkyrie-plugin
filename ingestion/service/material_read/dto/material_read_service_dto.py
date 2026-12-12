"""通用资料读取服务的查询参数和输出。"""

from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field

from ingestion.entity.bilibili_part import BilibiliPartEntity, BilibiliPartFields
from ingestion.entity.material import ArticleMaterial, MaterialContentType, MaterialEntry
from ingestion.entity.platform import Platform
from ingestion.entity.processed_material import SubtitleMaterial, SubtitleReviewIssue, SubtitleSegment

type SeriesId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,127}$")]
type Cursor = Annotated[str, Field(min_length=1, max_length=512)]
type PageLimit = Annotated[int, Field(strict=True, ge=1, le=20)]


class ListMaterialsParam(BaseModel, frozen=True):
    """目录查询的分页参数。"""

    #: 上一页返回的续页游标，首请求为空。
    cursor: Cursor | None = None
    #: 本页最大条数。
    limit: PageLimit = 10


class MaterialInfo(BaseModel, frozen=True):
    """交付宿主选取单份资料所需的目录信息。"""

    #: 资料所在渠道内的 ID。
    material_id: int
    #: 平台标题。
    title: str | None
    #: 正文类型。
    content_type: MaterialContentType

    @classmethod
    def from_entity(cls, entry: MaterialEntry, content_type: MaterialContentType) -> Self:
        """将目录实体投影为精简输出。

        :param entry: 仓储返回的目录项。
        :param content_type: 本页筛选的正文类型。
        :returns: 精简目录项。
        """
        return cls(material_id=entry.material_id, title=entry.title, content_type=content_type)


class MaterialPage(BaseModel, frozen=True):
    """当前页资料及下一页游标。"""

    #: 按目录或系列顺序排列的本页目录项。
    items: list[MaterialInfo]
    #: 最后一页为空。
    next_cursor: str | None


class _MaterialSourceDetail(BaseModel, frozen=True):
    """单份正文的公共身份与来源。"""

    #: 渠道内的资料 ID。
    material_id: int
    #: 资料所属数字人。
    avatar_id: int
    #: 发布渠道。
    platform: Platform
    #: 来源内容标识。
    source_key: str
    #: 平台标题。
    title: str | None
    #: 可用于追溯的来源地址。
    source_url: str | None


class SubtitleMaterialDetail(_MaterialSourceDetail, frozen=True):
    """单份字幕的正文和来源信息。"""

    #: 正文类型标签。
    content_type: Literal["subtitle"] = "subtitle"
    #: 平台标注的投稿时间。
    published_at: datetime | None
    #: 字幕段落与时间码。
    segments: list[SubtitleSegment]
    #: 全文关键词。
    global_keywords: list[str]
    #: 独立于正文的待审核事项。
    review_issues: list[SubtitleReviewIssue] = Field(default_factory=list)
    #: Bilibili 字幕的分 P 信息。
    bilibili_part: BilibiliPartFields | None = None

    @classmethod
    def from_entity(cls, entity: SubtitleMaterial) -> Self:
        """将字幕及其来源映射成单份输出。

        :param entity: 仓储返回的字幕实体。
        :returns: 字幕详情。
        """
        return cls(material_id=entity.id, avatar_id=entity.author_id, platform=entity.platform,
                   source_key=entity.source_key, title=entity.title, source_url=entity.source_url,
                   published_at=entity.published_at, segments=entity.segments, global_keywords=entity.global_keywords,
                   review_issues=entity.review_issues,
                   bilibili_part=entity.part if isinstance(entity, BilibiliPartEntity) else None)


class ArticleMaterialDetail(_MaterialSourceDetail, frozen=True):
    """单篇图文的 Markdown、图片定位和来源。"""

    #: 正文类型标签。
    content_type: Literal["article"] = "article"
    #: 网站标注的发布日期，保留日精度。
    published_at: date | None
    #: 本地 Markdown 原文。
    markdown: str
    #: 相对工作区根目录的文章目录，用于解析 Markdown 中的本地图片。
    asset_base: str

    @classmethod
    def from_entity(cls, entity: ArticleMaterial) -> Self:
        """将文章及其来源映射成单篇输出。

        :param entity: 仓储返回的文章实体。
        :returns: 文章详情。
        """
        return cls(material_id=entity.id, avatar_id=entity.author_id, platform=entity.platform,
                   source_key=entity.source_key, title=entity.title, source_url=entity.source_url,
                   published_at=entity.published_at, markdown=entity.markdown, asset_base=entity.asset_base)


type MaterialDetail = Annotated[SubtitleMaterialDetail | ArticleMaterialDetail, Field(discriminator="content_type")]
