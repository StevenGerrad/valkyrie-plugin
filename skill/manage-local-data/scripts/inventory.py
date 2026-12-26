"""统一盘点本地视频字幕四层数据覆盖率，并支持导出单阶段冻结批次清单。"""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from core.file import atomic, read_json


def _parse_range(raw: str | None) -> tuple[int, int] | None:
    """解析 `START-END` 期数范围字符串。"""
    if not raw:
        return None
    parts = raw.split("-", 1)
    if len(parts) != 2:
        raise ValueError(f"无效的期数范围格式：{raw}，应为 START-END")
    start, end = int(parts[0]), int(parts[1])
    if start < 1 or end < start:
        raise ValueError(f"无效的期数范围：{start}-{end}")
    return start, end


def _is_latest_processed(path: Path) -> bool:
    """判断是否为含 `review_issues` 字段的最新版加工稿。"""
    if not path.exists():
        return False
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return isinstance(obj, dict) and "review_issues" in obj and isinstance(obj.get("sections"), list)
    except Exception:
        return False


def _inspect_scenario(path: Path) -> tuple[bool, int, int, int, str | None]:
    """核验场景稿是否为四字段最新版，并返回 `(有效, 块数, 字数, 最大秒数, sha256)`。"""
    if not path.exists():
        return False, 0, 0, 0, None
    try:
        raw_bytes = path.read_bytes()
        obj = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(obj, list) or not obj:
            return False, 0, 0, 0, None
        first = obj[0]
        if not isinstance(first, dict) or not {"key", "start_time", "end_time", "text"}.issubset(first.keys()):
            return False, 0, 0, 0, None
        chars = sum(len(str(c.get("text", ""))) for c in obj if isinstance(c, dict))
        dur = int(round(max((float(c.get("end_time", 0)) for c in obj if isinstance(c, dict)), default=0)))
        sha = hashlib.sha256(raw_bytes).hexdigest()
        return True, len(obj), chars, dur, sha
    except Exception:
        return False, 0, 0, 0, None


def _inspect_dataset(path: Path, expected_sc_sha: str | None) -> tuple[bool, int]:
    """核验正式数据集是否存在、格式合规且与当前场景稿摘要匹配，返回 `(有效, 样本数)`。"""
    if not path.exists() or not expected_sc_sha:
        return False, 0
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(obj, dict):
            return False, 0
        if obj.get("schema_version") != 1:
            return False, 0
        if obj.get("scenario_sha256") != expected_sc_sha:
            return False, 0
        samples = obj.get("samples")
        if not isinstance(samples, list):
            return False, 0
        return True, len(samples)
    except Exception:
        return False, 0


