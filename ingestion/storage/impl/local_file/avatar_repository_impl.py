"""基于本地工作区 `data/avatar.json` 的数字人只读仓储实现。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from core.file import contained_path, read_json
from ingestion.entity.avatar import AVATAR_SLUG_PATTERN, AvatarEntity
from ingestion.entity.index import AvatarIndex

logger = logging.getLogger(__name__)


class LocalAvatarRepository:
    """从工作区 `data/avatar.json` 只读加载并校验数字人登记记录的唯一存储入口。"""

    def __init__(self, data_root: Path) -> None:
        """绑定工作区的 `data/` 根目录。

        :param data_root: 包含 `avatar.json` 的本地 `data/` 目录路径。
        """
        #: 已解析的 `data/` 根目录绝对路径。
        self._data_root = data_root.resolve()

    @staticmethod
    def _parse_record(avatar_id: int, raw: Any) -> AvatarEntity:
        """校验单条登记字典并转换为领域实体。

        :param avatar_id: 记录对应的数字人正整数 ID。
        :param raw: `records[str(avatar_id)]` 原始对象。
        :returns: 校验通过的数字人实体。
        :raises ValueError: 字段缺失、类型不符或 `slug` 不符合命名规范。
        """
        if avatar_id <= 0 or not isinstance(raw, dict):
            raise ValueError(f"无效的数字人登记项：avatar_id={avatar_id}")
        slug = raw.get("slug")
        if not isinstance(slug, str) or not AVATAR_SLUG_PATTERN.fullmatch(slug):
            raise ValueError(f"无效作者目录：{slug!r}")
        raw_name = raw.get("name")
        if raw_name is None:
            name = slug
        elif isinstance(raw_name, str) and raw_name.strip():
            name = raw_name.strip()
        else:
            raise ValueError(f"无效的数字人显示名：{raw_name!r}")

        raw_urls = raw.get("source_urls", [])
        if not isinstance(raw_urls, list) or any(not isinstance(u, str) for u in raw_urls):
            raise ValueError(f"无效的来源链接列表：avatar_id={avatar_id}")
        return AvatarEntity(
            avatar_id=avatar_id,
            slug=slug,
            name=name,
            source_urls=tuple(raw_urls),
        )

    def _load_records_dict(self) -> dict[str, Any] | None:
        """读取并核验 `data/avatar.json` 顶层 `records` 映射。

        :returns: `records` 字典；登记文件不存在时返回 None。
        :raises OSError: 路径重定向、JSON 损坏或 `records` 不是字典。
        """
        try:
            registry = contained_path(self._data_root, "avatar.json")
        except ValueError as exc:
            raise OSError(f"数字人登记表路径非法：{exc}") from exc
        if not registry.exists():
            return None
        try:
            payload = read_json(registry)
            if not isinstance(payload, dict) or not isinstance(payload.get("records"), dict):
                raise ValueError("avatar.json 缺少有效的 records 字典")
            return payload["records"]
        except (ValueError, TypeError, OSError) as exc:
            logger.error("读取数字人登记表失败 path=%s err=%s", registry, exc)
            raise OSError(f"无法解析数字人登记表：{exc}") from exc

    def get_avatar(self, avatar: AvatarIndex) -> AvatarEntity | None:
        """按数字人身份索引查询单条登记实体。

        :param avatar: 数字人身份索引。
        :returns: 数字人实体；未登记或文件尚未创建时返回 None。
        :raises OSError: 登记表损坏或目标记录字段非法。
        """
        avatar_id = avatar.get_avatar_index()
        if avatar_id <= 0:
            return None
        records = self._load_records_dict()
        if records is None:
            return None
        raw = records.get(str(avatar_id))
        if raw is None:
            return None
        try:
            return self._parse_record(avatar_id, raw)
        except ValueError as exc:
            logger.error("数字人记录校验失败 avatar_id=%d err=%s", avatar_id, exc)
            raise OSError(str(exc)) from exc

    def list_avatars(self) -> list[AvatarEntity]:
        """按 `avatar_id` 升序读取工作区内全部已登记数字人实体。

        :returns: 数字人实体列表。
        :raises OSError: 登记表损坏或任意记录键值非法。
        """
        records = self._load_records_dict()
        if not records:
            return []
        entities: list[AvatarEntity] = []
        try:
            for key_str, raw in records.items():
                if not key_str.isdigit():
                    raise ValueError(f"非法的数字人主键：{key_str!r}")
                entities.append(self._parse_record(int(key_str), raw))
        except ValueError as exc:
            logger.error("遍历数字人登记表失败 err=%s", exc)
            raise OSError(str(exc)) from exc
        entities.sort(key=lambda item: item.avatar_id)
        return entities
