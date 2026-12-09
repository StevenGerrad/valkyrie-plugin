"""读取工作区内的 Markdown 图文资料及其系列目录。"""

import logging
import re
from datetime import date
from pathlib import Path

from core.file import read_json
from ingestion.entity.material import ArticleMaterial, MaterialContentType, MaterialEntry
from ingestion.entity.platform import Platform
from ingestion.storage.material_repository import SeriesEntrySlice
from .read_catalog import matches_record, read_channel, read_records, slice_entries
from .workspace import workspace_path

logger = logging.getLogger(__name__)


class LocalArticleMaterialRepository:
    """从有知有行渠道索引读取 Markdown 资料与已保存的合集树。"""

    def __init__(self, root: Path) -> None:
        """绑定工作区数据目录。

        :param root: 工作区 data 目录。
        """
        self._root = root.resolve()

    @staticmethod
    def _require_article(platform: Platform, content_type: MaterialContentType) -> None:
        """校验当前文章存储支持的渠道和类型。

        :param platform: 来源渠道。
        :param content_type: 所选正文类型。
        :raises LookupError: 当前渠道类型组合没有图文读取实现。
        """
        if platform != Platform.YOUZHIYOUXING or content_type != MaterialContentType.ARTICLE:
            raise LookupError("该来源渠道暂未提供文章读取")

    @staticmethod
    def _series_ids(channel: Path, series_id: str) -> list[str]:
        """按合集的兄弟节点顺序展开资料叶子。

        :param channel: 已核对的渠道目录。
        :param series_id: 该渠道的合集 ID。
        :returns: 按系列顺序排列的资料 ID。
        :raises LookupError: 该系列不存在或 ID 无效。
        :raises OSError: 系列结构损坏或不可读。
        """
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,127}", series_id):
            raise LookupError("系列 ID 格式错误")
        try:
            series = read_json(workspace_path(channel, "collections", f"{series_id}.json"))
            if series["schema_version"] != 1 or series["id"] != series_id:
                raise ValueError("系列版本或身份不符")
            pending = [series["root"]]
            seen: set[str] = set()
            ids = []
            while pending:
                node = pending.pop()
                node_id = node["node_id"]
                if not isinstance(node_id, str) or not node_id or node_id in seen:
                    raise ValueError("系列节点 ID 无效或重复")
                seen.add(node_id)
                if "material_id" in node:
                    material_id = node["material_id"]
                    if (type(material_id) is not int or material_id <= 0
                            or "children" in node or "children_order" in node):
                        raise ValueError("系列资料节点无效")
                    ids.append(str(material_id))
                else:
                    children = node["children"]
                    if not isinstance(children, list) or node["children_order"] not in ("ordered", "unordered"):
                        raise ValueError("系列分组节点无效")
                    # 有序分组保留官网顺序，无序分组也沿用文件顺序以便确定翻页位置。
                    pending.extend(reversed(children))
            return ids
        except FileNotFoundError as exc:
            raise LookupError("该博主没有此系列") from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise OSError("系列目录损坏") from exc

    @staticmethod
    def _publication_order(item: tuple[str, dict]) -> tuple[bool, int, int]:
        """按网站发布日期倒序排目录，同一天按资料 ID 排序。

        :param item: 历史索引项的 ID 和记录。
        :returns: 用于稳定分页的排序键。
        """
        key, row = item
        published = row.get("published_at")
        return (published is None, -date.fromisoformat(published).toordinal() if published else 0, int(key))

    def list_entries(
        self, avatar_id: int, platform: Platform, content_type: MaterialContentType, *,
        series_id: str | None, after_position: int | None, limit: int, expected_revision: str | None = None,
    ) -> SeriesEntrySlice:
        """读取文章平铺目录或指定系列的一页索引项。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 资料类型。
        :param series_id: 文章系列 ID，空值读取全量目录。
        :param after_position: 上页末项的位置。
        :param limit: 本页最多返回的目录索引项。
        :param expected_revision: 上一页的目录版本。
        :returns: 目录项和当前目录版本。
        """
        self._require_article(platform, content_type)
        channel = read_channel(self._root, avatar_id, platform)
        if channel is None and series_id is not None:
            raise LookupError("该博主没有此系列")
        entries = []
        if channel is not None:
            records = read_records(channel)
            try:
                eligible = {key: row for key, row in records.items()
                            if matches_record(row, avatar_id, platform, content_type) and row.get("raw_file")}
                if series_id is None:
                    items = sorted(eligible.items(), key=self._publication_order)
                else:
                    ids = self._series_ids(channel, series_id)
                    items = [(key, eligible[key]) for key in ids if key in eligible]
                entries = [MaterialEntry(material_id=int(key), title=row["title"]) for key, row in items]
            except (KeyError, TypeError, ValueError) as exc:
                raise OSError("文章目录记录损坏") from exc
        page = slice_entries(entries, after_position, limit, expected_revision)
        logger.info("读取文章目录 author_id=%d count=%d", avatar_id, len(page.entries))
        return page

    def get_by_id(
        self, avatar_id: int, platform: Platform, content_type: MaterialContentType, material_id: int,
    ) -> ArticleMaterial | None:
        """读取一篇文章并验证正文路径在对应博主的渠道内。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 正文类型。
        :param material_id: 所选渠道的资料 ID。
        :returns: 本地 Markdown 和来源，未命中时为空。
        :raises OSError: 已登记的文章损坏或不可读。
        """
        self._require_article(platform, content_type)
        channel = read_channel(self._root, avatar_id, platform)
        if channel is None:
            return None
        row = read_records(channel).get(str(material_id))
        try:
            if row is None or not matches_record(row, avatar_id, platform, content_type) or not row.get("raw_file"):
                return None
            key = row["source_key"]
            if not re.fullmatch(r"[1-9][0-9]*", key):
                raise ValueError("无效的平台文章 ID")
            directory = workspace_path(channel, "materials", key)
            body = workspace_path(directory, "article.md")
            workspace_path(directory, "assets")
            if Path(row["raw_file"]) != body.relative_to(channel):
                raise ValueError("文章位置与索引不一致")
            markdown = body.read_text(encoding="utf-8-sig")
            if not markdown.strip():
                raise ValueError("文章正文为空")
            published = row.get("published_at")
            entity = ArticleMaterial(
                id=material_id, author_id=avatar_id, platform=platform, source_key=key,
                title=row["title"], source_url=row["source_url"],
                published_at=date.fromisoformat(published) if published else None,
                markdown=markdown, asset_base=directory.relative_to(self._root.parent).as_posix(),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise OSError("文章资料格式损坏") from exc
        logger.info("读取文章 author_id=%d material_id=%d", avatar_id, material_id)
        return entity
