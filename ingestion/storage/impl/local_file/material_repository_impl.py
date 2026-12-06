"""本地加工稿仓储。目录查询仅读取索引，详情查询额外打开一期加工文件。"""

import json
import logging
import re
from pathlib import Path

from ingestion.entity.processed_material import ProcessedMaterialEntity, ProcessedMaterialEntry, SubtitleSegment

logger = logging.getLogger(__name__)


class MaterialRepositoryImpl:
    """从本地资料索引定位并读取材料加工 skill 保存的 JSON。"""

    def __init__(self, root: Path) -> None:
        """绑定工作区的数据目录。

        :param root: data 目录。
        """
        self._root = root.resolve()
        self._index = self._root / "material.json"

    def _records(self) -> dict[str, dict]:
        """从最近一次完整落盘的索引读取记录。

        :returns: 以本地资料 ID 为键的记录集合，初次使用时为空。
        :raises OSError: 索引损坏或不可读。
        """
        try:
            index = json.loads(self._index.read_text(encoding="utf-8"))
            records = index["records"]
            if not isinstance(records, dict):
                raise ValueError("records 须为对象")
            return records
        except FileNotFoundError:
            return {}
        except (ValueError, KeyError, TypeError) as exc:
            raise OSError("无法解析采集索引") from exc

    def list_processed_entries(
        self, author_id: int, *, after_id: int | None, limit: int,
    ) -> list[ProcessedMaterialEntry]:
        """筛选目标博主的已加工索引项并按 ID 取页。

        :param author_id: 数字人 ID。
        :param after_id: 排他的 ID 下界。
        :param limit: 最多返回的索引项数。
        :returns: 按 ID 升序排列的目录项。
        :raises OSError: 索引结构损坏或读取失败。
        """
        records = self._records()
        try:
            ids = sorted(
                int(key) for key, row in records.items()
                if row["author_id"] == author_id and row["processed_file"]
                and int(key) > (after_id or 0)
            )
            entries = [ProcessedMaterialEntry(material_id=i, title=records[str(i)]["title"]) for i in ids[:limit]]
        except (KeyError, TypeError, ValueError) as exc:
            raise OSError("资料目录记录损坏") from exc
        logger.info("读取加工目录 author_id=%d count=%d", author_id, len(entries))
        return entries

    def _processed_path(self, row: dict) -> Path:
        """解析本地索引登记的相对路径。

        :param row: 已核对作者的索引记录。
        :returns: 数据目录内、与 BV 号一致的加工文件路径。
        :raises ValueError: 路径不符合工作区布局。
        """
        relative = Path(row["processed_file"])
        if relative.is_absolute() or relative.drive or len(relative.parts) != 4:
            raise ValueError("加工稿路径无效")
        slug, platform, folder, filename = relative.parts
        if (not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", slug)
                or platform != "bilibili" or folder != "processed"
                or filename != f"{row['source_key']}.json"):
            raise ValueError("加工稿位置与索引不一致")
        path = (self._root / relative).resolve()
        if not path.is_relative_to(self._root):
            raise ValueError("加工稿路径超出数据目录")
        return path

    def get_processed_by_id(self, author_id: int, material_id: int) -> ProcessedMaterialEntity | None:
        """读取一份加工稿并核对资料来源。

        :param author_id: 数字人 ID。
        :param material_id: 本地资料 ID。
        :returns: 加工稿实体，未命中时为空。
        :raises OSError: 索引已命中但文件损坏或不可读。
        """
        row = self._records().get(str(material_id))
        try:
            if row is None or row["author_id"] != author_id or not row["processed_file"]:
                logger.info("未命中加工稿 author_id=%d material_id=%d", author_id, material_id)
                return None
            data = json.loads(self._processed_path(row).read_text(encoding="utf-8"))
            if data["bvid"] != row["source_key"] or not isinstance(data["sections"], list):
                raise ValueError("加工稿来源或片段结构无效")
            material = ProcessedMaterialEntity(
                id=material_id, author_id=author_id, platform=row["platform"],
                source_key=row["source_key"], source_url=row["source_url"], title=row["title"],
                created_at=row["created_at"], updated_at=row["updated_at"], published_at=row["published_at"],
                segments=[SubtitleSegment(start_seconds=s["start_time"], end_seconds=s["end_time"], text=s["text"])
                          for s in data["sections"]],
                global_keywords=data.get("global_keywords", []),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise OSError("加工资料格式损坏") from exc
        logger.info("读取加工稿 author_id=%d material_id=%d segments=%d", author_id, material_id, len(material.segments))
        return material
