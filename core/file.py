"""共享的受控路径解析、跨进程可重入文件锁、原子文件读写、内容摘要与时间戳工具。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any


def now() -> str:
    """生成可跨进程比较的毫秒精度 UTC ISO-8601 时间戳。

    :returns: UTC 时间字符串。
    """
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def contained_path(root: Path, *parts: str) -> Path:
    """在已解析的受控根目录下拼接子路径，拒绝目录逃逸与软链接重定向。

    :param root: 已调用 `.resolve()` 解析的受控根目录。
    :param parts: 相对根目录的子路径片段。
    :returns: 校验通过的绝对路径。
    :raises ValueError: 拼接后的路径越出根目录或经软链接重定向到其他位置。
    """
    path = root.joinpath(*parts)
    if not path.is_relative_to(root) or path.resolve() != path:
        raise ValueError(f"路径超出受控目录范围或存在重定向：{path}")
    return path


def read_json(path: Path) -> Any:
    """读取并反序列化 UTF-8（兼容 BOM）JSON 文件。

    :param path: 目标 JSON 文件路径。
    :returns: 解析后的 Python 对象。
    """
    return json.loads(path.read_text(encoding="utf-8-sig"))


def strip_jsonc_comments(text: str) -> str:
    """剥离 JSONC 文本中位于双引号字符串之外的 `//` 单行注释与 `/* ... */` 块注释。

    :param text: 原始 JSONC 文本内容。
    :returns: 可交由标准库 `json.loads` 解析的纯净 JSON 文本（保留原换行数以便精确定位错误行号）。
    """
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in ("\r", "\n"):
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            if i + 1 >= n:
                raise ValueError("JSONC 存在未闭合的 /* ... */ 块注释")
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def read_jsonc(path: Path) -> Any:
    """读取并反序列化带 `//` 或 `/* ... */` 注释的 UTF-8 JSONC / JSON 文件。

    :param path: 目标 `.jsonc` 或 `.json` 文件路径。
    :returns: 解析后的 Python 对象。
    """
    raw_text = path.read_text(encoding="utf-8-sig")
    return json.loads(strip_jsonc_comments(raw_text))


def digest(path: Path) -> str:
    """流式计算文件的 64 位小写十六进制 SHA-256 摘要。

    :param path: 目标文件路径。
    :returns: SHA-256 摘要字符串。
    """
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def atomic(path: Path, content: bytes) -> None:
    """在同一父目录写出临时文件并刷盘后原子替换目标文件。

    :param path: 目标文件路径。
    :param content: 待写入的完整字节内容。
    """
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


def save(path: Path, value: Any) -> None:
    """将对象格式化为带缩进与尾换行的 UTF-8 JSON 并原子落盘。

    :param path: 目标 JSON 文件路径。
    :param value: 可 JSON 序列化的字典或列表对象。
    """
    atomic(path, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


class ReentrantFileLock:
    """跨平台（Windows `msvcrt` / POSIX `fcntl`）、同线程可重入的排他文件写锁。"""

    def __init__(self, lock_path: Path) -> None:
        """绑定锁文件路径（可传入绝对路径以解耦进程当前工作目录）。

        :param lock_path: 锁文件路径。
        """
        #: 锁文件路径。
        self._lock_path = lock_path
        #: 记录当前线程重入深度的线程局部存储。
        self._thread_local = threading.local()
        #: 保护同一进程内多线程竞争的递归互斥锁。
        self._inproc_mutex = threading.RLock()

    @contextmanager
    def acquire(self) -> Iterator[None]:
        """获取排他文件写锁；同一线程嵌套重入时仅递增引用计数而不重复加系统文件锁。"""
        depth = getattr(self._thread_local, "lock_depth", 0)
        if depth > 0:
            self._thread_local.lock_depth = depth + 1
            try:
                yield
            finally:
                self._thread_local.lock_depth = depth
            return

        with self._inproc_mutex:
            target = self._lock_path.resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("a+b", buffering=0) as lock_file:
                lock_file.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
                else:
                    import fcntl

                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                self._thread_local.lock_depth = 1
                try:
                    yield
                finally:
                    self._thread_local.lock_depth = 0
                    lock_file.seek(0)
                    if os.name == "nt":
                        import msvcrt

                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
