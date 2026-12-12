"""按正式 SRT 重整加工稿的批次交接、归档入口及报告。"""

import argparse
import json
import re
from difflib import SequenceMatcher
from pathlib import Path

from core.execution.batch import folder, history, initialize, manifest, record, task_data
from core.file import digest, read_json, save
from ingestion.bilibili.subtitle import read_part_cues
from ingestion.storage.impl.local_file.workspace import (
    bilibili_directory, read_material_index, video_part_directory, workspace_path, write_lock,
)

WORKFLOW = "raw_cue_realign"
TERMINAL = {"verified", "previewed", "failed"}


def task_folder(batch: str, mid: str) -> Path:
    """定位唯一资料的暂存目录。

    :param batch: 批次 ID。
    :param mid: 渠道资料 ID。
    :returns: 工作区内的暂存目录。
    """
    folder(batch)
    if not re.fullmatch(r"[1-9][0-9]*", mid):
        raise ValueError("无效资料 ID")
    return workspace_path(Path.cwd(), ".tmp", batch, mid)


def task_files(item: dict) -> tuple[Path, Path, Path, dict]:
    """用当前博主登记和渠道索引核对冻结路径。

    :param item: 冻结任务。
    :returns: 索引、正式原稿、正式加工稿，以及当前索引对象。
    """
    channel = bilibili_directory(Path("data"), item["avatar_id"])
    index_path = workspace_path(channel, "material.json")
    index = read_material_index(index_path)
    row = index["records"][item["id"]]
    expected = (item["avatar_id"], "bilibili", "subtitle", item["bvid"], item["cid"])
    if tuple(row[k] for k in ("author_id", "platform", "content_type", "source_key", "cid")) != expected:
        raise ValueError("索引资料身份已变化")
    part = video_part_directory(channel, item["bvid"], item["cid"])
    raw = workspace_path(part, "raw.srt")
    target = workspace_path(part, "processed.json")
    raw_ref, processed_ref = (p.relative_to(channel).as_posix() for p in (raw, target))
    allowed = {processed_ref} if item.get("old_sha") else {None, processed_ref}
    if row.get("raw_file") != raw_ref or row.get("processed_file") not in allowed:
        raise ValueError("索引未指向本分 P 的正式原稿和加工稿")
    return index_path, raw, target, index


def cue_texts(path: Path) -> list[str]:
    """读取已通过时间校验的 SRT 正文。

    :param path: SRT 文件。
    :returns: 原顺序的字幕正文。
    """
    blocks = re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip())
    return [" ".join(block.splitlines()[2:]).strip() for block in blocks]


def normalized(text: str) -> str:
    """提取用于统计的字母和数字。

    :param text: 待比较的正文。
    :returns: 忽略空白和标点后的字符序列。
    """
    return "".join(c for c in text if c.isalnum())


