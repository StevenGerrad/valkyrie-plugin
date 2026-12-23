"""跨模块复用采集侧 `AvatarReadService` 解析数字人身份与稳定目录标识的公共守卫。"""

from ingestion.entity.index import AvatarIndex
from ingestion.service.avatar_read.avatar_read_service import AvatarReadService
from ingestion.service.avatar_read.dto.avatar_read_service_dto import AvatarDetail


async def require_registered_avatar(
    avatar_service: AvatarReadService,
    avatar: AvatarIndex,
) -> AvatarDetail:
    """通过采集模块 `AvatarReadService` 核验数字人已登记并返回带 `slug` 的详情 DTO。

    :param avatar_service: 采集模块提供的数字人只读查询服务。
    :param avatar: 待核验的数字人身份索引。
    :returns: 已核验的数字人详情 DTO（同时满足 `ResolvedAvatarIndex`）。
    :raises LookupError: 数字人尚未在工作区登记。
    :raises OSError: 底层数字人登记表损坏。
    """
    avatar_id = avatar.get_avatar_index()
    detail = await avatar_service.get_avatar(avatar)
    if detail is None:
        raise LookupError(f"数字人 avatar_id={avatar_id} 尚未登记")
    return detail
