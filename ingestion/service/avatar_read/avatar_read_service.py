"""定义跨模块查询已登记数字人身份与目录标识的异步只读服务接口。"""

from typing import Protocol

from ingestion.entity.index import AvatarIndex
from ingestion.service.avatar_read.dto.avatar_read_service_dto import (
    AvatarDetail,
    AvatarInfo,
)


class AvatarReadService(Protocol):
    """对外及跨模块交付已登记数字人的身份、稳定目录名 `slug` 与采集来源详情。"""

    async def get_avatar(self, avatar: AvatarIndex) -> AvatarDetail | None:
        """按数字人身份索引查询完整登记详情。

        :param avatar: 数字人身份索引。
        :returns: 数字人登记详情；目标 ID 尚未登记时返回 None。
        :raises OSError: 底层登记表损坏或存在非法目录标识。
        """
        ...

    async def list_avatars(self) -> list[AvatarInfo]:
        """按 `avatar_id` 升序查询工作区内全部已登记数字人的精简列表。

        :returns: 已登记数字人列表；无登记记录时返回空列表。
        :raises OSError: 底层登记表损坏。
        """
        ...
