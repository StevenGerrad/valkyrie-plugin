"""采集 Phase 1C-1 全市场官方资金面：A 股两融余额汇总与沪深港通 4 通道官方流水。

遵循 scenario/skill/scenario-api-standards 与 collect-market-macro-info 契约：
1. 仅采交易所官方盘后流水，严拒软件自算主力资金流；
2. 东财数据中心 datacenter-web 严格单厂串行（concurrency=1, min_interval=0.70s），内置双熔断退出码 42；
3. 金额统一折算为对应结算币种“元/港元”（十进制字符串），严守 2024-08-19 北向净买停披客观边界（原样落盘 null）。
"""

from __future__ import annotations

import argparse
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
    """触发防封 IP 熔断。"""


class VendorPacer:
    def __init__(self, max_concurrency: int = 1, min_interval_sec: float = 0.70) -> None:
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
        self.rate_hits = 0
        self.tcp_streak = 0
        self.trip_reason: str | None = None

    def ok(self) -> None:
        with self._lock:
            self.tcp_streak = 0

    def hit_rate_limit(self, detail: str) -> None:
        with self._lock:
            self.rate_hits += 1
            if self.rate_hits >= 3:
                self.trip_reason = f"RATE_LIMIT [em_dc]: {detail}"
                raise CircuitBreakerTripped(self.trip_reason)

    def hit_tcp(self, detail: str) -> None:
        with self._lock:
            self.tcp_streak += 1
            if self.tcp_streak >= 3:
                self.trip_reason = f"TCP_DISCONNECT [em_dc]: {detail}"
                raise CircuitBreakerTripped(self.trip_reason)


EM_DC_PACER = VendorPacer(max_concurrency=1, min_interval_sec=0.70)


