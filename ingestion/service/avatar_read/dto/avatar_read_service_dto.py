"""定义数字人登记只读查询服务的输出 DTO。"""

from __future__ import annotations

from typing import Self

from pydantic import BaseModel

from ingestion.entity.avatar import AvatarEntity


class AvatarInfo(BaseModel, frozen=True):
    """跨模块交付的数字人精简身份与稳定目录标识 DTO，同时实现数字人索引契约。"""

    #: 全局唯一的正整数数字人 ID。
    avatar_id: int
    #: 跨 `data/`、`dataset/`、`training/` 共享的稳定目录名。
    slug: str
    #: 数字人显示名称。
    name: str

    def get_avatar_index(self) -> int:
        """读取数字人整数标识。

        :returns: 数字人 ID。
        """
        return self.avatar_id

    def get_avatar_slug(self) -> str:
        """读取数字人稳定目录名。

        :returns: 目录名 slug。
        """
        return self.slug

    @classmethod
    def from_entity(cls, entity: AvatarEntity) -> Self:
        """从数字人领域实体投影为精简身份 DTO。

        :param entity: 数字人领域实体。
        :returns: 数字人精简信息 DTO。
        """
        return cls(
            avatar_id=entity.avatar_id,
            slug=entity.slug,
            name=entity.name,
        )


class AvatarDetail(AvatarInfo, frozen=True):
    """包含外部采集来源链接的完整数字人登记详情 DTO。"""

    #: 已登记的外部采集来源主页或专栏链接列表。
    source_urls: list[str]

    @classmethod
    def from_entity(cls, entity: AvatarEntity) -> Self:
        """从数字人领域实体构造完整详情 DTO。

        :param entity: 数字人领域实体。
        :returns: 数字人详情 DTO。
        """
        return cls(
            avatar_id=entity.avatar_id,
            slug=entity.slug,
            name=entity.name,
            source_urls=list(entity.source_urls),
        )
