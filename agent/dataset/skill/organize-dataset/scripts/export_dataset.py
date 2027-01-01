"""从本地 data/ 按自定义系列导出冻结的训练与评测数据集快照至 dataset/。"""

import argparse
import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.file import atomic, read_json


def _sha256_bytes(data: bytes) -> str:
    """计算字节串的小写十六进制 SHA-256。"""
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    """计算文件完整字节的小写十六进制 SHA-256。"""
    return _sha256_bytes(path.read_bytes())


def _load_source_items(
    root: Path, avatar_id: int, series_id: str
) -> tuple[str, list[dict[str, Any]]]:
    """按视频发布时间正序、分 P 升序展开指定自定义系列的全部有效视频项。

    :param root: 工作区根目录。
    :param avatar_id: 博主全局 ID。
    :param series_id: 自定义系列 ID（如 `custom-training`）。
    :returns: `(slug, items)` 元组。
    :raises ValueError: 找不到博主、系列文件或存在缺失源文件的条目。
    """
    avatar_data = read_json(root / "data/avatar.json")
    rec = avatar_data["records"].get(str(avatar_id))
    if not rec:
        raise ValueError(f"未在 data/avatar.json 中找到 avatar_id={avatar_id}")
    slug = str(rec["slug"])

    channel = root / f"data/{slug}/bilibili"
    base = channel / "video_subtitle"
    series_path = base / f"custom_collections/{series_id}.json"
    if not series_path.exists():
        raise ValueError(f"自定义系列文件不存在：{series_path}")

    series_doc = read_json(series_path)
    target_bvs = set(series_doc.get("videos", []))

    mat_data = read_json(channel / "material.json")
    mat_map: dict[tuple[str, str], int] = {}
    for mid, mrec in mat_data.get("records", {}).items():
        if mrec.get("content_type") == "subtitle":
            mat_map[(str(mrec.get("source_key")), str(mrec.get("cid")))] = int(mid)

    subs_asc = list(reversed(read_json(base / "submissions.json").get("submissions", [])))
    items: list[dict[str, Any]] = []
    ep = 0
    seq = 0
    for s in subs_asc:
        bvid = str(s["bvid"])
        title = str(s.get("title", ""))
        published_at = str(s.get("published_at") or "")
        pages = sorted(s.get("pages", []), key=lambda p: p.get("page", 0))
        for p in pages:
            ep += 1
            if bvid not in target_bvs:
                continue
            cid = str(p["cid"])
            mdir = base / f"materials/{bvid}/{cid}"
            sc_src = mdir / "chunk_by_scenario.json"
            ds_src = mdir / "dataset.json"
            if not sc_src.exists() or not ds_src.exists():
                raise ValueError(f"ep={ep} {bvid}/{cid} 缺少场景稿或数据集文件")

            sc_bytes = sc_src.read_bytes()
            ds_bytes = ds_src.read_bytes()
            sc_sha = _sha256_bytes(sc_bytes)
            ds_sha = _sha256_bytes(ds_bytes)
            sc_obj = json.loads(sc_bytes.decode("utf-8"))
            ds_obj = json.loads(ds_bytes.decode("utf-8"))
            if ds_obj.get("scenario_sha256") != sc_sha:
                raise ValueError(f"ep={ep} {bvid}/{cid} 的 dataset.json 与当前场景稿哈希不匹配")

            seq += 1
            char_count = sum(len(str(c.get("text", ""))) for c in sc_obj)
            question_count = len(ds_obj.get("samples", []))
            items.append({
                "seq": seq,
                "ep": ep,
                "bvid": bvid,
                "cid": cid,
                "material_id": mat_map.get((bvid, cid)),
                "title": title,
                "published_at": published_at,
                "char_count": char_count,
                "question_count": question_count,
                "sc_src": sc_src,
                "ds_src": ds_src,
                "scenario_sha256": sc_sha,
                "dataset_sha256": ds_sha,
            })

    found_bvs = {it["bvid"] for it in items}
    missing_bvs = target_bvs - found_bvs
    if missing_bvs:
        raise ValueError(f"系列中存在 submissions.json 未收录的 BV：{sorted(missing_bvs)[:5]}")
    return slug, items


