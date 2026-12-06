"""加工资料读取服务的异步契约。"""

from typing import Protocol

from ingestion.entity.index import AvatarIndex, MaterialIndex
from .dto.material_process_service_dto import (
    ListProcessedMaterialParam, ProcessedMaterialDetail, ProcessedMaterialPage,
)


class IngestionError(Exception):
    """无法从本地存储读取约定格式的数据。"""


class MaterialProcessService(Protocol):
    """为本地宿主提供已加工稿件的目录与单期详情。"""

    async def list_processed_materials(
        self, avatar_index: AvatarIndex, param: ListProcessedMaterialParam,
    ) -> ProcessedMaterialPage:
        """按指定博主获取一页目录。

        :param avatar_index: 数字人身份。
        :param param: 游标与页大小。
        :returns: 当前页及后续游标。
        :raises IngestionError: 本地索引损坏或读取失败。
        """
        ...

    async def get_processed_material(
        self, avatar_index: AvatarIndex, material_index: MaterialIndex,
    ) -> ProcessedMaterialDetail | None:
        """按数字人与资料 ID 读取单期。

        :param avatar_index: 数字人身份。
        :param material_index: 资料身份。
        :returns: 加工资料详情，未命中时为空。
        :raises IngestionError: 已登记文件读取失败或格式损坏。
        """
        ...
