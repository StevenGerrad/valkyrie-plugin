"""整期校字、按段尾组装和一次返修的加工入口。"""
import argparse
import json
import re
from pathlib import Path

from process import assemble, boundary_samples, read_window
from core.execution.batch import folder, history, record, task_data
from core.file import digest, read_json, save
from ingestion.storage.impl.local_file.workspace import subtitle_task_paths, workspace_path, write_lock
from validate_processed import validate


def apply_delta(draft: dict, delta: dict, size: int, *, submit: bool, content_review: bool = False) -> None:
    """仅覆盖本次指定的原条目、段尾或关键词；允许把跨条的文字并到相邻条目。"""
    allowed = {"changes", "ends", "global_keywords", "review_issues"} if submit else {"changes", "review_issues"}
    if not isinstance(delta, dict) or delta.keys() - allowed:
        raise ValueError("补丁包含未知字段或在校字阶段提交了段尾")
    if content_review and submit and "changes" in delta:
        raise ValueError("先用 edit 保存校字和标点，再用 submit 提交段尾")
    changes = delta.get("changes", [])
    if not isinstance(changes, list):
        raise ValueError("changes 应为 [原段号, 正文] 的列表")
    seen = set()
    for row in changes:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError("每处改动应为 [原段号, 正文]")
        cue, body = row
        if type(cue) != int or not 1 <= cue <= size or cue in seen or not isinstance(body, str):
            raise ValueError(f"原段号重复、越界或正文无效：{cue!r}")
        seen.add(cue)
        draft["changes"][str(cue)] = body
    for key in ("ends", "global_keywords", "review_issues"):
        if key in delta:
            draft[key] = delta[key]


def sections(cues: list, draft: dict) -> list[dict]:
    """按最终段尾切出自然段，段间保留原稿顺序和精确时间来源。"""
    ends = draft.get("ends")
    if not isinstance(ends, list) or not ends or ends[-1] != len(cues):
        raise ValueError("最后一个段尾须覆盖整期")
    result = []
    first = 1
    for last in ends:
        if type(last) != int or not first <= last <= len(cues):
            raise ValueError(f"段尾须按原稿递增：{last!r}")
        body = "".join(draft["changes"].get(str(i), text) for i, text in cues[first-1:last])
        if not body.strip():
            raise ValueError(f"第 {first} 至 {last} 条组装后正文为空")
        result.append(dict(first=first, last=last, text=body))
        first = last + 1
    return result


def transcript_changes(cues: list, draft: dict) -> list[dict]:
    """列出需要核对的字词变动，保留可能影响数值和代码的符号。

    :param cues: 按原字幕编号排列的正文。
    :param draft: 已保存的校对补丁。
    :returns: 按原字幕编号排列的校对前后对照。
    """
    marks = r"[，。！？；：、…“”‘’「」『』;!?]"
    punctuation = re.compile(rf"(?<![A-Za-z0-9]){marks}|{marks}(?![A-Za-z0-9])")
    revisions = []
    for cue, original in cues:
        corrected = draft["changes"].get(str(cue), original)
        before, after = punctuation.sub("", original), punctuation.sub("", corrected)
        if before == after:
            continue
        if not after.strip():
            kind = "removed"
        elif len(after) < len(before):
            kind = "shortened"
        elif len(after) > len(before):
            kind = "expanded"
        else:
            kind = "changed"
        revisions.append(dict(cue=cue, kind=kind, original=original, corrected=corrected))
    return revisions


