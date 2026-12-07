"""工作区 JSON、来源路径和采集/加工共用的写锁。"""
import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def now() -> str:
    """记录可跨进程比较的 UTC 时刻。"""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def read_json(path: Path) -> dict:
    """读取 UTF-8 工作区文件。"""
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path: Path) -> str:
    """流式计算文件版本。"""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def atomic(path: Path, content: bytes) -> None:
    """在同一目录写出临时文件并原子替换。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def save(path: Path, value: dict) -> None:
    """保存人可读的 JSON。"""
    atomic(path, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode())


@contextmanager
def write_lock():
    """复用项目数据目录的跨进程单写锁。"""
    with Path("data/.workspace-write.lock").open("a+b", buffering=0) as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            lock.seek(0)
            if os.name == "nt":
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_UN)


def find(index: dict, item: dict) -> tuple[str | None, dict]:
    """按作者、平台、BV、CID 找到唯一记录。"""
    hits = [(k, r) for k, r in index["records"].items()
            if (r["author_id"], r["platform"], r["source_key"], r.get("cid")) ==
               (item["avatar_id"], "bilibili", item["bvid"], item["cid"])]
    if len(hits) > 1:
        raise ValueError("相同来源匹配到多份资料")
    return hits[0] if hits else (None, {})

