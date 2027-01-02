"""扫描 `dataset/<slug>/<dataset_id>/` 已发布单期文件，装配全局冻结索引 `dataset/<slug>/<dataset_id>.json`。"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from core.file import ReentrantFileLock, atomic, contained_path, read_json


#: 合法的冻结数据集标识正则，与 `LocalFrozenDatasetRepository` 保持一致。
DATASET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")

#: 防御、克制或负向决策语义关键词（用于导出时打印多空极性均衡审计摘要，不持久化派生字段）。
_DEFENSIVE_POLARITY_RE = re.compile(
    r"(不建议|不宜|观望|暂避|回避|规避|放弃|不碰|否决|谨慎|风险|高估|止损|减仓|止盈|清仓|卖出|落袋|留.{0,4}后手|分批|轻仓|小仓)"
)


def _sha256_bytes(data: bytes) -> str:
    """计算字节串的小写十六进制 SHA-256 摘要。

    :param data: 原始字节串。
    :returns: 64 位小写十六进制哈希。
    """
    return hashlib.sha256(data).hexdigest()


def _load_v2_items(
    root: Path,
    avatar_id: int,
    series_id: str,
    dataset_id: str,
    *,
    allow_partial: bool = False,
) -> tuple[str, list[dict[str, Any]], int]:
    """按投稿发布时间正序扫描 `dataset/<slug>/<dataset_id>/` 中已发布的单期文件。

    :param root: 工作区根目录。
    :param avatar_id: 博主全局 ID。
    :param series_id: 自定义系列 ID（如 `custom-training`）。
    :param dataset_id: 目标数据集目录名（如 `dataset_v2`）。
    :param allow_partial: 为 `True` 时允许仅装配目前已生成发布的分 P（试点模式）。
    :returns: `(slug, 已就绪条目列表, 系列内有效总分 P 数)`。
    :raises ValueError: 找不到博主、系列文件、哈希不匹配或在全量模式下存在缺失分 P。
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

    dataset_root = (root / "dataset").resolve()
    raw_subs = list(reversed(read_json(base / "submissions.json").get("submissions", [])))
    # 显式按 (发布时间升序, 原序列顺序, bvid) 稳定排序，确保生成的 seq 100% 单调非递减
    subs_asc = sorted(
        enumerate(raw_subs),
        key=lambda pair: (
            datetime.fromisoformat(str(pair[1].get("published_at") or "1970-01-01T00:00:00+00:00")),
            pair[0],
            str(pair[1].get("bvid") or ""),
        ),
    )
    subs_asc = [item for _, item in subs_asc]

    items: list[dict[str, Any]] = []
    found_bvs: set[str] = set()
    missing_items: list[str] = []
    ep = 0
    seq = 0
    total_series_active = 0

    for s in subs_asc:
        bvid = str(s["bvid"])
        title = str(s.get("title", ""))
        published_at = str(s.get("published_at") or "")
        pages = sorted(s.get("pages", []), key=lambda p: p.get("page", 0))
        for p in pages:
            ep += 1
            if bvid not in target_bvs:
                continue
            found_bvs.add(bvid)
            proc_meta = p.get("processing") or {}
            if proc_meta.get("status") == "skipped":
                continue

            total_series_active += 1
            cid = str(p["cid"])
            rel_dir = f"{dataset_id}/{bvid}/{cid}"
            sc_path = contained_path(dataset_root, slug, dataset_id, bvid, cid, "chunk_by_scenario.json")
            ds_path = contained_path(dataset_root, slug, dataset_id, bvid, cid, "dataset.json")

            if not sc_path.exists() or not ds_path.exists():
                if allow_partial:
                    continue
                missing_items.append(f"ep={ep} {bvid}/{cid}")
                continue

            sc_bytes = sc_path.read_bytes()
            ds_bytes = ds_path.read_bytes()
            sc_sha = _sha256_bytes(sc_bytes)
            ds_sha = _sha256_bytes(ds_bytes)
            sc_obj = json.loads(sc_bytes.decode("utf-8"))
            ds_obj = json.loads(ds_bytes.decode("utf-8"))
            if ds_obj.get("schema_version") != 1:
                raise ValueError(f"ep={ep} {bvid}/{cid} 的 schema_version 非 1：{ds_obj.get('schema_version')}")
            if ds_obj.get("scenario_sha256") != sc_sha:
                raise ValueError(f"ep={ep} {bvid}/{cid} 的 dataset.json 与同目录场景稿哈希不匹配")

            samples = ds_obj.get("samples", [])
            defensive_cnt = sum(
                1
                for sm in samples
                if _DEFENSIVE_POLARITY_RE.search(str(sm.get("judgment", {}).get("conclusion", "")))
            )

            seq += 1
            char_count = sum(len(str(c.get("text", ""))) for c in sc_obj)
            items.append({
                "seq": seq,
                "ep": ep,
                "bvid": bvid,
                "cid": cid,
                "material_id": mat_map.get((bvid, cid)),
                "title": title,
                "published_at": published_at,
                "char_count": char_count,
                "question_count": len(samples),
                "defensive_count": defensive_cnt,
                "scenario_file": f"{rel_dir}/chunk_by_scenario.json",
                "scenario_sha256": sc_sha,
                "dataset_file": f"{rel_dir}/dataset.json",
                "dataset_sha256": ds_sha,
            })

    missing_bvs = target_bvs - found_bvs
    if missing_bvs:
        raise ValueError(f"系列中存在 submissions.json 未收录的 BV：{sorted(missing_bvs)[:5]}")
    if missing_items:
        preview = ", ".join(missing_items[:5])
        raise ValueError(
            f"全量装配失败：{dataset_id} 目录下尚缺 {len(missing_items)} 份有效分 P（如 {preview}）；"
            "若处于试点阶段请传入 --allow-partial"
        )
    if not items:
        raise ValueError(f"在 dataset/{slug}/{dataset_id}/ 下未找到任何已发布的分 P 文件")
    return slug, items, total_series_active


