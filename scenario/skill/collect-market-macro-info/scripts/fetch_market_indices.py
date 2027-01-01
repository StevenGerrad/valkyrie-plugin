"""三厂隔离并发（VendorPacer）采集 Phase 1C-1 的 15 条核心宽基指数日线与官方原始估值。

遵循 scenario/skill/scenario-api-standards 与 collect-market-macro-info 契约：
1. 绝不调用高危 push2his.eastmoney.com；
2. 仅落盘最原始客观事实（OHLC + volume + amount + 官方原始 pe_ttm），严禁落盘分位数与均线；
3. 三厂物理隔离（单厂严格 concurrency=1）：
   - Baostock（Tier 1，min_interval=0.25s）：A 股宽基日线与元级精准成交额；
   - 中证官网 csindex（Tier 2，min_interval=1.50s）：7 条中证/上证系指数官方滚动 pe_ttm（peg）及科创 50 主力日线；
   - Yahoo Finance（Tier 3，min_interval=1.00s）：港股 3 条与美股 3 条指数日线；
4. 内置 socket 全局超时（防 Baostock 原始 TCP 永久阻塞）与双熔断退出码 42。
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import socket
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
    """按外部厂商物理隔离并发与最小间隔。"""

    def __init__(self, max_concurrency: int = 1, min_interval_sec: float = 1.0) -> None:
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
    """线程安全双熔断器（HTTP 429/403 零重试累计 3 次或单厂连续断连 3 次即停批）。"""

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


BAOSTOCK_PACER = VendorPacer(max_concurrency=1, min_interval_sec=0.25)
CSINDEX_PACER = VendorPacer(max_concurrency=1, min_interval_sec=1.50)
YAHOO_PACER = VendorPacer(max_concurrency=1, min_interval_sec=1.00)
TENCENT_PACER = VendorPacer(max_concurrency=1, min_interval_sec=0.60)

# 15 条核心宽基指数标准注册清单
CORE_INDICES: list[dict[str, Any]] = [
    {"index_id": "SSE.000001", "code": "000001", "name": "上证综指", "market": "CN", "currency": "CNY", "provider": "csindex", "bs_sym": "sh.000001", "cs_code": "000001", "has_official_valuation": True},
    {"index_id": "SZSE.399001", "code": "399001", "name": "深证成指", "market": "CN", "currency": "CNY", "provider": "szse", "bs_sym": "sz.399001", "cs_code": None, "has_official_valuation": False},
    {"index_id": "CSI.000300", "code": "000300", "name": "沪深300", "market": "CN", "currency": "CNY", "provider": "csindex", "bs_sym": "sh.000300", "cs_code": "000300", "has_official_valuation": True},
    {"index_id": "SSE.000016", "code": "000016", "name": "上证50", "market": "CN", "currency": "CNY", "provider": "csindex", "bs_sym": "sh.000016", "cs_code": "000016", "has_official_valuation": True},
    {"index_id": "CSI.000905", "code": "000905", "name": "中证500", "market": "CN", "currency": "CNY", "provider": "csindex", "bs_sym": "sh.000905", "cs_code": "000905", "has_official_valuation": True},
    {"index_id": "CSI.000852", "code": "000852", "name": "中证1000", "market": "CN", "currency": "CNY", "provider": "csindex", "bs_sym": "sh.000852", "cs_code": "000852", "has_official_valuation": True},
    {"index_id": "SZSE.399006", "code": "399006", "name": "创业板指", "market": "CN", "currency": "CNY", "provider": "szse", "bs_sym": "sz.399006", "cs_code": None, "has_official_valuation": False},
    {"index_id": "SSE.000688", "code": "000688", "name": "科创50", "market": "CN", "currency": "CNY", "provider": "csindex", "bs_sym": None, "cs_code": "000688", "has_official_valuation": True},
    {"index_id": "CSI.000922", "code": "000922", "name": "中证红利", "market": "CN", "currency": "CNY", "provider": "csindex", "bs_sym": "sh.000922", "cs_code": "000922", "has_official_valuation": True},
    {"index_id": "HKEX.HSI", "code": "HSI", "name": "恒生指数", "market": "HK", "currency": "HKD", "provider": "hsi", "yahoo_sym": "^HSI", "tx_sym": "hkHSI", "has_official_valuation": False},
    {"index_id": "HKEX.HSTECH", "code": "HSTECH", "name": "恒生科技指数", "market": "HK", "currency": "HKD", "provider": "hsi", "tx_sym": "hkHSTECH", "has_official_valuation": False},
    {"index_id": "HKEX.HSCEI", "code": "HSCEI", "name": "恒生国企指数", "market": "HK", "currency": "HKD", "provider": "hsi", "yahoo_sym": "^HSCE", "tx_sym": "hkHSCEI", "has_official_valuation": False},
    {"index_id": "US.SPX", "code": "SPX", "name": "标普500", "market": "US", "currency": "USD", "provider": "spglobal", "yahoo_sym": "^GSPC", "has_official_valuation": False},
    {"index_id": "US.IXIC", "code": "IXIC", "name": "纳斯达克综合", "market": "US", "currency": "USD", "provider": "nasdaq", "yahoo_sym": "^IXIC", "has_official_valuation": False},
    {"index_id": "US.DJI", "code": "DJI", "name": "道琼斯工业", "market": "US", "currency": "USD", "provider": "spglobal", "yahoo_sym": "^DJI", "has_official_valuation": False},
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dec_str(val: Any) -> str | None:
    if val in (None, "", "-", "None"):
        return None
    try:
        d = Decimal(str(val))
    except InvalidOperation:
        return None
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def _fetch_baostock_index(
    bs_mod: Any,
    sym: str,
    start_date: str,
    end_date: str,
    breaker: CircuitBreaker,
) -> list[dict[str, Any]]:
    breaker.check()
    try:
        with BAOSTOCK_PACER:
            breaker.check()
            rs = bs_mod.query_history_k_data_plus(
                sym,
                "date,open,high,low,close,volume,amount",
                start_date=start_date,
                end_date=end_date,
                frequency="d",
                adjustflag="3",
            )
    except Exception as exc:
        breaker.hit_tcp("baostock", f"{sym}: {exc!r}")
        raise

    if getattr(rs, "error_code", "0") != "0":
        breaker.hit_tcp("baostock", f"{sym}: {rs.error_code} {rs.error_msg}")
        raise RuntimeError(f"Baostock error for {sym}: {rs.error_code} {rs.error_msg}")

    breaker.ok("baostock")
    by_date: dict[str, dict[str, Any]] = {}
    while rs.next():
        row = rs.get_row_data()
        if len(row) < 7:
            continue
        td = str(row[0])[:10]
        o, h, l, c = _dec_str(row[1]), _dec_str(row[2]), _dec_str(row[3]), _dec_str(row[4])
        if not (td and o and h and l and c):
            continue
        by_date[td] = {
            "trade_date": td,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": _dec_str(row[5]),
            "amount": _dec_str(row[6]),
        }
    return [by_date[d] for d in sorted(by_date)]


def _fetch_tencent_hk_index(
    cli: httpx.Client,
    tx_sym: str,
    start_year: int,
    end_year: int,
    breaker: CircuitBreaker,
) -> list[dict[str, Any]]:
    """按 7 年切片从腾讯 newfqkline 拉取港股指数日线与原始成交额（港元）。"""
    by_date: dict[str, dict[str, Any]] = {}
    y = start_year
    while y <= end_year:
        breaker.check()
        y_end = min(y + 6, end_year)
        url = (
            "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get"
            f"?param={tx_sym},day,{y}-01-01,{y_end}-12-31,2000,"
        )
        try:
            with TENCENT_PACER:
                breaker.check()
                resp = cli.get(url, headers={"User-Agent": UA, "Connection": "close"})
        except (httpx.RemoteProtocolError, httpx.ConnectError, httpx.ReadTimeout) as exc:
            breaker.hit_tcp("tencent", f"{tx_sym} {y}..{y_end}: {exc!r}")
            raise
        if resp.status_code in (429, 403):
            breaker.hit_rate_limit("tencent", f"HTTP {resp.status_code} for {tx_sym}")
            raise RuntimeError(f"Tencent HTTP {resp.status_code} for {tx_sym}")
        resp.raise_for_status()
        breaker.ok("tencent")
        node = (resp.json().get("data") or {}).get(tx_sym) or {}
        for row in node.get("day") or []:
            if not isinstance(row, list) or len(row) < 9:
                continue
            td = str(row[0])[:10]
            o, c, h, l = _dec_str(row[1]), _dec_str(row[2]), _dec_str(row[3]), _dec_str(row[4])
            if not (td and o and h and l and c):
                continue
            # 腾讯港股指数第 [8] 列为万港元（第 [5] 列亦为港元成交额而非股数），故 volume 置 null、amount 存港元
            amt: str | None = None
            if row[8] not in (None, "", "-"):
                try:
                    amt = _dec_str(Decimal(str(row[8])) * Decimal("10000"))
                except InvalidOperation:
                    amt = None
            by_date[td] = {
                "trade_date": td,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": None,
                "amount": amt,
            }
        y = y_end + 1
    return [by_date[d] for d in sorted(by_date)]


def _fetch_csindex(
    cli: httpx.Client,
    cs_code: str,
    start_year: int,
    end_year: int,
    breaker: CircuitBreaker,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按 5 年分段从中证官网拉取原始日线与官方滚动 pe_ttm（peg）。"""
    bars_by_date: dict[str, dict[str, Any]] = {}
    vals_by_date: dict[str, dict[str, Any]] = {}

    y = start_year
    while y <= end_year:
        breaker.check()
        y_end = min(y + 4, end_year)
        url = (
            "https://www.csindex.com.cn/csindex-home/perf/index-perf"
            f"?indexCode={cs_code}&startDate={y}0101&endDate={y_end}1231"
        )
        try:
            with CSINDEX_PACER:
                breaker.check()
                resp = cli.get(
                    url,
                    headers={"User-Agent": UA, "Referer": "https://www.csindex.com.cn/", "Connection": "close"},
                )
        except (httpx.RemoteProtocolError, httpx.ConnectError, httpx.ReadTimeout) as exc:
            breaker.hit_tcp("csindex", f"{cs_code} {y}..{y_end}: {exc!r}")
            raise

        if resp.status_code in (429, 403):
            breaker.hit_rate_limit("csindex", f"HTTP {resp.status_code} for {cs_code}")
            raise RuntimeError(f"csindex HTTP {resp.status_code} for {cs_code}")
        resp.raise_for_status()
        breaker.ok("csindex")

        rows = resp.json().get("data") or []
        for r in rows:
            raw_d = str(r.get("tradeDate") or "").strip()
            if len(raw_d) == 8 and raw_d.isdigit():
                td = f"{raw_d[:4]}-{raw_d[4:6]}-{raw_d[6:8]}"
            elif len(raw_d) >= 10:
                td = raw_d[:10]
            else:
                continue

            o, h, l, c = _dec_str(r.get("open")), _dec_str(r.get("high")), _dec_str(r.get("low")), _dec_str(r.get("close"))
            vol = _dec_str(r.get("tradingVol"))
            raw_val = r.get("tradingValue")
            amt: str | None = None
            if raw_val not in (None, "", "-"):
                try:
                    # 中证官网 tradingValue 原始单位为“亿元”，统一折算为“元”
                    amt = _dec_str(Decimal(str(raw_val)) * Decimal("100000000"))
                except InvalidOperation:
                    amt = None

            if o and h and l and c:
                bars_by_date[td] = {
                    "trade_date": td,
                    "open": o,
                    "high": h,
                    "low": l,
                    "close": c,
                    "volume": vol,
                    "amount": amt,
                }

            pe = _dec_str(r.get("peg"))
            if pe is not None:
                vals_by_date[td] = {
                    "trade_date": td,
                    "pe_ttm": pe,
                    "pb": None,
                    "dividend_yield": None,
                    "source": "csindex",
                }
        y = y_end + 1

    return (
        [bars_by_date[d] for d in sorted(bars_by_date)],
        [vals_by_date[d] for d in sorted(vals_by_date)],
    )