def prepare(batch: str, avatar_id: int, ids: list[str], max_chars: int,
            preview: bool, allow_new: bool) -> None:
    """冻结显式选中的资料，生成可读的编号字幕。

    :param batch: 新批次 ID。
    :param avatar_id: 已登记的博主 ID。
    :param ids: 不重复的渠道资料 ID。
    :param max_chars: 每条原稿的字数上限，含上限。
    :param preview: 为真时只交候选。
    :param allow_new: 是否允许新建尚无加工稿的资料。
    """
    folder(batch)
    if max_chars < 1 or len(ids) != len(set(ids)):
        raise ValueError("须指定正整数字数上限和无重复的资料 ID")
    channel = bilibili_directory(Path("data"), avatar_id)
    index = read_material_index(channel / "material.json")
    glossary = Path("prompt") / channel.parent.name / "proofreading.md"
    tasks = []
    excerpts = {}
    for mid in ids:
        task_folder(batch, mid)
        row = index["records"][mid]
        item = dict(id=mid, avatar_id=avatar_id, bvid=row["source_key"], cid=row["cid"],
                    title=row["title"], duration=row.get("duration_seconds"))
        if row.get("processed_file"):
            item["old_sha"] = digest(video_part_directory(channel, item["bvid"], item["cid"]) / "processed.json")
        elif not allow_new:
            raise ValueError(f"资料 {mid} 尚无加工稿")
        _, raw, target, _ = task_files(item)
        raw_sha = digest(raw)
        cues = read_part_cues(raw, item["duration"])
        texts = cue_texts(raw)
        peak = max(len(normalized(text)) for text in texts)
        if peak > max_chars or len(cues) != len(texts) or digest(raw) != raw_sha:
            raise ValueError(f"资料 {mid} 的原稿超限、结构异常或已变化")
        item.update(raw=raw.relative_to(Path.cwd()).as_posix(), raw_sha=raw_sha,
                    target=target.relative_to(Path.cwd()).as_posix(), cue_count=len(cues), max_chars=peak)
        excerpts[mid] = "\n".join(f"{i:04d}\t{text}" for i, text in enumerate(texts, 1)) + "\n"
        tasks.append(item)
    if len({(t["bvid"], t["cid"]) for t in tasks}) != len(tasks):
        raise ValueError("同一分 P 只能出现一次")
    plan = dict(workflow=WORKFLOW, avatar_id=avatar_id, max_chars=max_chars, preview=preview,
                glossary=glossary.as_posix(), glossary_sha=digest(glossary) if glossary.is_file() else None,
                tasks=tasks)
    initialize(batch, plan)
    for item in tasks:
        work = task_folder(batch, item["id"])
        work.mkdir(parents=True, exist_ok=True)
        (work / "cues.txt").write_text(excerpts[item["id"]], encoding="utf-8")


def is_stopped(batch: str) -> bool:
    """从最新批次事件读取停批状态。

    :param batch: 批次 ID。
    :returns: 是否已经停止或结束。
    """
    return history(batch, task="@batch")[-1]["kind"] in {"stopped", "closed"}


def stop(batch: str, reason: str) -> None:
    """持写锁关闭本批正式写入入口。

    :param batch: 批次 ID。
    :param reason: 停批原因。
    """
    with write_lock():
        prior = history(batch, task="@batch")[-1]
        if prior["kind"] not in {"stopped", "closed"}:
            record(batch, "@batch", prior["seq"], "stopped", {"reason": reason})


def direct(batch: str, mid: str, action: str, worker: str, reason: str) -> None:
    """由主代理登记首次派发、唯一一次退回或终止失败。

    :param batch: 批次 ID。
    :param mid: 资料 ID。
    :param action: 派发、退回或终止。
    :param worker: 首次派发的执行者标识。
    :param reason: 退回或失败原因。
    """
    with write_lock():
        events = history(batch, task=mid)
        last = events[-1] if events else {"seq": 0, "kind": "planned", "detail": {}}
        if is_stopped(batch):
            raise ValueError("批次已停止")
        if action == "dispatch" and last["kind"] == "planned" and worker:
            record(batch, mid, last["seq"], "dispatched", {"worker": worker, "attempt": 1})
        elif action == "return" and last["kind"] == "rejected" and last["detail"]["attempt"] == 1 and reason:
            detail = last["detail"] | {"attempt": 2, "reason": reason}
            record(batch, mid, last["seq"], "returned", detail)
        elif action == "fail" and last["kind"] in {"dispatched", "returned", "rejected"} and reason:
            record(batch, mid, last["seq"], "failed", last["detail"] | {"reason": reason})
            stop_at_limit(batch)
        else:
            raise ValueError("当前任务状态或参数不允许此操作")


def stop_at_limit(batch: str) -> bool:
    """在写锁内累计终止失败并登记停批。

    :param batch: 批次 ID。
    :returns: 是否已经达到十份失败。
    """
    failed = {e["task"] for e in history(batch) if e["kind"] == "failed"}
    if len(failed) < 10:
        return False
    prior = history(batch, task="@batch")[-1]
    if prior["kind"] not in {"stopped", "closed"}:
        record(batch, "@batch", prior["seq"], "stopped", {"reason": "累计终止失败达到十份", "failed": len(failed)})
    return True


