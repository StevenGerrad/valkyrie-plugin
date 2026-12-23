"""本地资料写锁、Bilibili 目录定位与来源匹配。"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import re

from core.file import ReentrantFileLock, contained_path, read_json
from ingestion.entity.platform import Platform
from ingestion.storage.impl.local_file.avatar_repository_impl import LocalAvatarRepository


@dataclass(frozen=True)
class _AvatarIdRef:
    """将整数数字人 ID 适配为 `AvatarRepository` 所需的 `AvatarIndex`。"""

    #: 本地数字人整数 ID。
    avatar_id: int

    def get_avatar_index(self) -> int:
        """读取数字人 ID。

        :returns: 整数 ID。
        """
        return self.avatar_id


def workspace_path(root: Path, *parts: str) -> Path:
    """解析已选范围内的路径，并拒绝重定向到其他目录。

    :param root: 已解析的范围根目录。
    :param parts: 相对根目录的组成部分。
    :returns: 可用于读写的绝对路径。
    :raises ValueError: 路径越界或被重定向。
    """
    try:
        return contained_path(root, *parts)
    except ValueError as exc:
        raise ValueError("资料路径超出所选范围或被重定向") from exc


def channel_directory(
    data: Path, avatar_id: int, platform: Platform, *, mid: int | None = None,
) -> Path:
    """通过统一的数字人只读仓储定位来源渠道目录并核对可选的 B 站 UID。

    :param data: 数据根目录。
    :param avatar_id: 本地数字人 ID。
    :param platform: 资料来源渠道。
    :param mid: 采集或加工批次登记的 B 站 UID。
    :returns: 当前博主的渠道目录。
    :raises LookupError: 博主尚未登记。
    :raises ValueError: 来源账号与登记记录不符或渠道目录被重定向。
    :raises OSError: 登记表损坏或目录标识非法。
    """
    resolved_data = data.resolve()
    avatar = LocalAvatarRepository(resolved_data).get_avatar(_AvatarIdRef(avatar_id))
    if avatar is None:
        raise LookupError("数字人尚未登记")
    if mid is not None and f"https://space.bilibili.com/{mid}" not in {
        url.rstrip("/") for url in avatar.source_urls
    }:
        raise ValueError("Bilibili 来源 UID 与作者不符")
    return workspace_path(resolved_data, avatar.slug, Platform(platform).value)


def bilibili_directory(data: Path, avatar_id: int, *, mid: int | None = None) -> Path:
    """定位采集 Skill 使用的 Bilibili 渠道。

    :param data: 数据根目录。
    :param avatar_id: 本地数字人 ID。
    :param mid: 冻结的 B 站 UID，空值时只定位目录。
    :returns: 当前博主的 Bilibili 渠道目录。
    """
    return channel_directory(data, avatar_id, Platform.BILIBILI, mid=mid)


def video_part_directory(channel: Path, bvid: str, cid: int | None) -> Path:
    """根据投稿和分 P 定位视频字幕资料目录。

    :param channel: 已解析的 Bilibili 渠道目录。
    :param bvid: 投稿 BV 号。
    :param cid: 分 P 编号，旧稿没有 CID 时为空。
    :returns: 当前资料的目录。
    :raises ValueError: 资料标识无效或路径被重定向。
    """
    if not re.fullmatch(r"BV[A-Za-z0-9]+", bvid) or (
        cid is not None and (type(cid) is not int or cid <= 0)
    ):
        raise ValueError("无效 BV 或 CID")
    parts = (bvid,) if cid is None else (bvid, str(cid))
    return workspace_path(channel, "video_subtitle", "materials", *parts)


def subtitle_task_paths(item: dict) -> tuple[Path, Path]:
    """按冻结的来源身份定位当前路径，兼容旧批次记录的目录布局。

    :param item: Bilibili 字幕批次的冻结任务。
    :returns: 渠道目录和当前分 P 的资料目录。
    :raises ValueError: 历史目录与冻结身份不符。
    """
    channel = bilibili_directory(Path("data"), item["avatar_id"], mid=item["mid"])
    part = video_part_directory(channel, item["bvid"], item["cid"])
    recorded = Path(item["directory"])
    relative_new = part.relative_to(Path.cwd())
    relative_old = channel.relative_to(Path.cwd()) / item["bvid"] / str(item["cid"])
    if recorded not in (relative_new, relative_old):
        raise ValueError("批次目录与冻结的博主及分 P 不符")
    return channel, part


def read_material_index(path: Path) -> dict:
    """读取渠道资料索引，新渠道返回可分配首个 ID 的空索引。

    :param path: 渠道内的索引路径。
    :returns: 资料记录与下一个可用 ID。
    :raises ValueError: 索引结构损坏。
    """
    try:
        index = read_json(path)
    except FileNotFoundError:
        return {"records": {}, "next_id": 1}
    if (
        not isinstance(index["records"], dict)
        or type(index["next_id"]) is not int
        or index["next_id"] < 1
    ):
        raise ValueError("渠道资料索引无效")
    return index


@contextmanager
def write_lock() -> Iterator[None]:
    """复用项目数据目录的跨进程排他写锁。"""
    with ReentrantFileLock(Path("data/.workspace-write.lock")).acquire():
        yield


def find(index: dict, item: dict) -> tuple[str | None, dict]:
    """按作者、平台、BV、CID 找到唯一记录。

    :param index: 渠道资料索引字典。
    :param item: 待匹配的资料标识字典。
    :returns: `(记录键或 None, 记录内容字典)`。
    :raises ValueError: 相同来源匹配到多份资料。
    """
    hits = [
        (k, r)
        for k, r in index["records"].items()
        if (r["author_id"], r["platform"], r["source_key"], r.get("cid"))
        == (item["avatar_id"], "bilibili", item["bvid"], item["cid"])
        and r.get("content_type", "subtitle") == "subtitle"
    ]
    if len(hits) > 1:
        raise ValueError("相同来源匹配到多份资料")
    return hits[0] if hits else (None, {})
