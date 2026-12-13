"""区间重整候选稿的单进程归档与独立读回。"""

import asyncio
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from mcp import Client, StdioServerParameters

from core.execution.batch import folder, history, manifest, record
from core.file import atomic, digest, now, read_json, save
from ingestion.storage.impl.local_file.workspace import workspace_path, write_lock
from realign import TERMINAL, is_stopped, stop_at_limit, task_files, task_folder
from validate_processed import validate


def emit(batch: str, event: dict, kind: str, detail: dict) -> dict:
    """推进任务游标并输出阶段结果。

    :param batch: 批次 ID。
    :param event: 本任务前置事件。
    :param kind: 新阶段。
    :param detail: 新阶段的路径、摘要或原因。
    :returns: 新事件。
    """
    seq = record(batch, event["task"], event["seq"], kind, detail)
    print(json.dumps(dict(id=event["task"], state=kind, **detail), ensure_ascii=False), flush=True)
    return dict(seq=seq, task=event["task"], kind=kind, detail=detail)


def candidate_path(batch: str, event: dict) -> Path:
    """定位被冻结的候选稿，拒绝越界或替换。

    :param batch: 批次 ID。
    :param event: 交回或开始写入的事件。
    :returns: 摘要一致的暂存文件。
    """
    work = task_folder(batch, event["task"])
    path = workspace_path(Path.cwd(), event["detail"]["candidate"])
    if path.parent != work or digest(path) != event["detail"]["sha"]:
        raise ValueError("候选路径或摘要与交回记录不符")
    return path


def check_candidate(raw: Path, candidate: Path, item: dict) -> int:
    """校验正式归档前的结构与逐条区间。

    :param raw: 冻结的正式原稿。
    :param candidate: 封存的候选稿。
    :param item: 冻结资料。
    :returns: 核验通过的字幕段数。
    """
    return validate(raw, candidate, item["bvid"], item["cid"], item["duration"], one_to_one=True)


def commit(batch: str, event: dict, item: dict, preview: bool) -> None:
    """校验候选并原位写入，或恢复中断的写入。

    :param batch: 批次 ID。
    :param event: 交回或提交中事件。
    :param item: 冻结资料。
    :param preview: 是否只验收候选。
    """
    started = now()
    detail = event["detail"]
    with write_lock():
        if is_stopped(batch) or stop_at_limit(batch):
            return
        index_path, raw, target, index = task_files(item)
        if digest(raw) != item["raw_sha"]:
            if event["kind"] == "staged":
                emit(batch, event, "skipped", detail | {"reason": "正式原稿版本变化", "started": started})
                return
            # committing 可能已替换正式文件，不能将恢复冲突伪装成未写入。
            raise ValueError("提交中断后正式原稿已变化")
        candidate = candidate_path(batch, event)
        try:
            count = check_candidate(raw, candidate, item)
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError) as exc:
            if event["kind"] != "staged":
                raise
            kind = "rejected" if detail["attempt"] == 1 else "failed"
            emit(batch, event, kind, detail | {"reason": str(exc), "started": started})
            stop_at_limit(batch)
            return
        if preview:
            emit(batch, event, "previewed", detail | {"sections": count, "started": started})
            return
        old_sha, new_sha = item.get("old_sha"), detail["sha"]
        actual = digest(target) if target.exists() else None
        backup = task_folder(batch, event["task"]) / "processed.before.json"
        if event["kind"] == "staged" and actual != old_sha:
            raise ValueError("正式加工稿已变化")
        if actual not in {old_sha, new_sha}:
            raise ValueError("正式加工稿不属于本次写入版本")
        if old_sha:
            if not backup.exists() and actual == old_sha:
                atomic(backup, target.read_bytes())
            if not backup.exists() or digest(backup) != old_sha:
                raise ValueError("旧稿备份缺失或摘要不符")
        info = detail | dict(started=detail.get("started", started), sections=count,
                             backup=backup.relative_to(Path.cwd()).as_posix() if old_sha else None,
                             formal=item["target"], scene_pending=(target.parent / "chunk_by_scenario.json").exists())
        if event["kind"] == "staged":
            event = emit(batch, event, "committing", info)
        if actual != new_sha:
            content = candidate.read_bytes()
            if hashlib.sha256(content).hexdigest() != new_sha:
                raise ValueError("候选在提交期间发生变化")
            atomic(target, content)
        if digest(target) != new_sha:
            raise ValueError("正式加工稿写入后摘要不符")
        row = index["records"][item["id"]]
        if not row.get("processed_file"):
            row.update(processed_file=target.relative_to(index_path.parent).as_posix(), updated_at=now())
            save(index_path, index)
        emit(batch, event, "committed", info)


