"""校对准备、段号组装、串行提交与独立 MCP 读回。"""
import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

from validate_processed import validate
from ingestion.bilibili.subtitle import read_part_cues
from core.file import digest, now, read_json, save
from ingestion.storage.impl.local_file.workspace import find, read_material_index, subtitle_task_paths, workspace_path, write_lock

from core.execution.batch import folder, history, record, task_data


def assemble(item: dict, raw: Path, edits: dict) -> dict:
    """从连续原段号生成时间边界，拒绝跳段、倒序或重叠。"""
    cues = read_part_cues(raw, item["duration_seconds"])
    next_id = 1
    sections = []
    for edit in edits["sections"]:
        first, last = edit["first"], edit["last"]
        if type(first) != int or type(last) != int or first != next_id or not first <= last <= len(cues):
            raise ValueError(f"加工段应从 {next_id} 开始并覆盖连续原段")
        sections.append(dict(start_time=cues[first-1][0]/1000, end_time=cues[last-1][1]/1000, text=edit["text"]))
        next_id = last + 1
    if next_id != len(cues)+1:
        raise ValueError("尚有原段未校对")
    return dict(bvid=item["bvid"], cid=item["cid"], title=item["title"],
                sections=sections, global_keywords=edits["global_keywords"],
                review_issues=edits.get("review_issues", []))


def read_window(raw: Path, bounds: list[int] | None) -> tuple[list[list], list[dict]]:
    """按原段号返回正文和定点回听候选。

    :param raw: 已核对版本的原稿。
    :param bounds: 首尾原段号，均包含。为空时读取整期。
    :returns: 编号正文和回听候选。
    :raises ValueError: 读取范围超出原稿。
    """
    blocks = re.split(r"\n\s*\n", raw.read_text(encoding="utf-8-sig").strip())
    first, last = bounds or (1, len(blocks))
    if not 1 <= first <= last <= len(blocks):
        raise ValueError("原段读取范围无效")
    cues = [[i, " ".join(blocks[i-1].splitlines()[2:])] for i in range(first, last + 1)]
    suspicious = re.compile(r"(.{2,8})\1{3,}|简体中文字幕|(?:[\d.]+[万亿]+.{0,5}){3}")
    review = [dict(cue=i, time=blocks[i-1].splitlines()[1]) for i, body in cues if suspicious.search(body)]
    return cues, review