def scan_inventory(
    root: Path, avatar_id: int, *, dataset_id: str | None = None
) -> list[dict[str, Any]]:
    """按投稿时间正序、分 P 升序扫描指定博主的 B 站视频字幕四层状态（可选附带 `dataset/<slug>/<dataset_id>/` 状态）。"""
    avatar_data = read_json(root / "data/avatar.json")
    rec = avatar_data["records"].get(str(avatar_id))
    if not rec:
        raise ValueError(f"未在 data/avatar.json 中找到 avatar_id={avatar_id}")
    slug = rec["slug"]

    sub_file = root / f"data/{slug}/bilibili/video_subtitle/submissions.json"
    mat_file = root / f"data/{slug}/bilibili/material.json"
    subs_data = read_json(sub_file)
    mat_data = read_json(mat_file)

    mat_map: dict[tuple[str, str], str] = {}
    for mid, mrec in mat_data.get("records", {}).items():
        if mrec.get("content_type") == "subtitle":
            mat_map[(str(mrec.get("source_key")), str(mrec.get("cid")))] = str(mid)

    submissions = list(reversed(subs_data.get("submissions", [])))
    rows: list[dict[str, Any]] = []
    ep = 0
    for s in submissions:
        bvid = str(s.get("bvid"))
        title = str(s.get("title", ""))
        pub_raw = str(s.get("published_at") or "")
        pub_date = pub_raw[:10] if len(pub_raw) >= 10 else pub_raw
        pages = sorted(s.get("pages", []), key=lambda p: p.get("page", 0))
        for p in pages:
            ep += 1
            cid = str(p.get("cid"))
            proc_meta = p.get("processing") or {}
            is_skipped = proc_meta.get("status") == "skipped"
            skip_reason = proc_meta.get("reason") if is_skipped else None

            mdir = root / f"data/{slug}/bilibili/video_subtitle/materials/{bvid}/{cid}"
            raw_path = mdir / "raw.srt"
            pf_path = mdir / "processed.json"
            sc_path = mdir / "chunk_by_scenario.json"
            ds_path = mdir / "dataset.json"
            ds_v2_path = (
                root / f"dataset/{slug}/{dataset_id}/{bvid}/{cid}/dataset.json"
                if dataset_id
                else None
            )

            if is_skipped:
                rows.append({
                    "ep": ep,
                    "bv": bvid,
                    "cid": cid,
                    "mid": mat_map.get((bvid, cid)),
                    "title": title,
                    "published_at": pub_date,
                    "dur": int(p.get("duration_seconds") or 0),
                    "skipped": True,
                    "skip_reason": skip_reason,
                    "has_raw": False,
                    "has_processed": False,
                    "has_scenario": False,
                    "has_dataset": False,
                    "samples": 0,
                    "has_dataset_v2": False,
                    "samples_v2": 0,
                    "chunks": 0,
                    "chars": 0,
                    "sc_sha256": None,
                    "pf_path": pf_path,
                    "sc_path": sc_path,
                    "ds_path": ds_path,
                    "ds_v2_path": ds_v2_path,
                })
                continue

            has_raw = raw_path.exists()
            has_processed = _is_latest_processed(pf_path)
            has_scenario, chunks, chars, sc_dur, sc_sha = _inspect_scenario(sc_path)
            dur = sc_dur if sc_dur > 0 else int(p.get("duration_seconds") or 0)
            has_dataset, sample_cnt = _inspect_dataset(ds_path, sc_sha)
            has_dataset_v2, sample_cnt_v2 = (
                _inspect_dataset(ds_v2_path, sc_sha) if ds_v2_path is not None else (False, 0)
            )

            rows.append({
                "ep": ep,
                "bv": bvid,
                "cid": cid,
                "mid": mat_map.get((bvid, cid)),
                "title": title,
                "published_at": pub_date,
                "dur": dur,
                "skipped": False,
                "skip_reason": None,
                "has_raw": has_raw,
                "has_processed": has_processed,
                "has_scenario": has_scenario,
                "has_dataset": has_dataset,
                "samples": sample_cnt,
                "has_dataset_v2": has_dataset_v2,
                "samples_v2": sample_cnt_v2,
                "chunks": chunks,
                "chars": chars,
                "sc_sha256": sc_sha,
                "pf_path": pf_path,
                "sc_path": sc_path,
                "ds_path": ds_path,
                "ds_v2_path": ds_v2_path,
            })
    return rows


