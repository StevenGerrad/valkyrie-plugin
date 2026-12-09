"""供本地资料仓储复用的渠道索引和分页规则。"""

import hashlib
import json
from pathlib import Path

from ingestion.entity.material import MaterialContentType, MaterialEntry
from ingestion.entity.platform import Platform
from ingestion.storage.material_repository import SeriesEntrySlice
from .workspace import channel_directory, read_material_index, workspace_path


def read_channel(root: Path, avatar_id: int, platform: Platform) -> Path | None:
    """核对作者登记并解析资料渠道。

    :param root: 数据目录。
    :param avatar_id: 数字人 ID。
    :param platform: 来源渠道。
    :returns: 渠道目录，数字人未知时为空。
    :raises OSError: 博主登记损坏或目录越界。
    """
    try:
        return channel_directory(root, avatar_id, platform)
    except KeyError as exc:
        raise OSError("无法解析博主登记") from exc
    except LookupError:
        return None
    except (TypeError, ValueError) as exc:
        raise OSError("无法解析博主资料路径") from exc


def read_records(channel: Path) -> dict[str, dict]:
    """读取渠道索引中的资料记录。

    :param channel: 已核对的渠道目录。
    :returns: 资料记录，新渠道为空。
    :raises OSError: 索引损坏或路径不符。
    """
    try:
        return read_material_index(workspace_path(channel, "material.json"))["records"]
    except (ValueError, KeyError, TypeError) as exc:
        raise OSError("无法解析采集索引") from exc


def matches_record(row: dict, avatar_id: int, platform: Platform, content_type: MaterialContentType) -> bool:
    """核对索引行的博主、渠道和资料类型，兼容旧 B 站字幕记录。

    :param row: 资料索引记录。
    :param avatar_id: 数字人 ID。
    :param platform: 来源渠道。
    :param content_type: 所选正文类型。
    :returns: 同一博主、渠道和类型时为真。
    """
    stored_type = row.get("content_type", MaterialContentType.SUBTITLE if platform == Platform.BILIBILI else None)
    return row["author_id"] == avatar_id and row["platform"] == platform and stored_type == content_type


def slice_entries(
    entries: list[MaterialEntry], after_position: int | None, limit: int, expected_revision: str | None,
) -> SeriesEntrySlice:
    """按目录位置分页，并识别与先前请求之间的目录变化。

    :param entries: 已选定顺序的目录项。
    :param after_position: 上页末项的零基位置，首请求为空。
    :param limit: 最大返回项数。
    :param expected_revision: 上页的目录版本，首请求为空。
    :returns: 目录切片及其版本。
    :raises LookupError: 目录已变化或位置超出当前目录。
    """
    payload = json.dumps([(entry.material_id, entry.title) for entry in entries], ensure_ascii=False).encode()
    revision = hashlib.sha256(payload).hexdigest()
    if expected_revision is not None and expected_revision != revision:
        raise LookupError("目录已变化，请从第一页重新查询")
    if after_position is not None and not 0 <= after_position < len(entries):
        raise LookupError("目录游标位置超出范围")
    start = 0 if after_position is None else after_position + 1
    return SeriesEntrySlice(entries[start:start + limit], start, revision)