def overlap_warnings(raw: list[str], text: list[str]) -> list[list[int]]:
    """提示原稿没有的相邻整段重复，供执行者复核。

    :param raw: 原稿字幕。
    :param text: 拟交回的逐条正文。
    :returns: 从一开始编号的相邻字幕对。
    """
    before = list(map(normalized, raw))
    after = list(map(normalized, text))
    warnings = []
    for i in range(len(after) - 1):
        first, second = after[i:i + 2]
        a, b = before[i:i + 2]
        if ((len(second) >= 8 and second in first and second not in a and b not in a)
                or (len(first) >= 8 and first in second and first not in b and a not in b)):
            warnings.append([i + 1, i + 2])
    return warnings


def candidate_from_edits(item: dict, edits: dict) -> tuple[dict, list[list[int]]]:
    """根据编号补丁生成候选，时间始终来自正式 SRT。

    :param item: 冻结任务。
    :param edits: 按编号的正文补丁与疑点。
    :returns: 候选正文和相邻重复提示。
    """
    _, raw, target, _ = task_files(item)
    if digest(raw) != item["raw_sha"] or (item.get("old_sha") and digest(target) != item["old_sha"]):
        raise ValueError("正式输入已变化")
    cues = read_part_cues(raw, item["duration"])
    texts = cue_texts(raw)
    changes = edits["changes"]
    if not isinstance(changes, dict) or any(
        not re.fullmatch(r"[1-9][0-9]*", k) or not 1 <= int(k) <= len(cues)
        or not isinstance(v, str) or not v.strip() for k, v in changes.items()
    ):
        raise ValueError("修改条目的编号或正文无效")
    new_text = [changes.get(str(i), text) for i, text in enumerate(texts, 1)]
    obj = read_json(target) if item.get("old_sha") else {
        "bvid": item["bvid"], "cid": item["cid"], "title": item["title"], "global_keywords": [],
    }
    obj["sections"] = [
        {"start_time": a / 1000, "end_time": b / 1000, "text": text}
        for (a, b), text in zip(cues, new_text, strict=True)
    ]
    obj["review_issues"] = []
    for issue in edits.get("review_issues", []):
        first, last = issue["cue"], issue.get("last_cue", issue["cue"])
        if type(first) is not int or type(last) is not int or not 1 <= first <= last <= len(cues):
            raise ValueError("待核事项字幕编号无效")
        obj["review_issues"].append(dict(start_ms=cues[first - 1][0], end_ms=cues[last - 1][1],
                                         types=issue["types"], note=issue["note"]))
    return obj, overlap_warnings(texts, new_text)


def offer(batch: str, mid: str, worker: str, check: bool) -> None:
    """预查相邻重复，或封存候选并通知归档程序。

    :param batch: 批次 ID。
    :param mid: 资料 ID。
    :param worker: 冻结的执行者标识。
    :param check: 为真时只报告候选提示。
    """
    if is_stopped(batch):
        raise ValueError("批次已停止")
    last = history(batch, task=mid)[-1]
    if last["kind"] not in {"dispatched", "returned"} or last["detail"]["worker"] != worker:
        raise ValueError("执行者或交回状态不符")
    work = task_folder(batch, mid)
    obj, warnings = candidate_from_edits(task_data(batch, mid), read_json(work / "edits.json"))
    detail = dict(worker=worker, attempt=last["detail"]["attempt"], overlap_warnings=warnings)
    if not check:
        # 用待提交事件的前置游标区分候选，防止晚到的提交覆盖已封存文件。
        target = work / f"candidate-{last['seq']}.json"
        with write_lock():
            if is_stopped(batch) or history(batch, task=mid)[-1]["seq"] != last["seq"]:
                raise ValueError("任务已交回或已停止")
            if target.exists():
                if read_json(target) != obj:
                    raise ValueError("上次未登记的候选与本次内容不符")
            else:
                save(target, obj)
            detail.update(candidate=target.relative_to(Path.cwd()).as_posix(), sha=digest(target))
            record(batch, mid, last["seq"], "staged", detail)
    print(json.dumps(detail, ensure_ascii=False))


def score(before: str, after: str) -> tuple[int, int, int]:
    """计算匹配字符、双方字符总数与差异片段数量。

    :param before: 已归一化的参考文本。
    :param after: 已归一化的新正文。
    :returns: 匹配数、分母和差异片段数。
    """
    match = SequenceMatcher(None, before, after, autojunk=False)
    matching = sum(block.size for block in match.get_matching_blocks())
    return matching, len(before) + len(after), sum(op[0] != "equal" for op in match.get_opcodes())


