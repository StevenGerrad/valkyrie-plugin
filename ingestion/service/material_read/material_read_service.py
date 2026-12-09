"""本地宿主查询已备妥资料的异步接口。"""

from typing import Protocol

from ingestion.entity.material import MaterialContentType
from ingestion.entity.platform import Platform
from .dto.material_read_service_dto import ListMaterialsParam, MaterialDetail, MaterialPage


class MaterialReadService(Protocol):
    """交付全量目录、指定系列目录或单份资料。"""

    async def list_materials(
        self, avatar_id: int, platform: Platform, content_type: MaterialContentType, param: ListMaterialsParam,
    ) -> MaterialPage:
        """按来源发布时间读取一页资料目录。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 正文类型。
        :param param: 分页参数。
        :returns: 当前目录页。
        """
        ...

    async def list_series_materials(
        self, avatar_id: int, platform: Platform, content_type: MaterialContentType,
        series_id: str, param: ListMaterialsParam,
    ) -> MaterialPage:
        """按指定系列的顺序读取一页资料目录。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 正文类型。
        :param series_id: 系列 ID。
        :param param: 分页参数。
        :returns: 当前系列目录页。
        """
        ...

    async def get_material(
        self, avatar_id: int, platform: Platform, content_type: MaterialContentType, material_id: int,
    ) -> MaterialDetail | None:
        """读取指定渠道和类型下的一份资料。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 正文类型。
        :param material_id: 渠道内的资料 ID。
        :returns: 资料详情，未命中时为空。
        """
        ...
