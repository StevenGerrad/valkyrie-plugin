"""单写者批量预登记场景公司（解析巨潮/港交所官方 ID、去重与 B 股过滤、输出均衡分片清单）。"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[4]

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize_market(raw_market: str, code: str) -> tuple[str, str] | None:
    """将核验表市场名规范为 (Exchange, Currency)；兼容全称/英文简写与“A股”按代码前缀归位，跳过 B 股与美股。"""
    m = raw_market.strip()
    m_up = m.upper()
    if any(k in m for k in ("上交所", "上海证券交易所", "沪")) or m_up in ("SSE", "SH"):
        return None if code.startswith("900") else ("SSE", "CNY")
    if any(k in m for k in ("深交所", "深圳证券交易所", "深")) or m_up in ("SZSE", "SZ"):
        return None if code.startswith("200") else ("SZSE", "CNY")
    if any(k in m for k in ("北交所", "北京证券交易所")) or m_up == "BSE":
        return "BSE", "CNY"
    if "港" in m or "HK" in m_up:
        return "HKEX", "HKD"
    if m in ("A股", "A") or "沪深" in m:
        if code.startswith(("6",)):
            return "SSE", "CNY"
        if code.startswith(("0", "3")):
            return "SZSE", "CNY"
        if code.startswith(("4", "8", "92")):
            return "BSE", "CNY"
    return None


def _infer_market_segment(exchange: str, code: str) -> str:
    """参考 ISO 10383 Segment MIC 自动推断所属市场板块枚举。"""
    if exchange == "SSE":
        return "SSE_STAR" if code.startswith("688") else "SSE_MAIN"
    if exchange == "SZSE":
        return "SZSE_CHINEXT" if code.startswith("30") else "SZSE_MAIN"
    if exchange == "BSE":
        return "BSE_MAIN"
    if exchange == "HKEX":
        return "HKEX_GEM" if code.startswith("08") else "HKEX_MAIN"
    return "SSE_MAIN"


def _ascii_slug(name: str, slug_map: dict[str, str]) -> str:
    """生成全小写 ASCII 下划线目录后缀；优先使用 slug_map，其次尝试 pypinyin，最后校验纯 ASCII。"""
    if name in slug_map:
        raw = slug_map[name]
    else:
        try:
            from pypinyin import lazy_pinyin  # type: ignore[import-not-found]
            raw = "_".join(lazy_pinyin(name))
        except ImportError:
            raw = name
    slug = re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")
    if not slug or not slug.isascii():
        raise RuntimeError(
            f"无法为公司 '{name}' 自动生成 ASCII 拼音后缀（当前环境未安装 pypinyin），请通过 --slug-map 提供映射。"
        )
    return slug


def _load_cninfo_org_map(client: httpx.Client) -> dict[str, str]:
    resp = client.get(
        "https://www.cninfo.com.cn/new/data/szse_stock.json",
        headers={"User-Agent": UA, "Connection": "close"},
    )
    resp.raise_for_status()
    stock_list = resp.json().get("stockList") or []
    return {str(it["code"]): str(it["orgId"]) for it in stock_list if it.get("code") and it.get("orgId")}


def _resolve_cninfo_fallback(client: httpx.Client, code: str, exchange: str) -> str:
    """退市股兜底：先查巨潮 topSearch/detailOfQuery，失败则用历史规则 ID 在公告接口验真。"""
    headers = {
        "User-Agent": UA,
        "Referer": "https://www.cninfo.com.cn/",
        "X-Requested-With": "XMLHttpRequest",
        "Connection": "close",
    }
    try:
        resp = client.post(
            "https://www.cninfo.com.cn/new/information/topSearch/detailOfQuery",
            headers=headers,
            data={"keyWord": code, "maxSecNum": "10", "maxListNum": "5"},
        )
        resp.raise_for_status()
        for row in resp.json().get("keyBoardList") or []:
            if str(row.get("code")) == code and row.get("orgId"):
                return str(row["orgId"])
    except Exception as exc:
        print(f"  [warn] topSearch 解析 {code} 失败: {exc}")

    prefix = "gssh0" if exchange == "SSE" else "gssz0"
    candidate = f"{prefix}{code}"
    r = client.post(
        "https://www.cninfo.com.cn/new/hisAnnouncement/query",
        headers=headers,
        data={
            "pageNum": "1",
            "pageSize": "5",
            "column": "sse" if exchange == "SSE" else "szse",
            "tabName": "fulltext",
            "stock": f"{code},{candidate}",
            "seDate": "2019-01-01~2022-05-01",
            "category": "",
            "isHLtitle": "false",
        },
    )
    r.raise_for_status()
    if r.json().get("announcements"):
        return candidate
    raise RuntimeError(f"无法解析退市/未命中股 {exchange}.{code} 的巨潮 cninfo_org_id")


def _resolve_hkex_stock_id(client: httpx.Client, code: str) -> str:
    """解析港交所内部 stockId：先查在市 type=A，未命中（如已退市股 03333）自动回退 type=I。"""
    headers = {
        "User-Agent": UA,
        "Referer": "https://www1.hkexnews.hk/search/titlesearch.xhtml?lang=zh",
        "Connection": "close",
    }
    for query_type in ("A", "I"):
        url = (
            f"https://www1.hkexnews.hk/search/prefix.do?callback=callback&lang=ZH"
            f"&type={query_type}&name={code}&market=SEHK"
        )
        resp = client.get(url, headers=headers)
        resp.raise_for_status()
        m = re.search(r"callback\((.*)\)\s*;?\s*$", resp.text.strip(), flags=re.DOTALL)
        if not m:
            continue
        info = json.loads(m.group(1)).get("stockInfo") or []
        for item in info:
            if str(item.get("code", "")).zfill(5) == code.zfill(5):
                return str(item["stockId"])
        if info:
            return str(info[0]["stockId"])
    raise RuntimeError(f"未在港交所（type=A/I）找到代码 {code} 的 stockId")


def _collect_target_names(
    workspace: Path,
    *,
    slug: str | None,
    dataset_id: str,
    max_step: int | None,
    max_seq: int | None,
    companies_arg: str | None,
    ci: dict[str, Any],
) -> list[str]:
    if companies_arg:
        return sorted({c.strip() for c in companies_arg.split(",") if c.strip()})
    if not slug:
        raise SystemExit("必须指定 --slug（从冻结数据集提取缺口）或 --companies（手动指定公司简称）")
    ds_dir = workspace / "dataset" / slug
    ds_data = json.loads((ds_dir / f"{dataset_id}.json").read_text(encoding="utf-8"))
    if max_step is not None:
        seqs = {s for st in ds_data["steps"] if int(st["step"]) <= max_step for s in st["seqs"]}
    elif max_seq is not None:
        seqs = set(range(1, max_seq + 1))
    else:
        seqs = {int(it["seq"]) for it in ds_data["items"]}
    names: set[str] = set()
    for it in ds_data["items"]:
        if int(it["seq"]) not in seqs:
            continue
        sc = json.loads((ds_dir / it["scenario_file"]).read_text(encoding="utf-8"))
        for block in sc:
            key = block.get("key")
            if key in ci:
                names.add(key)
    return sorted(names)


def main() -> None:
    parser = argparse.ArgumentParser(description="扫描缺口、解析交易所官方 ID、原子更新 companies.json 并生成分片清单。")
    parser.add_argument("--workspace", type=Path, default=REPO_ROOT, help="工作区根目录")
    parser.add_argument("--slug", type=str, help="博主 slug（如 shi_shi_jiu_cai）")
    parser.add_argument("--dataset-id", type=str, default="dataset_v2", help="冻结数据集 ID")
    parser.add_argument("--max-step", type=int, help="按步数截止（含）扫描缺口")
    parser.add_argument("--max-seq", type=int, help="按视频序号截止（含）扫描缺口")
    parser.add_argument("--companies", type=str, help="逗号分隔的目标公司简称（直接指定模式）")
    parser.add_argument("--slug-map", type=Path, help="可选 JSON 文件：{公司简称: ascii_slug}")
    parser.add_argument("--shard-size", type=int, default=5, help="每分片公司数量，默认 5")
    parser.add_argument("--shards-out", type=Path, help="分片清单 JSON 输出路径")
    parser.add_argument("--backup-out", type=Path, help="companies.json 更新前备份路径")
    parser.add_argument("--dry-run", action="store_true", help="仅盘点缺口与市场，不请求外部接口也不写盘")
    args = parser.parse_args()

    workspace = args.workspace.resolve()
    scenario_root = workspace / "data" / "scenario"
    companies_json = scenario_root / "companies.json"
    ci = json.loads((scenario_root / "company_info.json").read_text(encoding="utf-8"))
    registry = json.loads(companies_json.read_text(encoding="utf-8"))

    done_names: set[str] = set()
    existing_sec_to_cid: dict[str, int] = {}
    for rec in registry["records"].values():
        done_names.add(rec["canonical_name"])
        done_names.update(rec.get("aliases") or [])
        for sec in rec.get("securities") or []:
            existing_sec_to_cid[sec["security_id"]] = int(rec["company_id"])
            for lh in sec.get("listing_history") or []:
                existing_sec_to_cid[f"{lh['exchange']}.{lh['code']}"] = int(rec["company_id"])

    target_names = _collect_target_names(
        workspace,
        slug=args.slug,
        dataset_id=args.dataset_id,
        max_step=args.max_step,
        max_seq=args.max_seq,
        companies_arg=args.companies,
        ci=ci,
    )
    missing = [n for n in target_names if n not in done_names]
    print(f"Target companies: {len(target_names)}, already registered: {len(target_names) - len(missing)}, missing: {len(missing)}")

    if not missing:
        print("All target companies are already registered in companies.json.")
        return

    # 预先清洗并去重每个缺失公司的 A/HK 证券（同时跨公司按 security_id 去重合并同股曾用名）
    candidates: list[dict[str, Any]] = []
    candidate_sec_to_cand: dict[str, dict[str, Any]] = {}
    merged_into_existing: list[tuple[str, int, str]] = []
    merged_in_batch: list[tuple[str, str, str]] = []
    skipped_unsupported: list[str] = []
    for name in missing:
        recs = ci.get(name) or []
        seen_sec: dict[tuple[str, str], dict[str, Any]] = {}
        for r in recs:
            code = str(r.get("code") or "").strip()
            norm = _normalize_market(str(r.get("market") or ""), code)
            if norm is None:
                continue
            ex, cur = norm
            key = (ex, code)
            if key not in seen_sec:
                seen_sec[key] = {
                    "exchange": ex,
                    "code": code,
                    "currency": cur,
                    "issuer_name": str(r.get("name") or name).strip(),
                }
        if not seen_sec:
            skipped_unsupported.append(name)
            continue

        # 单公司内北交所旧码(83/87/88/43)与新码(920)同股双码去重（后三位相同视为同一证券，保留 920 新码）
        bse_920_suffixes = {c[-3:] for (ex, c) in seen_sec if ex == "BSE" and c.startswith("920") and len(c) == 6}
        if bse_920_suffixes:
            for key in list(seen_sec.keys()):
                ex, c = key
                if ex == "BSE" and not c.startswith("920") and len(c) == 6 and c[-3:] in bse_920_suffixes:
                    del seen_sec[key]
                    print(f"  [BSE_DEDUP] '{name}': dropped old BSE.{c} in favor of BSE.920{c[-3:]} (remember CRSP listing_history!)")

        sec_ids = [f"{ex}.{code}" for ex, code in seen_sec]
        hit_existing = next((existing_sec_to_cid[sid] for sid in sec_ids if sid in existing_sec_to_cid), None)
        if hit_existing is not None:
            merged_into_existing.append((name, hit_existing, sec_ids[0]))
            continue

        hit_cand = next((candidate_sec_to_cand[sid] for sid in sec_ids if sid in candidate_sec_to_cand), None)
        if hit_cand is not None:
            if name != hit_cand["canonical_name"] and name not in hit_cand["aliases"]:
                hit_cand["aliases"].append(name)
            merged_in_batch.append((name, hit_cand["canonical_name"], sec_ids[0]))
            continue

        cand = {"canonical_name": name, "aliases": [], "securities": list(seen_sec.values())}
        candidates.append(cand)
        for sid in sec_ids:
            candidate_sec_to_cand[sid] = cand

    if skipped_unsupported:
        print(f"Skipped non-A/HK companies ({len(skipped_unsupported)}): {skipped_unsupported}")
    for alias_name, target_cid, sid in merged_into_existing:
        target_name = registry["records"][str(target_cid)]["canonical_name"]
        print(f"  [MERGE_EXISTING] '{alias_name}' ({sid}) -> existing id={target_cid} ({target_name}) aliases")
    for alias_name, target_name, sid in merged_in_batch:
        print(f"  [MERGE_BATCH] '{alias_name}' ({sid}) -> batch candidate '{target_name}' aliases (remember CRSP listing_history!)")

    if args.dry_run:
        for i, c in enumerate(candidates, start=int(registry["next_company_id"])):
            secs = [f"{s['exchange']}.{s['code']}" for s in c["securities"]]
            alias_note = f" | aliases={c['aliases']}" if c["aliases"] else ""
            print(f"  [dry-run] {i:04d} | {c['canonical_name']} | {secs}{alias_note}")
        return

    slug_map = json.loads(args.slug_map.read_text(encoding="utf-8")) if args.slug_map else {}
    if args.backup_out:
        args.backup_out.parent.mkdir(parents=True, exist_ok=True)
        args.backup_out.write_text(json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    for alias_name, target_cid, _ in merged_into_existing:
        rec = registry["records"][str(target_cid)]
        aliases = rec.setdefault("aliases", [])
        if alias_name != rec["canonical_name"] and alias_name not in aliases:
            aliases.append(alias_name)

    next_id = int(registry["next_company_id"])
    new_cids: list[int] = []

    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        cninfo_map = _load_cninfo_org_map(client)
        for comp in candidates:
            cid = next_id
            next_id += 1
            dir_slug = _ascii_slug(comp["canonical_name"], slug_map)
            dir_name = f"{cid:04d}_{dir_slug}"
            reg_secs: list[dict[str, Any]] = []
            for sec in comp["securities"]:
                ex, code = sec["exchange"], sec["code"]
                entry: dict[str, Any] = {
                    "security_id": f"{ex}.{code}",
                    "exchange": ex,
                    "code": code,
                    "issuer_name": sec["issuer_name"],
                    "currency": sec["currency"],
                    "market_segment": _infer_market_segment(ex, code),
                }
                if ex in ("SSE", "SZSE", "BSE"):
                    org_id = cninfo_map.get(code) or _resolve_cninfo_fallback(client, code, ex)
                    entry["cninfo_org_id"] = org_id
                elif ex == "HKEX":
                    entry["hkex_stock_id"] = _resolve_hkex_stock_id(client, code)
                    time.sleep(0.35)
                reg_secs.append(entry)

            registry["records"][str(cid)] = {
                "company_id": cid,
                "dir_name": dir_name,
                "canonical_name": comp["canonical_name"],
                "aliases": list(comp["aliases"]),
                "securities": reg_secs,
            }
            new_cids.append(cid)

    registry["records"] = {k: registry["records"][k] for k in sorted(registry["records"], key=lambda x: int(x))}
    registry["next_company_id"] = next_id
    registry["updated_at"] = _utc_now()
    companies_json.write_text(json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 按市场数大致均衡地轮询分配到各分片
    n_shards = max(1, (len(new_cids) + args.shard_size - 1) // args.shard_size)
    shards: dict[str, list[int]] = {str(i + 1): [] for i in range(n_shards)}
    for idx, cid in enumerate(new_cids):
        shards[str((idx % n_shards) + 1)].append(cid)

    if args.shards_out:
        args.shards_out.parent.mkdir(parents=True, exist_ok=True)
        args.shards_out.write_text(json.dumps(shards, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"Registered {len(new_cids)} new companies (total={len(registry['records'])}, next_id={next_id}).")
    print("Shards:", json.dumps(shards, ensure_ascii=False))


if __name__ == "__main__":
    main()
