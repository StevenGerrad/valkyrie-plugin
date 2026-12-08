"""无状态的批次入口。运行时清单和事务事件只保存在指定工作区的 logs 下。"""
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def folder(batch: str) -> Path:
    """解析工作区内的批次目录，拒绝路径穿越。"""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", batch):
        raise ValueError("批次 ID 只允许字母、数字、下划线和连字符")
    log_root = Path.cwd().resolve() / "logs" / "vibe-coding"
    path = (log_root / batch).resolve()
    if not path.is_relative_to(log_root):
        raise ValueError("批次目录超出工作区")
    return path


def initialize(batch: str, manifest: dict) -> None:
    """事务创建冻结清单。再次初始化只接受完全相同的清单。"""
    directory = folder(batch)
    directory.mkdir(parents=True, exist_ok=True)
    tasks = manifest["tasks"]
    if not tasks or len({t["id"] for t in tasks}) != len(tasks):
        raise ValueError("清单为空或任务 ID 重复")
    blob = json.dumps(manifest, ensure_ascii=False, sort_keys=True)
    with closing(sqlite3.connect(directory / "batch.sqlite3", timeout=30)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS plan (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, task TEXT, at TEXT, kind TEXT, body TEXT)")
        db.execute("CREATE INDEX IF NOT EXISTS task_events ON events(task,seq)")
        existing = db.execute("SELECT body FROM plan WHERE id=1").fetchone()
        if existing and existing[0] != blob:
            raise ValueError("清单已冻结；续跑原批次，或另取批次 ID")
        if not existing:
            db.execute("INSERT INTO plan VALUES (1,?)", (blob,))
            db.execute("INSERT INTO events(task,at,kind,body) VALUES (?,?,?,?)",
                       ("@batch", datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "opened", "{}"))


def connect(batch: str) -> sqlite3.Connection:
    """打开已存在的批次，拒绝隐式创建。"""
    path = folder(batch) / "batch.sqlite3"
    if not path.is_file():
        raise ValueError("批次尚未初始化")
    return sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=30)


def manifest(batch: str) -> dict:
    """读取原始清单，不含运行中追加的状态。"""
    with closing(connect(batch)) as db:
        return json.loads(db.execute("SELECT body FROM plan WHERE id=1").fetchone()[0])


def task_data(batch: str, task: str) -> dict:
    """返回某项的冻结输入，隔离同一批次内不同资料。"""
    for item in manifest(batch)["tasks"]:
        if item["id"] == task:
            return item
    raise ValueError(f"未知任务 {task}")


def history(batch: str, since: int = 0, *, task: str | None = None) -> list[dict]:
    """按游标返回新增事件，以 seq 去重。"""
    with closing(connect(batch)) as db:
        sql = "SELECT seq,task,at,kind,body FROM events WHERE seq>?"
        params = (since,) if task is None else (since, task)
        if task is not None:
            sql += " AND task=?"
        rows = db.execute(sql + " ORDER BY seq", params)
        return [dict(seq=n, task=t, at=a, kind=k, detail=json.loads(b)) for n,t,a,k,b in rows]


def record(batch: str, task: str, previous: int, kind: str, detail: dict) -> int:
    """事务比较上一事件序号再追加。并行执行者不能同时认领同一版本。"""
    if task != "@batch":
        task_data(batch, task)
    with closing(connect(batch)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        last = db.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE task=?", (task,)).fetchone()[0]
        if previous != last:
            raise ValueError(f"任务状态已变化，当前游标 {last}，请重新读取")
        now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        cur = db.execute("INSERT INTO events(task,at,kind,body) VALUES (?,?,?,?)",
                         (task, now, kind, json.dumps(detail, ensure_ascii=False)))
        return cur.lastrowid
