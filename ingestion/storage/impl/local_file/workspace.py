"""本地资料写锁与 Bilibili 来源索引匹配。"""
import os
from contextlib import contextmanager
from pathlib import Path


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