async def verify(batch: str, event: dict, item: dict, client: Client) -> None:
    """从独立 MCP 读回同一版本，并记录交付结果。

    :param batch: 批次 ID。
    :param event: 正式写入事件。
    :param item: 冻结资料。
    :param client: 本批复用的独立只读客户端。
    """
    started = now()
    detail = event["detail"]
    target = Path(detail["formal"])
    expected = read_json(target)
    reply = await asyncio.wait_for(client.call_tool(
        "get_processed_material", {"avatar_id": item["avatar_id"], "material_id": int(item["id"])}
    ), timeout=20)
    value = (reply.structured_content or {}).get("result") or {}
    data = value.get("processed_subtitle") or {}
    sections = [dict(start_seconds=s["start_time"], end_seconds=s["end_time"], text=s["text"])
                for s in expected["sections"]]
    if (reply.is_error or (value.get("bvid"), value.get("cid")) != (item["bvid"], item["cid"])
            or data.get("segments") != sections
            or data.get("global_keywords") != expected["global_keywords"]
            or data.get("review_issues", []) != expected.get("review_issues", [])
            or digest(target) != detail["sha"]):
        raise ValueError("独立 MCP 读回与提交版本不符")
    emit(batch, event, "verified", detail | {"verify_started": started})


async def archive(batch: str) -> None:
    """监听本批事件，收到候选即处理，整个批次共用一个读回进程。

    :param batch: 已冻结的批次 ID。
    :raises sqlite3.OperationalError: 同批已存在归档进程或 SQLite 不可用。
    """
    plan = manifest(batch)
    tasks = {t["id"]: t for t in plan["tasks"]}
    config = StdioServerParameters(
        command=sys.executable,
        args=["-m", "ingestion.interaction.mcp.server", "--workspace", str(Path.cwd()),
              "--avatar-id", str(plan["avatar_id"])],
    )
    # 锁库只用于持有单归档进程锁。批次事件使用原有数据库，可由子代理并发写入。
    guard = workspace_path(Path.cwd(), ".tmp", batch, "archiver.sqlite3")
    if is_stopped(batch):
        return
    with closing(sqlite3.connect(guard, timeout=0)) as lease:
        lease.execute("BEGIN IMMEDIATE")
        async with Client(config) as client:
            await consume(batch, tasks, plan["preview"], client)


async def consume(batch: str, tasks: dict, preview: bool, client: Client) -> None:
    """按持久游标处理可执行的任务，直到收尾或停批。

    :param batch: 批次 ID。
    :param tasks: 以渠道资料 ID 为键的冻结清单。
    :param preview: 是否只验收候选。
    :param client: 独立只读客户端。
    """
    cursor = 0
    latest = {}
    while True:
        for event in history(batch, cursor):
            cursor = event["seq"]
            latest[event["task"]] = event
        if latest["@batch"]["kind"] in {"stopped", "closed"}:
            return
        with write_lock():
            if stop_at_limit(batch):
                return
        if all(mid in latest and latest[mid]["kind"] in TERMINAL for mid in tasks):
            with write_lock():
                checkpoint = history(batch, task="@batch")[-1]
                if checkpoint["kind"] not in {"stopped", "closed"}:
                    record(batch, "@batch", checkpoint["seq"], "closed", {})
            return
        ready = sorted(
            (e for mid, e in latest.items() if mid in tasks and
             e["kind"] in {"staged", "committing", "committed", "verify_retry"}),
            key=lambda e: e["seq"],
        )
        if not ready:
            await asyncio.sleep(0.25)
            continue
        event = ready[0]
        mid = event["task"]
        try:
            if event["kind"] in {"staged", "committing"}:
                try:
                    commit(batch, event, tasks[mid], preview)
                except OSError:
                    # 若已写入开始事件，从最新阶段恢复，避免覆盖初始备份。
                    commit(batch, history(batch, task=mid)[-1], tasks[mid], preview)
            else:
                await verify(batch, event, tasks[mid], client)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, TimeoutError) as exc:
            with write_lock():
                last = history(batch, task=mid)[-1]
                kind = "verify_retry" if last["kind"] == "committed" else "failed"
                emit(batch, last, kind, last["detail"] | {"reason": str(exc), "failure_step": last["kind"]})
                stop_at_limit(batch)