def _partition_steps(
    src_items: list[dict[str, Any]],
    *,
    q_max: int = 25,
    c_max: int = 30000,
    n_max: int = 6,
    slack: float = 1.25,
) -> list[dict[str, Any]]:
    """按实质问题数与场景稿字数双阈值连续切分训练步，并吸纳 0 题期与平滑孤儿微步。

    :param src_items: 按发布时间正序展平的源条目列表。
    :param q_max: 单步实质问题数软上限。
    :param c_max: 单步场景稿字数软上限。
    :param n_max: 单步合并视频数软上限。
    :param slack: 吸纳 0 题期及孤儿微步时的弹性倍率。
    :returns: 不含派生统计修饰字段的 `steps` 列表。
    """
    groups: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for item in src_items:
        if not cur:
            cur = [item]
            continue
        cur_q = sum(x["question_count"] for x in cur)
        cur_c = sum(x["char_count"] for x in cur)
        if cur_q == 0 and cur_c + item["char_count"] <= int(c_max * slack):
            cur.append(item)
        elif (
            item["question_count"] == 0
            and cur_c + item["char_count"] <= int(c_max * slack)
            and len(cur) < n_max + 2
        ):
            cur.append(item)
        elif (
            cur_q + item["question_count"] > q_max
            or cur_c + item["char_count"] > c_max
            or len(cur) >= n_max
        ):
            groups.append(cur)
            cur = [item]
        else:
            cur.append(item)
    if cur:
        groups.append(cur)

    # 第二遍：平滑极小的孤儿微步（< 8 题且 < 10000 字）
    smoothed: list[list[dict[str, Any]]] = []
    i = 0
    while i < len(groups):
        grp = groups[i]
        gq = sum(x["question_count"] for x in grp)
        gc = sum(x["char_count"] for x in grp)
        if gq < 8 and gc < 10000:
            if (
                smoothed
                and sum(x["question_count"] for x in smoothed[-1]) + gq <= int(q_max * slack)
                and sum(x["char_count"] for x in smoothed[-1]) + gc <= int(c_max * slack)
            ):
                smoothed[-1].extend(grp)
                i += 1
                continue
            if (
                i + 1 < len(groups)
                and sum(x["question_count"] for x in groups[i + 1]) + gq <= int(q_max * slack)
                and sum(x["char_count"] for x in groups[i + 1]) + gc <= int(c_max * slack)
            ):
                groups[i + 1] = grp + groups[i + 1]
                i += 1
                continue
        smoothed.append(grp)
        i += 1

    steps: list[dict[str, Any]] = []
    for idx, grp in enumerate(smoothed, 1):
        seqs = [x["seq"] for x in grp]
        videos = [{"bvid": x["bvid"], "cid": x["cid"]} for x in grp]
        steps.append({
            "step": idx,
            "start_seq": seqs[0],
            "end_seq": seqs[-1],
            "seqs": seqs,
            "videos": videos,
            "published_from": grp[0]["published_at"],
            "published_to": grp[-1]["published_at"],
        })
    return steps


