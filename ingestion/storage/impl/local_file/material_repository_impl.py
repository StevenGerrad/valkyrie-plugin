"""本地加工稿仓储。目录查询仅读取索引，详情查询额外打开一期加工文件。"""

import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path

from ingestion.entity.bilibili_part import BilibiliPartEntity, BilibiliPartEntry, BilibiliPartFields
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

    @staticmethod
    def _part(row: dict) -> BilibiliPartFields:
        """从索引还原分 P 信息。

        :param row: 该份资料的索引记录。
        :returns: 投稿 BV 号与已登记的分 P 字段。
        """
        return BilibiliPartFields(
            bvid=row["source_key"], cid=row.get("cid"), page=row.get("page"),
            part_title=row.get("part_title"), duration_seconds=row.get("duration_seconds"),
        )

    @staticmethod
    def _order(item: tuple[str, dict]) -> tuple:
        """依次按投稿发布时间降序、BV、分 P 顺序和资料 ID 排序。"""
        key, row = item
        published = row.get("published_at")
        return (published is None, -datetime.fromisoformat(published).timestamp() if published else 0,
                row["source_key"], row.get("page") or 1, int(key))

    def _series_members(self, author_id: int, series_id: str) -> set[str]:
        """读取该作者的系列成员，并核对平台快照指向的文件版本。"""
        if not re.fullmatch(r"(?:(?:season|series)-[1-9][0-9]*|custom-[a-z0-9]+(?:-[a-z0-9]+)*)", series_id):
            raise ValueError("系列 ID 格式错误")
        try:
            avatars = json.loads((self._root / "avatar.json").read_bytes())["records"]
            author = avatars.get(str(author_id))
            if author is None:
                raise LookupError("该博主没有此系列")
            slug = author["slug"]
            if not re.fullmatch(r"[a-z][a-z0-9_]*", slug):
                raise ValueError("无效作者目录")
            custom = series_id.startswith("custom-")
            directory = self._root / slug / "bilibili" / ("custom_collections" if custom else "collections")
            path = (directory / f"{series_id}.json").resolve()
            if not path.is_relative_to(self._root) or path.parent != directory:
                raise ValueError("无效系列路径")
            if not custom:
                snapshot = json.loads((directory / "_snapshot.json").read_bytes())
                if path.name not in snapshot["files"]:
                    raise LookupError("该博主没有此系列")
            source = path.read_bytes()
            if not custom and hashlib.sha256(source).hexdigest() != snapshot["files"][path.name]:
                raise ValueError("系列与快照版本不一致")
            doc = json.loads(source)
            identity = doc["id"] if custom else f"{doc['type']}-{doc['id']}"
            if identity != series_id:
                raise ValueError("系列身份不符")
            groups = doc["sections"] if "sections" in doc else [doc]
            if not isinstance(groups, list):
                raise ValueError("系列小节结构错误")
            members = set()
            for group in groups:
                videos = group["videos"]
                if not isinstance(videos, list) or not all(isinstance(bv, str) and re.fullmatch(r"BV[a-zA-Z0-9]{10}", bv) for bv in videos):
                    raise ValueError("系列成员格式错误")
                members.update(videos)
            return members
        except FileNotFoundError as exc:
            raise LookupError("该博主的系列文件不存在") from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise OSError("系列目录损坏") from exc

    def list_processed_entries(
        self, author_id: int, *, after_id: int | None, limit: int, series_id: str | None = None,
    ) -> list[ProcessedMaterialEntry]:
        """筛选目标博主的已加工索引项并按投稿和分 P 取页。

        :param author_id: 数字人 ID。
        :param after_id: 上页末项 ID。
        :param limit: 最多返回的索引项数。
        :returns: 按投稿和分 P 排列的目录项。
        :raises OSError: 索引结构损坏或读取失败。
        """
        members = self._series_members(author_id, series_id) if series_id is not None else None
        records = self._records()
        try:
            ordered = sorted(((key, row) for key, row in records.items()
                              if row["author_id"] == author_id and row["processed_file"]
                              and (members is None or (row["platform"] == "bilibili" and row["source_key"] in members))), key=self._order)
            start = 0
            if after_id is not None:
                start = next((i + 1 for i, (key, _) in enumerate(ordered) if int(key) == after_id), len(ordered))
            entries: list[ProcessedMaterialEntry] = [
                BilibiliPartEntry(material_id=int(key), title=row["title"], part=self._part(row))
                for key, row in ordered[start:start + limit]
            ]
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
        parts = relative.parts
        bv = row["source_key"]
        if (relative.is_absolute() or relative.drive or not parts
                or not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", parts[0])
                or not re.fullmatch(r"BV[A-Za-z0-9]+", bv)):
            raise ValueError("加工稿路径无效")
        cid = row.get("cid")
        expected = (("bilibili", "processed", f"{bv}.json") if cid is None
                    else ("bilibili", bv, str(cid), "processed.json"))
        if parts[1:] != expected or row["platform"] != "bilibili":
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
            if (data["bvid"] != row["source_key"] or data.get("cid") != row.get("cid")
                    or not isinstance(data["sections"], list)):
                raise ValueError("加工稿来源或片段结构无效")
            material = BilibiliPartEntity(
                part=self._part(row), id=material_id, author_id=author_id, platform=row["platform"],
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
