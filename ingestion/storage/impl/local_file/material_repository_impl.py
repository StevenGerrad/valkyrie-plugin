"""本地加工稿仓储。目录查询仅读取索引，详情查询额外打开一期加工文件。"""

import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path

from ingestion.entity.bilibili_part import BilibiliPartEntity, BilibiliPartEntry, BilibiliPartFields
from ingestion.entity.processed_material import ProcessedMaterialEntity, ProcessedMaterialEntry, SubtitleSegment
from .workspace import bilibili_directory, read_material_index, video_part_directory, workspace_path

logger = logging.getLogger(__name__)


class MaterialRepositoryImpl:
    """从本地资料索引定位并读取材料加工 skill 保存的 JSON。"""

    def __init__(self, root: Path) -> None:
        """绑定工作区的数据目录。

        :param root: data 目录。
        """
        self._root = root.resolve()

    def _channel(self, author_id: int) -> Path | None:
        """从登记表取得该博主的 Bilibili 渠道。

        :param author_id: 数字人 ID。
        :returns: 该博主的渠道目录，博主未登记时为空。
        :raises OSError: 登记表损坏或目录越界。
        """
        try:
            return bilibili_directory(self._root, author_id)
        except KeyError as exc:
            raise OSError("无法解析博主登记") from exc
        except LookupError:
            return None
        except (TypeError, ValueError) as exc:
            raise OSError("无法解析博主资料路径") from exc

    @staticmethod
    def _records(channel: Path) -> dict[str, dict]:
        """从该博主的渠道索引读取资料记录。

        :param channel: 已核对的渠道目录。
        :returns: 以本地资料 ID 为键的记录集合，初次使用时为空。
        :raises OSError: 索引损坏或不可读。
        """
        try:
            return read_material_index(workspace_path(channel, "material.json"))["records"]
        except (ValueError, KeyError, TypeError) as exc:
            raise OSError("无法解析采集索引") from exc

    @staticmethod
    def _is_processed_subtitle(row: dict, author_id: int) -> bool:
        """判断索引条目是否属于该博主的 Bilibili 字幕查询范围。

        :param row: 渠道资料索引项。
        :param author_id: 数字人 ID。
        :returns: 仅在作者、来源、类型和加工状态匹配时为真。
        """
        return (row["author_id"] == author_id and row["platform"] == "bilibili"
                and row.get("content_type", "subtitle") == "subtitle" and bool(row["processed_file"]))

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

    @staticmethod
    def _series_members(channel: Path, series_id: str) -> set[str]:
        """读取该频道的视频系列成员，并核对平台快照指向的文件版本。

        :param channel: 该博主已核对的 Bilibili 渠道目录。
        :param series_id: 官方或自定义系列 ID。
        :returns: 系列包含的投稿 BV 集合。
        :raises LookupError: 系列不存在。
        :raises OSError: 系列目录损坏。
        """
        if not re.fullmatch(r"(?:(?:season|series)-[1-9][0-9]*|custom-[a-z0-9]+(?:-[a-z0-9]+)*)", series_id):
            raise ValueError("系列 ID 格式错误")
        try:
            custom = series_id.startswith("custom-")
            directory = workspace_path(channel, "video_subtitle", "custom_collections" if custom else "collections")
            path = workspace_path(directory, f"{series_id}.json")
            if not custom:
                snapshot = json.loads(workspace_path(directory, "_snapshot.json").read_bytes())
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
        :param series_id: 选择的 Bilibili 视频系列，空值查询字幕目录。
        :returns: 按投稿和分 P 排列的目录项。
        :raises OSError: 索引结构损坏或读取失败。
        """
        channel = self._channel(author_id)
        if channel is None:
            if series_id is not None:
                raise LookupError("该博主没有此系列")
            return []
        members = self._series_members(channel, series_id) if series_id is not None else None
        records = self._records(channel)
        try:
            ordered = sorted(((key, row) for key, row in records.items()
                              if self._is_processed_subtitle(row, author_id)
                              and (members is None or row["source_key"] in members)), key=self._order)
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

    @staticmethod
    def _processed_path(channel: Path, row: dict) -> Path:
        """核对加工文件相对渠道目录的路径。

        :param channel: 已核对的渠道目录。
        :param row: 已核对作者的索引记录。
        :returns: 与 BV 及 CID 一致的加工文件绝对路径。
        :raises ValueError: 路径不符合工作区布局。
        """
        directory = video_part_directory(channel, row["source_key"], row.get("cid"))
        path = workspace_path(directory, "processed.json")
        if Path(row["processed_file"]) != path.relative_to(channel):
            raise ValueError("加工稿位置与索引不一致")
        return path

    def get_processed_by_id(self, author_id: int, material_id: int) -> ProcessedMaterialEntity | None:
        """读取一份加工稿并核对资料来源。

        :param author_id: 数字人 ID。
        :param material_id: 本地资料 ID。
        :returns: 加工稿实体，未命中时为空。
        :raises OSError: 索引已命中但文件损坏或不可读。
        """
        channel = self._channel(author_id)
        if channel is None:
            return None
        row = self._records(channel).get(str(material_id))
        try:
            if row is None or not self._is_processed_subtitle(row, author_id):
                logger.info("未命中加工稿 author_id=%d material_id=%d", author_id, material_id)
                return None
            data = json.loads(self._processed_path(channel, row).read_text(encoding="utf-8"))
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
