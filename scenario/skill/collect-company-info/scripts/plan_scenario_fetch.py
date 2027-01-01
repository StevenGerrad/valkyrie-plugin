"""聚合跨博主场景需求索引与已拉水位线，生成精确多区间差集拉取计划与均衡分片。"""

from __future__ import annotations

import argparse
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


def merge_intervals(intervals: list[tuple[date, date]]) -> list[tuple[date, date]]:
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


def clip_intervals(intervals: list[tuple[date, date]], cap_date: date | None) -> list[tuple[date, date]]:
    """将区间右端点截断到 cap_date（含），完全晚于 cap_date 的区间直接剔除。"""
    if cap_date is None:
        return intervals
    out: list[tuple[date, date]] = []
    for s, e in intervals:
        if s > cap_date:
            continue
        out.append((s, min(e, cap_date)))
    return merge_intervals(out)


def subtract_intervals(
    required: list[tuple[date, date]],
    covered: list[tuple[date, date]],
) -> list[tuple[date, date]]:
    """精确计算闭区间集合差：delta = merge(required) - merge(covered)。"""
    req = merge_intervals(required)
    cov = merge_intervals(covered)
    if not req or not cov:
        return req

    delta: list[tuple[date, date]] = []
    for rs, re in req:
        cur = rs
        for cs, ce in cov:
            if ce < cur:
                continue
            if cs > re:
                break
            if cs > cur:
                delta.append((cur, min(re, cs - timedelta(days=1))))
            cur = max(cur, ce + timedelta(days=1))
            if cur > re:
                break
        if cur <= re:
            delta.append((cur, re))
    return delta


def _parse_window_list(raw: list[Any]) -> list[tuple[date, date]]:
    pairs: list[tuple[date, date]] = []
    for item in raw or []:
        if isinstance(item, dict) and item.get("start") and item.get("end"):
            pairs.append((date.fromisoformat(str(item["start"])), date.fromisoformat(str(item["end"]))))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            pairs.append((date.fromisoformat(str(item[0])), date.fromisoformat(str(item[1]))))
    return pairs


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


def _collect_cids_by_step(workspace: Path, slug: str, dataset_id: str, max_step: int, registry: dict[str, Any]) -> set[int]:
    ds_dir = workspace / "dataset" / slug
    ds_data = json.loads((ds_dir / f"{dataset_id}.json").read_text(encoding="utf-8"))
    ci = json.loads((workspace / "data/scenario/company_info.json").read_text(encoding="utf-8"))

    name_to_cid: dict[str, int] = {}
    for rec in registry["records"].values():
        cid = int(rec["company_id"])
        name_to_cid[rec["canonical_name"]] = cid
        for a in rec.get("aliases") or []:
            name_to_cid[a] = cid
        for sec in rec.get("securities") or []:
            for lh in sec.get("listing_history") or []:
                if lh.get("short_name"):
                    name_to_cid[lh["short_name"]] = cid

    seqs = {int(s) for st in ds_data["steps"] if int(st["step"]) <= max_step for s in st["seqs"]}
    cids: set[int] = set()
    for it in ds_data["items"]:
        if int(it["seq"]) not in seqs:
            continue
        sc = json.loads((ds_dir / it["scenario_file"]).read_text(encoding="utf-8"))
        for b in sc:
            k = b.get("key")
            if k in ci and k in name_to_cid:
                cids.add(name_to_cid[k])
    return cids