def _partition_steps(
    src_items: list[dict[str, Any]],
    *,
    q_max: int = 25,
    c_max: int = 30000,
    n_max: int = 6,
    slack: float = 1.25,
) -> list[dict[str, Any]]:
    """按实质问题数与场景稿字数双阈值连续切分训练步，并平滑孤儿微步（绝不注水造题）。

    :param src_items: 按发布时间正序展平的已发布条目列表。
    :param q_max: 单步实质问题数软上限。
    :param c_max: 单步场景稿字数软上限。
    :param n_max: 单步合并视频数软上限。
    :param slack: 吸纳 0 题期与孤儿微步时的弹性倍率。
    :returns: 不含派生统计字段的 `steps` 列表。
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

    # 第二遍：平滑孤儿微步（含普通短孤儿步，以及长文极少题步 < 3 题时的弹性窗口合并）
    smoothed: list[list[dict[str, Any]]] = []
    i = 0
    while i < len(groups):
        grp = groups[i]
        gq = sum(x["question_count"] for x in grp)
        gc = sum(x["char_count"] for x in grp)
        is_small_orphan = gq < 8 and gc < 10000
        is_sparse_long = gq < 3 and len(groups) > 1
        if is_small_orphan or is_sparse_long:
            char_cap = int(c_max * (1.6 if is_sparse_long else slack))
            q_cap = int(q_max * slack)
            if (
                smoothed
                and sum(x["question_count"] for x in smoothed[-1]) + gq <= q_cap
                and sum(x["char_count"] for x in smoothed[-1]) + gc <= char_cap
            ):
                smoothed[-1].extend(grp)
                i += 1
                continue
            if (
                i + 1 < len(groups)
                and sum(x["question_count"] for x in groups[i + 1]) + gq <= q_cap
                and sum(x["char_count"] for x in groups[i + 1]) + gc <= char_cap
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
    """强校验 steps 与 items 的连续性及 `(seq, bvid, cid)` 双重身份一致性。

    :param items: 数据集索引中的 items 列表。
    :param steps: 数据集索引中的 steps 列表。
    :raises AssertionError: 步序断号、区间错位或 `(bvid, cid)` 不匹配。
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
                f"step={expected_step} seq={seq_no} 的 (bvid, cid) 不匹配"
            )
        assert st["published_from"] == items[seqs[0] - 1]["published_at"]
        assert st["published_to"] == items[seqs[-1] - 1]["published_at"]
        flattened_seqs.extend(seqs)
    assert flattened_seqs == list(range(1, len(items) + 1)), "steps 展平后未严格覆盖 1..N 全部 seq"