def _validate_steps(items: list[dict[str, Any]], steps: list[dict[str, Any]]) -> None:
    """强校验 steps 与 items 的连续性及 (seq, bvid, cid) 双重身份一致性。

    :param items: 数据集索引中的 items 列表。
    :param steps: 数据集索引中的 steps 列表。
    :raises AssertionError: 步序断号、区间错位或 (bvid, cid) 不匹配。
    """
    assert steps, "steps 不能为空"
    flattened_seqs: list[int] = []
    for expected_step, st in enumerate(steps, 1):
        assert st["step"] == expected_step, f"step 序号不连续：期望 {expected_step}，实际 {st['step']}"
        seqs = st["seqs"]
        videos = st["videos"]
        assert seqs and len(seqs) == len(videos), f"step={expected_step} 的 seqs 与 videos 长度不一致"
        assert st["start_seq"] == seqs[0] and st["end_seq"] == seqs[-1], (
            f"step={expected_step} 的 start_seq/end_seq 与 seqs 首尾不一致"
        )
        for seq_no, vref in zip(seqs, videos):
            item = items[seq_no - 1]
            assert item["seq"] == seq_no, f"step={expected_step} seq={seq_no} 错位"
            assert vref["bvid"] == item["bvid"] and vref["cid"] == item["cid"], (
                f"step={expected_step} seq={seq_no} 的 (bvid, cid) 不匹配："
                f"{vref} != ({item['bvid']}, {item['cid']})"
            )
        assert st["published_from"] == items[seqs[0] - 1]["published_at"], (
            f"step={expected_step} published_from 不匹配"
        )
        assert st["published_to"] == items[seqs[-1] - 1]["published_at"], (
            f"step={expected_step} published_to 不匹配"
        )
        flattened_seqs.extend(seqs)
    assert flattened_seqs == list(range(1, len(items) + 1)), "steps 展平后未严格覆盖 1..N 全部 seq"


def export_dataset(
    root: Path,
    avatar_id: int,
    series_id: str,
    dataset_id: str,
    title: str,
    *,
    force: bool = False,
) -> Path:
    """物理拷贝场景稿与数据集文件，生成冻结数据集索引并全量读回校验。

    :param root: 工作区根目录。
    :param avatar_id: 博主全局 ID。
    :param series_id: 来源自定义系列 ID。
    :param dataset_id: 目标数据集 ID（如 `common_dataset`）。
    :param title: 数据集显示标题。
    :param force: 是否允许覆盖已存在的目标数据集。
    :returns: 生成的索引 JSON 路径。
    """
    slug, src_items = _load_source_items(root, avatar_id, series_id)
    avatar_dir = root / f"dataset/{slug}"
    index_path = avatar_dir / f"{dataset_id}.json"
    content_dir = avatar_dir / dataset_id

    if (index_path.exists() or content_dir.exists()) and not force:
        raise FileExistsError(
            f"目标数据集已存在（{index_path} 或 {content_dir}），如需覆盖请显式传入 --force"
        )

    if force and content_dir.exists():
        shutil.rmtree(content_dir)

    index_items: list[dict[str, Any]] = []
    for it in src_items:
        rel_dir = f"{dataset_id}/{it['bvid']}/{it['cid']}"
        dst_dir = avatar_dir / rel_dir
        dst_dir.mkdir(parents=True, exist_ok=True)
        sc_dst = dst_dir / "chunk_by_scenario.json"
        ds_dst = dst_dir / "dataset.json"
        shutil.copy2(it["sc_src"], sc_dst)
        shutil.copy2(it["ds_src"], ds_dst)

        index_items.append({
            "seq": it["seq"],
            "ep": it["ep"],
            "bvid": it["bvid"],
            "cid": it["cid"],
            "material_id": it["material_id"],
            "title": it["title"],
            "published_at": it["published_at"],
            "scenario_file": f"{rel_dir}/chunk_by_scenario.json",
            "scenario_sha256": it["scenario_sha256"],
            "dataset_file": f"{rel_dir}/dataset.json",
            "dataset_sha256": it["dataset_sha256"],
        })

    steps = _partition_steps(src_items)
    _validate_steps(index_items, steps)

    doc = {
        "schema_version": 1,
        "dataset_id": dataset_id,
        "title": title,
        "avatar_id": avatar_id,
        "slug": slug,
        "source_channel": "bilibili",
        "source_series": series_id,
        "order": "published_at_asc",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "items": index_items,
        "steps": steps,
    }
    payload = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    avatar_dir.mkdir(parents=True, exist_ok=True)
    atomic(index_path, payload)

    # 全量读回校验所有拷贝文件的字节 SHA-256 及 steps 双重身份对齐
    rb = read_json(index_path)
    assert len(rb["items"]) == len(index_items), "索引条目数读回不一致"
    _validate_steps(rb["items"], rb["steps"])
    for row in rb["items"]:
        sc_p = avatar_dir / row["scenario_file"]
        ds_p = avatar_dir / row["dataset_file"]
        assert _sha256_file(sc_p) == row["scenario_sha256"], f"场景稿读回哈希不匹配：{sc_p}"
        assert _sha256_file(ds_p) == row["dataset_sha256"], f"数据集读回哈希不匹配：{ds_p}"
        ds_parsed = json.loads(ds_p.read_text(encoding="utf-8"))
        assert ds_parsed["scenario_sha256"] == row["scenario_sha256"], f"内部场景摘要不匹配：{ds_p}"

    print(
        f"导出并全量读回校验通过：{index_path} | "
        f"items={len(rb['items'])} | steps={len(rb['steps'])} | files={len(rb['items']) * 2}"
    )
    return index_path