def _fetch_yahoo_index(
    cli: httpx.Client,
    yahoo_sym: str,
    start_date: str,
    end_date: str,
    breaker: CircuitBreaker,
) -> list[dict[str, Any]]:
    breaker.check()
    p1 = int(datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    p2 = int(datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()) + 86400
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_sym}?period1={p1}&period2={p2}&interval=1d"
    try:
        with YAHOO_PACER:
            breaker.check()
            resp = cli.get(url, headers={"User-Agent": UA, "Connection": "close"})
    except (httpx.RemoteProtocolError, httpx.ConnectError, httpx.ReadTimeout) as exc:
        breaker.hit_tcp("yahoo", f"{yahoo_sym}: {exc!r}")
        raise

    if resp.status_code in (429, 403):
        breaker.hit_rate_limit("yahoo", f"HTTP {resp.status_code} for {yahoo_sym}")
        raise RuntimeError(f"Yahoo HTTP {resp.status_code} for {yahoo_sym}")
    resp.raise_for_status()
    breaker.ok("yahoo")

    res = ((resp.json().get("chart") or {}).get("result") or [{}])[0]
    ts_list = res.get("timestamp") or []
    quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    vols = quote.get("volume") or []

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
        if not (o and h and l and c):
            continue
        v_raw = vols[i] if i < len(vols) else None
        vol = _dec_str(int(v_raw)) if v_raw is not None else None
        by_date[td] = {
            "trade_date": td,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": vol,
            "amount": None,
        }
    return [by_date[d] for d in sorted(by_date)]


