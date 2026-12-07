"""从作者快照按投稿序号冻结 BV+CID；可显式补齐所选 BV 的分 P 详情。"""
import argparse
import json
import re
import sys
from pathlib import Path
from urllib.request import Request, urlopen

sys.path[:0] = [
    str(Path(__file__).resolve().parents[3] / "vibe-coding-execution/scripts"),
    str(Path(__file__).resolve().parents[1]),
]
from common.workspace import find, now, read_json, save, write_lock
from common.srt import read_cues

from batch import initialize


def details(bvid: str, mid: int) -> dict:
    """只读取指定 BV 信息，并校验投稿者或联合投稿者。"""
    req = Request("https://api.bilibili.com/x/web-interface/view?bvid=" + bvid,
                  headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.bilibili.com/"})
    with urlopen(req, timeout=30) as response:
        result = json.load(response)
    if result["code"]:
        raise ValueError(f"视频详情接口返回 {result['code']}")
    info = result["data"]
    owners = [info["owner"], *(info.get("staff") or [])]
    if info["bvid"] != bvid or mid not in {int(owner["mid"]) for owner in owners}:
        raise ValueError("单条详情来源不符")
    pages = [dict(page=p["page"], cid=p["cid"], part_title=p["part"], duration_seconds=p["duration"])
             for p in info["pages"]]
    if not pages or [p["page"] for p in pages] != list(range(1, len(pages)+1)) or len({p["cid"] for p in pages}) != len(pages):
        raise ValueError("分 P 信息不完整")
    return dict(pages=pages, duration_seconds=info["duration"], pages_checked_at=now())


def plan(avatar_id: int, start: int, end: int, fetch: bool) -> dict:
    """校验快照范围，生成固定输入并记录批次开始时已有的稿件。"""
    author = read_json(Path("data/avatar.json"))["records"][str(avatar_id)]
    slug = author["slug"]
    if not re.fullmatch(r"[a-z][a-z0-9_]*", slug):
        raise ValueError("无效作者目录")
    home = Path("data") / slug / "bilibili"
    catalog_path = home / "submissions.json"
    catalog = read_json(catalog_path)
    mid = int(catalog["mid"])
    if f"https://space.bilibili.com/{mid}" not in [url.rstrip("/") for url in author["source_urls"]]:
        raise ValueError("快照 UID 与作者不符")
    selected = [s for s in catalog["submissions"] if start <= s["rank"] <= end]
    if start < 1 or end < start or [s["rank"] for s in selected] != list(range(start, end+1)):
        raise ValueError("所选区间不完整")
    index = read_json(Path("data/material.json"))
    tasks = []
    for s in selected:
        bv = s["bvid"]
        if not re.fullmatch(r"BV[A-Za-z0-9]+", bv):
            raise ValueError("无效 BV")
        if not s["pages"]:
            if not fetch:
                raise ValueError(f"{bv} 缺分 P，可用 --fetch-pages 单条补录")
            update = details(bv, mid)
            with write_lock():
                current = read_json(catalog_path)
                if (current["snapshot_at"], current["mid"]) != (catalog["snapshot_at"], catalog["mid"]):
                    raise ValueError("采集时快照已变化")
                item = next(v for v in current["submissions"] if v["bvid"] == bv and v["rank"] == s["rank"])
                if not item["pages"]:
                    item.update(update)
                    save(catalog_path, current)
                s = item
        for page in s["pages"]:
            cid = int(page["cid"])
            if cid <= 0 or int(page["page"]) <= 0:
                raise ValueError("无效分 P")
            directory = home / bv / str(cid)
            task = dict(id=f"{bv}-{cid}", bvid=bv, **page, avatar_id=avatar_id, mid=mid,
                        rank=s["rank"], title=s["title"], published_at=s["published_at"],
                        video_duration=s["duration_seconds"], directory=directory.as_posix(),
                        url=f"https://www.bilibili.com/video/{bv}/?p={page['page']}")
            key, record = find(index, task)
            raw = directory / "raw.srt"
            proc = directory / "processed.json"
            valid_raw = False
            valid_proc = False
            raw_count = None
            try:
                if record.get("raw_file") == raw.relative_to("data").as_posix():
                    raw_count = len(read_cues(raw, page["duration_seconds"]))
                    valid_raw = bool(raw_count)
            except (OSError, ValueError):
                pass
            try:
                if record.get("processed_file") == proc.relative_to("data").as_posix():
                    obj = read_json(proc)
                    valid_proc = (obj["bvid"], obj["cid"]) == (bv, cid) and bool(obj["sections"]) and all(
                        v["text"].strip() and 0 <= v["start_time"] < v["end_time"] for v in obj["sections"])
            except (OSError, ValueError, KeyError, TypeError):
                pass
            task.update(initial_material_id=int(key) if key else None, initial_raw=valid_raw,
                        initial_raw_segments=raw_count, initial_processed=valid_proc)
            tasks.append(task)
    return dict(snapshot_at=catalog["snapshot_at"], author=author["name"], tasks=tasks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch")
    parser.add_argument("avatar", type=int)
    parser.add_argument("start", type=int)
    parser.add_argument("end", type=int)
    parser.add_argument("--fetch-pages", action="store_true")
    args = parser.parse_args()
    result = plan(args.avatar, args.start, args.end, args.fetch_pages)
    initialize(args.batch, result)
    print(f"{result['author']} | {result['snapshot_at']} | {len(result['tasks'])} 份资料")
    print("|投稿序号|标题|BV|P|CID|分P秒数|资料ID|原稿段数|视频秒数|原稿|加工稿|")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for t in result["tasks"]:
        title = t["title"].replace("|", r"\|").replace("\n", " ")
        cells = [t["rank"], f"[{title}]({t['url']})", t["bvid"], t["page"], t["cid"], t["duration_seconds"],
                 t["initial_material_id"] or "-", t["initial_raw_segments"] or "-", t["video_duration"],
                 "有" if t["initial_raw"] else "-", "有" if t["initial_processed"] else "-"]
        print("|" + "|".join(map(str, cells)) + "|")

