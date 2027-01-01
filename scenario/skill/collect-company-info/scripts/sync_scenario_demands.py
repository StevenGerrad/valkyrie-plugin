"""同步博主场景需求索引（demands/<slug>.json）与初始化既有市场覆盖水位线（coverage.json）。"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[4]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _save_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def merge_date_intervals(intervals: list[tuple[date, date]]) -> list[tuple[date, date]]:
    """合并重叠或首尾相邻（间隔 <= 1 天）的闭区间列表。"""
    if not intervals:
        return []
    ordered = sorted((min(s, e), max(s, e)) for s, e in intervals)
    merged: list[list[date]] = [[ordered[0][0], ordered[0][1]]]
    for s, e in ordered[1:]:
        if s <= merged[-1][1] + timedelta(days=1):
            if e > merged[-1][1]:
                merged[-1][1] = e
        else:
            merged.append([s, e])
    return [(a, b) for a, b in merged]


def build_attributed_windows(videos: list[dict[str, Any]], lookback_days: int) -> list[dict[str, Any]]:
    """对单家公司的提及视频列表按回溯天数求区间并集，并在每段保留触发视频反向索引。"""
    if not videos:
        return []
    raw: list[tuple[date, date, dict[str, Any]]] = []
    for v in videos:
        d = date.fromisoformat(v["published_at"])
        raw.append((d - timedelta(days=lookback_days), d, v))
    raw.sort(key=lambda x: (x[0], x[1], x[2]["bvid"], x[2]["cid"]))

    merged: list[list[Any]] = []
    for s, e, v in raw:
        if not merged or s > merged[-1][1] + timedelta(days=1):
            merged.append([s, e, [v]])
        else:
            if e > merged[-1][1]:
                merged[-1][1] = e
            merged[-1][2].append(v)

    result: list[dict[str, Any]] = []
    for s, e, vlist in merged:
        vlist.sort(key=lambda v: (v["published_at"], v["bvid"], v["page"]))
        result.append(
            {
                "start": s.isoformat(),
                "end": e.isoformat(),
                "video_count": len(vlist),
                "videos": [
                    {
                        "bvid": v["bvid"],
                        "cid": v["cid"],
                        "published_at": v["published_at"],
                        "title": v["title"],
                    }
                    for v in vlist
                ],
            }
        )
    return result


def classify_tier(mention_count: int) -> str:
    """按全量提及频次划分公司跟踪层级。"""
    if mention_count >= 10:
        return "core"
    if mention_count >= 4:
        return "active"
    if mention_count >= 2:
        return "occasional"
    return "one_off"


def _load_valid_bilibili_videos(data_bili: Path) -> dict[tuple[str, str], dict[str, Any]]:
    sub_path = data_bili / "video_subtitle" / "submissions.json"
    sub_data = json.loads(sub_path.read_text(encoding="utf-8"))
    valid: dict[tuple[str, str], dict[str, Any]] = {}
    for s in sub_data.get("submissions") or []:
        bvid = str(s["bvid"])
        pub = str(s.get("published_at") or "")[:10]
        title = str(s.get("title") or "")
        sub_skip = (s.get("processing") or {}).get("status") == "skipped"
        pages = s.get("pages") or [{"cid": s.get("cid"), "page": 1}]
        for p in pages:
            p_skip = sub_skip or ((p.get("processing") or {}).get("status") == "skipped")
            if p_skip:
                continue
            cid = str(p["cid"])
            valid[(bvid, cid)] = {
                "bvid": bvid,
                "cid": cid,
                "published_at": pub,
                "title": title,
                "page": int(p.get("page") or 1),
            }
    return valid


def sync_demands(
    *,
    workspace: Path,
    slug: str,
    company_ids: set[int] | None = None,
    core_fr_days: int = 900,
    a_bse_fr_days: int = 450,
    hkex_fr_days: int = 760,
    ann_days: int = 90,
) -> dict[str, Any]:
    """扫描指定博主全部有效场景稿，生成/更新已登记公司的 demands/<slug>.json（保留既有 manual_overrides）。"""
    workspace = workspace.resolve()
    scenario_root = workspace / "data" / "scenario"
    data_bili = workspace / "data" / slug / "bilibili"

    comp_data = json.loads((scenario_root / "companies.json").read_text(encoding="utf-8"))
    comp_records = list(comp_data["records"].values())
    comp_by_id = {int(c["company_id"]): c for c in comp_records}

    name_to_cid: dict[str, int] = {}
    for c in comp_records:
        cid = int(c["company_id"])
        name_to_cid[c["canonical_name"]] = cid
        for a in c.get("aliases") or []:
            name_to_cid[a] = cid
        for sec in c.get("securities") or []:
            for lh in sec.get("listing_history") or []:
                if lh.get("short_name"):
                    name_to_cid[lh["short_name"]] = cid

    valid_videos = _load_valid_bilibili_videos(data_bili)
    mat_root = data_bili / "video_subtitle" / "materials"

    scanned_dates: list[str] = []
    scanned_count = 0
    mentions_by_cid: dict[int, list[dict[str, Any]]] = defaultdict(list)

    for cf in mat_root.glob("*/*/chunk_by_scenario.json"):
        key = (cf.parent.parent.name, cf.parent.name)
        vmeta = valid_videos.get(key)
        if vmeta is None or not vmeta["published_at"]:
            continue
        scanned_count += 1
        scanned_dates.append(vmeta["published_at"])
        sc = json.loads(cf.read_text(encoding="utf-8"))
        hit_cids: set[int] = set()
        for block in sc:
            k = block.get("key")
            if k in name_to_cid:
                hit_cids.add(name_to_cid[k])
        for comp_id in hit_cids:
            mentions_by_cid[comp_id].append(vmeta)

    if not scanned_dates:
        raise RuntimeError(f"未在 {mat_root} 找到任何有效场景稿")

    min_scan_date, max_scan_date = min(scanned_dates), max(scanned_dates)
    now_utc = _utc_now()
    written = 0
    preserved_overrides = 0
    tier_counts: dict[str, int] = defaultdict(int)

    target_cids = sorted(mentions_by_cid.keys())
    if company_ids is not None:
        target_cids = [cid for cid in target_cids if cid in company_ids]

    for cid in target_cids:
        c = comp_by_id[cid]
        vids = sorted(mentions_by_cid[cid], key=lambda v: (v["published_at"], v["bvid"], v["page"]))
        cnt = len(vids)
        tier = classify_tier(cnt)
        tier_counts[tier] += 1

        has_hkex = any(s["exchange"] == "HKEX" for s in c["securities"])
        fr_days = core_fr_days if tier == "core" else (hkex_fr_days if has_hkex else a_bse_fr_days)

        fr_windows = build_attributed_windows(vids, fr_days)
        ann_windows = build_attributed_windows(vids, ann_days)

        out_path = scenario_root / "companies" / c["dir_name"] / "demands" / f"{slug}.json"
        manual_overrides: dict[str, Any] = {
            "financial_reports": [],
            "announcements": [],
            "note": "",
        }
        if out_path.is_file():
            try:
                prev = json.loads(out_path.read_text(encoding="utf-8"))
                prev_mo = prev.get("manual_overrides")
                if isinstance(prev_mo, dict):
                    manual_overrides = {
                        "financial_reports": list(prev_mo.get("financial_reports") or []),
                        "announcements": list(prev_mo.get("announcements") or []),
                        "note": str(prev_mo.get("note") or ""),
                    }
                    if manual_overrides["financial_reports"] or manual_overrides["announcements"] or manual_overrides["note"]:
                        preserved_overrides += 1
            except Exception:
                pass

        payload = {
            "schema_version": 1,
            "avatar_slug": slug,
            "domain": "company",
            "company_id": cid,
            "dir_name": c["dir_name"],
            "canonical_name": c["canonical_name"],
            "updated_at": now_utc,
            "source_scope": {
                "platform": "bilibili",
                "scanned_videos_count": scanned_count,
                "scanned_date_range": [min_scan_date, max_scan_date],
            },
            "summary": {
                "mention_count": cnt,
                "tier": tier,
                "first_mention_date": vids[0]["published_at"],
                "last_mention_date": vids[-1]["published_at"],
                "lookback_days": {
                    "financial_reports": fr_days,
                    "announcements": ann_days,
                },
            },
            "required_windows": {
                "daily_bars": "full_history",
                "corporate_actions": "full_history",
                "financial_reports": fr_windows,
                "announcements": ann_windows,
            },
            "manual_overrides": manual_overrides,
        }
        _save_json(out_path, payload)
        written += 1

    summary = {
        "slug": slug,
        "scanned_videos": scanned_count,
        "scanned_date_range": [min_scan_date, max_scan_date],
        "matched_companies_total": len(mentions_by_cid),
        "written_files": written,
        "preserved_manual_overrides": preserved_overrides,
        "tiers": dict(tier_counts),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return summary


def init_coverage_from_existing(
    *,
    workspace: Path,
    fr_window: tuple[str, str],
    ann_window: tuple[str, str],
    company_ids: set[int] | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """为物理上已落盘财报/公告索引的既有市场初始化 markets/<SID>/coverage.json。"""
    workspace = workspace.resolve()
    scenario_root = workspace / "data" / "scenario"
    comp_data = json.loads((scenario_root / "companies.json").read_text(encoding="utf-8"))
    now_utc = _utc_now()

    initialized = 0
    skipped_existing = 0
    skipped_unfetched = 0

    for rec in comp_data["records"].values():
        cid = int(rec["company_id"])
        if company_ids is not None and cid not in company_ids:
            continue
        dir_name = rec["dir_name"]
        for sec in rec.get("securities") or []:
            sid = sec["security_id"]
            mkt_dir = scenario_root / "companies" / dir_name / "markets" / sid
            fr_idx = mkt_dir / "financial_reports" / "index.json"
            ann_idx = mkt_dir / "announcements" / "index.json"
            bars_path = mkt_dir / "daily_bars.jsonl"
            ca_path = mkt_dir / "corporate_actions.json"

            # 仅对确实已完成历史落盘的市场写入 coverage.json
            if not (fr_idx.is_file() and ann_idx.is_file()):
                skipped_unfetched += 1
                continue

            cov_path = mkt_dir / "coverage.json"
            if cov_path.is_file() and not overwrite:
                skipped_existing += 1
                continue

            fr_w = [[fr_window[0], fr_window[1]]]
            ann_w = [[ann_window[0], ann_window[1]]]
            # 若已有 coverage.json 且 overwrite=True，也与既有区间合并（只增不缩）
            if cov_path.is_file():
                prev = json.loads(cov_path.read_text(encoding="utf-8"))
                fr_pairs = [
                    (date.fromisoformat(a), date.fromisoformat(b))
                    for a, b in (prev.get("financial_reports_windows") or []) + fr_w
                ]
                ann_pairs = [
                    (date.fromisoformat(a), date.fromisoformat(b))
                    for a, b in (prev.get("announcements_windows") or []) + ann_w
                ]
                fr_w = [[a.isoformat(), b.isoformat()] for a, b in merge_date_intervals(fr_pairs)]
                ann_w = [[a.isoformat(), b.isoformat()] for a, b in merge_date_intervals(ann_pairs)]

            payload = {
                "schema_version": 1,
                "security_id": sid,
                "updated_at": now_utc,
                "daily_bars": "full_history" if (bars_path.is_file() and bars_path.stat().st_size > 200) else "missing",
                "corporate_actions": "full_history" if (ca_path.is_file() and ca_path.stat().st_size > 50) else "missing",
                "financial_reports_windows": fr_w,
                "announcements_windows": ann_w,
            }
            _save_json(cov_path, payload)
            initialized += 1

    res = {
        "initialized_markets": initialized,
        "skipped_existing_coverage": skipped_existing,
        "skipped_unfetched_markets": skipped_unfetched,
        "fr_window": list(fr_window),
        "ann_window": list(ann_window),
    }
    print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
    return res


def _parse_id_spec(spec: str) -> set[int]:
    out: set[int] = set()
    for part in spec.split(","):
        p = part.strip()
        if not p:
            continue
        if "-" in p:
            lo, hi = p.split("-", 1)
            out.update(range(int(lo), int(hi) + 1))
        else:
            out.add(int(p))
    return out


def _parse_window_pair(spec: str) -> tuple[str, str]:
    if ":" not in spec:
        raise SystemExit(f"窗口参数格式必须为 YYYY-MM-DD:YYYY-MM-DD，收到：{spec!r}")
    a, b = spec.split(":", 1)
    date.fromisoformat(a)
    date.fromisoformat(b)
    return a, b


def main() -> None:
    parser = argparse.ArgumentParser(description="同步博主场景需求索引并初始化既有市场 coverage.json。")
    parser.add_argument("--workspace", type=Path, default=REPO_ROOT, help="工作区根目录")
    parser.add_argument("--slug", type=str, help="博主 slug（如 shi_shi_jiu_cai）；提供时同步该博主 demands/<slug>.json")
    parser.add_argument("--company-ids", type=str, help="可选公司 ID 过滤（支持逗号与范围，如 1-264 或 3,4,36）")
    parser.add_argument("--core-fr-days", type=int, default=900, help="高频核心股(>=10次)财报回溯天数（默认 900）")
    parser.add_argument("--a-bse-fr-days", type=int, default=450, help="常规 A/北交所股财报回溯天数（默认 450）")
    parser.add_argument("--hkex-fr-days", type=int, default=760, help="非核心港股财报回溯天数（默认 760）")
    parser.add_argument("--ann-days", type=int, default=90, help="公告回溯天数（默认 90）")
    parser.add_argument("--init-coverage", action="store_true", help="为已落盘财报/公告的市场初始化 coverage.json")
    parser.add_argument("--fr-window", type=str, default="2019-01-01:2022-05-01", help="初始化 coverage 的财报已拉区间")
    parser.add_argument("--ann-window", type=str, default="2021-01-01:2022-05-01", help="初始化 coverage 的公告已拉区间")
    parser.add_argument("--overwrite-coverage", action="store_true", help="合并更新已存在的 coverage.json")
    args = parser.parse_args()

    cids = _parse_id_spec(args.company_ids) if args.company_ids else None
    if not args.slug and not args.init_coverage:
        raise SystemExit("必须指定 --slug（同步需求索引）或 --init-coverage（初始化水位线）至少其一。")

    if args.slug:
        sync_demands(
            workspace=args.workspace,
            slug=args.slug,
            company_ids=cids,
            core_fr_days=args.core_fr_days,
            a_bse_fr_days=args.a_bse_fr_days,
            hkex_fr_days=args.hkex_fr_days,
            ann_days=args.ann_days,
        )
    if args.init_coverage:
        init_coverage_from_existing(
            workspace=args.workspace,
            fr_window=_parse_window_pair(args.fr_window),
            ann_window=_parse_window_pair(args.ann_window),
            company_ids=cids,
            overwrite=args.overwrite_coverage,
        )


if __name__ == "__main__":
    main()
