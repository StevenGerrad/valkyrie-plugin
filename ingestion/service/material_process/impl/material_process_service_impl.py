"""把单期加工资料和目录记录转换为服务输出。"""

import asyncio
import logging

from ingestion.entity.index import AvatarIndex, MaterialIndex
from ingestion.storage.material_repository import ProcessedSubtitleRepository
from ..dto.material_process_service_dto import (
    ListProcessedMaterialParam, ListSeriesMaterialParam, ProcessedMaterialDetail, ProcessedMaterialInfo, ProcessedMaterialPage,
)
from ..material_process_service import IngestionError

logger = logging.getLogger(__name__)


class MaterialProcessServiceImpl:
    """在工作线程查询文件仓储，保持 MCP 事件循环可用。"""

    def __init__(self, materials: ProcessedSubtitleRepository) -> None:
        """接收只读资料仓储。

        :param materials: 当前工作区的资料仓储。
        """
        self._materials = materials

    async def list_processed_materials(
        self, avatar_index: AvatarIndex, param: ListProcessedMaterialParam,
    ) -> ProcessedMaterialPage:
        """交付精简目录页并计算后续游标。

        :param avatar_index: 博主索引。
        :param param: 页大小与排他游标。
        :returns: 当前目录页。
        :raises IngestionError: 仓储索引无法读取。
        """
        author_id = avatar_index.get_avatar_index()
        try:
            entries = await asyncio.to_thread(
                self._materials.list_processed_entries, author_id, after_id=param.after_id, limit=param.limit + 1,
                series_id=param.series_id if isinstance(param, ListSeriesMaterialParam) else None,
            )
        except OSError as exc:
            logger.error("目录读取失败 author_id=%d error_type=%s", author_id, type(exc).__name__)
            raise IngestionError("无法读取本地资料目录") from exc
        items = [ProcessedMaterialInfo.from_entity(entry) for entry in entries[:param.limit]]
        cursor = items[-1].material_id if len(entries) > param.limit else None
        logger.info("返回目录 author_id=%d count=%d", author_id, len(items))
        return ProcessedMaterialPage(items=items, next_after_id=cursor)

    async def get_processed_material(
        self, avatar_index: AvatarIndex, material_index: MaterialIndex,
    ) -> ProcessedMaterialDetail | None:
        """交付特定博主的一期加工稿。

        :param avatar_index: 博主索引。
        :param material_index: 资料索引。
        :returns: 加工稿详情，未找到时为空。
        :raises IngestionError: 已登记的资料损坏或无法读取。
        """
        author_id = avatar_index.get_avatar_index()
        material_id = material_index.get_material_index()
        try:
            entity = await asyncio.to_thread(self._materials.get_processed_by_id, author_id, material_id)
        except OSError as exc:
            logger.error("资料读取失败 author_id=%d material_id=%d error_type=%s", author_id, material_id, type(exc).__name__)
            raise IngestionError("无法读取本期加工稿") from exc
        logger.info("返回加工稿 material_id=%d found=%s", material_id, entity is not None)
        return ProcessedMaterialDetail.from_entity(entity) if entity is not None else None
