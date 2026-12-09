"""定义资料目录项、公共来源和本地图文实体。"""

from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel

from .platform import Platform


class MaterialContentType(StrEnum):
    """标识独立于渠道的资料正文类型。"""

    #: 带时间码的字幕。
    SUBTITLE = "subtitle"
    #: 以 Markdown 保存的图文文章。
    ARTICLE = "article"


class MaterialEntry(BaseModel, frozen=True):
    """系列或全量目录里的一条资料记录。"""

    #: 资料在所属博主的渠道索引内的 ID。
    material_id: int
    #: 平台标题，来源缺失时为空。
    title: str | None


class MaterialEntity(BaseModel, frozen=True):
    """单份资料的公共身份和来源。"""

    #: 资料在所属博主的渠道索引内的 ID。
    id: int
    #: 本地数字人 ID。
    author_id: int
    #: 来源渠道。
    platform: Platform
    #: 平台内容标识。
    source_key: str
    #: 平台标题。
    title: str | None
    #: 可回查的来源地址。
    source_url: str | None
    #: 来源公布的时间，保留平台提供的精度。
    published_at: datetime | date | None

    def get_material_index(self) -> int:
        """取得资料在当前渠道内的身份值。

        :returns: 本地资料 ID。
        """
        return self.id


class ArticleMaterial(MaterialEntity):
    """从工作区读取的一篇图文文章。"""

    #: 网站标注的文章发布日期。
    published_at: date | None
    #: 本地 Markdown 原文，保留图片相对引用。
    markdown: str
    #: 相对工作区根目录的文章目录，供解析 Markdown 中的本地图片。
    asset_base: str