def boundary_samples(raw: Path, sections: list[dict], ends: list[int]) -> list[dict]:
    """从加工段反查对应的原条目，只返回至多两组实测毫秒端点。"""
    cues = read_part_cues(raw)
    samples = []
    for i in sorted({(len(sections) - 1) // 2, len(sections) - 1}):
        first, end = (ends[i-1] + 1 if i else 1), ends[i]
        actual = [round(sections[i][k] * 1000) for k in ("start_time", "end_time")]
        if actual != [cues[first-1][0], cues[end-1][1]]:
            raise ValueError(f"加工段 {i+1} 与原段 {first} 至 {end} 的端点不符")
        samples.append(dict(section=i+1, first=first, last=end, milliseconds=actual))
    return samples


def read_legacy(item: dict, channel: Path, raw: Path, target: Path, last: dict) -> dict:
    """读回复用的历史加工稿，并记录现行时间校验结果。

    :param item: 冻结任务，开批时已有可读加工稿。
    :param channel: 已核对的 Bilibili 渠道目录。
    :param raw: 该分 P 的原稿路径。
    :param target: 该分 P 的加工稿路径。
    :param last: 当前任务的上一事件。
    :returns: 待写入的复用读回事件详情。
    :raises ValueError: 资料身份、版本或加工内容不符。
    """
    if not item["initial_processed"] or last["kind"] not in {"planned", "raw_ready"}:
        raise ValueError("仅可读回复用开批时已有且未派工的加工稿")
    with write_lock():
        key, rec = find(read_material_index(workspace_path(channel, "material.json")), item)
        if key is None or rec.get("processed_file") != target.relative_to(channel).as_posix():
            raise ValueError("历史加工稿位置与正式索引不符")
        obj = read_json(target)
        sections = obj["sections"]
        if ((obj["bvid"], obj["cid"]) != (item["bvid"], item["cid"]) or not sections
                or any(not s["text"].strip() or not 0 <= s["start_time"] < s["end_time"] for s in sections)):
            raise ValueError("历史加工稿身份或正文无效")
        detail = dict(material_id=int(key), processed_segments=len(sections), processed_sha256=digest(target),
                      reused=True, strict_valid=False)
        try:
            if rec.get("raw_file") != raw.relative_to(channel).as_posix():
                raise ValueError("原稿路径与正式索引不符")
            sha = digest(raw)
            if rec.get("content_hash") not in (None, sha):
                raise ValueError("原稿摘要与正式索引不符")
            detail.update(raw_sha256=sha, raw_segments=len(read_part_cues(raw)))
            validate(raw, target, item["bvid"], item["cid"], item["duration_seconds"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            detail["validation_warning"] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        else:
            detail["strict_valid"] = True
    asyncio.run(verify(item, int(key), obj))
    if digest(target) != detail["processed_sha256"]:
        raise ValueError("读回期间历史加工稿已变化")
    return detail


async def verify(item: dict, material_id: int, obj: dict) -> None:
    """在独立 MCP 服务进程中逐项比较稿件。"""
    from mcp import Client, StdioServerParameters
    params = StdioServerParameters(command=sys.executable, args=["-m", "ingestion.interaction.mcp.server",
                                                                  "--workspace", str(Path.cwd()),
                                                                  "--avatar-id", str(item["avatar_id"])])
    async with Client(params) as client:
        reply = await client.call_tool("get_processed_material", {"avatar_id": item["avatar_id"], "material_id": material_id})
        value = (reply.structured_content or {}).get("result") or {}
        subtitle = value.get("processed_subtitle") or {}
        expected = [dict(start_seconds=s["start_time"], end_seconds=s["end_time"], text=s["text"]) for s in obj["sections"]]
        if (reply.is_error or value.get("bvid") != item["bvid"] or value.get("cid") != item["cid"]
                or subtitle.get("segments") != expected or subtitle.get("global_keywords") != obj["global_keywords"]
                or subtitle.get("review_issues", []) != obj.get("review_issues", [])):
            raise ValueError("MCP 读回与待验收版本不一致")


def main() -> None:
    """每次只操作一个任务，复用时直接验收，返工需明确指定原版本。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch")
    parser.add_argument("task")
    parser.add_argument("action", choices=["prepare", "stage", "commit", "verify", "verify-reuse"])
    parser.add_argument("--cue-range", nargs=2, type=int, metavar=("FIRST", "LAST"), help="只读指定的连续原段")
    parser.add_argument("--staged-sha", help="提交前已审阅的暂存稿摘要")
    parser.add_argument("--review-sha", help="校对前后对照已复核的回执摘要")
    parser.add_argument("--replace-sha", help="明确重做已存在加工稿时，传入原加工稿摘要")
    args = parser.parse_args()
    item = task_data(args.batch, args.task)
    events = history(args.batch, task=args.task)
    last = events[-1] if events else {"seq": 0, "kind": "planned"}
    work = folder(args.batch) / args.task
    channel, directory = subtitle_task_paths(item)
    raw = workspace_path(directory, "raw.srt")
    target = workspace_path(directory, "processed.json")
    if args.cue_range and args.action != "prepare":
        parser.error("--cue-range 仅用于 prepare")
    if args.review_sha and args.action != "commit":
        parser.error("--review-sha 仅用于 commit")
    if args.action == "verify-reuse":
        detail = read_legacy(item, channel, raw, target, last)
        seq = record(args.batch, args.task, last["seq"], "verified", detail)
        print(json.dumps(dict(seq=seq, kind="verified", **detail), ensure_ascii=False))
        return
    expected = next((e["detail"]["raw_sha256"] for e in reversed(events) if e["kind"] == "raw_ready"), None)
    if not expected or digest(raw) != expected:
        raise ValueError("原稿未读回或版本已变化")
    two_pass = any(e["detail"].get("workflow") == "two_pass" for e in events)
    if two_pass and args.action in {"prepare", "stage"}:
        raise ValueError("本期由 proof.py 维护局部补丁和返修次数")
    if args.action == "prepare":
        if last["kind"] not in ("dispatched", "retry", "proof_started"):
            raise ValueError("须由调度方先派工")
        cues, review = read_window(raw, args.cue_range)
        work.mkdir(parents=True, exist_ok=True)
        seq = last["seq"] if last["kind"] == "proof_started" else record(
            args.batch, args.task, last["seq"], "proof_started", {})
        raw_ready = next(e for e in reversed(events) if e["kind"] == "raw_ready")
        print(json.dumps(dict(seq=seq, title=item["title"], raw_sha256=expected,
                              raw_segments=raw_ready["detail"].get("raw_segments"),
                              review_candidates=review, cues=cues), ensure_ascii=False))
        return
    staged = work / "processed.json"
    if args.action == "stage":
        if last["kind"] != "proof_started":
            raise ValueError("任务尚未开始校对")
        edits = read_json(work / "edits.json")
        candidate = assemble(item, raw, edits)
        save(staged, candidate)
        count = validate(raw, staged, item["bvid"], item["cid"], item["duration_seconds"])
        detail = dict(processed_segments=count, processed_sha256=digest(staged))
        if "usage" in edits:
            detail["usage"] = edits["usage"]
        kind = "staged"
    else:
        index_path = workspace_path(channel, "material.json")
        with write_lock():
            if two_pass and history(args.batch, task=args.task)[-1]["seq"] != last["seq"]:
                raise ValueError("加工版本已变化，请按本期最新事件继续")
            index = read_material_index(index_path)
            key, rec = find(index, item)
            if key is None or rec.get("raw_file") != raw.relative_to(channel).as_posix() or digest(raw) != expected:
                raise ValueError("原稿或索引已变化")
            rel = target.relative_to(channel).as_posix()
            if args.action == "commit":
                if last["kind"] != "staged" or digest(staged) != last["detail"]["processed_sha256"]:
                    raise ValueError("加工稿未暂存或版本已变化")
                if args.staged_sha and args.staged_sha != last["detail"]["processed_sha256"]:
                    raise ValueError("待提交稿与已审阅的版本不符")
                review = last["detail"].get("transcript_review")
                if review:
                    review_path = work / review["file"]
                    if digest(review_path) != review["sha256"]:
                        raise ValueError("正文复核回执已变化")
                    if review["count"] and args.review_sha != review["sha256"]:
                        raise ValueError("请核对校对前后正文并传入该回执的 --review-sha")
                if rec.get("processed_file") not in (None, rel):
                    raise ValueError("加工稿索引位置异常")
                obj = read_json(staged)
                if target.exists() and read_json(target) != obj and digest(target) != args.replace_sha:
                    raise ValueError("现有稿件不同，需确认原加工稿版本")
                validate(raw, staged, item["bvid"], item["cid"], item["duration_seconds"])
                save(target, obj)
                rec.update(processed_file=rel, updated_at=now())
                save(index_path, index)
                kind, detail = "committed", dict(material_id=int(key), processed_sha256=digest(target))
                if review:
                    detail["transcript_review"] = review
                if two_pass:
                    seq = record(args.batch, args.task, last["seq"], kind, detail)
                    print(json.dumps(dict(seq=seq, kind=kind, **detail)))
                    return
            else:
                if last["kind"] not in ("committed", "raw_ready") or rec.get("processed_file") != rel:
                    raise ValueError("尚无可验收的正式稿")
                if last["kind"] == "committed" and digest(target) != last["detail"]["processed_sha256"]:
                    raise ValueError("正式加工稿已变化")
                obj = read_json(target)
                count = validate(raw, target, item["bvid"], item["cid"], item["duration_seconds"])
                detail = dict(material_id=int(key), processed_segments=count, processed_sha256=digest(target),
                              reused=last["kind"] == "raw_ready")
                if two_pass:
                    version = next(e["detail"] for e in reversed(events) if e["kind"] == "staged")
                    ends = read_json(work / version["draft"])["ends"]
                    detail["boundary_samples"] = boundary_samples(raw, obj["sections"], ends)
                kind = "verified"
        if args.action == "verify":
            asyncio.run(verify(item, int(key), obj))
    seq = record(args.batch, args.task, last["seq"], kind, detail)
    print(json.dumps(dict(seq=seq, kind=kind, **detail)))


if __name__ == "__main__":
    main()

