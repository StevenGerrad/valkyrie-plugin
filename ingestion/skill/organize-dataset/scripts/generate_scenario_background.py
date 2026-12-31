"""确定性生成 dataset/<slug>/scenario_background/ v2 场景背景索引（0 语义加工、0 大模型 Token）。"""

from __future__ import annotations

import argparse
import asyncio
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    CompanyDetail,
    ListAnnouncementsParam,
    ListCorporateActionsParam,
    ListFinancialReportsParam,
)
from scenario.knowledge.service.scenario_read.impl.scenario_read_service_impl import (
    ScenarioReadServiceImpl,
)
from scenario.knowledge.storage.impl.local_file.announcement_repository_impl import (
    LocalAnnouncementRepository,
)
from scenario.knowledge.storage.impl.local_file.company_repository_impl import (
    LocalCompanyRepository,
)
from scenario.knowledge.storage.impl.local_file.financial_report_repository_impl import (
    LocalFinancialReportRepository,
)
from scenario.knowledge.storage.impl.local_file.market_data_repository_impl import (
    LocalMarketDataRepository,
)

METADATA_ONLY_CATS = {"debt_financing", "other"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


async def generate_backgrounds(
    *,
    workspace: Path,
    slug: str,
    dataset_id: str,
    max_step: int | None,
    max_seq: int | None,
    fr_limit: int,
    ann_days: int,
    ann_limit: int,
    clean_legacy: bool,
) -> dict[str, Any]:
    """按 v2 契约确定性生成 scenario_background 目录并执行 4 项强制防泄露与引用一致性断言。"""
    workspace = workspace.resolve()
    scenario_root = workspace / "data" / "scenario"
    dataset_dir = workspace / "dataset" / slug
    dataset_json = dataset_dir / f"{dataset_id}.json"
    bg_out_root = dataset_dir / "scenario_background"
    company_info_json = scenario_root / "company_info.json"

    policy = {
        "financial_reports_max_per_market": fr_limit,
        "announcements_lookback_days": ann_days,
        "announcements_max_per_market": ann_limit,
    }

    if clean_legacy and bg_out_root.exists():
        removed_legacy = 0
        for legacy_file in bg_out_root.rglob("background.json"):
            legacy_file.unlink()
            removed_legacy += 1
        if removed_legacy:
            print(f"Cleaned {removed_legacy} legacy background.json files.", flush=True)

    comp_repo = LocalCompanyRepository(scenario_root)
    mkt_repo = LocalMarketDataRepository(scenario_root)
    fr_repo = LocalFinancialReportRepository(scenario_root)
    ann_repo = LocalAnnouncementRepository(scenario_root)
    svc = ScenarioReadServiceImpl(comp_repo, mkt_repo, fr_repo, ann_repo, workspace_root=workspace)

    ds_data = json.loads(dataset_json.read_text(encoding="utf-8"))
    ci = json.loads(company_info_json.read_text(encoding="utf-8"))

    name_to_comp = {}
    for comp in comp_repo.list_companies():
        name_to_comp[comp.canonical_name] = comp
        for alias in comp.aliases:
            name_to_comp[alias] = comp

    if max_step is not None:
        target_seqs = {s for st in ds_data["steps"] if int(st["step"]) <= max_step for s in st["seqs"]}
        target_items = [it for it in ds_data["items"] if int(it["seq"]) in target_seqs]
    elif max_seq is not None:
        target_items = [it for it in ds_data["items"] if int(it["seq"]) <= max_seq]
    else:
        target_items = list(ds_data["items"])

    sha_cache: dict[str, str] = {}

    def get_pdf_sha(rel_path: str) -> str:
        if rel_path not in sha_cache:
            abs_p = (workspace / rel_path).resolve()
            assert abs_p.is_file(), f"PDF missing on disk: {abs_p}"
            assert abs_p.read_bytes()[:4] == b"%PDF", f"Invalid PDF magic: {abs_p}"
            sha_cache[rel_path] = _sha256_file(abs_p)
        return sha_cache[rel_path]

    generated_at = _utc_now()
    index_entries: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []

    for item in target_items:
        bvid = str(item["bvid"])
        cid = str(item["cid"])
        published_at_full = str(item["published_at"])
        as_of_str = published_at_full[:10]
        as_of = date.fromisoformat(as_of_str)
        video_title = str(item.get("title") or "")

        sc = json.loads((dataset_dir / item["scenario_file"]).read_text(encoding="utf-8"))
        company_names = sorted({b["key"] for b in sc if b["key"] in ci})

        matched_comps = []
        unregistered_companies: list[str] = []
        seen_cids: set[int] = set()
        for cname in company_names:
            comp = name_to_comp.get(cname)
            if comp is None:
                unregistered_companies.append(cname)
                continue
            if comp.company_id not in seen_cids:
                seen_cids.add(comp.company_id)
                matched_comps.append(comp)
        matched_comps.sort(key=lambda c: c.company_id)

        video_dir = bg_out_root / bvid / cid
        companies_dir = video_dir / "companies"
        companies_dir.mkdir(parents=True, exist_ok=True)
        for stale in companies_dir.glob("*.json"):
            stale.unlink()

        manifest_companies: list[dict[str, Any]] = []
        allowed_reference_files: dict[str, dict[str, Any]] = {}
        referenced_doc_ids: set[str] = set()
        skipped_future_markets: list[str] = []
        total_active_markets = 0
        total_company_bytes = 0

        for comp in matched_comps:
            # 按 as_of 执行 CRSP 时间窗投影：自动屏蔽晚于 as_of 的未来更名与换号
            projected_comp = CompanyDetail.from_entity(comp, as_of=as_of)
            markets_payload: list[dict[str, Any]] = []
            active_market_ids: list[str] = []

            for sec, proj_sec in zip(comp.securities, projected_comp.securities, strict=True):
                sid = proj_sec.security_id
                bars_up_to = mkt_repo.list_daily_bars(comp, sec, end_date=as_of)
                ca_detail = await svc.list_corporate_actions(sec, ListCorporateActionsParam(as_of=as_of))
                fr_detail = await svc.list_financial_reports(
                    sec, ListFinancialReportsParam(as_of=as_of, limit=fr_limit)
                )
                ann_detail = await svc.list_announcements(
                    sec,
                    ListAnnouncementsParam(
                        as_of=as_of, start_date=as_of - timedelta(days=ann_days), limit=100
                    ),
                )

                # 自动屏蔽截至 as_of 尚未上市的关联市场
                if not bars_up_to and not fr_detail.reports and not ann_detail.announcements:
                    skipped_future_markets.append(sid)
                    continue

                core_anns = [a for a in ann_detail.announcements if a.category.value not in METADATA_ONLY_CATS]
                other_anns = [a for a in ann_detail.announcements if a.category.value in METADATA_ONLY_CATS]
                selected_anns = core_anns[:ann_limit]
                if len(selected_anns) < ann_limit:
                    selected_anns.extend(other_anns[: ann_limit - len(selected_anns)])
                selected_anns.sort(
                    key=lambda a: (a.published_at.isoformat(), a.published_datetime or "", a.announcement_id),
                    reverse=True,
                )

                fr_list: list[dict[str, Any]] = []
                for rep in fr_detail.reports:
                    pub_s = rep.published_at.isoformat()
                    assert pub_s <= as_of_str, f"FR leak: {pub_s} > {as_of_str}"
                    doc_id = f"fr:{sid}:{pub_s}:{rep.period_end.isoformat()}_{rep.report_type.value}"
                    sha = get_pdf_sha(rep.local_pdf_path)
                    allowed_reference_files[doc_id] = {
                        "company_id": comp.company_id,
                        "security_id": sid,
                        "doc_type": "financial_report",
                        "published_at": pub_s,
                        "local_pdf_path": rep.local_pdf_path,
                        "pdf_sha256": sha,
                    }
                    referenced_doc_ids.add(doc_id)
                    fr_list.append(
                        {
                            "doc_id": doc_id,
                            "published_at": pub_s,
                            "published_datetime": rep.published_datetime,
                            "period_end": rep.period_end.isoformat(),
                            "report_type": rep.report_type.value,
                            "title": rep.title,
                            "source": rep.source,
                            "source_url": rep.source_url,
                        }
                    )

                ann_list: list[dict[str, Any]] = []
                for ann in selected_anns:
                    pub_s = ann.published_at.isoformat()
                    assert pub_s <= as_of_str, f"ANN leak: {pub_s} > {as_of_str}"
                    doc_id: str | None = None
                    if ann.local_pdf_path:
                        doc_id = f"ann:{sid}:{ann.announcement_id}"
                        sha = get_pdf_sha(ann.local_pdf_path)
                        allowed_reference_files[doc_id] = {
                            "company_id": comp.company_id,
                            "security_id": sid,
                            "doc_type": "announcement",
                            "published_at": pub_s,
                            "local_pdf_path": ann.local_pdf_path,
                            "pdf_sha256": sha,
                        }
                        referenced_doc_ids.add(doc_id)
                    ann_list.append(
                        {
                            "doc_id": doc_id,
                            "announcement_id": ann.announcement_id,
                            "published_at": pub_s,
                            "published_datetime": ann.published_datetime,
                            "category": ann.category.value,
                            "title": ann.title,
                            "exchange_tags": list(ann.exchange_tags),
                            "source": ann.source,
                            "source_urls": list(ann.source_urls),
                        }
                    )

                earliest_td = bars_up_to[0].trade_date.isoformat() if bars_up_to else None
                latest_td = bars_up_to[-1].trade_date.isoformat() if bars_up_to else None
                if latest_td is not None:
                    assert latest_td <= as_of_str, f"Bar leak: {latest_td} > {as_of_str}"

                lh_payload: list[dict[str, Any]] = []
                for h in proj_sec.listing_history:
                    ef_s = h.effective_from.isoformat() if h.effective_from else None
                    et_s = h.effective_to.isoformat() if h.effective_to else None
                    if ef_s is not None:
                        assert ef_s <= as_of_str, f"LH effective_from leak: {ef_s} > {as_of_str}"
                    if et_s is not None:
                        assert et_s <= as_of_str, f"LH effective_to leak: {et_s} > {as_of_str}"
                    lh_payload.append(
                        {
                            "security_id": h.security_id,
                            "exchange": h.exchange.value,
                            "code": h.code,
                            "short_name": h.short_name,
                            "segment": h.segment.value if h.segment else None,
                            "effective_from": ef_s,
                            "effective_to": et_s,
                            "change_reason": h.change_reason.value if h.change_reason else None,
                        }
                    )

                markets_payload.append(
                    {
                        "security_id": sid,
                        "exchange": proj_sec.exchange.value,
                        "code": proj_sec.code,
                        "market_segment": proj_sec.market_segment.value if proj_sec.market_segment else None,
                        "currency": proj_sec.currency.value,
                        "listing_history": lh_payload,
                        "predecessor_security_id": proj_sec.predecessor_security_id,
                        "successor_security_id": proj_sec.successor_security_id,
                        "market_data_ref": {
                            "earliest_trade_date": earliest_td,
                            "latest_trade_date": latest_td,
                            "bars_count_up_to_as_of": len(bars_up_to),
                            "corporate_actions_count_up_to_as_of": len(ca_detail.events),
                        },
                        "financial_reports": fr_list,
                        "announcements": ann_list,
                    }
                )
                active_market_ids.append(sid)
                total_active_markets += 1

            rel_comp_file = f"companies/{comp.dir_name}.json"
            comp_payload = {
                "schema_version": 2,
                "bvid": bvid,
                "cid": cid,
                "as_of": as_of_str,
                "company_id": comp.company_id,
                "dir_name": comp.dir_name,
                "canonical_name": projected_comp.canonical_name,
                "aliases": list(projected_comp.aliases),
                "markets": markets_payload,
            }
            comp_text = json.dumps(comp_payload, ensure_ascii=False, indent=2) + "\n"
            assert "local_pdf_path" not in comp_text and "pdf_sha256" not in comp_text
            assert '"seq"' not in comp_text
            comp_path = video_dir / rel_comp_file
            comp_path.write_text(comp_text, encoding="utf-8")
            total_company_bytes += comp_path.stat().st_size

            manifest_companies.append(
                {
                    "company_id": comp.company_id,
                    "dir_name": comp.dir_name,
                    "canonical_name": projected_comp.canonical_name,
                    "aliases": list(projected_comp.aliases),
                    "active_markets": active_market_ids,
                    "file": rel_comp_file,
                }
            )

        assert set(allowed_reference_files.keys()) == referenced_doc_ids
        ordered_whitelist = {k: allowed_reference_files[k] for k in sorted(allowed_reference_files)}

        manifest_payload = {
            "schema_version": 2,
            "bvid": bvid,
            "cid": cid,
            "video_title": video_title,
            "published_at": published_at_full,
            "as_of": as_of_str,
            "generated_at": generated_at,
            "policy": policy,
            "companies": manifest_companies,
            "unregistered_companies": unregistered_companies,
            "allowed_reference_files": ordered_whitelist,
        }
        manifest_text = json.dumps(manifest_payload, ensure_ascii=False, indent=2) + "\n"
        assert '"seq"' not in manifest_text
        manifest_path = video_dir / "manifest.json"
        manifest_path.write_text(manifest_text, encoding="utf-8")

        index_entries.append(
            {
                "bvid": bvid,
                "cid": cid,
                "as_of": as_of_str,
                "video_title": video_title,
                "companies_count": len(manifest_companies),
                "active_markets_count": total_active_markets,
                "allowed_pdfs_count": len(ordered_whitelist),
                "manifest_file": f"{bvid}/{cid}/manifest.json",
                "generated_at": generated_at,
            }
        )
        summaries.append(
            {
                "bvid": bvid,
                "cid": cid,
                "as_of": as_of_str,
                "companies_count": len(manifest_companies),
                "active_markets_count": total_active_markets,
                "skipped_future_markets": skipped_future_markets,
                "allowed_pdfs_count": len(ordered_whitelist),
                "manifest_kb": round(manifest_path.stat().st_size / 1024, 1),
                "companies_total_kb": round(total_company_bytes / 1024, 1),
            }
        )
        print(
            f"  [{bvid}/{cid}] as_of={as_of_str} | companies={len(manifest_companies)} | "
            f"markets={total_active_markets} (skipped={skipped_future_markets}) | "
            f"pdfs={len(ordered_whitelist)} | manifest={manifest_path.stat().st_size/1024:.1f} KB",
            flush=True,
        )

    index_payload = {
        "schema_version": 2,
        "updated_at": generated_at,
        "total_videos": len(index_entries),
        "entries": index_entries,
    }
    index_path = bg_out_root / "index.json"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(json.dumps(index_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    total_kb = sum(s["manifest_kb"] + s["companies_total_kb"] for s in summaries) + index_path.stat().st_size / 1024
    print(f"\n=== DONE: {len(summaries)} videos generated in v2 format, total={total_kb:.1f} KB ===", flush=True)
    return {"index_path": str(index_path), "total_kb": round(total_kb, 1), "videos": summaries}


def main() -> None:
    parser = argparse.ArgumentParser(description="确定性生成 dataset/<slug>/scenario_background/ v2 场景背景索引。")
    parser.add_argument("--workspace", type=Path, default=REPO_ROOT, help="工作区根目录")
    parser.add_argument("--slug", type=str, required=True, help="博主 slug（如 shi_shi_jiu_cai）")
    parser.add_argument("--dataset-id", type=str, default="dataset_v2", help="冻结数据集 ID")
    parser.add_argument("--max-step", type=int, help="按步数截止（含）生成")
    parser.add_argument("--max-seq", type=int, help="按视频序号截止（含）生成")
    parser.add_argument("--fr-limit", type=int, default=4, help="每市场最多挂出最近几份财报（默认 4）")
    parser.add_argument("--ann-days", type=int, default=90, help="公告向前回溯自然日数（默认 90）")
    parser.add_argument("--ann-limit", type=int, default=15, help="每市场最多挂出公告条数（默认 15）")
    parser.add_argument("--clean-legacy", action="store_true", help="清理旧版单文件 background.json")
    args = parser.parse_args()
    asyncio.run(
        generate_backgrounds(
            workspace=args.workspace,
            slug=args.slug,
            dataset_id=args.dataset_id,
            max_step=args.max_step,
            max_seq=args.max_seq,
            fr_limit=args.fr_limit,
            ann_days=args.ann_days,
            ann_limit=args.ann_limit,
            clean_legacy=args.clean_legacy,
        )
    )


if __name__ == "__main__":
    main()
