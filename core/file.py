"""共享的文件读写、内容摘要与时间戳。"""
import hashlib
import json
import os
import tempfile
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
