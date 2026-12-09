"""读取本地视频栏目，或按明确请求从 B 站刷新栏目快照。"""
import argparse
import json
import re
from pathlib import Path

from core.file import digest, now, read_json, save
from ingestion.storage.impl.local_file.workspace import bilibili_directory, workspace_path, write_lock


def refresh(root, mid):
    from integration.fetcher.bilibili.platform import fetch, season, series

    manifest = workspace_path(root, "_snapshot.json")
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
            path = workspace_path(root, name)
            save(path, doc)
            files[name] = digest(path)
        save(manifest, dict(schema_version=1, mid=mid, snapshot_at=now(), complete=True, files=files))


def lookup(root, mid, bv):
    manifest = workspace_path(root, "_snapshot.json")
    if not manifest.exists():
        return dict(status="归属未知", items=[])
    snapshot = read_json(manifest)
    if snapshot["mid"] != mid:
        raise ValueError("快照作者不符")
    items = []
    complete = snapshot["complete"]
    for name, expected in snapshot["files"].items():
        if not re.fullmatch(r"(?:season|series)-[1-9][0-9]*\.json", name):
            raise ValueError("无效栏目文件名")
        path = workspace_path(root, name)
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
    data = Path("data").resolve()
    avatars = read_json(workspace_path(data, "avatar.json"))["records"]
    matches = [int(key) for key, avatar in avatars.items() if avatar["slug"] == args.slug]
    if len(matches) != 1:
        parser.error("作者目录未唯一登记")
    avatar_id = matches[0]
    home = bilibili_directory(data, avatar_id)
    mid = int(read_json(workspace_path(home, "video_subtitle", "submissions.json"))["mid"])
    bilibili_directory(data, avatar_id, mid=mid)
    root = workspace_path(home, "video_subtitle", "collections")
    if args.refresh:
        refresh(root, mid)
    with write_lock():
        print(json.dumps(lookup(root, mid, args.bv), ensure_ascii=False))
