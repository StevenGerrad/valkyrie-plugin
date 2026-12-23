"""定义工作区已登记数字人元数据的同步只读仓储接口。"""

from typing import Protocol

from ingestion.entity.avatar import AvatarEntity
from ingestion.entity.index import AvatarIndex


class AvatarRepository(Protocol):
    """从采集登记表同步只读查询已登记数字人的身份、目录标识与来源链接。"""

    def get_avatar(self, avatar: AvatarIndex) -> AvatarEntity | None:
        """按数字人身份索引查询单条数字人登记实体。

        :param avatar: 数字人身份索引。
        :returns: 匹配的数字人实体；登记表尚未创建或该 ID 未登记时返回 None。
        :raises OSError: 登记表文件损坏、结构非法或目录名 slug 不符合受控命名规范。
        """
        ...

    def list_avatars(self) -> list[AvatarEntity]:
        """按 `avatar_id` 升序读取工作区内全部已登记数字人实体。

        :returns: 已登记数字人实体列表；登记表尚未创建或无记录时返回空列表。
        :raises OSError: 登记表文件损坏或存在非法记录。
        """
        ...
