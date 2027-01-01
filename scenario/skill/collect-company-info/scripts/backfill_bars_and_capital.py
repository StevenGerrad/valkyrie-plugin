"""按厂商隔离并发（VendorPacer）无损回填日线原始成交额 amount 并拉取股本变动表 share_capital.json。

遵循 scenario/skill/scenario-api-standards 与 collect-company-info 契约：
1. 绝不调用高危 push2his.eastmoney.com；
2. 腾讯新版 newfqkline/get（单厂 concurrency=1）负责左连接无损回填既有 daily_bars.jsonl 的 amount，
   内置 VWAP 物理区间硬断言防止 10/100/10000 倍单位错配；
3. 东财数据中心 datacenter-web（单厂 concurrency=1）负责拉取每只证券的 share_capital.json
   （A 股/北交所 RPT_F10_EH_EQUITY，港股 RPT_HKF10_INFO_EQUITY）；
4. 两家独立厂商可跨厂并行，单厂严格串行限速。
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[4]
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class VendorPacer:
    """按外部厂商/域名物理隔离并发数与最小请求间隔（跨厂商并行、单厂商串行限速）。"""

    def __init__(self, max_concurrency: int = 1, min_interval_sec: float = 0.5) -> None:
        self._sem = threading.Semaphore(max_concurrency)
        self._lock = threading.Lock()
        self._min_interval = min_interval_sec
        self._last_ts = 0.0

    def __enter__(self) -> VendorPacer:
        self._sem.acquire()
        with self._lock:
            wait = self._min_interval - (time.monotonic() - self._last_ts)
            if wait > 0:
                time.sleep(wait)
            self._last_ts = time.monotonic()
        return self

    def __exit__(self, *args: object) -> None:
        self._sem.release()


TENCENT_PACER = VendorPacer(max_concurrency=1, min_interval_sec=0.5)
EM_DC_PACER = VendorPacer(max_concurrency=1, min_interval_sec=0.5)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dec_str(val: Any) -> str:
    d = Decimal(str(val))
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def _tencent_symbol(exchange: str, code: str) -> str:
    if exchange == "SSE":
        return f"sh{code}"
    if exchange == "SZSE":
        return f"sz{code}"
    if exchange == "BSE":
        return f"bj{code}"
    if exchange == "HKEX":
        return f"hk{code}"
    raise ValueError(f"Unsupported exchange: {exchange}")


def _fetch_tencent_newfqkline_segment(
    cli: httpx.Client,
    sym: str,
    start_date: str,
    end_date: str,
) -> list[list[Any]]:
    url = (
        "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get"
        f"?param={sym},day,{start_date},{end_date},2000,"
    )
    with TENCENT_PACER:
        resp = cli.get(url, headers={"User-Agent": UA, "Connection": "close"})
    if resp.status_code in (429, 403):
        raise RuntimeError(f"RATE_LIMIT_HIT: Tencent HTTP {resp.status_code} for {sym}")
    resp.raise_for_status()
    payload = resp.json()
    data = payload.get("data")
    if not isinstance(data, dict):
        return []
    node = data.get(sym)
    if not isinstance(node, dict):
        return []
    return node.get("day") or []


def fetch_amount_and_reported_tr_tencent(
    cli: httpx.Client,
    exchange: str,
    code: str,
    *,
    min_date: str,
    max_date: str,
) -> tuple[dict[str, str], dict[str, str]]:
    """按 7 年切片从腾讯 newfqkline 拉取原始成交额（统一转元/港元）与盘面换手率（仅用于试点验算，不落盘）。"""
    symbols = [_tencent_symbol(exchange, code)]
    if exchange == "BSE" and code.startswith(("83", "87", "88")):
        symbols.append(f"bj920{code[-3:]}")
    elif exchange == "BSE" and code.startswith("920"):
        # 腾讯新码通常已含历史，保底单码即可
        pass

    start_year = max(1990, int(min_date[:4]))
    end_year = int(max_date[:4])

    amounts: dict[str, str] = {}
    reported_tr: dict[str, str] = {}

    for sym in symbols:
        y = start_year
        while y <= end_year:
            y_end = min(y + 6, end_year)
            s_d = f"{y}-01-01"
            e_d = f"{y_end}-12-31"
            rows = _fetch_tencent_newfqkline_segment(cli, sym, s_d, e_d)
            for row in rows:
                if not isinstance(row, list) or len(row) < 9:
                    continue
                td = str(row[0])[:10]
                raw_amt = row[8]
                if raw_amt not in (None, "", "-"):
                    try:
                        # 腾讯 newfqkline 第 9 列 [8] 单位为万元（A/北交所）或万港元（港股）
                        yuan = Decimal(str(raw_amt)) * Decimal("10000")
                        amounts[td] = _dec_str(yuan)
                    except InvalidOperation:
                        pass
                raw_tr = row[7]
                if raw_tr not in (None, "", "-"):
                    reported_tr[td] = str(raw_tr)
            y = y_end + 1

    return amounts, reported_tr


def backfill_security_amount(
    cli: httpx.Client,
    bars_path: Path,
    exchange: str,
    code: str,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """左连接无损回填既有 daily_bars.jsonl 的 amount，并执行 VWAP 物理区间硬断言。"""
    raw_lines = [line for line in bars_path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    bars = [json.loads(line) for line in raw_lines]
    if not bars:
        return {"total_bars": 0, "filled": 0, "still_null": 0, "vwap_checked": 0, "vwap_outliers": 0, "reported_tr": {}}

    need_dates = [b["trade_date"] for b in bars if b.get("amount") is None]
    if not need_dates:
        # 即使已满也顺带拉近 1 年腾讯盘面换手率供试点验算
        _, rep_tr = fetch_amount_and_reported_tr_tencent(
            cli, exchange, code, min_date=bars[-1]["trade_date"], max_date=bars[-1]["trade_date"]
        )
        return {
            "total_bars": len(bars),
            "already_filled": len(bars),
            "filled": 0,
            "still_null": 0,
            "vwap_checked": 0,
            "vwap_outliers": 0,
            "reported_tr": rep_tr,
        }

    amounts, reported_tr = fetch_amount_and_reported_tr_tencent(
        cli, exchange, code, min_date=need_dates[0], max_date=need_dates[-1]
    )

    filled = 0
    still_null = 0
    vwap_checked = 0
    vwap_outliers = 0
    outlier_samples: list[dict[str, Any]] = []

    updated_bars: list[dict[str, Any]] = []
    for b in bars:
        new_b = dict(b)
        if new_b.get("amount") is None:
            td = new_b["trade_date"]
            amt_str = amounts.get(td)
            if amt_str is not None:
                vol = Decimal(str(new_b["volume"]))
                amt = Decimal(amt_str)
                low_p = Decimal(str(new_b["low"]))
                high_p = Decimal(str(new_b["high"]))
                if vol > 0 and amt > 0 and low_p > 0 and high_p > 0:
                    vwap = amt / vol
                    vwap_checked += 1
                    if not (low_p * Decimal("0.90") <= vwap <= high_p * Decimal("1.10")):
                        vwap_outliers += 1
                        if len(outlier_samples) < 5:
                            outlier_samples.append({
                                "trade_date": td,
                                "low": str(low_p),
                                "high": str(high_p),
                                "vwap": f"{vwap:.4f}",
                                "volume": str(vol),
                                "amount": amt_str,
                            })
                new_b["amount"] = amt_str
                filled += 1
            elif Decimal(str(new_b["volume"])) == 0:
                new_b["amount"] = "0"
                filled += 1
            else:
                still_null += 1
        updated_bars.append(new_b)

    outlier_ratio = (vwap_outliers / vwap_checked) if vwap_checked else 0.0
    if outlier_ratio > 0.02:
        raise RuntimeError(
            f"VWAP 物理校验失败 ({exchange}.{code}): outliers={vwap_outliers}/{vwap_checked} "
            f"({outlier_ratio*100:.2f}%), samples={outlier_samples}"
        )

    if not dry_run:
        tmp = bars_path.with_suffix(".jsonl.tmp")
        tmp.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in updated_bars) + "\n",
            encoding="utf-8",
        )
        tmp.replace(bars_path)

    return {
        "total_bars": len(bars),
        "already_filled": len(bars) - len(need_dates),
        "filled": filled,
        "still_null": still_null,
        "coverage_pct": round((len(bars) - still_null) * 100 / len(bars), 2),
        "vwap_checked": vwap_checked,
        "vwap_outliers": vwap_outliers,
        "outlier_samples": outlier_samples,
        "reported_tr": reported_tr,
    }


def _fetch_em_datacenter_all_pages(
    cli: httpx.Client,
    report_name: str,
    filter_expr: str,
    sort_col: str,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    page = 1
    while True:
        params = {
            "reportName": report_name,
            "columns": "ALL",
            "pageNumber": str(page),
            "pageSize": "500",
            "sortColumns": sort_col,
            "sortTypes": "1",
            "filter": filter_expr,
        }
        with EM_DC_PACER:
            resp = cli.get(
                "https://datacenter-web.eastmoney.com/api/data/v1/get",
                params=params,
                headers={"User-Agent": UA, "Referer": "https://data.eastmoney.com/", "Connection": "close"},
            )
        if resp.status_code in (429, 403):
            raise RuntimeError(f"RATE_LIMIT_HIT: Eastmoney DC HTTP {resp.status_code} ({report_name})")
        resp.raise_for_status()
        res = resp.json().get("result") or {}
        batch = res.get("data") or []
        if not batch:
            break
        rows.extend(batch)
        total_pages = int(res.get("pages") or 1)
        if page >= total_pages:
            break
        page += 1
    return rows


def fetch_share_capital(
    cli: httpx.Client,
    exchange: str,
    code: str,
) -> list[dict[str, Any]]:
    """拉取全历史股本结构变动表，映射为厂商无关标准记录列表（按 effective_date 升序去重）。"""
    by_date: dict[str, dict[str, Any]] = {}

    if exchange in ("SSE", "SZSE", "BSE"):
        codes_to_try = [code]
        if exchange == "BSE" and code.startswith(("83", "87", "88")):
            codes_to_try.append(f"920{code[-3:]}")
        raw_rows: list[dict[str, Any]] = []
        for c in codes_to_try:
            raw_rows = _fetch_em_datacenter_all_pages(
                cli, "RPT_F10_EH_EQUITY", f'(SECURITY_CODE="{c}")', "END_DATE"
            )
            if raw_rows:
                break
        for r in raw_rows:
            eff = str(r.get("END_DATE") or "")[:10]
            tot = r.get("TOTAL_SHARES")
            flt = r.get("LISTED_A_SHARES")
            if flt is None:
                flt = r.get("UNLIMITED_SHARES")
            if not eff or tot is None or flt is None:
                continue
            rst = r.get("LIMITED_A_SHARES")
            if rst is None:
                rst = r.get("LIMITED_SHARES")
            by_date[eff] = {
                "effective_date": eff,
                "announced_at": None,
                "total_shares": _dec_str(tot),
                "float_shares": _dec_str(flt),
                "restricted_shares": _dec_str(rst) if rst is not None else None,
                "change_reason": str(r.get("CHANGE_REASON")).strip() if r.get("CHANGE_REASON") else None,
                "source": "eastmoney_datacenter",
            }
    elif exchange == "HKEX":
        raw_rows = _fetch_em_datacenter_all_pages(
            cli, "RPT_HKF10_INFO_EQUITY", f'(SECURITY_CODE="{code}")', "CHANGE_DATE"
        )
        for r in raw_rows:
            eff = str(r.get("CHANGE_DATE") or "")[:10]
            ann = str(r.get("NOTICE_DATE") or "")[:10] or None
            tot = r.get("TOTAL_SHARES") or r.get("ISSUED_COMMON_SHARES")
            flt = r.get("HK_SHARES") or tot
            if not eff or tot is None or flt is None:
                continue
            by_date[eff] = {
                "effective_date": eff,
                "announced_at": ann,
                "total_shares": _dec_str(tot),
                "float_shares": _dec_str(flt),
                "restricted_shares": None,
                "change_reason": str(r.get("CHANGE_REASON")).strip() if r.get("CHANGE_REASON") else None,
                "source": "eastmoney_datacenter",
            }

    return [by_date[d] for d in sorted(by_date)]


def _as_of_join_sample(
    bars_path: Path,
    cap_records: list[dict[str, Any]],
    reported_tr: dict[str, str],
) -> dict[str, Any] | None:
    """选取最近一个有成交量与盘面换手率的交易日，演练内存 As-Of Join 反算换手率与市值。"""
    if not cap_records:
        return None
    bars = [json.loads(x) for x in bars_path.read_text(encoding="utf-8-sig").splitlines() if x.strip()]
    # 倒序找一个 volume > 0 且在 cap_records 生效之后的交易日（优先有腾讯盘面换手率可对照）
    first_eff = cap_records[0]["effective_date"]
    chosen = None
    for b in reversed(bars):
        td = b["trade_date"]
        if td < first_eff:
            break
        if Decimal(str(b["volume"])) > 0 and td in reported_tr and reported_tr[td] not in ("0", "0.00"):
            chosen = b
            break
    if chosen is None:
        for b in reversed(bars):
            if b["trade_date"] >= first_eff and Decimal(str(b["volume"])) > 0:
                chosen = b
                break
    if chosen is None:
        return None

    td = chosen["trade_date"]
    active_cap = None
    for rec in cap_records:
        if rec["effective_date"] <= td:
            active_cap = rec
        else:
            break
    if active_cap is None:
        return None

    vol = Decimal(str(chosen["volume"]))
    close = Decimal(str(chosen["close"]))
    amt = Decimal(str(chosen["amount"])) if chosen.get("amount") is not None else None
    tot_sh = Decimal(active_cap["total_shares"])
    flt_sh = Decimal(active_cap["float_shares"])

    calc_tr = (vol / flt_sh * Decimal("100")) if flt_sh > 0 else None
    vwap = (amt / vol) if (amt is not None and vol > 0) else None
    tot_mc = close * tot_sh / Decimal("100000000")  # 亿元/亿港元
    flt_mc = close * flt_sh / Decimal("100000000")

    return {
        "trade_date": td,
        "close": str(close),
        "vwap": f"{vwap:.4f}" if vwap is not None else None,
        "calc_turnover_rate_pct": f"{calc_tr:.4f}" if calc_tr is not None else None,
        "tencent_reported_tr_pct": reported_tr.get(td),
        "total_market_cap_yi": f"{tot_mc:.2f}",
        "float_market_cap_yi": f"{flt_mc:.2f}",
        "capital_effective_date": active_cap["effective_date"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="无损回填日线原始成交额 amount 并拉取股本变动表 share_capital.json。")
    parser.add_argument("--workspace", type=Path, default=REPO_ROOT, help="工作区根目录")
    parser.add_argument("--company-ids", type=str, help="逗号分隔的目标 company_id（如 1,3,4,25,53,515,520,581）")
    parser.add_argument("--all", action="store_true", help="处理 companies.json 中的全部公司")
    parser.add_argument("--dry-run", action="store_true", help="仅校验不写盘")
    parser.add_argument("--report-out", type=Path, help="输出汇总报告 JSON 路径")
    args = parser.parse_args()

    scenario_root = args.workspace.resolve() / "data" / "scenario"
    reg = json.loads((scenario_root / "companies.json").read_text(encoding="utf-8"))["records"]

    if args.company_ids:
        target_ids = [int(x.strip()) for x in args.company_ids.split(",") if x.strip()]
    elif args.all:
        target_ids = sorted(int(k) for k in reg.keys())
    else:
        raise SystemExit("必须指定 --company-ids 或 --all")

    tasks: list[tuple[int, str, str, str, str, str]] = []
    for cid in target_ids:
        rec = reg[str(cid)]
        for sec in rec.get("securities", []):
            tasks.append((cid, rec["dir_name"], rec["canonical_name"], sec["security_id"], sec["exchange"], sec["code"]))

    print(f"Processing {len(target_ids)} companies / {len(tasks)} securities (2 cross-vendor threads, per-vendor concurrency=1)...", flush=True)

    amount_results: dict[str, dict[str, Any]] = {}
    capital_results: dict[str, dict[str, Any]] = {}

    def _run_amount_track() -> None:
        with httpx.Client(timeout=20.0, follow_redirects=True) as cli:
            for cid, dn, cname, sid, ex, code in tasks:
                bars_path = scenario_root / "companies" / dn / "markets" / sid / "daily_bars.jsonl"
                if not bars_path.exists():
                    continue
                res = backfill_security_amount(cli, bars_path, ex, code, dry_run=args.dry_run)
                amount_results[f"{dn}/{sid}"] = res
                print(
                    f"  [AMOUNT] {dn} {sid}: filled=+{res['filled']} (still_null={res['still_null']}, "
                    f"cov={res.get('coverage_pct', 100)}%, vwap_outliers={res['vwap_outliers']}/{res['vwap_checked']})",
                    flush=True,
                )

    def _run_capital_track() -> None:
        with httpx.Client(timeout=20.0, follow_redirects=True) as cli:
            for cid, dn, cname, sid, ex, code in tasks:
                mdir = scenario_root / "companies" / dn / "markets" / sid
                if not mdir.exists():
                    continue
                records = fetch_share_capital(cli, ex, code)
                cap_path = mdir / "share_capital.json"
                if not args.dry_run:
                    payload = {
                        "schema_version": 1,
                        "security_id": sid,
                        "updated_at": _utc_now(),
                        "records": records,
                    }
                    tmp = cap_path.with_suffix(".json.tmp")
                    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    tmp.replace(cap_path)
                rng = f"{records[0]['effective_date']}~{records[-1]['effective_date']}" if records else "EMPTY"
                capital_results[f"{dn}/{sid}"] = {"records_count": len(records), "range": rng, "records": records}
                print(f"  [CAPITAL] {dn} {sid}: records={len(records)} ({rng})", flush=True)

    # 跨厂商双轨并行：Track 1 腾讯 newfqkline（单厂 concurrency=1）+ Track 2 东财 datacenter-web（单厂 concurrency=1）
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_amt = pool.submit(_run_amount_track)
        f_cap = pool.submit(_run_capital_track)
        f_amt.result()
        f_cap.result()

    summary_rows: list[dict[str, Any]] = []
    for cid, dn, cname, sid, ex, code in tasks:
        key = f"{dn}/{sid}"
        bars_path = scenario_root / "companies" / dn / "markets" / sid / "daily_bars.jsonl"
        ar = amount_results.get(key, {})
        cr = capital_results.get(key, {})
        sample = _as_of_join_sample(bars_path, cr.get("records", []), ar.get("reported_tr", {})) if bars_path.exists() else None
        row = {
            "company_id": cid,
            "dir_name": dn,
            "canonical_name": cname,
            "security_id": sid,
            "amount_total_bars": ar.get("total_bars", 0),
            "amount_filled": ar.get("filled", 0),
            "amount_still_null": ar.get("still_null", 0),
            "amount_coverage_pct": ar.get("coverage_pct", 100.0),
            "vwap_outliers": ar.get("vwap_outliers", 0),
            "vwap_checked": ar.get("vwap_checked", 0),
            "share_capital_records": cr.get("records_count", 0),
            "share_capital_range": cr.get("range", "EMPTY"),
            "sample_verification": sample,
        }
        summary_rows.append(row)

    print("\n=== CROSS-VERIFICATION SUMMARY ===", flush=True)
    for r in summary_rows:
        sv = r["sample_verification"] or {}
        print(
            f"  {r['security_id']:12s} {r['canonical_name']:6s} | amt_cov={r['amount_coverage_pct']:6.2f}% "
            f"| cap={r['share_capital_records']:3d} | date={sv.get('trade_date')} "
            f"calc_tr={sv.get('calc_turnover_rate_pct')}% vs tencent={sv.get('tencent_reported_tr_pct')}% "
            f"| tot_mc={sv.get('total_market_cap_yi')}亿 flt_mc={sv.get('float_market_cap_yi')}亿",
            flush=True,
        )

    if args.report_out:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(
            json.dumps({"generated_at": _utc_now(), "results": summary_rows}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"Report written -> {args.report_out}", flush=True)


if __name__ == "__main__":
    main()