def _fetch_tencent_hk_index(
    cli: httpx.Client,
    tx_sym: str,
    start_year: int,
    end_year: int,
    breaker: CircuitBreaker,
) -> list[dict[str, Any]]:
    """按 7 年切片从腾讯 newfqkline 拉取港股指数日线与原始成交额（港元）。"""
    by_date: dict[str, dict[str, Any]] = {}
    y = start_year
    while y <= end_year:
        breaker.check()
        y_end = min(y + 6, end_year)
        url = (
            "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get"
            f"?param={tx_sym},day,{y}-01-01,{y_end}-12-31,2000,"
        )
        try:
            with TENCENT_PACER:
                breaker.check()
                resp = cli.get(url, headers={"User-Agent": UA, "Connection": "close"})
        except (httpx.RemoteProtocolError, httpx.ConnectError, httpx.ReadTimeout) as exc:
            breaker.hit_tcp("tencent", f"{tx_sym} {y}..{y_end}: {exc!r}")
            raise
        if resp.status_code in (429, 403):
            breaker.hit_rate_limit("tencent", f"HTTP {resp.status_code} for {tx_sym}")
            raise RuntimeError(f"Tencent HTTP {resp.status_code} for {tx_sym}")
        resp.raise_for_status()
        breaker.ok("tencent")
        node = (resp.json().get("data") or {}).get(tx_sym) or {}
        for row in node.get("day") or []:
            if not isinstance(row, list) or len(row) < 9:
                continue
            td = str(row[0])[:10]
            o, c, h, l = _dec_str(row[1]), _dec_str(row[2]), _dec_str(row[3]), _dec_str(row[4])
            if not (td and o and h and l and c):
                continue
            # 腾讯港股指数第 [8] 列为万港元（第 [5] 列亦为港元成交额而非股数），故 volume 置 null、amount 存港元
            amt: str | None = None
            if row[8] not in (None, "", "-"):
                try:
                    amt = _dec_str(Decimal(str(row[8])) * Decimal("10000"))
                except InvalidOperation:
                    amt = None
            by_date[td] = {
                "trade_date": td,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": None,
                "amount": amt,
            }
        y = y_end + 1
    return [by_date[d] for d in sorted(by_date)]


