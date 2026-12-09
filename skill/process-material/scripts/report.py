"""按冻结清单、正式文件和批次事件交付联动报告。"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median, quantiles

from core.execution.batch import history, manifest
from integration.converter.subtitle import read_cues
from core.file import digest, read_json
from ingestion.storage.impl.local_file.workspace import find, read_material_index, subtitle_task_paths, workspace_path


def timestamp(event: dict) -> datetime:
    """读取可跨批次比较的事件时刻。

    :param event: 批次事件。
    :returns: 带时区的时刻。
    """
    return datetime.fromisoformat(event["at"])


def duration(seconds: int | float | None) -> str:
    """格式化时间间隔或平台时长。

    :param seconds: 秒数，未知时为空。
    :returns: 显示用的时分秒。
    """
    if seconds is None:
        return "-"
    value = round(seconds)
    return f"{value//3600:02}:{value//60%60:02}:{value%60:02}"


def interval(start: dict | None, end: dict | None, intervals: list) -> str:
    """记录一对实际发生的事件和两者的经过时间。

    :param start: 起点事件，未知时为空。
    :param end: 终点事件，未知时为空。
    :param intervals: 同一阶段已知的区间，便于汇总。
    :returns: 可显示的耗时。
    """
    if not start or not end:
        return "-"
    a, b = timestamp(start), timestamp(end)
    if b < a:
        return "-"
    intervals.append((a, b))
    return duration((b - a).total_seconds())


def link(path: Path | None) -> str:
    """链接到已读回的正式文件。

    :param path: 有效文件，未知时为空。
    :returns: Markdown 链接。
    """
    return f"[{path.suffix[1:].upper()}](<{path.resolve().as_posix()}>)" if path else "-"


def read_scope(names: list[str]) -> tuple[list[dict], list[dict], dict, dict]:
    """合并同一快照和作者的执行批次，按正式资料身份去重。

    :param names: 主批次和显式关联的补充批次。
    :returns: 清单、批级事件、逐项事件、历史读回记录。
    :raises ValueError: 批次来源或冻结的投稿位置冲突。
    """
    tasks, grouped, legacy = {}, defaultdict(list), {}
    batch_events = []
    scope = None
    for name in dict.fromkeys(names):
        plan = manifest(name)
        rows = history(name)
        items = plan["tasks"]
        header = (plan["snapshot_at"], items[0]["avatar_id"], items[0]["mid"])
        if scope is not None and scope != header:
            raise ValueError("补充批次与主批次的作者或快照不同")
        scope = header
        events = {e["kind"]: e["detail"] for e in rows if e["task"] == "@batch"}
        closed = events.get("closed", {})
        existing = [t for t in items if t["initial_processed"]]
        old_readback = (closed.get("local_and_mcp_readback") == "complete"
                        and events.get("reused_mcp_readback", {}).get("ok") == len(existing))
        if old_readback:
            warnings = {(x["rank"], x["page"]): x["reason"]
                        for x in closed.get("legacy_timing_discrepancies", [])}
            legacy.update({t["id"]: warnings.get((t["rank"], t["page"]), "") for t in existing})
        ranks = {}
        for t in items:
            identity = t["bvid"], t["cid"]
            original = tasks.setdefault(identity, t)
            fields = ("id", "avatar_id", "mid", "rank", "page", "directory")
            if any(original[k] != t[k] for k in fields):
                raise ValueError(f"补充批次的冻结任务不符：{t['id']}")
            ranks[t["id"]] = original["id"]
        for e in rows:
            if e["task"] == "@batch":
                batch_events.append(e)
            elif e["task"] in ranks:
                grouped[ranks[e["task"]]].append(dict(e, batch=name))
    for rows in grouped.values():
        rows.sort(key=timestamp)
    return sorted(tasks.values(), key=lambda t: (t["rank"], t["page"])), sorted(batch_events, key=timestamp), grouped, legacy


def read_files(t: dict, index: dict) -> tuple[str | None, Path | None, int, Path | None, int]:
    """从正式索引核对当前文件及原稿摘要。

    :param t: 冻结的任务。
    :param index: 正式资料索引。
    :returns: 资料 ID、可读原稿及段数、可读加工稿及段数。
    """
    mid, record = find(index, t)
    channel, path = subtitle_task_paths(t)
    raw, processed = workspace_path(path, "raw.srt"), workspace_path(path, "processed.json")
    raw_count = processed_count = 0
    try:
        if record.get("raw_file") == raw.relative_to(channel).as_posix() and raw.is_file():
            if record.get("content_hash") in (None, digest(raw)):
                raw_count = len(read_cues(raw))
    except (OSError, ValueError):
        pass
    try:
        if record.get("processed_file") == processed.relative_to(channel).as_posix() and processed.is_file():
            obj = read_json(processed)
            sections = obj["sections"]
            if (obj["bvid"], obj["cid"]) == (t["bvid"], t["cid"]) and all(
                    s["text"].strip() and 0 <= s["start_time"] < s["end_time"] for s in sections):
                processed_count = len(sections)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return mid, raw if raw_count else None, raw_count, processed if processed_count else None, processed_count


def usage_text(events: list[dict], reused: bool) -> str:
    """累加可按单次校对归属的用量。

    :param events: 单个任务的事件流水。
    :param reused: 是否直接复用已有加工稿。
    :returns: 输入、缓存、输出和总用量，信息不完整时注明。
    """
    if reused:
        return "0"
    attempts = sum(e["kind"] == "proof_started" for e in events)
    records = [e["detail"]["usage"] for e in events if
               e["kind"] in {"staged", "retry", "failed", "proof_rejected"} and "usage" in e["detail"]]
    if not attempts or len(records) != attempts:
        return "未取得"
    if attempts > 1 and any(u.get("scope") != "attempt" for u in records):
        return "未取得"
    fields = ("input", "cached", "output", "total")
    return "/".join(str(sum(u[k] for u in records)) if all(type(u.get(k)) is int for u in records)
                    else "未取得" for k in fields)


def repair_result(events: list[dict], accepted: bool) -> tuple[str, list[dict]]:
    """按显式责任交接统计分 P，历史批次不从暂存版本数推测返工。"""
    attempts = defaultdict(list)
    for event in events:
        detail = event["detail"]
        if event["kind"] == "proof_started" and detail.get("workflow") == "two_pass":
            attempts[event["batch"]].append(detail)
    if not attempts:
        return "-", []
    route, repairs = "初稿", []
    for starts in attempts.values():
        roles = {s["role"] for s in starts}
        if {"child_repair", "main_repair"} <= roles:
            route, repairs = "子代理返修后主代理接手", starts[1:]
            break
        if "main_repair" in roles:
            route = "主代理自行返修"
        elif "child_repair" in roles and route == "初稿":
            route = "原执行子代理返修一次"
    return f"{route}（{'已验收' if accepted else '待验收'}）", repairs


def main() -> None:
    """在窗口输出每期结果和按真实事件计算的批次耗时。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch")
    parser.add_argument("--include-batch", action="append", default=[], help="沿用同一快照的补充批次，可重复")
    parser.add_argument("--raw-only", action="store_true")
    parser.add_argument("--summary-only", action="store_true")
    args = parser.parse_args()
    plan = manifest(args.batch)
    tasks, batches, grouped, legacy = read_scope([args.batch, *args.include_batch])
    channel, _ = subtitle_task_paths(tasks[0])
    index = read_material_index(workspace_path(channel, "material.json"))
    counts, spans = Counter(), defaultdict(list)
    routes, cases = Counter(), []
    verified = []
    cols = ["投稿序号", "标题", "BV", "P", "CID", "投稿时长", "分P时长", "资料ID", "原稿段数",
            "原稿", "音轨获取", "等待转写", "转写并入库", "采集总耗时"]
    if not args.raw_only:
        cols += ["加工段数", "加工稿", "等待校对", "首次校对", "校对含返工", "最终稿暂存至读回",
                 "加工总耗时", "token（输入/缓存/输出/总量）", "加工实验路径"]
    cols += ["结果"]
    print(f"{plan['author']}（avatar_id={tasks[0]['avatar_id']}）｜快照 {plan['snapshot_at']}｜"
          f"{len({t['bvid'] for t in tasks})} 个投稿，{len(tasks)} 份资料")
    if not args.summary_only:
        print("\n| " + " | ".join(cols) + " |")
        print("|" + "---|" * len(cols))
    for t in tasks:
        events = grouped[t["id"]]
        by_kind = {e["kind"]: e for e in events}
        first = {}
        for e in events:
            first.setdefault(e["kind"], e)
        latest = events[-1] if events else {}
        mid, raw, nraw, processed, nproc = read_files(t, index)
        raw_ready = by_kind.get("raw_ready")
        raw_sha = raw_ready["detail"].get("raw_sha256") if raw_ready else None
        raw_current = bool(raw and raw_sha and digest(raw) == raw_sha)
        result = latest.get("kind", "planned")
        done = latest if latest.get("kind") == "verified" else None
        done_detail = done["detail"] if done else {}
        reused = bool(done_detail.get("reused"))
        legacy_read = t["id"] in legacy and not events and bool(processed)
        confirmed = bool(done and processed and digest(processed) == done_detail.get("processed_sha256"))
        raw_reused = bool(raw and (t["initial_raw"] or legacy_read or (reused and confirmed)))
        if raw_reused:
            counts["原稿复用"] += 1
        elif raw_current:
            raw_event = raw_ready["detail"]
            counts["原稿修复" if t["initial_material_id"] and not first.get("audio_started") and
                   raw_event.get("origin") not in {"whisper", "seaco"} else "原稿新增"] += 1
        if not args.raw_only:
            if legacy_read or (reused and confirmed):
                warning = legacy[t["id"]] if legacy_read else done_detail.get("validation_warning", "")
                result = "历史稿已读回" if legacy_read else "复用已读回"
                counts["加工稿复用"] += 1
                if warning:
                    result += f"（现行校验异常：{warning}）"
                    counts["复用稿现行校验异常"] += 1
            elif confirmed and raw_current:
                counts["加工稿新增"] += 1
                verified.append(done)
                result = "完成"
            elif done:
                result = "文件与验收摘要不符"
            elif processed:
                result = f"{result}（已有稿件，待核对）"
            if not (legacy_read or confirmed and (reused or raw_current)):
                counts["加工核对未完成"] += 1
        else:
            result = "复用" if raw_reused else "完成" if raw_current else result
            if not (raw_reused or raw_current):
                counts["原稿核对未完成"] += 1
        audio_start, audio_end = first.get("audio_started"), by_kind.get("audio_ready")
        raw_start = first.get("raw_started")
        proof_start, final_stage = first.get("proof_started"), by_kind.get("staged")
        origin = raw_ready["detail"].get("origin") if raw_ready else None
        wait_asr = interval(audio_end, raw_start, spans["等待转写"])
        collect = interval(audio_start or raw_start, raw_ready, spans["采集总耗时"]) if not raw_reused else "复用"
        audio = interval(audio_start, audio_end, spans["音轨获取"])
        asr = (interval(raw_start, raw_ready, spans["转写并入库"])
               if origin in {"whisper", "seaco"} or (origin is None and audio_end and raw_current) else "-")
        title = t["title"].replace("|", r"\|").replace("\n", " ")
        cells = [t["rank"], f"[{title}]({t['url']})", t["bvid"], t["page"], t["cid"],
                 duration(t["video_duration"]), duration(t["duration_seconds"]), mid or "-", nraw or "-", link(raw),
                 audio, wait_asr, asr, collect]
        if not args.raw_only:
            route, repairs = repair_result(events, confirmed and raw_current)
            if route != "-":
                routes[route] += 1
            if repairs and route.startswith("子代理返修后主代理接手"):
                cases.append((t, route, repairs))
            cells += [nproc or "-", link(processed),
                      interval(raw_ready, proof_start, spans["等待校对"]),
                      interval(proof_start, next((e for e in events if e["kind"] in {"staged", "proof_rejected"}), None),
                               spans["首次校对"]),
                      interval(proof_start, final_stage, spans["校对含返工"]),
                      interval(final_stage, done, spans["最终稿暂存至读回"]),
                      "复用" if reused or legacy_read else interval(proof_start, done, spans["加工总耗时"]),
                      usage_text(events, reused or legacy_read), route]
        cells.append(result.replace("|", r"\|").replace("\n", " "))
        if not args.summary_only:
            print("| " + " | ".join(map(str, cells)) + " |")
    print("\n" + "，".join(f"{name} {count}" for name, count in counts.items()))
    if routes:
        print("\n| 加工实验路径 | 分 P 数 |\n|---|---:|")
        for route, count in sorted(routes.items()):
            print(f"| {route} | {count} |")
        print(f"\n子代理返修一次后由主代理接手 {len(cases)} 份，涉及 {len({t['bvid'] for t, _, _ in cases})} 个投稿。")
    if cases:
        print("\n| 投稿序号 | BV | P | CID | 原执行者 | 首次退回原因 | 主代理接手原因 | 结果 |")
        print("|---|---|---:|---|---|---|---|---|")
        for t, route, repairs in cases:
            reasons = [r["reason"].replace("|", r"\|").replace("\n", " ") for r in repairs]
            print(f"| {t['rank']} | {t['bvid']} | {t['page']} | {t['cid']} | {repairs[0]['worker']} "
                  f"| {reasons[0]} | {reasons[1]} | {route} |")
    if batches:
        print(f"批次日志首末间隔 {duration((timestamp(batches[-1]) - timestamp(batches[0])).total_seconds())}")
    print("\n| 阶段 | 份数 | 单项中位数 | P90 | 首项开始至末项结束 |")
    print("|---|---:|---:|---:|---:|")
    for name, pairs in spans.items():
        if not pairs:
            continue
        values = [(b-a).total_seconds() for a,b in pairs]
        p90 = quantiles(values, n=10, method="inclusive")[8] if len(values) > 1 else values[0]
        wall = (max(b for _,b in pairs) - min(a for a,_ in pairs)).total_seconds()
        print(f"| {name} | {len(values)} | {duration(median(values))} | {duration(p90)} | {duration(wall)} |")
    if spans["转写并入库"] and verified:
        last_raw = max(b for _,b in spans["转写并入库"])
        last_done = max(map(timestamp, verified))
        remaining = len(verified) - sum(timestamp(e) <= last_raw for e in verified)
        if last_done > last_raw:
            print(f"\n最后一份新原稿就绪后才最终读回的新增加工稿 {remaining} 份，"
                  f"至最后一次单项验收经过 {duration((last_done-last_raw).total_seconds())}。")
    print("各阶段可重叠，墙钟区间不能相加。")


if __name__ == "__main__":
    main()