def build_dataset_v2_index(
    root: Path,
    avatar_id: int,
    series_id: str,
    dataset_id: str = "dataset_v2",
    title: str = "判断评测数据集 v2",
    *,
    source_dir_id: str | None = None,
    q_max: int = 25,
    c_max: int = 30000,
    n_max: int = 6,
    slack: float = 1.25,
    allow_partial: bool = False,
    force: bool = False,
) -> tuple[Path, dict[str, Any]]:
    """装配全局 `dataset/<slug>/<dataset_id>.json` 并执行全量读回校验。

    :param root: 工作区根目录。
    :param avatar_id: 博主全局 ID。
    :param series_id: 来源自定义系列 ID。
    :param dataset_id: 目标数据集 ID（默认 `dataset_v2`）。
    :param title: 数据集显示标题。
    :param source_dir_id: 单期原始文件所在子目录名（为空时默认与 `dataset_id` 相同；供宏观步索引零复制复用 `dataset_v2/`）。
    :param q_max: 单步实质问题数软上限。
    :param c_max: 单步场景稿字数软上限。
    :param n_max: 单步合并视频数软上限。
    :param slack: 吸纳 0 题期与孤儿微步时的弹性倍率。
    :param allow_partial: 是否允许试点局部装配（仅纳入已发布分 P）。
    :param force: 是否允许覆盖已存在的索引文件。
    :returns: `(生成的索引路径, 运行时统计摘要字典)`。
    :raises ValueError: 参数非法或校验不通过。
    :raises FileExistsError: 索引已存在且未传 `force=True`。
    """
    if not DATASET_ID_RE.match(dataset_id):
        raise ValueError(f"非法的 dataset_id：{dataset_id}")
    effective_source_dir = source_dir_id or dataset_id
    if not DATASET_ID_RE.match(effective_source_dir):
        raise ValueError(f"非法的 source_dir_id：{effective_source_dir}")

    slug, src_items, total_series_active = _load_v2_items(
        root, avatar_id, series_id, effective_source_dir, allow_partial=allow_partial
    )
    dataset_root = (root / "dataset").resolve()
    index_path = contained_path(dataset_root, slug, f"{dataset_id}.json")
    if index_path.exists() and not force:
        raise FileExistsError(f"目标索引已存在（{index_path}），如需更新请显式传入 --force")

    index_items = [
        {
            "seq": it["seq"],
            "ep": it["ep"],
            "bvid": it["bvid"],
            "cid": it["cid"],
            "material_id": it["material_id"],
            "title": it["title"],
            "published_at": it["published_at"],
            "scenario_file": it["scenario_file"],
            "scenario_sha256": it["scenario_sha256"],
            "dataset_file": it["dataset_file"],
            "dataset_sha256": it["dataset_sha256"],
        }
        for it in src_items
    ]
    steps = _partition_steps(
        src_items, q_max=q_max, c_max=c_max, n_max=n_max, slack=slack,
    )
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

    lock = ReentrantFileLock(dataset_root / ".write.lock")
    with lock.acquire():
        payload = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        atomic(index_path, payload)
        # 读回核验索引与磁盘文件哈希严格一致
        reloaded = read_json(index_path)
        _validate_steps(reloaded["items"], reloaded["steps"])
        for row in reloaded["items"]:
            sc_p = contained_path(dataset_root, slug, *Path(row["scenario_file"]).parts)
            ds_p = contained_path(dataset_root, slug, *Path(row["dataset_file"]).parts)
            assert _sha256_bytes(sc_p.read_bytes()) == row["scenario_sha256"]
            assert _sha256_bytes(ds_p.read_bytes()) == row["dataset_sha256"]

    step_q_counts = [sum(src_items[s - 1]["question_count"] for s in st["seqs"]) for st in steps]
    total_q = sum(it["question_count"] for it in src_items)
    total_def = sum(it["defensive_count"] for it in src_items)
    summary = {
        "slug": slug,
        "dataset_id": dataset_id,
        "items": len(src_items),
        "total_series_active": total_series_active,
        "steps": len(steps),
        "total_questions": total_q,
        "defensive_questions": total_def,
        "defensive_ratio": (total_def / total_q) if total_q else 0.0,
        "min_step_questions": min(step_q_counts) if step_q_counts else 0,
        "max_step_questions": max(step_q_counts) if step_q_counts else 0,
        "partial": allow_partial,
    }
    return index_path, summary