def run(args) -> dict:
    """从批次事件恢复草稿和责任人，每次写入都绑定上一个游标。"""
    item = task_data(args.batch, args.task)
    events = history(args.batch, task=args.task)
    last = events[-1] if events else {}
    state = last.get("kind")
    starts = [e["detail"] for e in events if e["kind"] == "proof_started"
              and e["detail"].get("workflow") == "two_pass"]
    _, directory = subtitle_task_paths(item)
    raw = workspace_path(directory, "raw.srt")
    ready = next((e["detail"] for e in reversed(events) if e["kind"] == "raw_ready"), {})
    if not ready.get("raw_sha256") or digest(raw) != ready["raw_sha256"]:
        raise ValueError("原稿未就绪或已改变")
    work = folder(args.batch) / args.task
    snapshot = next((e["detail"]["draft"] for e in reversed(events) if "draft" in e["detail"]), None)
    draft = read_json(work / snapshot) if snapshot else {"changes": {}, "global_keywords": []}
    cues, _ = read_window(raw, None)

    def append(kind: str, **detail) -> dict:
        seq = record(args.batch, args.task, last["seq"], kind, detail)
        return dict(seq=seq, kind=kind, **detail)

    if args.action == "start":
        if starts or state != "dispatched" or last["detail"].get("worker") != args.worker:
            raise ValueError("须使用本期派工登记的 worker 开始一次加工")
        event = append("proof_started", workflow="two_pass", role="initial", worker=args.worker, content_review=True)
        return dict(**event, title=item["title"], cues=cues)
    if not starts:
        raise ValueError("该任务尚未开始两遍加工")
    current = starts[-1]
    content_review = starts[0].get("content_review", False)
    if args.action == "view":
        first, end = args.cue_range or (1, len(cues))
        if not 1 <= first <= end <= len(cues):
            raise ValueError("原段范围无效")
        return dict(seq=last["seq"], state=state, worker=current["worker"], role=current["role"],
                    ends=draft.get("ends"), global_keywords=draft["global_keywords"], review_issues=draft.get("review_issues", []),
                    cues=[[i, draft["changes"].get(str(i), text)] for i, text in cues[first-1:end]])
    if args.previous != last["seq"]:
        raise ValueError(f"草稿已变化，请刷新，本期当前游标为 {last['seq']}")
    if args.action == "repair":
        if state not in {"staged", "proof_rejected"} or not (args.reason or "").strip():
            raise ValueError("返修须有交回的版本和具体原因")
        child_turn = current["role"] == "initial" and current["worker"] != "/root"
        role = "child_repair" if child_turn else "main_repair"
        worker = starts[0]["worker"] if child_turn else "/root"
        if args.worker != worker:
            raise ValueError(f"本次修正须交给 {worker}")
        return append("proof_started", workflow="two_pass", role=role, worker=worker,
                      reason=args.reason, from_seq=last["seq"])
    if args.worker != current["worker"] or state not in {"proof_started", "draft_saved"}:
        raise ValueError("执行者不匹配或该轮已经交回")
    if args.action == "decline":
        if not (args.reason or "").strip():
            raise ValueError("请登记无法完成本轮的具体原因")
        detail = {"usage": read_json(args.usage_file)} if args.usage_file else {}
        return append("proof_rejected", reason=args.reason, role=current["role"], worker=args.worker, **detail)
    detail = dict(worker=args.worker, role=current["role"])
    if args.usage_file:
        detail["usage"] = read_json(args.usage_file)
    try:
        delta = read_json(args.patch) if args.patch else {}
        apply_delta(draft, delta, len(cues), submit=args.action == "submit", content_review=content_review)
    except ValueError as exc:
        if args.action == "submit":
            return append("proof_rejected", reason=str(exc), **detail)
        raise
    # 文件先落盘，事件再引用。中断留下的孤立版本不会被恢复为有效草稿。
    name = f"draft-after-{last['seq']}.json"
    save(work / name, draft)
    detail["draft"] = name
    if args.action == "edit":
        return append("draft_saved", **detail)
    try:
        edits = dict(sections=sections(cues, draft), global_keywords=draft["global_keywords"],
                     review_issues=draft.get("review_issues", []))
        candidate = assemble(item, raw, edits)
        expected_text = "".join(draft["changes"].get(str(cue), text) for cue, text in cues)
        if "".join(section["text"] for section in candidate["sections"]) != expected_text:
            raise ValueError("加工段拼接与按原字幕编号排列的校对正文不一致")
        path = work / f"candidate-after-{last['seq']}.json"
        save(path, candidate)
        count = validate(raw, path, item["bvid"], item["cid"], item["duration_seconds"])
        detail["boundary_samples"] = boundary_samples(raw, candidate["sections"], draft["ends"])
    except (ValueError, TypeError, KeyError) as exc:
        return append("proof_rejected", reason=str(exc), **detail)
    if content_review:
        revisions = transcript_changes(cues, draft)
        review = work / f"transcript-review-after-{last['seq']}.json"
        save(review, dict(raw_sha256=ready["raw_sha256"], changes=revisions))
        detail["transcript_review"] = dict(file=review.name, sha256=digest(review), count=len(revisions))
    path.replace(work / "processed.json")
    return append("staged", processed_segments=count, processed_sha256=digest(work / "processed.json"), **detail)


def main() -> None:
    """运行一次局部编辑、整期组装或返修交接。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch")
    parser.add_argument("task")
    parser.add_argument("action", choices=["start", "view", "edit", "submit", "repair", "decline"])
    parser.add_argument("--worker", help="派工时登记的执行者标识；主代理用 /root")
    parser.add_argument("--previous", type=int, help="本任务上一事件序号")
    parser.add_argument("--patch", type=Path, help="只含本轮改动的 JSON 文件")
    parser.add_argument("--reason")
    parser.add_argument("--usage-file", type=Path, help="本次可归属的用量 JSON")
    parser.add_argument("--cue-range", type=int, nargs=2, metavar=("FIRST", "LAST"))
    args = parser.parse_args()
    if args.action != "view" and not args.worker:
        parser.error("写操作须提供 --worker")
    if args.cue_range and args.action != "view":
        parser.error("--cue-range 仅用于 view")
    if args.patch and args.action not in {"edit", "submit"}:
        parser.error("--patch 仅用于 edit 或 submit")
    if args.usage_file and args.action not in {"submit", "decline"}:
        parser.error("--usage-file 仅用于交回本轮")
    if args.action == "edit" and not args.patch:
        parser.error("edit 需要 --patch")
    if args.action == "view":
        result = run(args)
    else:
        with write_lock():
            result = run(args)
    print(json.dumps(result, ensure_ascii=False))
    if args.action == "submit" and result["kind"] == "proof_rejected":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
