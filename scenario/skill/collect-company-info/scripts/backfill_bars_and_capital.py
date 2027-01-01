"""三厂物理隔离并发（VendorPacer）无损回填日线原始成交额 amount 并拉取股本变动表 share_capital.json。

遵循 scenario/skill/scenario-api-standards 与 collect-company-info 契约：
1. 绝不调用高危 push2his.eastmoney.com；
2. 轨道 1（Tier 1 官方 API：Baostock，单厂 concurrency=1）负责 SSE/SZSE A 股全历史 amount 回填
   （单次请求获取全历史，精度至分，远低于 20 QPS 安全线；若个别退市/早期日期缺失则按需降级腾讯兜底）；
3. 轨道 2（Tier 3 腾讯 newfqkline/get，单厂 concurrency=1）负责 HKEX/BSE amount 回填，
   与轨道 1 共用同一套分级 VWAP 物理区间硬断言防止 10/100/10000 倍单位错配；
4. 轨道 3（Tier 3 东财 datacenter-web，单厂 concurrency=1）负责全市场 share_capital.json
   （A 股/北交所 RPT_F10_EH_EQUITY，港股 RPT_HKF10_INFO_EQUITY）；
5. 内置线程安全双熔断器（HTTP 429/403 零重试累计 3 次、单厂连续 TCP 静默断连 3 次或单轨连续失败 5 只，
   立即停止所有轨道、落盘局部报告并以退出码 42 退出），支持分片（--shards-file / --shard）与零浪费断点续传。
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
EXIT_RATE_LIMIT_CIRCUIT_BREAKER = 42
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class CircuitBreakerTripped(RuntimeError):
    """触发防封 IP 熔断（HTTP 429/403 或连续 TCP 静默断连 / 连续标的失败）。"""


class VendorPacer:
    """按外部厂商/域名物理隔离并发数与最小请求间隔（跨厂商并行、单厂商串行限速）。"""

    def __init__(self, max_concurrency: int = 1, min_interval_sec: float = 0.6) -> None:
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


class DualCircuitBreaker:
    """线程安全双熔断器：监控 HTTP 429/403 零重试、TCP 静默断连与单轨连续标的失败。"""

    def __init__(
        self,
        *,
        max_rate_limit_hits: int = 3,
        max_tcp_disconnect_streak: int = 3,
        max_consecutive_sec_failures: int = 5,
    ) -> None:
        self._lock = threading.Lock()
        self.stop_event = threading.Event()
        self.max_rate_limit_hits = max_rate_limit_hits
        self.max_tcp_disconnect_streak = max_tcp_disconnect_streak
        self.max_consecutive_sec_failures = max_consecutive_sec_failures
        self.rate_limit_hits: dict[str, int] = {}
        self.tcp_disconnect_streak: dict[str, int] = {}
        self.sec_failure_streak: dict[str, int] = {}
        self.trip_reason: str | None = None

    @property
    def tripped(self) -> bool:
        return self.stop_event.is_set()

    def check(self) -> None:
        if self.stop_event.is_set():
            raise CircuitBreakerTripped(self.trip_reason or "circuit breaker tripped")

    def record_vendor_ok(self, vendor: str) -> None:
        with self._lock:
            self.tcp_disconnect_streak[vendor] = 0

    def record_rate_limit(self, vendor: str, detail: str) -> None:
        with self._lock:
            self.rate_limit_hits[vendor] = self.rate_limit_hits.get(vendor, 0) + 1
            hits = self.rate_limit_hits[vendor]
            if hits >= self.max_rate_limit_hits and not self.stop_event.is_set():
                self.trip_reason = f"RATE_LIMIT_CIRCUIT_BREAKER [{vendor}] hits={hits}: {detail}"
                self.stop_event.set()
        if self.stop_event.is_set():
            raise CircuitBreakerTripped(self.trip_reason or detail)

    def record_tcp_disconnect(self, vendor: str, detail: str) -> None:
        with self._lock:
            self.tcp_disconnect_streak[vendor] = self.tcp_disconnect_streak.get(vendor, 0) + 1
            streak = self.tcp_disconnect_streak[vendor]
            if streak >= self.max_tcp_disconnect_streak and not self.stop_event.is_set():
                self.trip_reason = f"TCP_DISCONNECT_CIRCUIT_BREAKER [{vendor}] streak={streak}: {detail}"
                self.stop_event.set()
        if self.stop_event.is_set():
            raise CircuitBreakerTripped(self.trip_reason or detail)

    def record_security_ok(self, track: str) -> None:
        with self._lock:
            self.sec_failure_streak[track] = 0

    def record_security_failure(self, track: str, detail: str) -> None:
        with self._lock:
            self.sec_failure_streak[track] = self.sec_failure_streak.get(track, 0) + 1
            streak = self.sec_failure_streak[track]
            if streak >= self.max_consecutive_sec_failures and not self.stop_event.is_set():
                self.trip_reason = f"CONSECUTIVE_FAILURE_CIRCUIT_BREAKER [{track}] streak={streak}: {detail}"
                self.stop_event.set()
        if self.stop_event.is_set():
            raise CircuitBreakerTripped(self.trip_reason or detail)


BAOSTOCK_PACER = VendorPacer(max_concurrency=1, min_interval_sec=0.25)
TENCENT_PACER = VendorPacer(max_concurrency=1, min_interval_sec=0.60)
EM_DC_PACER = VendorPacer(max_concurrency=1, min_interval_sec=0.70)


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


def _baostock_symbol(exchange: str, code: str) -> str:
    if exchange == "SSE":
        return f"sh.{code}"
    if exchange == "SZSE":
        return f"sz.{code}"
    raise ValueError(f"Baostock only supports SSE/SZSE, got {exchange}.{code}")


def fetch_amount_baostock(
    bs_module: Any,
    exchange: str,
    code: str,
    *,
    min_date: str,
    max_date: str,
    breaker: DualCircuitBreaker,
) -> tuple[dict[str, str], dict[str, str]]:
    """通过 Tier 1 官方 API Baostock 一次拉取 A 股全历史不复权成交额（元）与换手率。"""
    breaker.check()
    sym = _baostock_symbol(exchange, code)
    try:
        with BAOSTOCK_PACER:
            breaker.check()
            rs = bs_module.query_history_k_data_plus(
                sym,
                "date,amount,turn",
                start_date=min_date,
                end_date=max_date,
                frequency="d",
                adjustflag="3",
            )
    except Exception as exc:
        breaker.record_tcp_disconnect("baostock", f"{sym}: {exc!r}")
        raise

    if getattr(rs, "error_code", "0") != "0":
        msg = f"{sym}: error_code={rs.error_code} msg={rs.error_msg}"
        breaker.record_tcp_disconnect("baostock", msg)
        raise RuntimeError(f"Baostock query error: {msg}")

    breaker.record_vendor_ok("baostock")
    amounts: dict[str, str] = {}
    reported_tr: dict[str, str] = {}
    while rs.next():
        row = rs.get_row_data()
        if len(row) < 3:
            continue
        td = str(row[0])[:10]
        raw_amt = row[1]
        if raw_amt not in (None, "", "-"):
            try:
                amounts[td] = _dec_str(raw_amt)
            except InvalidOperation:
                pass
        raw_tr = row[2]
        if raw_tr not in (None, "", "-"):
            reported_tr[td] = str(raw_tr)
    return amounts, reported_tr


def _fetch_tencent_newfqkline_segment(
    cli: httpx.Client,
    sym: str,
    start_date: str,
    end_date: str,
    breaker: DualCircuitBreaker,
) -> list[list[Any]]:
    breaker.check()
    url = (
        "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get"
        f"?param={sym},day,{start_date},{end_date},2000,"
    )
    try:
        with TENCENT_PACER:
            breaker.check()
            resp = cli.get(url, headers={"User-Agent": UA, "Connection": "close"})
    except (httpx.RemoteProtocolError, httpx.ConnectError, httpx.ReadTimeout) as exc:
        breaker.record_tcp_disconnect("tencent", f"{sym} {start_date}..{end_date}: {exc!r}")
        raise

    if resp.status_code in (429, 403):
        breaker.record_rate_limit("tencent", f"HTTP {resp.status_code} for {sym}")
        raise RuntimeError(f"RATE_LIMIT_HIT: Tencent HTTP {resp.status_code} for {sym}")
    resp.raise_for_status()
    breaker.record_vendor_ok("tencent")

    payload = resp.json()
    data = payload.get("data")
    if not isinstance(data, dict):
        return []
    node = data.get(sym)
    if not isinstance(node, dict):
        return []
    return node.get("day") or []


def fetch_amount_tencent(
    cli: httpx.Client,
    exchange: str,
    code: str,
    *,
    min_date: str,
    max_date: str,
    breaker: DualCircuitBreaker,
) -> tuple[dict[str, str], dict[str, str]]:
    """按 7 年切片从腾讯 newfqkline 拉取原始成交额（统一转元/港元）与盘面换手率。"""
    symbols = [_tencent_symbol(exchange, code)]
    if exchange == "BSE" and code.startswith(("83", "87", "88")):
        symbols.append(f"bj920{code[-3:]}")

    start_year = max(1990, int(min_date[:4]))
    end_year = int(max_date[:4])

    amounts: dict[str, str] = {}
    reported_tr: dict[str, str] = {}

    for sym in symbols:
        y = start_year
        while y <= end_year:
            y_end = min(y + 6, end_year)
            rows = _fetch_tencent_newfqkline_segment(
                cli, sym, f"{y}-01-01", f"{y_end}-12-31", breaker
            )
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
    *,
    bars_path: Path,
    exchange: str,
    code: str,
    primary_vendor: str,
    bs_module: Any | None,
    tx_cli: httpx.Client,
    breaker: DualCircuitBreaker,
    dry_run: bool = False,
    skip_existing: bool = True,
) -> dict[str, Any]:
    """左连接无损回填既有 daily_bars.jsonl 的 amount，执行分级 VWAP 物理区间校验。"""
    raw_lines = [line for line in bars_path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    bars = [json.loads(line) for line in raw_lines]
    if not bars:
        return {
            "status": "empty_bars",
            "source": "none",
            "total_bars": 0,
            "filled": 0,
            "still_null": 0,
            "coverage_pct": 100.0,
            "vwap_status": "ok",
            "vwap_checked": 0,
            "vwap_outliers": 0,
            "reported_tr": {},
        }

    need_dates = [b["trade_date"] for b in bars if b.get("amount") is None]
    already_filled = len(bars) - len(need_dates)
    if skip_existing and (not need_dates or already_filled >= len(bars) * 0.5):
        return {
            "status": "skipped_already_filled",
            "source": "existing",
            "total_bars": len(bars),
            "already_filled": already_filled,
            "filled": 0,
            "still_null": len(need_dates),
            "coverage_pct": round(already_filled * 100 / len(bars), 2),
            "vwap_status": "ok",
            "vwap_checked": 0,
            "vwap_outliers": 0,
            "reported_tr": {},
        }

    min_d = need_dates[0] if need_dates else bars[0]["trade_date"]
    max_d = need_dates[-1] if need_dates else bars[-1]["trade_date"]

    amounts: dict[str, str] = {}
    reported_tr: dict[str, str] = {}
    used_sources: list[str] = []

    if primary_vendor == "baostock" and exchange in ("SSE", "SZSE") and bs_module is not None:
        bs_amt, bs_tr = fetch_amount_baostock(
            bs_module, exchange, code, min_date=min_d, max_date=max_d, breaker=breaker
        )
        amounts.update(bs_amt)
        reported_tr.update(bs_tr)
        used_sources.append("baostock")

        # 若仍有非零成交量的缺失日期（如退市老股或早期缺口），仅对缺失时间窗降级腾讯兜底
        missing_nonzero_dates = [
            b["trade_date"]
            for b in bars
            if b.get("amount") is None
            and b["trade_date"] not in amounts
            and Decimal(str(b["volume"])) > 0
        ]
        if missing_nonzero_dates:
            tx_amt, tx_tr = fetch_amount_tencent(
                tx_cli,
                exchange,
                code,
                min_date=missing_nonzero_dates[0],
                max_date=missing_nonzero_dates[-1],
                breaker=breaker,
            )
            for d in missing_nonzero_dates:
                if d in tx_amt:
                    amounts[d] = tx_amt[d]
            for d, v in tx_tr.items():
                reported_tr.setdefault(d, v)
            used_sources.append("tencent_fallback")
    else:
        tx_amt, tx_tr = fetch_amount_tencent(
            tx_cli, exchange, code, min_date=min_d, max_date=max_d, breaker=breaker
        )
        amounts.update(tx_amt)
        reported_tr.update(tx_tr)
        used_sources.append("tencent")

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
                    # 港股极低价仙股（<0.1 港元）允许稍宽的四舍五入容差，常规股严格 0.90~1.10
                    lo_mul = Decimal("0.85") if (exchange == "HKEX" and low_p < Decimal("0.10")) else Decimal("0.90")
                    hi_mul = Decimal("1.15") if (exchange == "HKEX" and low_p < Decimal("0.10")) else Decimal("1.10")
                    if not (low_p * lo_mul <= vwap <= high_p * hi_mul):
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
    if outlier_ratio > 0.05:
        vwap_status = "quarantined"
    elif outlier_ratio > 0.02:
        vwap_status = "warning"
    else:
        vwap_status = "ok"

    if not dry_run and vwap_status != "quarantined":
        tmp = bars_path.with_suffix(".jsonl.tmp")
        tmp.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in updated_bars) + "\n",
            encoding="utf-8",
        )
        tmp.replace(bars_path)

    return {
        "status": "quarantined" if vwap_status == "quarantined" else "ok",
        "source": "+".join(used_sources),
        "total_bars": len(bars),
        "already_filled": len(bars) - len(need_dates),
        "filled": 0 if vwap_status == "quarantined" else filled,
        "still_null": still_null,
        "coverage_pct": round((len(bars) - still_null) * 100 / len(bars), 2),
        "vwap_status": vwap_status,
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
    breaker: DualCircuitBreaker,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    page = 1
    while True:
        breaker.check()
        params = {
            "reportName": report_name,
            "columns": "ALL",
            "pageNumber": str(page),
            "pageSize": "500",
            "sortColumns": sort_col,
            "sortTypes": "1",
            "filter": filter_expr,
        }
        try:
            with EM_DC_PACER:
                breaker.check()
                resp = cli.get(
                    "https://datacenter-web.eastmoney.com/api/data/v1/get",
                    params=params,
                    headers={"User-Agent": UA, "Referer": "https://data.eastmoney.com/", "Connection": "close"},
                )
        except (httpx.RemoteProtocolError, httpx.ConnectError, httpx.ReadTimeout) as exc:
            breaker.record_tcp_disconnect("em_dc", f"{report_name} {filter_expr} p={page}: {exc!r}")
            raise

        if resp.status_code in (429, 403):
            breaker.record_rate_limit("em_dc", f"HTTP {resp.status_code} ({report_name} {filter_expr})")
            raise RuntimeError(f"RATE_LIMIT_HIT: Eastmoney DC HTTP {resp.status_code} ({report_name})")
        resp.raise_for_status()
        breaker.record_vendor_ok("em_dc")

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
    breaker: DualCircuitBreaker,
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
                cli, "RPT_F10_EH_EQUITY", f'(SECURITY_CODE="{c}")', "END_DATE", breaker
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
            cli, "RPT_HKF10_INFO_EQUITY", f'(SECURITY_CODE="{code}")', "CHANGE_DATE", breaker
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


def _load_existing_capital(cap_path: Path) -> list[dict[str, Any]] | None:
    if not cap_path.exists():
        return None
    try:
        obj = json.loads(cap_path.read_text(encoding="utf-8"))
        if isinstance(obj, dict) and isinstance(obj.get("records"), list):
            return obj["records"]
    except Exception:
        return None
    return None


def _as_of_join_sample(
    bars_path: Path,
    cap_records: list[dict[str, Any]],
    reported_tr: dict[str, str],
) -> dict[str, Any] | None:
    """选取最近一个有成交量与盘面换手率的交易日，演练内存 As-Of Join 反算换手率与市值。"""
    if not cap_records or not bars_path.exists():
        return None
    bars = [json.loads(x) for x in bars_path.read_text(encoding="utf-8-sig").splitlines() if x.strip()]
    first_eff = cap_records[0]["effective_date"]
    chosen = None
    for b in reversed(bars):
        td = b["trade_date"]
        if td < first_eff:
            break
        if Decimal(str(b["volume"])) > 0 and td in reported_tr and reported_tr[td] not in ("0", "0.00", "0.000000"):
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
    tot_mc = close * tot_sh / Decimal("100000000")
    flt_mc = close * flt_sh / Decimal("100000000")

    return {
        "trade_date": td,
        "close": str(close),
        "vwap": f"{vwap:.4f}" if vwap is not None else None,
        "calc_turnover_rate_pct": f"{calc_tr:.4f}" if calc_tr is not None else None,
        "vendor_reported_tr_pct": reported_tr.get(td),
        "total_market_cap_yi": f"{tot_mc:.2f}",
        "float_market_cap_yi": f"{flt_mc:.2f}",
        "capital_effective_date": active_cap["effective_date"],
    }


def _resolve_target_ids(args: argparse.Namespace, reg: dict[str, Any]) -> list[int]:
    if args.shards_file:
        if not args.shard:
            raise SystemExit("使用 --shards-file 时必须同时指定 --shard <1..N>")
        shard_data = json.loads(args.shards_file.read_text(encoding="utf-8"))
        shards = shard_data.get("shards") or []
        if args.shard < 1 or args.shard > len(shards):
            raise SystemExit(f"--shard 越界: {args.shard}（总片数 {len(shards)}）")
        return [int(x) for x in shards[args.shard - 1]["company_ids"]]
    if args.company_ids:
        return [int(x.strip()) for x in args.company_ids.split(",") if x.strip()]
    if args.all:
        return sorted(int(k) for k in reg.keys())
    raise SystemExit("必须指定 --company-ids、--shards-file + --shard 或 --all")


def main() -> None:
    parser = argparse.ArgumentParser(description="三厂隔离无损回填日线原始成交额 amount 并拉取股本变动表 share_capital.json。")
    parser.add_argument("--workspace", type=Path, default=REPO_ROOT, help="工作区根目录")
    parser.add_argument("--company-ids", type=str, help="逗号分隔的目标 company_id")
    parser.add_argument("--shards-file", type=Path, help="分片计划 JSON 路径")
    parser.add_argument("--shard", type=int, help="要执行的分片序号（1-indexed）")
    parser.add_argument("--all", action="store_true", help="处理 companies.json 中的全部公司")
    parser.add_argument(
        "--vendor-mode",
        choices=("three-vendor", "two-vendor"),
        default="three-vendor",
        help="three-vendor: Baostock(A股) + 腾讯(港/北交所) + 东财数据中心(股本)；two-vendor: 腾讯 + 东财数据中心",
    )
    parser.add_argument("--no-skip-existing", action="store_true", help="强制重拉已满 amount 或已有 share_capital.json 的证券")
    parser.add_argument("--dry-run", action="store_true", help="仅校验不写盘")
    parser.add_argument("--report-out", type=Path, help="输出汇总报告 JSON 路径")
    args = parser.parse_args()

    skip_existing = not args.no_skip_existing
    scenario_root = args.workspace.resolve() / "data" / "scenario"
    reg = json.loads((scenario_root / "companies.json").read_text(encoding="utf-8"))["records"]
    target_ids = _resolve_target_ids(args, reg)

    tasks: list[tuple[int, str, str, str, str, str]] = []
    for cid in target_ids:
        rec = reg[str(cid)]
        for sec in rec.get("securities", []):
            tasks.append((cid, rec["dir_name"], rec["canonical_name"], sec["security_id"], sec["exchange"], sec["code"]))

    bs_tasks = [t for t in tasks if t[4] in ("SSE", "SZSE")] if args.vendor_mode == "three-vendor" else []
    tx_tasks = [t for t in tasks if t[4] not in ("SSE", "SZSE")] if args.vendor_mode == "three-vendor" else list(tasks)

    print(
        f"Start backfill ({args.vendor_mode}): {len(target_ids)} companies / {len(tasks)} securities "
        f"[baostock={len(bs_tasks)}, tencent={len(tx_tasks)}, em_dc={len(tasks)}] skip_existing={skip_existing}",
        flush=True,
    )

    t0 = time.monotonic()
    breaker = DualCircuitBreaker()
    amount_results: dict[str, dict[str, Any]] = {}
    capital_results: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, Any]] = []
    lock = threading.Lock()

    def _run_baostock_track() -> None:
        if not bs_tasks:
            return
        import baostock as bs

        lg = bs.login()
        if lg.error_code != "0":
            breaker.record_tcp_disconnect("baostock", f"login failed: {lg.error_code} {lg.error_msg}")
            raise RuntimeError(f"Baostock login failed: {lg.error_code} {lg.error_msg}")
        try:
            with httpx.Client(timeout=20.0, follow_redirects=True) as tx_cli:
                for cid, dn, cname, sid, ex, code in bs_tasks:
                    if breaker.tripped:
                        break
                    bars_path = scenario_root / "companies" / dn / "markets" / sid / "daily_bars.jsonl"
                    if not bars_path.exists():
                        continue
                    try:
                        res = backfill_security_amount(
                            bars_path=bars_path,
                            exchange=ex,
                            code=code,
                            primary_vendor="baostock",
                            bs_module=bs,
                            tx_cli=tx_cli,
                            breaker=breaker,
                            dry_run=args.dry_run,
                            skip_existing=skip_existing,
                        )
                        with lock:
                            amount_results[f"{dn}/{sid}"] = res
                        breaker.record_security_ok("baostock")
                        if res["status"] != "skipped_already_filled":
                            print(
                                f"  [BS-AMT] {dn} {sid}: +{res['filled']} (null={res['still_null']}, "
                                f"cov={res['coverage_pct']}%, vwap={res['vwap_status']}:{res['vwap_outliers']}/{res['vwap_checked']}, src={res['source']})",
                                flush=True,
                            )
                    except CircuitBreakerTripped:
                        break
                    except Exception as exc:
                        with lock:
                            errors.append({"track": "baostock", "company_id": cid, "security_id": sid, "error": repr(exc)})
                        print(f"  [BS-AMT][ERR] {dn} {sid}: {exc!r}", flush=True)
                        try:
                            breaker.record_security_failure("baostock", f"{sid}: {exc!r}")
                        except CircuitBreakerTripped:
                            break
        finally:
            try:
                bs.logout()
            except Exception:
                pass

    def _run_tencent_track() -> None:
        if not tx_tasks:
            return
        with httpx.Client(timeout=20.0, follow_redirects=True) as tx_cli:
            for cid, dn, cname, sid, ex, code in tx_tasks:
                if breaker.tripped:
                    break
                bars_path = scenario_root / "companies" / dn / "markets" / sid / "daily_bars.jsonl"
                if not bars_path.exists():
                    continue
                try:
                    res = backfill_security_amount(
                        bars_path=bars_path,
                        exchange=ex,
                        code=code,
                        primary_vendor="tencent",
                        bs_module=None,
                        tx_cli=tx_cli,
                        breaker=breaker,
                        dry_run=args.dry_run,
                        skip_existing=skip_existing,
                    )
                    with lock:
                        amount_results[f"{dn}/{sid}"] = res
                    breaker.record_security_ok("tencent")
                    if res["status"] != "skipped_already_filled":
                        print(
                            f"  [TX-AMT] {dn} {sid}: +{res['filled']} (null={res['still_null']}, "
                            f"cov={res['coverage_pct']}%, vwap={res['vwap_status']}:{res['vwap_outliers']}/{res['vwap_checked']})",
                            flush=True,
                        )
                except CircuitBreakerTripped:
                    break
                except Exception as exc:
                    with lock:
                        errors.append({"track": "tencent", "company_id": cid, "security_id": sid, "error": repr(exc)})
                    print(f"  [TX-AMT][ERR] {dn} {sid}: {exc!r}", flush=True)
                    try:
                        breaker.record_security_failure("tencent", f"{sid}: {exc!r}")
                    except CircuitBreakerTripped:
                        break

    def _run_capital_track() -> None:
        with httpx.Client(timeout=20.0, follow_redirects=True) as cli:
            for cid, dn, cname, sid, ex, code in tasks:
                if breaker.tripped:
                    break
                mdir = scenario_root / "companies" / dn / "markets" / sid
                if not mdir.exists():
                    continue
                cap_path = mdir / "share_capital.json"
                if skip_existing:
                    existing = _load_existing_capital(cap_path)
                    if existing is not None:
                        rng = f"{existing[0]['effective_date']}~{existing[-1]['effective_date']}" if existing else "EMPTY"
                        with lock:
                            capital_results[f"{dn}/{sid}"] = {
                                "status": "skipped_existing",
                                "records_count": len(existing),
                                "range": rng,
                                "records": existing,
                            }
                        continue
                try:
                    records = fetch_share_capital(cli, ex, code, breaker)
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
                    with lock:
                        capital_results[f"{dn}/{sid}"] = {
                            "status": "empty_capital" if not records else "ok",
                            "records_count": len(records),
                            "range": rng,
                            "records": records,
                        }
                    breaker.record_security_ok("em_dc")
                    print(f"  [EM-CAP] {dn} {sid}: records={len(records)} ({rng})", flush=True)
                except CircuitBreakerTripped:
                    break
                except Exception as exc:
                    with lock:
                        errors.append({"track": "em_dc", "company_id": cid, "security_id": sid, "error": repr(exc)})
                    print(f"  [EM-CAP][ERR] {dn} {sid}: {exc!r}", flush=True)
                    try:
                        breaker.record_security_failure("em_dc", f"{sid}: {exc!r}")
                    except CircuitBreakerTripped:
                        break

    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [
            pool.submit(_run_baostock_track),
            pool.submit(_run_tencent_track),
            pool.submit(_run_capital_track),
        ]
        for f in futs:
            f.result()

    elapsed = round(time.monotonic() - t0, 1)
    summary_rows: list[dict[str, Any]] = []
    vwap_warnings: list[dict[str, Any]] = []
    vwap_quarantined: list[dict[str, Any]] = []
    empty_cap: list[str] = []

    for cid, dn, cname, sid, ex, code in tasks:
        key = f"{dn}/{sid}"
        bars_path = scenario_root / "companies" / dn / "markets" / sid / "daily_bars.jsonl"
        ar = amount_results.get(key, {})
        cr = capital_results.get(key, {})
        sample = None
        if len(tasks) <= 20:
            sample = _as_of_join_sample(bars_path, cr.get("records", []), ar.get("reported_tr", {}))
        row = {
            "company_id": cid,
            "dir_name": dn,
            "canonical_name": cname,
            "security_id": sid,
            "amount_status": ar.get("status", "not_run"),
            "amount_source": ar.get("source", ""),
            "amount_total_bars": ar.get("total_bars", 0),
            "amount_filled": ar.get("filled", 0),
            "amount_still_null": ar.get("still_null", 0),
            "amount_coverage_pct": ar.get("coverage_pct", 0.0),
            "vwap_status": ar.get("vwap_status", "not_run"),
            "vwap_outliers": ar.get("vwap_outliers", 0),
            "vwap_checked": ar.get("vwap_checked", 0),
            "share_capital_status": cr.get("status", "not_run"),
            "share_capital_records": cr.get("records_count", 0),
            "share_capital_range": cr.get("range", "EMPTY"),
            "sample_verification": sample,
        }
        summary_rows.append(row)
        if ar.get("vwap_status") == "warning":
            vwap_warnings.append({"security_id": sid, "dir_name": dn, "outliers": ar.get("vwap_outliers"), "checked": ar.get("vwap_checked"), "samples": ar.get("outlier_samples", [])})
        elif ar.get("vwap_status") == "quarantined":
            vwap_quarantined.append({"security_id": sid, "dir_name": dn, "outliers": ar.get("vwap_outliers"), "checked": ar.get("vwap_checked"), "samples": ar.get("outlier_samples", [])})
        if cr.get("status") == "empty_capital":
            empty_cap.append(f"{dn}/{sid}")

    report = {
        "generated_at": _utc_now(),
        "vendor_mode": args.vendor_mode,
        "shard": args.shard,
        "elapsed_sec": elapsed,
        "companies_count": len(target_ids),
        "securities_count": len(tasks),
        "circuit_breaker_tripped": breaker.tripped,
        "trip_reason": breaker.trip_reason,
        "errors_count": len(errors),
        "errors": errors,
        "vwap_warnings_count": len(vwap_warnings),
        "vwap_warnings": vwap_warnings,
        "vwap_quarantined_count": len(vwap_quarantined),
        "vwap_quarantined": vwap_quarantined,
        "empty_capital_count": len(empty_cap),
        "empty_capital_securities": empty_cap,
        "results": summary_rows,
    }

    if args.report_out:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Report written -> {args.report_out}", flush=True)

    print(
        f"\n=== BACKFILL DONE in {elapsed}s | companies={len(target_ids)} sec={len(tasks)} "
        f"| errs={len(errors)} vwap_warn={len(vwap_warnings)} vwap_quar={len(vwap_quarantined)} "
        f"empty_cap={len(empty_cap)} breaker={breaker.tripped} ===",
        flush=True,
    )
    if len(tasks) <= 20:
        for r in summary_rows:
            sv = r["sample_verification"] or {}
            print(
                f"  {r['security_id']:12s} {r['canonical_name']:6s} | src={r['amount_source']:10s} cov={r['amount_coverage_pct']:6.2f}% "
                f"| cap={r['share_capital_records']:3d} | date={sv.get('trade_date')} "
                f"calc_tr={sv.get('calc_turnover_rate_pct')}% vs vendor={sv.get('vendor_reported_tr_pct')}% "
                f"| tot_mc={sv.get('total_market_cap_yi')}亿 flt_mc={sv.get('float_market_cap_yi')}亿",
                flush=True,
            )

    if breaker.tripped:
        print(f"FATAL CIRCUIT BREAKER: {breaker.trip_reason}", file=sys.stderr, flush=True)
        sys.exit(EXIT_RATE_LIMIT_CIRCUIT_BREAKER)


if __name__ == "__main__":
    main()
