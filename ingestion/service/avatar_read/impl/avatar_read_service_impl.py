"""实现工作区已登记数字人元数据的异步只读查询服务。"""

from __future__ import annotations

import asyncio
import logging

from ingestion.entity.index import AvatarIndex
from ingestion.service.avatar_read.dto.avatar_read_service_dto import (
    AvatarDetail,
    AvatarInfo,
)
from ingestion.storage.avatar_repository import AvatarRepository

logger = logging.getLogger("ingestion.service.avatar_read")


class AvatarReadServiceImpl:
    """基于 `AvatarRepository` 在后台线程提供非阻塞的数字人身份与 `slug` 解析服务。"""

    def __init__(self, repository: AvatarRepository) -> None:
        """注入数字人只读仓储。

        :param repository: 数字人登记只读仓储。
        """
        #: 数字人登记只读仓储。
        self._repository = repository

    async def get_avatar(self, avatar: AvatarIndex) -> AvatarDetail | None:
        """异步查询单个数字人登记详情。

        :param avatar: 数字人身份索引。
        :returns: 数字人详情 DTO；未登记时返回 None。
        """
        entity = await asyncio.to_thread(self._repository.get_avatar, avatar)
        if entity is None:
            logger.debug("数字人未登记 avatar_id=%d", avatar.get_avatar_index())
            return None
        return AvatarDetail.from_entity(entity)

    async def list_avatars(self) -> list[AvatarInfo]:
        """异步查询工作区内全部已登记数字人列表。

        :returns: 按 `avatar_id` 升序排列的数字人信息列表。
        """
        entities = await asyncio.to_thread(self._repository.list_avatars)
        return [AvatarInfo.from_entity(item) for item in entities]
