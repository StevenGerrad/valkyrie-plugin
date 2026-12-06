"""联动批次的窗口报告；只输出 Markdown，不生成报告文件。"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vibe-coding-execution/scripts"))
from batch import manifest, history


def elapsed(first: dict | None, last: dict | None) -> str:
    """把两个实际事件之间的间隔格式化为分秒。"""
    if not first or not last:
        return "-"
    seconds = round((datetime.fromisoformat(last["at"]) - datetime.fromisoformat(first["at"])).total_seconds())
    return f"{seconds//60}:{seconds%60:02}"


def duration(seconds: int | None) -> str:
    """把平台时长格式化为时分秒。"""
    if seconds is None:
        return "未取得"
    return f"{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}"


def link(path: Path) -> str:
    """给实际文件生成绝对路径链接。"""
    return f"[{path.suffix[1:].upper()}](<{path.resolve().as_posix()}>)" if path.is_file() else "-"


def main() -> None:
    """按清单顺序、实际文件及验收事件打印报告。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch")
    parser.add_argument("--raw-only", action="store_true")
    args = parser.parse_args()
    plan = manifest(args.batch)
    timeline = history(args.batch)
    grouped = defaultdict(list)
    for e in timeline:
        grouped[e["task"]].append(e)
    counts = Counter()
    tasks = plan["tasks"]
    print(f"{plan['author']}（avatar_id={tasks[0]['avatar_id']}）｜快照 {plan['snapshot_at']}｜"
          f"{len({t['bvid'] for t in tasks})} 个投稿，{len(tasks)} 份资料")
    cols = ["投稿序号", "标题", "BV", "P", "CID", "投稿时长", "分P时长", "资料ID", "原稿段数", "原稿", "采集耗时"]
    if not args.raw_only:
        cols += ["加工段数", "加工稿", "校对耗时", "加工总耗时", "token（输入/缓存/输出/总量）"]
    cols += ["结果"]
    print("\n| " + " | ".join(cols) + " |")
    print("|" + "---|" * len(cols))
    for t in tasks:
        events = grouped[t["id"]]
        by_kind = {e["kind"]: e for e in events}
        raw = by_kind.get("raw_ready", {}).get("detail", {})
        done = by_kind.get("verified", {}).get("detail", {})
        path = Path(t["directory"])
        start = next((e for e in events if e["kind"] in ("audio_started", "raw_started")), None)
        proof = next((e for e in events if e["kind"] == "proof_started"), None)
        title = t["title"].replace("|", r"\|").replace("\n", " ")
        cells = [t["rank"], f"[{title}]({t['url']})", t["bvid"], t["page"], t["cid"],
                 duration(t["video_duration"]), duration(t["duration_seconds"]), raw.get("material_id", "-"),
                 raw.get("raw_segments","-"), link(path/"raw.srt"), "复用" if raw and t["initial_raw"] else elapsed(start, by_kind.get("raw_ready"))]
        if raw:
            counts["原稿复用" if t["initial_raw"] else "原稿新增"] += 1
        if not args.raw_only:
            usage = next((e["detail"]["usage"] for e in reversed(events) if "usage" in e["detail"]), {})
            used = "/".join(str(usage.get(k, "未取得")) for k in ("input", "cached", "output", "total")) if usage else "未取得"
            cells += [done.get("processed_segments","-"), link(path/"processed.json"),
                      "复用" if done.get("reused") else elapsed(proof, by_kind.get("staged")),
                      "复用" if done.get("reused") else elapsed(proof, by_kind.get("verified")),
                      "0" if done.get("reused") else used]
            if done:
                counts["加工稿复用" if done["reused"] else "加工稿新增"] += 1
        latest = events[-1] if events else {}
        result = "完成" if (raw if args.raw_only else done) else latest.get("kind","planned")
        if result != "完成":
            result += " " + str(latest.get("detail", {}).get("reason", "")).replace("|", r"\|")
        print("| " + " | ".join(map(str, [*cells, result])) + " |")
    print("\n" + "，".join(f"{k} {v}" for k,v in counts.items()))
    if timeline:
        print("首末事件间隔（分:秒）", elapsed(timeline[0], timeline[-1]))
        first_raw = next((e for e in timeline if e["kind"] == "raw_ready"), None)
        print("首份原稿就绪（分:秒）", elapsed(timeline[0], first_raw))
        active = set()
        peak = 0
        for e in timeline:
            if e["kind"] == "proof_started":
                active.add(e["task"])
                peak = max(peak, len(active))
            elif e["kind"] in {"staged", "retry", "failed"}:
                active.discard(e["task"])
        if not args.raw_only:
            print("按开始至暂存事件计的校对重叠峰值", peak)


if __name__ == "__main__":
    main()

