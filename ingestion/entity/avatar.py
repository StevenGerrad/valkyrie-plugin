"""定义工作区已登记数字人（博主）的领域实体。"""

from __future__ import annotations

from dataclasses import dataclass
import re

AVATAR_SLUG_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")


@dataclass(frozen=True)
class AvatarEntity:
    """工作区 `data/avatar.json` 中登记的数字人身份与来源实体，实现 `AvatarIndex`。"""

    #: 全局唯一的正整数数字人标识。
    avatar_id: int
    #: 跨工作区各目录（`data/`、`dataset/`、`training/`）稳定的小写下划线目录名。
    slug: str
    #: 数字人显示名称。
    name: str
    #: 已登记的外部采集来源主页或专栏链接元组。
    source_urls: tuple[str, ...]

    def get_avatar_index(self) -> int:
        """读取数字人的本地整数标识。

        :returns: 数字人 ID。
        """
        return self.avatar_id

    def get_avatar_slug(self) -> str:
        """读取数字人的稳定目录标识。

        :returns: 目录名 slug。
        """
        return self.slug