def validate_steps_only(root: Path, avatar_id: int, dataset_id: str) -> None:
    """只读校验已有冻结数据集索引中的 steps 连续性与 (seq, bvid, cid) 一致性。"""
    avatar_data = read_json(root / "data/avatar.json")
    rec = avatar_data["records"].get(str(avatar_id))
    if not rec:
        raise ValueError(f"未在 data/avatar.json 中找到 avatar_id={avatar_id}")
    slug = str(rec["slug"])
    index_path = root / f"dataset/{slug}/{dataset_id}.json"
    if not index_path.exists():
        raise FileNotFoundError(f"冻结数据集索引不存在：{index_path}")
    doc = read_json(index_path)
    _validate_steps(doc["items"], doc["steps"])
    print(f"steps 校验通过：{index_path} | items={len(doc['items'])} | steps={len(doc['steps'])}")


def diff_dataset(root: Path, avatar_id: int, series_id: str, dataset_id: str) -> None:
    """只读对比当前 data/ 上游系列与已有冻结数据集之间的增删与内容哈希差异。"""
    slug, src_items = _load_source_items(root, avatar_id, series_id)
    index_path = root / f"dataset/{slug}/{dataset_id}.json"
    if not index_path.exists():
        raise FileNotFoundError(f"冻结数据集索引不存在：{index_path}")
    frozen = read_json(index_path)
    frozen_map = {(r["bvid"], r["cid"]): r for r in frozen["items"]}
    src_map = {(r["bvid"], r["cid"]): r for r in src_items}

    added = [k for k in src_map if k not in frozen_map]
    removed = [k for k in frozen_map if k not in src_map]
    sc_changed = [
        k for k in src_map
        if k in frozen_map and src_map[k]["scenario_sha256"] != frozen_map[k]["scenario_sha256"]
    ]
    ds_changed = [
        k for k in src_map
        if k in frozen_map and src_map[k]["dataset_sha256"] != frozen_map[k]["dataset_sha256"]
    ]
    print(
        f"DIFF {dataset_id} vs {series_id}: "
        f"added={len(added)} removed={len(removed)} "
        f"scenario_changed={len(sc_changed)} dataset_changed={len(ds_changed)}"
    )


def main() -> None:
    """导出或比对冻结的训练与评测数据集快照。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--avatar-id", type=int, default=1, help="博主全局 ID，默认 1")
    parser.add_argument("--series", default="custom-training", help="来源自定义系列 ID，默认 custom-training")
    parser.add_argument("--dataset-id", default="common_dataset", help="目标数据集 ID，默认 common_dataset")
    parser.add_argument("--title", default="通用训练与评测数据集（非娱乐全量）", help="数据集标题")
    parser.add_argument("--force", action="store_true", help="允许覆盖已存在的目标数据集")
    parser.add_argument("--diff", action="store_true", help="只读对比 data/ 与已冻结数据集的差异")
    parser.add_argument("--validate-steps", action="store_true", help="只读校验已有数据集的 steps 划分")
    args = parser.parse_args()

    root = Path.cwd()
    if args.diff:
        diff_dataset(root, args.avatar_id, args.series, args.dataset_id)
    elif args.validate_steps:
        validate_steps_only(root, args.avatar_id, args.dataset_id)
    else:
        export_dataset(
            root, args.avatar_id, args.series, args.dataset_id, args.title, force=args.force
        )


if __name__ == "__main__":
    main()
