"""读取本地视频栏目，或按明确请求从 B 站刷新栏目快照。"""
import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.workspace import digest, now, read_json, save, write_lock


def fetch(endpoint, **params):
    url = "https://api.bilibili.com" + endpoint + "?" + urlencode(params)
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://space.bilibili.com/"})
    with urlopen(request, timeout=30) as response:
        result = json.load(response)
    if result["code"] != 0:
        raise ValueError(f"{endpoint} 返回 {result['code']} {result.get('message', '')}")
    return result["data"]


def season(row, mid):
    meta = row["meta"]
    for preview in row["archives"]:
        obj = fetch("/x/web-interface/view", bvid=preview["bvid"]).get("ugc_season") or {}
        if obj.get("id") != meta["season_id"] or int(obj["mid"]) != mid:
            continue
        sections = [dict(id=s["id"], title=s["title"], videos=[e["bvid"] for e in s["episodes"]])
                    for s in obj["sections"]]
        if sum(len(s["videos"]) for s in sections) != meta["total"]:
            raise ValueError(f"合集 {obj['id']} 小节成员数不符")
        return dict(type="season", id=obj["id"], title=obj["title"], sections=sections)
    raise ValueError(f"未取得合集 {meta['season_id']} 的小节结构")


def series(row, mid):
    meta = row["meta"]
    videos = []
    page = 1
    while len(videos) < meta["total"]:
        data = fetch("/x/series/archives", mid=mid, series_id=meta["series_id"], pn=page, ps=100, sort="desc")
        rows = data["archives"]
        if not rows or data["page"]["num"] != page or data["page"]["total"] != meta["total"]:
            raise ValueError("系列分页中断或总数变化")
        videos.extend(v["bvid"] for v in rows)
        page += 1
    if len(videos) != meta["total"] or len(set(videos)) != len(videos):
        raise ValueError("系列成员重复或数量不符")
    return dict(type="series", id=meta["series_id"], title=meta["name"], videos=videos)


def refresh(root, mid):
    manifest = root / "_snapshot.json"
    previous = digest(manifest) if manifest.exists() else None
    documents = {}
    page = 1
    total = None
    while True:
        data = fetch("/x/polymer/web-space/seasons_series_list", mid=mid, page_num=page, page_size=20)["items_lists"]
        count = data["page"]["total"]
        if data["page"]["page_num"] != page or total not in (None, count):
            raise ValueError("栏目目录分页发生变化")
        total = count
        before = len(documents)
        for field, load in (("seasons_list", season), ("series_list", series)):
            for row in data[field]:
                if int(row["meta"]["mid"]) != mid:
                    raise ValueError("栏目作者不符")
                doc = load(row, mid)
                name = f"{doc['type']}-{doc['id']}.json"
                if name in documents:
                    raise ValueError("栏目重复")
                for section in doc.get("sections", [doc]):
                    if not all(re.fullmatch(r"BV[a-zA-Z0-9]{10}", bv) for bv in section["videos"]):
                        raise ValueError(f"{name} 含无效 BV")
                documents[name] = doc
        if len(documents) == total:
            break
        if len(documents) > total or len(documents) == before:
            raise ValueError("栏目目录数量不符")
        page += 1
    with write_lock():
        if previous != (digest(manifest) if manifest.exists() else None):
            raise ValueError("已有其他刷新提交，请重新读取")
        files = {}
        for name, doc in documents.items():
            save(root / name, doc)
            files[name] = digest(root / name)
        save(manifest, dict(schema_version=1, mid=mid, snapshot_at=now(), complete=True, files=files))


def lookup(root, mid, bv):
    manifest = root / "_snapshot.json"
    if not manifest.exists():
        return dict(status="归属未知", items=[])
    snapshot = read_json(manifest)
    if snapshot["mid"] != mid:
        raise ValueError("快照作者不符")
    items = []
    complete = snapshot["complete"]
    for name, expected in snapshot["files"].items():
        path = root / name
        if not path.is_file() or digest(path) != expected:
            complete = False
            continue
        doc = read_json(path)
        base = {k: doc[k] for k in ("type", "id", "title")}
        if bv is None:
            items.append(base)
            continue
        for group in doc.get("sections", [doc]):
            if bv in group["videos"]:
                items.append(dict(**base, section=group["title"] if "sections" in doc else None))
    status = ("已归类" if items else "未归类" if complete else "归属未知") if bv else "栏目目录"
    return dict(snapshot_at=snapshot["snapshot_at"], complete=complete, status=status, items=items)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("slug")
    option = parser.add_mutually_exclusive_group()
    option.add_argument("--refresh", action="store_true")
    option.add_argument("--bv")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9_]*", args.slug):
        parser.error("作者目录名无效")
    home = Path("data") / args.slug / "bilibili"
    mid = int(read_json(home / "submissions.json")["mid"])
    root = home / "collections"
    if args.refresh:
        refresh(root, mid)
    with write_lock():
        print(json.dumps(lookup(root, mid, args.bv), ensure_ascii=False))