def print_inventory_report(
    rows: list[dict[str, Any]],
    bucket_size: int,
    ep_range: tuple[int, int] | None,
    *,
    dataset_id: str | None = None,
) -> None:
    """按区间打印盘点汇总与 Markdown 覆盖率表格。"""
    filtered = [
        r for r in rows if not ep_range or (ep_range[0] <= r["ep"] <= ep_range[1])
    ]
    if not filtered:
        print("指定范围内无分 P 记录。")
        return

    skipped_cnt = sum(1 for r in filtered if r["skipped"])
    active = [r for r in filtered if not r["skipped"]]
    n_act = len(active)
    raw_cnt = sum(1 for r in active if r["has_raw"])
    pf_cnt = sum(1 for r in active if r["has_processed"])
    sc_cnt = sum(1 for r in active if r["has_scenario"])
    ds_cnt = sum(1 for r in active if r["has_dataset"])
    tot_samples = sum(r["samples"] for r in active)
    ds_v2_cnt = sum(1 for r in active if r["has_dataset_v2"])
    tot_samples_v2 = sum(r["samples_v2"] for r in active)
    skip_reasons = Counter(r["skip_reason"] for r in filtered if r["skipped"])

    print(
        f"总分P: {len(filtered)} | 已跳过: {skipped_cnt} {dict(skip_reasons)} | 有效分P: {n_act}"
    )
    if n_act:
        summary_line = (
            f"原稿: {raw_cnt}/{n_act} ({raw_cnt/n_act*100:.1f}%) | "
            f"最新加工稿: {pf_cnt}/{n_act} ({pf_cnt/n_act*100:.1f}%) | "
            f"最新场景稿: {sc_cnt}/{n_act} ({sc_cnt/n_act*100:.1f}%) | "
            f"正式数据集(v1): {ds_cnt}/{n_act} ({ds_cnt/n_act*100:.1f}%) | v1题数: {tot_samples}"
        )
        if dataset_id:
            summary_line += (
                f" | {dataset_id}: {ds_v2_cnt}/{n_act} ({ds_v2_cnt/n_act*100:.1f}%) | "
                f"v2题数: {tot_samples_v2}"
            )
        print(summary_line)

    if dataset_id:
        print(f"\n| 期数区间 | 有效数 | 跳过 | 原稿 | 最新加工稿 | 最新场景稿 | v1数据集 | {dataset_id} | v2题数 |")
        print("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    else:
        print("\n| 期数区间 | 有效数 | 跳过 | 原稿 | 最新加工稿 | 最新场景稿 | 正式数据集 | 题数 |")
        print("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    min_ep = filtered[0]["ep"]
    max_ep = filtered[-1]["ep"]
    start_bucket = ((min_ep - 1) // bucket_size) * bucket_size + 1
    for b_start in range(start_bucket, max_ep + 1, bucket_size):
        b_end = b_start + bucket_size - 1
        sub = [r for r in filtered if b_start <= r["ep"] <= b_end]
        if not sub:
            continue
        s_skip = sum(1 for r in sub if r["skipped"])
        s_act = [r for r in sub if not r["skipped"]]
        na = len(s_act)
        r_c = sum(1 for r in s_act if r["has_raw"])
        p_c = sum(1 for r in s_act if r["has_processed"])
        c_c = sum(1 for r in s_act if r["has_scenario"])
        d_c = sum(1 for r in s_act if r["has_dataset"])
        q_c = sum(r["samples"] for r in s_act)
        if dataset_id:
            d2_c = sum(1 for r in s_act if r["has_dataset_v2"])
            q2_c = sum(r["samples_v2"] for r in s_act)
            print(
                f"| {b_start}-{b_end} | {na} | {s_skip} | {r_c} | {p_c} | {c_c} | {d_c} | {d2_c} | {q2_c} |"
            )
        else:
            print(
                f"| {b_start}-{b_end} | {na} | {s_skip} | {r_c} | {p_c} | {c_c} | {d_c} | {q_c} |"
            )


def export_manifest(
    root: Path,
    rows: list[dict[str, Any]],
    out_path: Path,
    stage: str,
    batch_id: str,
    limit: int,
    ep_range: tuple[int, int] | None,
    *,
    dataset_id: str | None = None,
) -> None:
    """筛选靠前的就绪待做分 P，按时长降序冻结导出单阶段批次 manifest.json。"""
    candidates = []
    for r in rows:
        if r["skipped"]:
            continue
        if ep_range and not (ep_range[0] <= r["ep"] <= ep_range[1]):
            continue
        if stage == "processed":
            ready = r["has_raw"] and not r["has_processed"]
            target_name = "processed.json"
        elif stage == "scenario":
            ready = r["has_processed"] and not r["has_scenario"]
            target_name = "chunk_by_scenario.json"
        elif stage == "dataset":
            ready = r["has_scenario"] and not r["has_dataset"]
            target_name = "dataset.json"
        elif stage == "dataset_v2":
            ready = r["has_scenario"] and not r["has_dataset_v2"]
            target_name = "dataset.json"
        else:
            raise ValueError(f"不支持的 stage：{stage}")

        if ready:
            cand_path = root / f".tmp/{batch_id}/{r['bv']}-{r['cid']}/{target_name}"
            task = {
                "ep": r["ep"],
                "bv": r["bv"],
                "cid": r["cid"],
                "mid": r["mid"],
                "title": r["title"],
                "published_at": r["published_at"],
                "dur": r["dur"],
                "chunks": r["chunks"],
                "chars": r["chars"],
                "pf_path": str(r["pf_path"]).replace("\\", "/"),
                "sc_path": str(r["sc_path"]).replace("\\", "/"),
                "ds_path": str(r["ds_path"]).replace("\\", "/"),
                "sc_sha256": r["sc_sha256"],
                "cand_path": str(cand_path).replace("\\", "/"),
                "status": "pending",
            }
            if stage == "dataset_v2" and r["ds_v2_path"] is not None:
                task["dataset_id"] = dataset_id or "dataset_v2"
                task["ds_v2_path"] = str(r["ds_v2_path"]).replace("\\", "/")
            candidates.append(task)
        if len(candidates) >= limit:
            break

    # 混长批次按时长降序入队，避免长稿最后触发拖长尾延迟
    candidates.sort(key=lambda t: (-t["dur"], t["ep"]))
    manifest: dict[str, Any] = {
        "batch_id": batch_id,
        "stage": stage,
        "total_tasks": len(candidates),
        "tasks": candidates,
    }
    if stage == "dataset_v2":
        manifest["dataset_id"] = dataset_id or "dataset_v2"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    atomic(out_path, json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
    print(f"已冻结导出 {len(candidates)} 项（stage={stage}，按时长降序）-> {out_path}")
    for idx, t in enumerate(candidates, 1):
        m, s = divmod(t["dur"], 60)
        print(
            f"{idx:2d}. ep={t['ep']} {t['published_at']} {t['bv']}-{t['cid']} "
            f"{m:2d}m{s:02d}s chunks={t['chunks']:2d} chars={t['chars']:5d}"
        )


def main() -> None:
    """盘点本地字幕四层覆盖率或导出单阶段冻结批次清单。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--avatar-id", type=int, default=1, help="博主 avatar_id，默认 1")
    parser.add_argument("--bucket-size", type=int, default=100, help="区间统计步长，默认 100")
    parser.add_argument("--range", dest="ep_range", help="限定期数区间，如 1-900")
    parser.add_argument("--export-manifest", type=Path, help="导出单阶段冻结 manifest.json 路径")
    parser.add_argument(
        "--stage",
        choices=("processed", "scenario", "dataset", "dataset_v2"),
        default="dataset",
        help="盘点或导出清单的目标阶段",
    )
    parser.add_argument(
        "--dataset-id",
        help="配合 --stage dataset_v2 使用的目标数据集 ID（默认 dataset_v2）",
    )
    parser.add_argument("--batch-id", help="导出清单时的批次 ID")
    parser.add_argument("--limit", type=int, default=30, help="导出任务数量上限，默认 30")
    args = parser.parse_args()

    dataset_id = args.dataset_id or ("dataset_v2" if args.stage == "dataset_v2" else None)
    root = Path.cwd()
    ep_range = _parse_range(args.ep_range)
    rows = scan_inventory(root, args.avatar_id, dataset_id=dataset_id)
    if args.export_manifest:
        if not args.batch_id:
            parser.error("使用 --export-manifest 时必须指定 --batch-id")
        export_manifest(
            root,
            rows,
            args.export_manifest,
            args.stage,
            args.batch_id,
            args.limit,
            ep_range,
            dataset_id=dataset_id,
        )
    else:
        print_inventory_report(rows, args.bucket_size, ep_range, dataset_id=dataset_id)


if __name__ == "__main__":
    main()
