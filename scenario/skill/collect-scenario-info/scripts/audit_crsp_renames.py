"""纯本地审计新入库公司的潜在更名股与北交所换号股，辅助补齐 CRSP listing_history 防泄露。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[4]

RENAME_KEYWORDS = (
    "变更证券简称",
    "证券简称变更",
    "更改证券简称",
    "更改公司简称",
    "更改股份简称",
    "更改簡稱",
    "更改公司名稱",
    "變更證券簡稱",
    "變更公司名稱",
    "变更公司名称",
    "简称变更",
)


def _build_code_to_ci_names(ci_path: Path) -> dict[str, set[str]]:
    if not ci_path.exists():
        return {}
    raw = json.loads(ci_path.read_text(encoding="utf-8"))
    code_map: dict[str, set[str]] = {}
    if not isinstance(raw, dict):
        return code_map
    for name, val in raw.items():
        items = val if isinstance(val, list) else [val]
        for it in items:
            if not isinstance(it, dict):
                continue
            code = str(it.get("code") or "").strip()
            if code:
                code_map.setdefault(code, set()).add(name)
    return code_map


def audit_crsp_renames(
    *,
    workspace: Path,
    min_company_id: int = 1,
    company_ids: list[int] | None = None,
    include_patched: bool = False,
) -> dict[str, Any]:
    """扫描已落盘公司，检出缺少 CRSP listing_history 的北交所换号股与疑似更名股。"""
    scenario_root = workspace / "data" / "scenario"
    comp_reg = json.loads((scenario_root / "companies.json").read_text(encoding="utf-8"))["records"]
    code_to_ci = _build_code_to_ci_names(scenario_root / "company_info.json")

    id_filter = set(company_ids) if company_ids else None
    bse_candidates: list[dict[str, Any]] = []
    rename_candidates: list[dict[str, Any]] = []

    for cid_str, rec in sorted(comp_reg.items(), key=lambda kv: int(kv[0])):
        cid = int(cid_str)
        if cid < min_company_id:
            continue
        if id_filter is not None and cid not in id_filter:
            continue

        dn = rec["dir_name"]
        cname = rec["canonical_name"]
        aliases = [a for a in rec.get("aliases", []) if a != cname]

        for sec in rec.get("securities", []):
            sid = sec["security_id"]
            ex, code = sid.split(".", 1)
            has_lh = bool(sec.get("listing_history"))
            if has_lh and not include_patched:
                continue

            # Signal 1: BSE code migration candidate
            if ex == "BSE" and code.startswith(("43", "83", "87", "88", "920")):
                bse_candidates.append(
                    {
                        "company_id": cid,
                        "dir_name": dn,
                        "canonical_name": cname,
                        "security_id": sid,
                        "has_listing_history": has_lh,
                    }
                )

            # Signal 2: Multiple names sharing same code in company_info.json or aliases
            ci_other = sorted(code_to_ci.get(code, set()) - {cname})
            # Signal 3: Rename announcements in local announcements/index.json
            ann_hits: list[dict[str, str]] = []
            ann_idx_path = scenario_root / "companies" / dn / "markets" / sid / "announcements" / "index.json"
            if ann_idx_path.exists():
                ann_data = json.loads(ann_idx_path.read_text(encoding="utf-8"))
                for a in ann_data.get("announcements", []):
                    title = str(a.get("title") or "")
                    if any(kw in title for kw in RENAME_KEYWORDS):
                        ann_hits.append({"published_at": str(a.get("published_at") or ""), "title": title})

            if aliases or ci_other or ann_hits:
                rename_candidates.append(
                    {
                        "company_id": cid,
                        "dir_name": dn,
                        "canonical_name": cname,
                        "security_id": sid,
                        "aliases": aliases,
                        "company_info_other_names": ci_other,
                        "rename_announcements": ann_hits[:5],
                        "has_listing_history": has_lh,
                    }
                )

    return {
        "min_company_id": min_company_id,
        "bse_candidates_count": len(bse_candidates),
        "rename_candidates_count": len(rename_candidates),
        "bse_candidates": bse_candidates,
        "rename_candidates": rename_candidates,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="纯本地审计北交所换号股与疑似更名股（辅助补齐 CRSP listing_history）。")
    parser.add_argument("--workspace", type=Path, default=REPO_ROOT, help="工作区根目录")
    parser.add_argument("--min-company-id", type=int, default=1, help="仅检查 >= 该 company_id 的公司")
    parser.add_argument("--company-ids", type=int, nargs="*", help="仅检查指定的 company_id 列表")
    parser.add_argument("--include-patched", action="store_true", help="同时包含已补齐 listing_history 的公司")
    parser.add_argument("--out", type=Path, help="可选：将审计结果写入 JSON 文件")
    args = parser.parse_args()

    result = audit_crsp_renames(
        workspace=args.workspace.resolve(),
        min_company_id=args.min_company_id,
        company_ids=args.company_ids,
        include_patched=args.include_patched,
    )
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        f"=== CRSP AUDIT (min_id={result['min_company_id']}): "
        f"bse_candidates={result['bse_candidates_count']}, "
        f"rename_candidates={result['rename_candidates_count']} ==="
    )
    for item in result["bse_candidates"]:
        print(f"  [BSE] {item['company_id']:04d} {item['canonical_name']} ({item['security_id']})")
    for item in result["rename_candidates"]:
        anns = "; ".join(f"{a['published_at']} {a['title']}" for a in item["rename_announcements"][:2])
        print(
            f"  [RENAME] {item['company_id']:04d} {item['canonical_name']} ({item['security_id']}) | "
            f"aliases={item['aliases']} | ci_other={item['company_info_other_names']} | anns=[{anns}]"
        )


if __name__ == "__main__":
    main()