def _dec_str(val: Any, mul: Decimal | None = None) -> str | None:
    if val in (None, "", "-", "None"):
        return None
    try:
        d = Decimal(str(val))
    except InvalidOperation:
        return None
    if mul is not None:
        d = d * mul
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def _fetch_em_pages(
    cli: httpx.Client,
    *,
    report_name: str,
    columns: str,
    sort_col: str,
    filter_expr: str | None,
    breaker: CircuitBreaker,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    page = 1
    while True:
        params: dict[str, str] = {
            "reportName": report_name,
            "columns": columns,
            "pageNumber": str(page),
            "pageSize": "500",
            "sortColumns": sort_col,
            "sortTypes": "-1",
        }
        if filter_expr:
            params["filter"] = filter_expr
        try:
            with EM_DC_PACER:
                resp = cli.get(
                    "https://datacenter-web.eastmoney.com/api/data/v1/get",
                    params=params,
                    headers={"User-Agent": UA, "Referer": "https://data.eastmoney.com/", "Connection": "close"},
                )
        except (httpx.RemoteProtocolError, httpx.ConnectError, httpx.ReadTimeout) as exc:
            breaker.hit_tcp(f"{report_name} p={page}: {exc!r}")
            raise

        if resp.status_code in (429, 403):
            breaker.hit_rate_limit(f"HTTP {resp.status_code} ({report_name} p={page})")
            raise RuntimeError(f"EM DC HTTP {resp.status_code}")
        resp.raise_for_status()
        breaker.ok()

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


def _write_jsonl_atomic(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".jsonl.tmp")
    tmp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    tmp.replace(path)


def fetch_cn_margin(cli: httpx.Client, breaker: CircuitBreaker) -> list[dict[str, Any]]:
    raw = _fetch_em_pages(
        cli,
        report_name="RPTA_RZRQ_LSHJ",
        columns="DIM_DATE,RZYE,RQYE,RZRQYE,LTSZ",
        sort_col="DIM_DATE",
        filter_expr=None,
        breaker=breaker,
    )
    by_date: dict[str, dict[str, Any]] = {}
    for r in raw:
        td = str(r.get("DIM_DATE") or "")[:10]
        if len(td) != 10:
            continue
        by_date[td] = {
            "trade_date": td,
            "margin_balance": _dec_str(r.get("RZYE")),
            "short_balance": _dec_str(r.get("RQYE")),
            "total_balance": _dec_str(r.get("RZRQYE")),
            "float_market_cap": _dec_str(r.get("LTSZ")),
            "currency": "CNY",
        }
    return [by_date[d] for d in sorted(by_date)]


def fetch_hsgt(cli: httpx.Client, breaker: CircuitBreaker) -> list[dict[str, Any]]:
    channels = [
        ("001", "northbound_sh", "CNY"),
        ("003", "northbound_sz", "CNY"),
        ("002", "southbound_sh", "HKD"),
        ("004", "southbound_sz", "HKD"),
    ]
    mul = Decimal("1000000")  # 百万元 -> 元/港元
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for mtype, ch_name, ccy in channels:
        raw = _fetch_em_pages(
            cli,
            report_name="RPT_MUTUAL_DEAL_HISTORY",
            columns="MUTUAL_TYPE,TRADE_DATE,BUY_AMT,SELL_AMT,DEAL_AMT,NET_DEAL_AMT",
            sort_col="TRADE_DATE",
            filter_expr=f'(MUTUAL_TYPE="{mtype}")',
            breaker=breaker,
        )
        print(f"  [HSGT] {ch_name:14s} (type={mtype}): raw_rows={len(raw)}", flush=True)
        for r in raw:
            td = str(r.get("TRADE_DATE") or "")[:10]
            if len(td) != 10:
                continue
            by_key[(td, ch_name)] = {
                "trade_date": td,
                "channel": ch_name,
                "currency": ccy,
                "buy_amount": _dec_str(r.get("BUY_AMT"), mul),
                "sell_amount": _dec_str(r.get("SELL_AMT"), mul),
                "total_turnover": _dec_str(r.get("DEAL_AMT"), mul),
                "net_buy_amount": _dec_str(r.get("NET_DEAL_AMT"), mul),
            }
    return [by_key[k] for k in sorted(by_key)]


def main() -> None:
    parser = argparse.ArgumentParser(description="采集 Phase 1C-1 全市场官方资金面（两融汇总与沪深港通）。")
    parser.add_argument("--workspace", type=Path, default=REPO_ROOT, help="工作区根目录")
    parser.add_argument("--dry-run", action="store_true", help="仅校验不写盘")
    args = parser.parse_args()

    flows_dir = args.workspace.resolve() / "data" / "scenario" / "market" / "flows"
    t0 = time.monotonic()
    breaker = CircuitBreaker()

    try:
        with httpx.Client(timeout=25.0, follow_redirects=True) as cli:
            print("Fetching A-share margin summary (RPTA_RZRQ_LSHJ)...", flush=True)
            margin_rows = fetch_cn_margin(cli, breaker)
            print(f"  [MARGIN] rows={len(margin_rows)} ({margin_rows[0]['trade_date']}~{margin_rows[-1]['trade_date']})", flush=True)

            print("Fetching HSGT 4-channel daily flows (RPT_MUTUAL_DEAL_HISTORY)...", flush=True)
            hsgt_rows = fetch_hsgt(cli, breaker)
            print(f"  [HSGT] total_rows={len(hsgt_rows)} ({hsgt_rows[0]['trade_date']}~{hsgt_rows[-1]['trade_date']})", flush=True)
    except CircuitBreakerTripped as exc:
        print(f"FATAL CIRCUIT BREAKER: {exc}", file=sys.stderr, flush=True)
        sys.exit(EXIT_RATE_LIMIT_CIRCUIT_BREAKER)

    # 专项核验：2024-08-19 起北向 net_buy_amount 官方停披边界
    nb_before = [r for r in hsgt_rows if r["channel"] == "northbound_sh" and r["trade_date"] < "2024-08-19" and r["net_buy_amount"] is not None]
    nb_after_nonnull = [r for r in hsgt_rows if r["channel"] == "northbound_sh" and r["trade_date"] >= "2024-08-19" and r["net_buy_amount"] is not None]
    nb_after_turnover = [r for r in hsgt_rows if r["channel"] == "northbound_sh" and r["trade_date"] >= "2024-08-19" and r["total_turnover"] is not None]
    sb_after_net = [r for r in hsgt_rows if r["channel"] == "southbound_sh" and r["trade_date"] >= "2024-08-19" and r["net_buy_amount"] is not None]

    print(
        f"\n[CHECK] 北向沪股通净买入边界: <2024-08-19 非空={len(nb_before)}, >=2024-08-19 非空={len(nb_after_nonnull)} (预期0), "
        f">=2024-08-19 总成交非空={len(nb_after_turnover)} | 南向沪股通 >=2024-08-19 净买入非空={len(sb_after_net)}",
        flush=True,
    )
    print(f"[CHECK] 最新两融样本: {margin_rows[-1]}", flush=True)

    if not args.dry_run:
        _write_jsonl_atomic(flows_dir / "cn_margin_daily.jsonl", margin_rows)
        _write_jsonl_atomic(flows_dir / "hsgt_daily.jsonl", hsgt_rows)

    print(f"\nDONE in {round(time.monotonic() - t0, 1)}s", flush=True)


if __name__ == "__main__":
    main()