def _validate_bars(bars: list[dict[str, Any]]) -> dict[str, Any]:
    prev_d = ""
    ohlc_bad = 0
    amt_cnt = 0
    for b in bars:
        td = b["trade_date"]
        if td <= prev_d:
            raise ValueError(f"Non-monotonic trade_date: {td} <= {prev_d}")
        prev_d = td
        o, h, l, c = Decimal(b["open"]), Decimal(b["high"]), Decimal(b["low"]), Decimal(b["close"])
        if l > min(o, c) or h < max(o, c):
            ohlc_bad += 1
        if b.get("amount") is not None:
            amt_cnt += 1
    return {
        "rows": len(bars),
        "start": bars[0]["trade_date"] if bars else None,
        "end": bars[-1]["trade_date"] if bars else None,
        "amount_rows": amt_cnt,
        "ohlc_bad": ohlc_bad,
    }


def _write_jsonl_atomic(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".jsonl.tmp")
    tmp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    tmp.replace(path)


def main() -> None:
    socket.setdefaulttimeout(20)
    parser = argparse.ArgumentParser(description="三厂隔离采集 Phase 1C-1 的 15 条核心宽基指数日线与官方原始估值。")
    parser.add_argument("--workspace", type=Path, default=REPO_ROOT, help="工作区根目录")
    parser.add_argument("--index-ids", type=str, help="逗号分隔的目标 index_id（默认拉取全部 15 条）")
    parser.add_argument("--start-date", type=str, default="2005-01-01", help="起始日期 YYYY-MM-DD")
    parser.add_argument("--end-date", type=str, default="2026-12-31", help="截止日期 YYYY-MM-DD")
    parser.add_argument("--dry-run", action="store_true", help="仅校验不写盘")
    args = parser.parse_args()

    market_root = args.workspace.resolve() / "data" / "scenario" / "market"
    indices_dir = market_root / "indices"
    start_year = int(args.start_date[:4])
    end_year = int(args.end_date[:4])

    if args.index_ids:
        want = {x.strip() for x in args.index_ids.split(",") if x.strip()}
        targets = [cfg for cfg in CORE_INDICES if cfg["index_id"] in want]
    else:
        targets = list(CORE_INDICES)

    print(f"Fetching {len(targets)} core indices ({args.start_date} ~ {args.end_date}) with 3-vendor VendorPacer...", flush=True)
    t0 = time.monotonic()
    breaker = CircuitBreaker()
    bars_map: dict[str, list[dict[str, Any]]] = {}
    cs_bars_map: dict[str, list[dict[str, Any]]] = {}
    tx_bars_map: dict[str, list[dict[str, Any]]] = {}
    vals_map: dict[str, list[dict[str, Any]]] = {}
    errors: list[str] = []
    lock = threading.Lock()

    bs_targets = [c for c in targets if c.get("bs_sym")]
    cs_targets = [c for c in targets if c.get("cs_code")]
    yh_targets = [c for c in targets if c.get("yahoo_sym")]
    tx_targets = [c for c in targets if c.get("tx_sym")]

    def _run_baostock() -> None:
        if not bs_targets:
            return
        import baostock as bs

        lg = bs.login()
        if lg.error_code != "0":
            breaker.hit_tcp("baostock", f"login failed: {lg.error_code} {lg.error_msg}")
            raise RuntimeError(f"Baostock login failed: {lg.error_code}")
        try:
            for cfg in bs_targets:
                if breaker.tripped:
                    break
                iid = cfg["index_id"]
                try:
                    rows = _fetch_baostock_index(bs, cfg["bs_sym"], args.start_date, args.end_date, breaker)
                    with lock:
                        bars_map[iid] = rows
                    print(f"  [BS] {iid:12s} {cfg['name']:8s}: bars={len(rows)}", flush=True)
                except CircuitBreakerTripped:
                    break
                except Exception as exc:
                    with lock:
                        errors.append(f"BS {iid}: {exc!r}")
                    print(f"  [BS][ERR] {iid}: {exc!r}", flush=True)
        finally:
            try:
                bs.logout()
            except Exception:
                pass

    def _run_csindex() -> None:
        if not cs_targets:
            return
        with httpx.Client(timeout=20.0, follow_redirects=True) as cli:
            for cfg in cs_targets:
                if breaker.tripped:
                    break
                iid = cfg["index_id"]
                try:
                    b_rows, v_rows = _fetch_csindex(cli, cfg["cs_code"], start_year, end_year, breaker)
                    with lock:
                        cs_bars_map[iid] = b_rows
                        vals_map[iid] = v_rows
                    print(f"  [CS] {iid:12s} {cfg['name']:8s}: bars={len(b_rows)} val_pe={len(v_rows)}", flush=True)
                except CircuitBreakerTripped:
                    break
                except Exception as exc:
                    with lock:
                        errors.append(f"CS {iid}: {exc!r}")
                    print(f"  [CS][ERR] {iid}: {exc!r}", flush=True)

    def _run_yahoo() -> None:
        if not yh_targets:
            return
        with httpx.Client(timeout=20.0, follow_redirects=True) as cli:
            for cfg in yh_targets:
                if breaker.tripped:
                    break
                iid = cfg["index_id"]
                try:
                    rows = _fetch_yahoo_index(cli, cfg["yahoo_sym"], args.start_date, args.end_date, breaker)
                    with lock:
                        bars_map[iid] = rows
                    print(f"  [YH] {iid:12s} {cfg['name']:8s}: bars={len(rows)}", flush=True)
                except CircuitBreakerTripped:
                    break
                except Exception as exc:
                    with lock:
                        errors.append(f"YH {iid}: {exc!r}")
                    print(f"  [YH][ERR] {iid}: {exc!r}", flush=True)

    def _run_tencent() -> None:
        if not tx_targets:
            return
        with httpx.Client(timeout=20.0, follow_redirects=True) as cli:
            for cfg in tx_targets:
                if breaker.tripped:
                    break
                iid = cfg["index_id"]
                try:
                    rows = _fetch_tencent_hk_index(cli, cfg["tx_sym"], start_year, end_year, breaker)
                    with lock:
                        tx_bars_map[iid] = rows
                    print(f"  [TX] {iid:12s} {cfg['name']:8s}: bars={len(rows)}", flush=True)
                except CircuitBreakerTripped:
                    break
                except Exception as exc:
                    with lock:
                        errors.append(f"TX {iid}: {exc!r}")
                    print(f"  [TX][ERR] {iid}: {exc!r}", flush=True)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [
            pool.submit(_run_baostock),
            pool.submit(_run_csindex),
            pool.submit(_run_yahoo),
            pool.submit(_run_tencent),
        ]
        for f in futs:
            f.result()

    if breaker.tripped:
        print(f"FATAL CIRCUIT BREAKER: {breaker.trip_reason}", file=sys.stderr, flush=True)
        sys.exit(EXIT_RATE_LIMIT_CIRCUIT_BREAKER)

    # 合并落盘：若 Baostock 无数据（如科创 50）用 csindex；若 Yahoo 无数据（如恒科）用腾讯，并给 HSI/HSCEI 补齐港元成交额
    reg_indices: dict[str, dict[str, Any]] = {}
    print("\n=== VALIDATION & WRITE SUMMARY ===", flush=True)
    for cfg in targets:
        iid = cfg["index_id"]
        bars = bars_map.get(iid) or cs_bars_map.get(iid) or tx_bars_map.get(iid) or []
        if iid in bars_map and iid in tx_bars_map:
            tx_amt_by_date = {r["trade_date"]: r["amount"] for r in tx_bars_map[iid] if r.get("amount") is not None}
            for b in bars:
                if b.get("amount") is None and b["trade_date"] in tx_amt_by_date:
                    b["amount"] = tx_amt_by_date[b["trade_date"]]
        vals = vals_map.get(iid) or []
        stats = _validate_bars(bars)
        if not args.dry_run:
            if bars:
                _write_jsonl_atomic(indices_dir / iid / "daily_bars.jsonl", bars)
            if vals:
                _write_jsonl_atomic(indices_dir / iid / "daily_valuation.jsonl", vals)
        reg_indices[iid] = {
            "index_id": iid,
            "code": cfg["code"],
            "name": cfg["name"],
            "market": cfg["market"],
            "currency": cfg["currency"],
            "provider": cfg["provider"],
            "has_official_valuation": bool(vals),
        }
        pe_rng = f"{vals[0]['trade_date']}~{vals[-1]['trade_date']} ({len(vals)})" if vals else "N/A"
        print(
            f"  {iid:12s} {cfg['name']:8s} | bars={stats['rows']:5d} ({stats['start']}~{stats['end']}) "
            f"| amt={stats['amount_rows']:5d} | ohlc_bad={stats['ohlc_bad']} | pe={pe_rng}",
            flush=True,
        )

    if not args.dry_run and not args.index_ids:
        reg_payload = {
            "schema_version": 1,
            "updated_at": _utc_now(),
            "indices": reg_indices,
        }
        market_root.mkdir(parents=True, exist_ok=True)
        tmp = (market_root / "indices.json").with_suffix(".json.tmp")
        tmp.write_text(json.dumps(reg_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(market_root / "indices.json")

    # 关键历史拐点物理抽检
    sh_map = {r["trade_date"]: r for r in (bars_map.get("SSE.000001") or [])}
    sz_map = {r["trade_date"]: r for r in (bars_map.get("SZSE.399001") or [])}
    if "2024-10-08" in sh_map and "2024-10-08" in sz_map:
        tot = (Decimal(sh_map["2024-10-08"]["amount"]) + Decimal(sz_map["2024-10-08"]["amount"])) / Decimal("1000000000000")
        print(f"\n[CHECK] 2024-10-08 沪深两市总成交额 = {tot:.4f} 万亿元 (预期 ~3.45 万亿)", flush=True)
    csi300_vals = vals_map.get("CSI.000300") or []
    if csi300_vals:
        pes = [Decimal(r["pe_ttm"]) for r in csi300_vals]
        print(f"[CHECK] CSI.000300 官方 pe_ttm: min={min(pes)} max={max(pes)} latest={csi300_vals[-1]}", flush=True)

    elapsed = round(time.monotonic() - t0, 1)
    print(f"\nDONE in {elapsed}s | indices={len(targets)} errors={len(errors)}", flush=True)
    if errors:
        print("ERRORS:", errors, file=sys.stderr, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
