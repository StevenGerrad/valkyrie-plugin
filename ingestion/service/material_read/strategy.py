"""在资料读取服务内部装配各类型的仓储和详情转换。"""

from typing import Protocol

from ingestion.entity.material import ArticleMaterial, MaterialContentType, MaterialEntity
from ingestion.entity.platform import Platform
from ingestion.entity.processed_material import SubtitleMaterial
from ingestion.storage.material_repository import MaterialRepository, SeriesEntrySlice
from .dto.material_read_service_dto import ArticleMaterialDetail, MaterialDetail, SubtitleMaterialDetail


class MaterialReadStrategy(Protocol):
    """读取固定类型的资料，供异步服务在工作线程中调用。"""

    @property
    def content_type(self) -> MaterialContentType:
        """声明策略处理的正文类型。

        :returns: 用于服务注册和路由的资料类型。
        """
        ...

    def list_entries(
        self, avatar_id: int, platform: Platform, *, after_position: int | None, limit: int,
        expected_revision: str | None = None,
    ) -> SeriesEntrySlice:
        """读取该类型的平铺目录。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param after_position: 上页末项位置，首请求为空。
        :param limit: 最多返回项数。
        :param expected_revision: 上页目录版本，首请求为空。
        :returns: 当前目录切片。
        """
        ...

    def list_series_entries(
        self, avatar_id: int, platform: Platform, series_id: str, *, after_position: int | None, limit: int,
        expected_revision: str | None = None,
    ) -> SeriesEntrySlice:
        """读取指定系列下的目录项。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param series_id: 所选系列 ID。
        :param after_position: 上页末项位置，首请求为空。
        :param limit: 最多返回项数。
        :param expected_revision: 上页目录版本，首请求为空。
        :returns: 已遵循系列顺序的目录切片。
        """
        ...

    def get_material_detail(self, avatar_id: int, platform: Platform, material_id: int) -> MaterialDetail | None:
        """读取单份资料并转换为该类型的详情。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param material_id: 渠道内的资料 ID。
        :returns: 对应类型的详情，未命中时为空。
        """
        ...


class _RepositoryReadStrategy[MaterialT: MaterialEntity]:
    """共享字幕和图文策略的 Repository 注入与目录查询。"""

    #: 子策略声明的正文类型。
    content_type: MaterialContentType

    def __init__(self, repository: MaterialRepository[MaterialT]) -> None:
        """注入返回对应实体类型的只读仓储。

        :param repository: 当前资料类型的仓储。
        """
        self._repository = repository

    def list_entries(
        self, avatar_id: int, platform: Platform, *, after_position: int | None, limit: int,
        expected_revision: str | None = None,
    ) -> SeriesEntrySlice:
        """向仓储请求按发布时间排序的全量目录切片。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param after_position: 上页末项位置。
        :param limit: 最大返回项数。
        :param expected_revision: 上一页的目录版本。
        :returns: 当前目录切片。
        """
        return self._repository.list_entries(
            avatar_id, platform, self.content_type, series_id=None, after_position=after_position,
            limit=limit, expected_revision=expected_revision,
        )

    def list_series_entries(
        self, avatar_id: int, platform: Platform, series_id: str, *, after_position: int | None, limit: int,
        expected_revision: str | None = None,
    ) -> SeriesEntrySlice:
        """向仓储请求指定系列顺序的目录切片。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param series_id: 所选系列 ID。
        :param after_position: 上页末项位置。
        :param limit: 最大返回项数。
        :param expected_revision: 上一页的目录版本。
        :returns: 当前系列目录切片。
        """
        return self._repository.list_entries(
            avatar_id, platform, self.content_type, series_id=series_id, after_position=after_position,
            limit=limit, expected_revision=expected_revision,
        )


class SubtitleReadStrategy(_RepositoryReadStrategy[SubtitleMaterial]):
    """通过字幕仓储交付带时间码的加工正文。"""

    #: 交付字幕正文。
    content_type = MaterialContentType.SUBTITLE

    def get_material_detail(
        self, avatar_id: int, platform: Platform, material_id: int,
    ) -> SubtitleMaterialDetail | None:
        """读取并转换所选字幕。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param material_id: 渠道内的资料 ID。
        :returns: 字幕详情，未命中时为空。
        """
        entity = self._repository.get_by_id(avatar_id, platform, self.content_type, material_id)
        return SubtitleMaterialDetail.from_entity(entity) if entity is not None else None


class ArticleReadStrategy(_RepositoryReadStrategy[ArticleMaterial]):
    """通过文章仓储交付 Markdown 原文和图片定位。"""

    #: 交付图文正文。
    content_type = MaterialContentType.ARTICLE

    def get_material_detail(
        self, avatar_id: int, platform: Platform, material_id: int,
    ) -> ArticleMaterialDetail | None:
        """读取并转换所选图文文章。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param material_id: 渠道内的资料 ID。
        :returns: 文章详情，未命中时为空。
        """
        entity = self._repository.get_by_id(avatar_id, platform, self.content_type, material_id)
        return ArticleMaterialDetail.from_entity(entity) if entity is not None else None
