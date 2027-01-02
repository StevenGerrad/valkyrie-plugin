"""四厂隔离并发（VendorPacer）采集 Phase 1C-1 核心基准利率（4 组）与汇率/美元指数（2 组）。

遵循 scenario/skill/scenario-api-standards 与 collect-market-macro-info 契约：
1. 优先采用 Tier 1 官方正式开放 API：
   - 纽约联储 Markets Data API（EFFR 与目标利率区间，免 Key）；
   - 美国财政部官方每日国债收益率曲线 CSV（3M/2Y/5Y/10Y/30Y，免 Key）；
   - Frankfurter 欧洲央行官方参考汇率 API（USD/CNY、USD/HKD、EUR/USD、USD/JPY，仅存原始汇率不存交叉派生）；
2. 中国 LPR 与中债国债收益率曲线采用东财数据中心（单厂 concurrency=1, min_interval=0.70s）；
3. 美元指数 DXY 采用 Yahoo Finance DX-Y.NYB（单厂 concurrency=1）；
4. 全部百分比利率以十进制字符串落盘（如 "3.5" 表示 3.5%），内置双熔断退出码 42。
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import io
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[4]
EXIT_RATE_LIMIT_CIRCUIT_BREAKER = 42
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class CircuitBreakerTripped(RuntimeError):
    """触发防封 IP 熔断。"""


class VendorPacer:
    def __init__(self, max_concurrency: int = 1, min_interval_sec: float = 0.60) -> None:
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


class CircuitBreaker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.stop_event = threading.Event()
        self.rate_hits: dict[str, int] = {}
        self.tcp_streak: dict[str, int] = {}
        self.trip_reason: str | None = None

    @property
    def tripped(self) -> bool:
        return self.stop_event.is_set()

    def check(self) -> None:
        if self.stop_event.is_set():
            raise CircuitBreakerTripped(self.trip_reason or "circuit breaker tripped")

    def ok(self, vendor: str) -> None:
        with self._lock:
            self.tcp_streak[vendor] = 0

    def hit_rate_limit(self, vendor: str, detail: str) -> None:
        with self._lock:
            self.rate_hits[vendor] = self.rate_hits.get(vendor, 0) + 1
            if self.rate_hits[vendor] >= 3 and not self.stop_event.is_set():
                self.trip_reason = f"RATE_LIMIT [{vendor}]: {detail}"
                self.stop_event.set()
        if self.stop_event.is_set():
            raise CircuitBreakerTripped(self.trip_reason or detail)

    def hit_tcp(self, vendor: str, detail: str) -> None:
        with self._lock:
            self.tcp_streak[vendor] = self.tcp_streak.get(vendor, 0) + 1
            if self.tcp_streak[vendor] >= 3 and not self.stop_event.is_set():
                self.trip_reason = f"TCP_DISCONNECT [{vendor}]: {detail}"
                self.stop_event.set()
        if self.stop_event.is_set():
            raise CircuitBreakerTripped(self.trip_reason or detail)


EM_DC_PACER = VendorPacer(max_concurrency=1, min_interval_sec=0.70)
NYFED_PACER = VendorPacer(max_concurrency=1, min_interval_sec=0.60)
TREASURY_PACER = VendorPacer(max_concurrency=1, min_interval_sec=0.60)
ECB_PACER = VendorPacer(max_concurrency=1, min_interval_sec=0.60)
YAHOO_PACER = VendorPacer(max_concurrency=1, min_interval_sec=1.00)


def _dec_str(val: Any) -> str | None:
    if val in (None, "", "-", "None", "N/A"):
        return None
    try:
        d = Decimal(str(val).strip())
    except InvalidOperation:
        return None
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def _get(
    cli: httpx.Client,
    vendor: str,
    pacer: VendorPacer,
    url: str,
    breaker: CircuitBreaker,
    *,
    params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    breaker.check()
    hdrs = {"User-Agent": UA, "Connection": "close"}
    if headers:
        hdrs.update(headers)
    try:
        with pacer:
            breaker.check()
            resp = cli.get(url, params=params, headers=hdrs)
    except (httpx.RemoteProtocolError, httpx.ConnectError, httpx.ReadTimeout) as exc:
        breaker.hit_tcp(vendor, f"{url}: {exc!r}")
        raise
    if resp.status_code in (429, 403):
        breaker.hit_rate_limit(vendor, f"HTTP {resp.status_code} ({url})")
        raise RuntimeError(f"{vendor} HTTP {resp.status_code}")
    resp.raise_for_status()
    breaker.ok(vendor)
    return resp


def _write_jsonl_atomic(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".jsonl.tmp")
    tmp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    tmp.replace(path)


def fetch_cn_rates_em(cli: httpx.Client, breaker: CircuitBreaker) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """东财数据中心拉取中国 LPR 与中债国债收益率曲线（2Y/5Y/10Y/30Y）。"""
    # 1. LPR
    lpr_by_date: dict[str, dict[str, Any]] = {}
    page = 1
    while True:
        resp = _get(
            cli,
            "em_dc",
            EM_DC_PACER,
            "https://datacenter-web.eastmoney.com/api/data/v1/get",
            breaker,
            params={
                "reportName": "RPTA_WEB_RATE",
                "columns": "TRADE_DATE,LPR1Y,LPR5Y",
                "pageNumber": str(page),
                "pageSize": "500",
                "sortColumns": "TRADE_DATE",
                "sortTypes": "-1",
            },
            headers={"Referer": "https://data.eastmoney.com/"},
        )
        res = resp.json().get("result") or {}
        batch = res.get("data") or []
        if not batch:
            break
        for r in batch:
            td = str(r.get("TRADE_DATE") or "")[:10]
            l1, l5 = _dec_str(r.get("LPR1Y")), _dec_str(r.get("LPR5Y"))
            if len(td) == 10 and (l1 is not None or l5 is not None):
                lpr_by_date[td] = {"effective_date": td, "lpr_1y": l1, "lpr_5y": l5}
        if page >= int(res.get("pages") or 1):
            break
        page += 1

    # 2. 中债国债收益率曲线
    cn_bond_by_date: dict[str, dict[str, Any]] = {}
    page = 1
    while True:
        resp = _get(
            cli,
            "em_dc",
            EM_DC_PACER,
            "https://datacenter-web.eastmoney.com/api/data/v1/get",
            breaker,
            params={
                "reportName": "RPTA_WEB_TREASURYYIELD",
                "columns": "SOLAR_DATE,EMM00588704,EMM00166462,EMM00166466,EMM00166469",
                "pageNumber": str(page),
                "pageSize": "500",
                "sortColumns": "SOLAR_DATE",
                "sortTypes": "-1",
            },
            headers={"Referer": "https://data.eastmoney.com/"},
        )
        res = resp.json().get("result") or {}
        batch = res.get("data") or []
        if not batch:
            break
        for r in batch:
            td = str(r.get("SOLAR_DATE") or "")[:10]
            y2 = _dec_str(r.get("EMM00588704"))
            y5 = _dec_str(r.get("EMM00166462"))
            y10 = _dec_str(r.get("EMM00166466"))
            y30 = _dec_str(r.get("EMM00166469"))
            if len(td) == 10 and any(x is not None for x in (y2, y5, y10, y30)):
                cn_bond_by_date[td] = {
                    "trade_date": td,
                    "y2": y2,
                    "y5": y5,
                    "y10": y10,
                    "y30": y30,
                }
        if page >= int(res.get("pages") or 1):
            break
        page += 1

    return (
        [lpr_by_date[d] for d in sorted(lpr_by_date)],
        [cn_bond_by_date[d] for d in sorted(cn_bond_by_date)],
    )


def fetch_us_fed_effr(cli: httpx.Client, start_year: int, end_year: int, breaker: CircuitBreaker) -> list[dict[str, Any]]:
    """纽约联储官方 API 拉取美联储 EFFR 与联邦基金目标利率区间（按 4 年切片）。"""
    by_date: dict[str, dict[str, Any]] = {}
    y = start_year
    while y <= end_year:
        y_end = min(y + 3, end_year)
        resp = _get(
            cli,
            "nyfed",
            NYFED_PACER,
            "https://markets.newyorkfed.org/api/rates/unsecured/effr/search.json",
            breaker,
            params={"startDate": f"{y}-01-01", "endDate": f"{y_end}-12-31"},
        )
        for r in resp.json().get("refRates") or []:
            ed = str(r.get("effectiveDate") or "")[:10]
            if len(ed) != 10:
                continue
            by_date[ed] = {
                "effective_date": ed,
                "effr": _dec_str(r.get("percentRate")),
                "target_rate_lower": _dec_str(r.get("targetRateFrom")),
                "target_rate_upper": _dec_str(r.get("targetRateTo")),
            }
        y = y_end + 1
    return [by_date[d] for d in sorted(by_date)]


def fetch_us_treasury_yield(cli: httpx.Client, start_year: int, end_year: int, breaker: CircuitBreaker) -> list[dict[str, Any]]:
    """美国财政部官方按年 CSV 拉取美债每日收益率曲线（3M/2Y/5Y/10Y/30Y）。"""
    by_date: dict[str, dict[str, Any]] = {}
    for y in range(start_year, end_year + 1):
        url = (
            f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
            f"daily-treasury-rates.csv/{y}/all"
            f"?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv"
        )
        resp = _get(cli, "treasury", TREASURY_PACER, url, breaker)
        text = resp.text.lstrip("\ufeff")
        if not text.strip():
            continue
        reader = csv.DictReader(io.StringIO(text))
        for row in reader:
            raw_d = (row.get("Date") or "").strip()
            if not raw_d:
                continue
            try:
                td = datetime.strptime(raw_d, "%m/%d/%Y").strftime("%Y-%m-%d")
            except ValueError:
                continue
            m3 = _dec_str(row.get("3 Mo"))
            y2 = _dec_str(row.get("2 Yr"))
            y5 = _dec_str(row.get("5 Yr"))
            y10 = _dec_str(row.get("10 Yr"))
            y30 = _dec_str(row.get("30 Yr"))
            if any(x is not None for x in (m3, y2, y5, y10, y30)):
                by_date[td] = {
                    "trade_date": td,
                    "m3": m3,
                    "y2": y2,
                    "y5": y5,
                    "y10": y10,
                    "y30": y30,
                }
    return [by_date[d] for d in sorted(by_date)]


def fetch_fx_ecb(cli: httpx.Client, start_date: str, end_date: str, breaker: CircuitBreaker) -> list[dict[str, Any]]:
    """Frankfurter（ECB 官方参考汇率）单次拉取 USD/CNY、USD/HKD、EUR/USD、USD/JPY（纯原始，不落盘交叉派生）。"""
    resp = _get(
        cli,
        "ecb",
        ECB_PACER,
        f"https://api.frankfurter.dev/v1/{start_date}..{end_date}",
        breaker,
        params={"base": "USD", "symbols": "CNY,HKD,EUR,JPY"},
    )
    rates = resp.json().get("rates") or {}
    out: list[dict[str, Any]] = []
    for td in sorted(rates):
        item = rates[td] or {}
        eur_per_usd = item.get("EUR")
        eur_usd: str | None = None
        if eur_per_usd not in (None, 0, "0"):
            d_eur = (Decimal("1") / Decimal(str(eur_per_usd))).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
            eur_usd = _dec_str(d_eur)
        out.append({
            "trade_date": td,
            "usd_cny": _dec_str(item.get("CNY")),
            "usd_hkd": _dec_str(item.get("HKD")),
            "eur_usd": eur_usd,
            "usd_jpy": _dec_str(item.get("JPY")),
            "source": "frankfurter_ecb",
        })
    return out


def fetch_dxy_yahoo(cli: httpx.Client, start_date: str, end_date: str, breaker: CircuitBreaker) -> list[dict[str, Any]]:
    """Yahoo Finance 拉取美元指数 DXY 日线。"""
    p1 = int(datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    p2 = int(datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()) + 86400
    resp = _get(
        cli,
        "yahoo",
        YAHOO_PACER,
        f"https://query1.finance.yahoo.com/v8/finance/chart/DX-Y.NYB?period1={p1}&period2={p2}&interval=1d",
        breaker,
    )
    res = ((resp.json().get("chart") or {}).get("result") or [{}])[0]
    ts_list = res.get("timestamp") or []
    quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    opens, highs, lows, closes = (
        quote.get("open") or [],
        quote.get("high") or [],
        quote.get("low") or [],
        quote.get("close") or [],
    )
    by_date: dict[str, dict[str, Any]] = {}
    for i, ts in enumerate(ts_list):
        if ts is None:
            continue
        td = datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")
        if td < start_date or td > end_date:
            continue
        o = _dec_str(opens[i] if i < len(opens) else None)
        h = _dec_str(highs[i] if i < len(highs) else None)
        l = _dec_str(lows[i] if i < len(lows) else None)
        c = _dec_str(closes[i] if i < len(closes) else None)
        if o and h and l and c:
            by_date[td] = {"trade_date": td, "open": o, "high": h, "low": l, "close": c}
    return [by_date[d] for d in sorted(by_date)]


def main() -> None:
    parser = argparse.ArgumentParser(description="四厂隔离采集 Phase 1C-1 核心利率（4 组）与汇率/美元指数（2 组）。")
    parser.add_argument("--workspace", type=Path, default=REPO_ROOT, help="工作区根目录")
    parser.add_argument("--start-year", type=int, default=2010, help="美债/EFFR/汇率起始年份（默认 2010）")
    parser.add_argument("--end-year", type=int, default=2026, help="截止年份（默认 2026）")
    parser.add_argument("--dry-run", action="store_true", help="仅校验不写盘")
    args = parser.parse_args()

    macro_root = args.workspace.resolve() / "data" / "scenario" / "macro"
    rates_dir = macro_root / "rates"
    fx_dir = macro_root / "fx"

    t0 = time.monotonic()
    breaker = CircuitBreaker()
    results: dict[str, list[dict[str, Any]]] = {}
    errors: list[str] = []
    lock = threading.Lock()

    def _task_em() -> None:
        try:
            with httpx.Client(timeout=25.0, follow_redirects=True) as cli:
                lpr, cn_bond = fetch_cn_rates_em(cli, breaker)
                with lock:
                    results["cn_lpr"] = lpr
                    results["cn_gov_bond_yield"] = cn_bond
                print(f"  [EM_DC] cn_lpr={len(lpr)}, cn_gov_bond_yield={len(cn_bond)}", flush=True)
        except CircuitBreakerTripped:
            pass
        except Exception as exc:
            with lock:
                errors.append(f"EM_DC: {exc!r}")
            print(f"  [EM_DC][ERR] {exc!r}", flush=True)

    def _task_nyfed() -> None:
        try:
            with httpx.Client(timeout=25.0, follow_redirects=True) as cli:
                effr = fetch_us_fed_effr(cli, args.start_year, args.end_year, breaker)
                with lock:
                    results["us_fed_effr"] = effr
                print(f"  [NYFED] us_fed_effr={len(effr)}", flush=True)
        except CircuitBreakerTripped:
            pass
        except Exception as exc:
            with lock:
                errors.append(f"NYFED: {exc!r}")
            print(f"  [NYFED][ERR] {exc!r}", flush=True)

    def _task_treasury() -> None:
        try:
            with httpx.Client(timeout=25.0, follow_redirects=True) as cli:
                ust = fetch_us_treasury_yield(cli, args.start_year, args.end_year, breaker)
                with lock:
                    results["us_treasury_yield"] = ust
                print(f"  [TREASURY] us_treasury_yield={len(ust)}", flush=True)
        except CircuitBreakerTripped:
            pass
        except Exception as exc:
            with lock:
                errors.append(f"TREASURY: {exc!r}")
            print(f"  [TREASURY][ERR] {exc!r}", flush=True)

    def _task_fx_dxy() -> None:
        try:
            with httpx.Client(timeout=25.0, follow_redirects=True) as cli:
                fx = fetch_fx_ecb(cli, f"{args.start_year}-01-01", f"{args.end_year}-12-31", breaker)
                dxy = fetch_dxy_yahoo(cli, "2005-01-01", f"{args.end_year}-12-31", breaker)
                with lock:
                    results["fx_rates_daily"] = fx
                    results["dxy_daily"] = dxy
                print(f"  [ECB+YH] fx_rates_daily={len(fx)}, dxy_daily={len(dxy)}", flush=True)
        except CircuitBreakerTripped:
            pass
        except Exception as exc:
            with lock:
                errors.append(f"FX_DXY: {exc!r}")
            print(f"  [FX_DXY][ERR] {exc!r}", flush=True)

    print(f"Fetching Phase 1C-1 rates & FX ({args.start_year}~{args.end_year}) across 4 isolated vendor threads...", flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [
            pool.submit(_task_em),
            pool.submit(_task_nyfed),
            pool.submit(_task_treasury),
            pool.submit(_task_fx_dxy),
        ]
        for f in futs:
            f.result()

    if breaker.tripped:
        print(f"FATAL CIRCUIT BREAKER: {breaker.trip_reason}", file=sys.stderr, flush=True)
        sys.exit(EXIT_RATE_LIMIT_CIRCUIT_BREAKER)

    file_map = {
        "cn_lpr": (rates_dir / "cn_lpr.jsonl", "effective_date"),
        "cn_gov_bond_yield": (rates_dir / "cn_gov_bond_yield.jsonl", "trade_date"),
        "us_fed_effr": (rates_dir / "us_fed_effr.jsonl", "effective_date"),
        "us_treasury_yield": (rates_dir / "us_treasury_yield.jsonl", "trade_date"),
        "fx_rates_daily": (fx_dir / "fx_rates_daily.jsonl", "trade_date"),
        "dxy_daily": (fx_dir / "dxy_daily.jsonl", "trade_date"),
    }

    print("\n=== VALIDATION & WRITE SUMMARY ===", flush=True)
    for key, (path, date_col) in file_map.items():
        rows = results.get(key) or []
        prev = ""
        for r in rows:
            d = r[date_col]
            if d <= prev:
                raise ValueError(f"{key}: non-monotonic date {d} <= {prev}")
            prev = d
        if not args.dry_run and rows:
            _write_jsonl_atomic(path, rows)
        rng = f"{rows[0][date_col]}~{rows[-1][date_col]}" if rows else "EMPTY"
        print(f"  {key:20s} | rows={len(rows):5d} | range={rng} | latest={rows[-1] if rows else None}", flush=True)

    print(f"\nDONE in {round(time.monotonic() - t0, 1)}s | errors={len(errors)}", flush=True)
    if errors:
        print("ERRORS:", errors, file=sys.stderr, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