def report(batch: str) -> dict:
    """对独立读回后的冻结版本做非阻断统计。

    :param batch: 批次 ID。
    :returns: 资料事件、字数与文本统计。
    """
    plan = manifest(batch)
    rows = []
    for item in plan["tasks"]:
        events = history(batch, task=item["id"])
        result = dict(item=item, events=events)
        rows.append(result)
        if not events or events[-1]["kind"] != "verified":
            continue
        handoff = events[-1]["detail"]
        result.update(old_similarity=None, raw_similarity=None, lowest_cues=[])
        try:
            raw, new = Path(item["raw"]), Path(item["target"])
            if digest(raw) != item["raw_sha"] or digest(new) != handoff["sha"]:
                raise ValueError("原稿或正式加工稿已变化")
            final = [s["text"] for s in read_json(new)["sections"]]
            per_cue = [score(normalized(a), normalized(b)) for a, b in zip(cue_texts(raw), final, strict=True)]
            denominator = sum(b for _, b, _ in per_cue)
            result["raw_similarity"] = round(200 * sum(a for a, _, _ in per_cue) / denominator, 2) if denominator else None
            result["lowest_cues"] = sorted(
                (dict(cue=i, similarity=round(200 * a / b, 2), diff_windows=n)
                 for i, (a, b, n) in enumerate(per_cue, 1) if b and n),
                key=lambda x: x["similarity"],
            )[:3]
            if handoff.get("backup"):
                backup = Path(handoff["backup"])
                if digest(backup) != item["old_sha"]:
                    raise ValueError("旧稿备份摘要不符")
                before = normalized("".join(s["text"] for s in read_json(backup)["sections"]))
                after = normalized("".join(final))
                # 避免对超长稿执行二次复杂度的整稿比较，逐段指标仍保留。
                if len(before) * len(after) > 100_000_000 and before != after:
                    result["old_similarity_note"] = "整稿比较超出计算量上限"
                else:
                    a, b, _ = score(before, after) if before != after else (len(before), 2 * len(before), 0)
                    result["old_similarity"] = round(200 * a / b, 2) if b else None
        except (OSError, TypeError, ValueError, KeyError, AttributeError) as exc:
            result["metrics_error"] = str(exc)
    return dict(batch=batch, batch_events=history(batch, task="@batch"), results=rows)


def main() -> None:
    """运行区间重整的本地命令。"""
    import asyncio
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch")
    commands = parser.add_subparsers(dest="action", required=True)
    init = commands.add_parser("prepare")
    init.add_argument("--avatar-id", type=int, required=True)
    init.add_argument("--max-chars", type=int, default=50)
    init.add_argument("--preview", action="store_true")
    init.add_argument("--allow-new", action="store_true")
    init.add_argument("ids", nargs="+")
    for name in ("dispatch", "return", "fail", "check", "stage"):
        command = commands.add_parser(name)
        command.add_argument("id")
        if name in {"dispatch", "check", "stage"}:
            command.add_argument("--worker", required=True)
        else:
            command.add_argument("--reason", required=True)
    commands.add_parser("archive")
    commands.add_parser("report")
    commands.add_parser("stop").add_argument("--reason", required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.batch, args.avatar_id, args.ids, args.max_chars, args.preview, args.allow_new)
        return
    if manifest(args.batch).get("workflow") != WORKFLOW:
        parser.error("本命令只适用于新区间重整批次")
    if args.action == "archive":
        # CLI 模块以 __main__ 启动时，由归档模块复用其普通导入名称。
        from realign_archive import archive
        asyncio.run(archive(args.batch))
    elif args.action == "report":
        save(folder(args.batch) / "results.json", report(args.batch))
    elif args.action == "stop":
        stop(args.batch, args.reason)
    elif args.action in {"check", "stage"}:
        offer(args.batch, args.id, args.worker, check=args.action == "check")
    else:
        direct(args.batch, args.id, args.action, getattr(args, "worker", ""), getattr(args, "reason", ""))


if __name__ == "__main__":
    main()