def main() -> None:
    """解析命令行参数，装配 `dataset/<slug>/<dataset_id>.json` 并输出审计摘要。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--avatar-id", type=int, default=1, help="博主 avatar_id，默认 1")
    parser.add_argument("--series-id", default="custom-training", help="自定义系列 ID，默认 custom-training")
    parser.add_argument("--dataset-id", default=None, help="目标数据集 ID，默认 dataset_v2（--macro 时默认 dataset_v2_macro）")
    parser.add_argument("--source-dir-id", default=None, help="单期原始文件所在子目录名（为空时默认与 dataset_id 相同）")
    parser.add_argument("--title", default=None, help="数据集标题")
    parser.add_argument("--q-max", type=int, default=None, help="单步实质问题数软上限（默认 25，--macro 默认 150）")
    parser.add_argument("--c-max", type=int, default=None, help="单步场景稿字数软上限（默认 30000，--macro 默认 180000）")
    parser.add_argument("--n-max", type=int, default=None, help="单步合并视频数软上限（默认 6，--macro 默认 10）")
    parser.add_argument(
        "--macro",
        action="store_true",
        help="宏观步预设：复用 dataset_v2 单期文件生成粗粒度索引 dataset_v2_macro.json（约 9~10 期/步）",
    )
    parser.add_argument(
        "--allow-partial",
        action="store_true",
        help="允许局部试点装配（仅纳入 dataset_v2/ 下目前已生成发布的分 P）",
    )
    parser.add_argument("--force", action="store_true", help="覆盖已存在的全局索引文件")
    args = parser.parse_args()

    dataset_id = args.dataset_id or ("dataset_v2_macro" if args.macro else "dataset_v2")
    source_dir_id = args.source_dir_id or ("dataset_v2" if args.macro else dataset_id)
    title = args.title or ("判断评测数据集 v2（宏观步索引）" if args.macro else "判断评测数据集 v2")
    q_max = args.q_max if args.q_max is not None else (150 if args.macro else 25)
    c_max = args.c_max if args.c_max is not None else (180000 if args.macro else 30000)
    n_max = args.n_max if args.n_max is not None else (10 if args.macro else 6)

    try:
        index_path, summary = build_dataset_v2_index(
            Path.cwd(),
            args.avatar_id,
            args.series_id,
            dataset_id,
            title,
            source_dir_id=source_dir_id,
            q_max=q_max,
            c_max=c_max,
            n_max=n_max,
            allow_partial=args.allow_partial,
            force=args.force,
        )
        mode_tag = "局部试点" if summary["partial"] else "全量冻结"
        print(
            f"装配并读回通过（{mode_tag}）：{index_path}\n"
            f"覆盖分P：{summary['items']}/{summary['total_series_active']} | "
            f"训练步数：{summary['steps']} | 总题数：{summary['total_questions']} | "
            f"单步题数区间：[{summary['min_step_questions']}, {summary['max_step_questions']}] | "
            f"防御/负向极性初筛占比：{summary['defensive_questions']}/{summary['total_questions']} "
            f"({summary['defensive_ratio'] * 100:.1f}%)"
        )
    except (AssertionError, FileExistsError, KeyError, OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