def build_fetch_plan(
    *,
    workspace: Path,
    company_ids: set[int] | None = None,
    avatars: set[str] | None = None,
    cap_date: date | None = None,
    shard_size: int = 45,
    plan_out: Path | None = None,
    shards_out: Path | None = None,
) -> dict[str, Any]:
    """跨博主合并 demands/*.json，减去 markets/<SID>/coverage.json，生成精确增量拉取计划。"""
    workspace = workspace.resolve()
    scenario_root = workspace / "data" / "scenario"
    registry = json.loads((scenario_root / "companies.json").read_text(encoding="utf-8"))

    plan_companies: dict[str, Any] = {}
    total_fr_days = 0
    total_ann_days = 0
    new_markets_cnt = 0
    extend_markets_cnt = 0
    already_satisfied_companies = 0
    no_demand_companies = 0

    for cid_str in sorted(registry["records"].keys(), key=lambda x: int(x)):
        cid = int(cid_str)
        if company_ids is not None and cid not in company_ids:
            continue
        rec = registry["records"][cid_str]
        dir_name = rec["dir_name"]
        comp_dir = scenario_root / "companies" / dir_name
        demands_dir = comp_dir / "demands"

        # 汇总所有（或指定）博主的需求区间与 manual_overrides
        req_fr_raw: list[tuple[date, date]] = []
        req_ann_raw: list[tuple[date, date]] = []
        demand_avatars: list[str] = []
        if demands_dir.is_dir():
            for df in sorted(demands_dir.glob("*.json")):
                slug_name = df.stem
                if avatars is not None and slug_name not in avatars:
                    continue
                dobj = json.loads(df.read_text(encoding="utf-8"))
                demand_avatars.append(slug_name)
                rw = dobj.get("required_windows") or {}
                mo = dobj.get("manual_overrides") or {}
                req_fr_raw.extend(_parse_window_list(rw.get("financial_reports") or []))
                req_fr_raw.extend(_parse_window_list(mo.get("financial_reports") or []))
                req_ann_raw.extend(_parse_window_list(rw.get("announcements") or []))
                req_ann_raw.extend(_parse_window_list(mo.get("announcements") or []))

        if not demand_avatars:
            no_demand_companies += 1
            continue

        req_fr = clip_intervals(merge_intervals(req_fr_raw), cap_date)
        req_ann = clip_intervals(merge_intervals(req_ann_raw), cap_date)

        market_plans: dict[str, Any] = {}
        for sec in rec.get("securities") or []:
            sid = sec["security_id"]
            mkt_dir = comp_dir / "markets" / sid
            bars_path = mkt_dir / "daily_bars.jsonl"
            ca_path = mkt_dir / "corporate_actions.json"
            cov_path = mkt_dir / "coverage.json"

            need_bars = not (bars_path.is_file() and bars_path.stat().st_size > 200)
            need_ca = not (ca_path.is_file() and ca_path.stat().st_size > 50)

            cov_fr: list[tuple[date, date]] = []
            cov_ann: list[tuple[date, date]] = []
            if cov_path.is_file():
                cov = json.loads(cov_path.read_text(encoding="utf-8"))
                cov_fr = _parse_window_list(cov.get("financial_reports_windows") or [])
                cov_ann = _parse_window_list(cov.get("announcements_windows") or [])

            delta_fr = subtract_intervals(req_fr, cov_fr)
            delta_ann = subtract_intervals(req_ann, cov_ann)

            if need_bars or need_ca or delta_fr or delta_ann:
                if need_bars:
                    new_markets_cnt += 1
                else:
                    extend_markets_cnt += 1
                total_fr_days += sum((e - s).days + 1 for s, e in delta_fr)
                total_ann_days += sum((e - s).days + 1 for s, e in delta_ann)
                market_plans[sid] = {
                    "need_bars": need_bars,
                    "need_ca": need_ca,
                    "fr_windows": [[s.isoformat(), e.isoformat()] for s, e in delta_fr],
                    "ann_windows": [[s.isoformat(), e.isoformat()] for s, e in delta_ann],
                }

        if market_plans:
            plan_companies[str(cid)] = {
                "company_id": cid,
                "dir_name": dir_name,
                "canonical_name": rec["canonical_name"],
                "demand_avatars": demand_avatars,
                "markets": market_plans,
            }
        else:
            already_satisfied_companies += 1

    # 按公司 ID 轮询切分均衡分片（新拉与续窗均匀分布，避免某片过于集中）
    ordered_cids = sorted(int(k) for k in plan_companies.keys())
    shards: dict[str, list[int]] = {}
    if ordered_cids:
        n_shards = max(1, (len(ordered_cids) + shard_size - 1) // shard_size)
        shards = {str(i + 1): [] for i in range(n_shards)}
        for idx, cid in enumerate(ordered_cids):
            shards[str((idx % n_shards) + 1)].append(cid)

    fr_cy = round(total_fr_days / 365.25, 2)
    ann_cy = round(total_ann_days / 365.25, 2)
    est_gb = round((fr_cy * 11.5 + ann_cy * 12.1 + new_markets_cnt * 0.6) / 1024.0, 2)

    plan_payload = {
        "schema_version": 1,
        "generated_at": _utc_now(),
        "cap_date": cap_date.isoformat() if cap_date else None,
        "avatars_filter": sorted(avatars) if avatars else "ALL",
        "stats": {
            "planned_companies": len(plan_companies),
            "already_satisfied_companies": already_satisfied_companies,
            "no_demand_companies": no_demand_companies,
            "new_markets": new_markets_cnt,
            "extend_markets": extend_markets_cnt,
            "delta_fr_company_years": fr_cy,
            "delta_ann_company_years": ann_cy,
            "estimated_download_gb": est_gb,
            "shards_count": len(shards),
            "shard_sizes": {k: len(v) for k, v in shards.items()},
        },
        "companies": plan_companies,
    }

    if plan_out is not None:
        _save_json(plan_out, plan_payload)
    if shards_out is not None:
        _save_json(shards_out, shards)

    print(json.dumps(plan_payload["stats"], ensure_ascii=False, indent=2), flush=True)
    return plan_payload


def main() -> None:
    parser = argparse.ArgumentParser(description="汇总跨博主需求并集减已拉水位线，生成精确差集 fetch_plan.json 与分片。")
    parser.add_argument("--workspace", type=Path, default=REPO_ROOT, help="工作区根目录")
    parser.add_argument("--company-ids", type=str, help="可选公司 ID 过滤（如 1-601 或 484-601）")
    parser.add_argument("--slug", type=str, help="配合 --max-step 按冻结数据集步数筛选公司范围")
    parser.add_argument("--dataset-id", type=str, default="dataset_v2", help="冻结数据集 ID（默认 dataset_v2）")
    parser.add_argument("--max-step", type=int, help="按步数截止（含）筛选目标公司")
    parser.add_argument("--avatars", type=str, help="可选逗号分隔的博主 slug 过滤；不传则汇总全部博主 demands/*.json")
    parser.add_argument("--cap-date", type=str, help="可选截断上限日期 YYYY-MM-DD（分阶段推进时截断未来区间）")
    parser.add_argument("--shard-size", type=int, default=45, help="每分片公司数量（默认 45）")
    parser.add_argument("--plan-out", type=Path, help="差集拉取计划 fetch_plan.json 输出路径")
    parser.add_argument("--shards-out", type=Path, help="分片清单 shards.json 输出路径")
    args = parser.parse_args()

    workspace = args.workspace.resolve()
    registry = json.loads((workspace / "data/scenario/companies.json").read_text(encoding="utf-8"))

    cids: set[int] | None = None
    if args.company_ids:
        cids = _parse_id_spec(args.company_ids)
    if args.max_step is not None:
        if not args.slug:
            raise SystemExit("使用 --max-step 时必须同时指定 --slug")
        step_cids = _collect_cids_by_step(workspace, args.slug, args.dataset_id, args.max_step, registry)
        cids = step_cids if cids is None else (cids & step_cids)

    avatars = {a.strip() for a in args.avatars.split(",") if a.strip()} if args.avatars else None
    cap = date.fromisoformat(args.cap_date) if args.cap_date else None

    build_fetch_plan(
        workspace=workspace,
        company_ids=cids,
        avatars=avatars,
        cap_date=cap,
        shard_size=args.shard_size,
        plan_out=args.plan_out,
        shards_out=args.shards_out,
    )


if __name__ == "__main__":
    main()
