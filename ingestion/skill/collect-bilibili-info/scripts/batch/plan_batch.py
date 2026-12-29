"""从作者快照按投稿序号冻结 BV+CID；可显式补齐所选 BV 的分 P 详情。"""
import argparse
import re
from pathlib import Path
from urllib.request import Request, urlopen


from core.file import read_json, save
from ingestion.storage.impl.local_file.workspace import (
    bilibili_directory, find, read_material_index, video_part_directory, workspace_path, write_lock,
)
from ingestion.bilibili.subtitle import read_part_cues

from core.execution.batch import initialize


def plan(avatar_id: int, start: int, end: int, fetch: bool, include_skipped: bool = False) -> dict:
    """校验快照范围，生成固定输入并记录批次开始时已有的稿件。"""
    data = Path("data").resolve()
    home = bilibili_directory(data, avatar_id)
    author = read_json(workspace_path(data, "avatar.json"))["records"][str(avatar_id)]
    catalog_path = workspace_path(home, "video_subtitle", "submissions.json")
    catalog = read_json(catalog_path)
    mid = int(catalog["mid"])
    bilibili_directory(data, avatar_id, mid=mid)
    selected = [s for s in catalog["submissions"] if start <= s["rank"] <= end]
    if start < 1 or end < start or [s["rank"] for s in selected] != list(range(start, end+1)):
        raise ValueError("所选区间不完整")
    index = read_material_index(workspace_path(home, "material.json"))
    tasks = []
    skipped = []
    for s in selected:
        bv = s["bvid"]
        if not re.fullmatch(r"BV[A-Za-z0-9]+", bv):
            raise ValueError("无效 BV")
        if not s["pages"]:
            if not fetch:
                raise ValueError(f"{bv} 缺分 P，可用 --fetch-pages 单条补录")
            from integration.fetcher.bilibili.platform import details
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
            proc_mark = page.get("processing")
            if isinstance(proc_mark, dict) and proc_mark.get("status") == "skipped" and not include_skipped:
                skipped.append(dict(
                    rank=s["rank"], bvid=bv, page=page["page"], cid=cid,
                    title=s["title"], reason=proc_mark.get("reason") or "skipped",
                ))
                continue
            directory = video_part_directory(home, bv, cid)
            task = dict(id=f"{bv}-{cid}", bvid=bv, **page, avatar_id=avatar_id, mid=mid,
                        rank=s["rank"], title=s["title"], published_at=s["published_at"],
                        video_duration=s["duration_seconds"], directory=directory.relative_to(Path.cwd()).as_posix(),
                        url=f"https://www.bilibili.com/video/{bv}/?p={page['page']}")
            key, record = find(index, task)
            raw = workspace_path(directory, "raw.srt")
            proc = workspace_path(directory, "processed.json")
            valid_raw = False
            valid_proc = False
            raw_count = None
            try:
                if record.get("raw_file") == raw.relative_to(home).as_posix():
                    raw_count = len(read_part_cues(raw, page["duration_seconds"]))
                    valid_raw = bool(raw_count)
            except (OSError, ValueError):
                pass
            try:
                if record.get("processed_file") == proc.relative_to(home).as_posix():
                    obj = read_json(proc)
                    valid_proc = (obj["bvid"], obj["cid"]) == (bv, cid) and bool(obj["sections"]) and all(
                        v["text"].strip() and 0 <= v["start_time"] < v["end_time"] for v in obj["sections"])
            except (OSError, ValueError, KeyError, TypeError):
                pass
            task.update(initial_material_id=int(key) if key else None, initial_raw=valid_raw,
                        initial_raw_segments=raw_count, initial_processed=valid_proc)
            tasks.append(task)
    return dict(snapshot_at=catalog["snapshot_at"], author=author["name"], tasks=tasks, skipped=skipped)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch")
    parser.add_argument("avatar", type=int)
    parser.add_argument("start", type=int)
    parser.add_argument("end", type=int)
    parser.add_argument("--fetch-pages", action="store_true")
    parser.add_argument("--include-skipped", action="store_true", help="强制纳入标记为 skipped 的分 P")
    args = parser.parse_args()
    result = plan(args.avatar, args.start, args.end, args.fetch_pages, args.include_skipped)
    if result["tasks"]:
        initialize(args.batch, result)
    print(f"{result['author']} | {result['snapshot_at']} | {len(result['tasks'])} 份资料（跳过 {len(result['skipped'])} 份）")
    if result["tasks"]:
        print("|投稿序号|标题|BV|P|CID|分P秒数|资料ID|原稿段数|视频秒数|原稿|加工稿|")
        print("|---|---|---|---|---|---|---|---|---|---|---|")
        for t in result["tasks"]:
            title = t["title"].replace("|", r"\|").replace("\n", " ")
            cells = [t["rank"], f"[{title}]({t['url']})", t["bvid"], t["page"], t["cid"], t["duration_seconds"],
                     t["initial_material_id"] or "-", t["initial_raw_segments"] or "-", t["video_duration"],
                     "有" if t["initial_raw"] else "-", "有" if t["initial_processed"] else "-"]
            print("|" + "|".join(map(str, cells)) + "|")
    else:
        print("所选区间内无待处理分 P，未初始化批次。")
    if result["skipped"]:
        print("\n已跳过分 P（submissions.json 标为 skipped）：")
        for item in result["skipped"]:
            print(f"- #{item['rank']} {item['bvid']} P{item['page']} ({item['cid']}): {item['reason']} | {item['title']}")

