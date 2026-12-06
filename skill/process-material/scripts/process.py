"""校对准备、段号组装、串行提交与独立 MCP 读回。"""
import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

from validate_processed import validate
from validate_srt import read_cues
from workspace import digest, find, now, read_json, save, write_lock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vibe-coding-execution/scripts"))
from batch import folder, history, record, task_data


def assemble(item: dict, raw: Path, edits: dict) -> dict:
    """从连续原段号生成时间边界，拒绝跳段、倒序或重叠。"""
    cues = read_cues(raw, item["duration_seconds"])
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
                sections=sections, global_keywords=edits["global_keywords"])


async def verify(item: dict, material_id: int, obj: dict) -> None:
    """在独立 MCP 服务进程中逐项比较稿件。"""
    from mcp import Client, StdioServerParameters
    params = StdioServerParameters(command=sys.executable, args=["-m", "ingestion.interaction.mcp.server",
                                                                  "--workspace", str(Path.cwd())])
    async with Client(params) as client:
        reply = await client.call_tool("get_processed_material", {"avatar_id": item["avatar_id"], "material_id": material_id})
        value = (reply.structured_content or {}).get("result") or {}
        subtitle = value.get("processed_subtitle") or {}
        expected = [dict(start_seconds=s["start_time"], end_seconds=s["end_time"], text=s["text"]) for s in obj["sections"]]
        if (reply.is_error or value.get("bvid") != item["bvid"] or value.get("cid") != item["cid"]
                or subtitle.get("segments") != expected or subtitle.get("global_keywords") != obj["global_keywords"]):
            raise ValueError("MCP 读回与待验收版本不一致")


def main() -> None:
    """每次只操作一个任务，复用时直接验收，返工需明确指定原版本。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch")
    parser.add_argument("task")
    parser.add_argument("action", choices=["prepare", "stage", "commit", "verify"])
    parser.add_argument("--replace-sha", help="明确重做已存在加工稿时，传入原加工稿摘要")
    args = parser.parse_args()
    item = task_data(args.batch, args.task)
    events = history(args.batch, task=args.task)
    last = events[-1] if events else {"seq": 0, "kind": "planned"}
    work = folder(args.batch) / args.task
    raw = Path(item["directory"]) / "raw.srt"
    target = raw.with_name("processed.json")
    expected = next((e["detail"]["raw_sha256"] for e in reversed(events) if e["kind"] == "raw_ready"), None)
    if not expected or digest(raw) != expected:
        raise ValueError("原稿未读回或版本已变化")
    if args.action == "prepare":
        if last["kind"] not in ("dispatched", "retry"):
            raise ValueError("须由调度方先派工")
        work.mkdir(parents=True, exist_ok=True)
        seq = record(args.batch, args.task, last["seq"], "proof_started", {})
        blocks = re.split(r"\n\s*\n", raw.read_text(encoding="utf-8-sig").strip())
        cues = [[i, " ".join(b.splitlines()[2:])] for i,b in enumerate(blocks,1)]
        # 只标出回听候选；重复口语、含数字的原句仍须执行者判断。
        suspicious = re.compile(r"(.{2,8})\1{3,}|简体中文字幕|(?:[\d.]+[万亿]+.{0,5}){3}")
        review = [dict(cue=i, time=blocks[i-1].splitlines()[1]) for i, body in cues if suspicious.search(body)]
        print(json.dumps(dict(seq=seq, title=item["title"], raw_sha256=expected,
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
        index_path = Path("data/material.json")
        with write_lock():
            index = read_json(index_path)
            key, rec = find(index, item)
            if key is None or rec.get("raw_file") != raw.relative_to("data").as_posix() or digest(raw) != expected:
                raise ValueError("原稿或索引已变化")
            rel = target.relative_to("data").as_posix()
            if args.action == "commit":
                if last["kind"] != "staged" or digest(staged) != last["detail"]["processed_sha256"]:
                    raise ValueError("加工稿未暂存或版本已变化")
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
            else:
                if last["kind"] not in ("committed", "raw_ready") or rec.get("processed_file") != rel:
                    raise ValueError("尚无可验收的正式稿")
                if last["kind"] == "committed" and digest(target) != last["detail"]["processed_sha256"]:
                    raise ValueError("正式加工稿已变化")
                obj = read_json(target)
                count = validate(raw, target, item["bvid"], item["cid"], item["duration_seconds"])
                detail = dict(material_id=int(key), processed_segments=count, processed_sha256=digest(target),
                              reused=last["kind"] == "raw_ready")
                kind = "verified"
        if args.action == "verify":
            asyncio.run(verify(item, int(key), obj))
    seq = record(args.batch, args.task, last["seq"], kind, detail)
    print(json.dumps(dict(seq=seq, kind=kind, **detail)))


if __name__ == "__main__":
    main()

