"""场景公司底库分片拉取与生产仓储读回验收通用脚本（遵循 collect-company-info 与 scenario-api-standards Skill）。"""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import html
import json
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any
from urllib.parse import urlparse

import httpx

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scenario.common.enums import Exchange
from scenario.common.index import SecurityCoord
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

MAX_ANN_PDF_BYTES = 15 * 1024 * 1024  # 单份法定公告原件 PDF 硬上限 15 MB
CIRCUIT_BREAKER_EXIT_CODE = 42  # 限流/疑似封禁熔断专用退出码


class RateLimitHitError(RuntimeError):
    """单次请求命中 HTTP 429/403（零重试，立即停止继续冲击同一接口）。"""


class CircuitBreakerTrippedError(RuntimeError):
    """全局限流/连续失败熔断已触发，立即中止整批抓取任务。"""


class _CircuitBreaker:
    """线程安全的全局防封禁熔断器（监测 HTTP 429/403 与连续公司失败）。"""

    def __init__(self, max_rate_limit_hits: int = 3, max_consecutive_failures: int = 5) -> None:
        self._lock = threading.Lock()
        self._abort = threading.Event()
        self.max_rate_limit_hits = max(1, max_rate_limit_hits)
        self.max_consecutive_failures = max(1, max_consecutive_failures)
        self.rate_limit_hits: list[dict[str, Any]] = []
        self.consecutive_failures = 0
        self.tripped_reason: str | None = None

    def configure(self, *, max_rate_limit_hits: int, max_consecutive_failures: int) -> None:
        with self._lock:
            self._abort.clear()
            self.max_rate_limit_hits = max(1, max_rate_limit_hits)
            self.max_consecutive_failures = max(1, max_consecutive_failures)
            self.rate_limit_hits = []
            self.consecutive_failures = 0
            self.tripped_reason = None

    @property
    def is_tripped(self) -> bool:
        return self._abort.is_set()

    def check_aborted(self) -> None:
        if self._abort.is_set():
            raise CircuitBreakerTrippedError(self.tripped_reason or "circuit_breaker_tripped")

    def record_rate_limit(self, status_code: int, url: str) -> None:
        host = urlparse(url).netloc or url
        with self._lock:
            hit = {
                "at": _utc_now(),
                "status_code": status_code,
                "host": host,
                "url": url[:200],
            }
            self.rate_limit_hits.append(hit)
            cnt = len(self.rate_limit_hits)
            print(
                f"!!! [RATE_LIMIT] HTTP {status_code} on {host} "
                f"(hit {cnt}/{self.max_rate_limit_hits}, 0 retry)",
                flush=True,
            )
            if cnt >= self.max_rate_limit_hits and not self._abort.is_set():
                self.tripped_reason = (
                    f"HTTP 429/403 rate-limit hits reached {cnt}/{self.max_rate_limit_hits} "
                    f"(latest: {status_code} on {host})"
                )
                self._abort.set()
                print(f"!!! [CIRCUIT_BREAKER TRIPPED] {self.tripped_reason}", flush=True)

    def record_company_success(self) -> None:
        with self._lock:
            self.consecutive_failures = 0

    def record_company_failure(self, cid: int, name: str, err: str) -> None:
        with self._lock:
            self.consecutive_failures += 1
            if self.consecutive_failures >= self.max_consecutive_failures and not self._abort.is_set():
                self.tripped_reason = (
                    f"Consecutive company failures reached "
                    f"{self.consecutive_failures}/{self.max_consecutive_failures} "
                    f"(latest: [{cid} {name}] {err[:120]})"
                )
                self._abort.set()
                print(f"!!! [CIRCUIT_BREAKER TRIPPED] {self.tripped_reason}", flush=True)

    def summary(self) -> dict[str, Any]:
        with self._lock:
            return {
                "tripped": self._abort.is_set(),
                "tripped_reason": self.tripped_reason,
                "rate_limit_hits_count": len(self.rate_limit_hits),
                "max_rate_limit_hits": self.max_rate_limit_hits,
                "rate_limit_hits": list(self.rate_limit_hits),
                "consecutive_failures": self.consecutive_failures,
                "max_consecutive_failures": self.max_consecutive_failures,
            }


CIRCUIT_BREAKER = _CircuitBreaker()

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
TZ_CN = timezone(timedelta(hours=8))

PERIODIC_REPORT_PATTERNS = (
    "年度报告",
    "半年度报告",
    "第一季度报告",
    "第三季度报告",
    "一季度报告",
    "三季度报告",
    "年度報告",
    "中期報告",
    "全年業績公告",
    "年度業績公告",
    "中期業績公告",
    "年度業績公佈",
    "中期業績公佈",
    "截至二零二一年十二月三十一日止年度業績",
    "截至二零二一年六月三十日止六個月業績",
    "截至二零二零年十二月三十一日止年度業績",
)

ADMIN_NOISE_PATTERNS = (
    "致登記股東",
    "致非登記持有人",
    "申請表格",
    "展示文件",
    "公司通訊之新安排",
    "更換股份過戶登記處",
    "董事名單與其角色和職能",
    "憲章文件",
    "海外監管公告",
    "法律意见书",
    "独立董事述职",
    "独立董事候选人",
    "独立董事提名人",
    "独立董事关于",
    "独立意见",
    "保荐机构核查意见",
    "保荐人",
    "内幕信息知情人",
    "内部控制审计报告",
    "内部控制评价报告",
    "内部控制自我评价",
    "审计报告",
    "财务报表",
    "社会责任报告",
    "可持续发展报告",
    "环境、社会及管治报告",
    "ESG报告",
    "英文版",
    "摘要",
    "议事规则",
    "工作细则",
    "工作制度",
    "管理制度",
    "章程修正案",
    "公司章程",
    "组织章程",
    "組織章程",
    "会议资料",
    "会议文件",
    "专项说明",
    "专项审核报告",
    "鉴证报告",
    "核查意见",
    "监事会决议",
    "董事会决议",
    "獨立董事",
    "核數師",
    "通函",
    "代表委任表格",
    "選擇收取公司通訊",
)

CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("share_repurchase", ("回购", "購回", "翌日披露", "月報表", "注销")),
    ("earnings_guidance", ("业绩预告", "业绩快报", "盈利警告", "盈利喜讯", "正面盈利預告", "季度業績", "業績快報", "業績公佈")),
    ("regulatory_risk", ("问询函", "关注函", "监管函", "立案", "行政处罚", "风险提示", "退市风险", "违约", "诉讼", "仲裁", "澄清公告", "停牌", "复牌")),
    ("ma_restructuring", ("收购", "並購", "并购", "重组", "重整", "出售", "剥离", "分拆", "须予公布的交易", "須予公佈的交易", "主要交易", "非常重大", "关连交易", "關連交易", "关联交易", "合资", "对外投资", "對外投資", "实物分派", "實物分派")),
    ("shareholder_change", ("增持", "减持", "減持", "举牌", "權益變動", "权益变动", "股权转让", "股權轉讓", "持股变动", "简式权益", "详式权益")),
    ("refinancing_equity", ("定向增发", "向特定对象发行", "非公开发行", "配售", "配股", "可转债", "可轉換債券", "限售股", "解禁", "上市流通", "发行股份", "發行股份", "以股代息", "股本结构")),
    ("governance_control", ("实际控制人", "控制权", "辞职", "辭任", "委任", "董事长", "董事長", "首席执行官", "财务总监", "变更董事", "變更董事", "董事變更", "质押", "質押", "冻结", "凍結")),
    ("operating_update", ("销售简报", "銷售簡報", "合同销售", "发电量", "發電量", "产销", "保费", "经营数据", "經營數據", "营业收入简报", "营收简报", "中标", "重大合同", "战略合作")),
    ("equity_incentive", ("股权激励", "股權激勵", "股票期权", "購股權", "股份奖励", "股份獎勵", "员工持股", "限制性股票", "股份計劃")),
    ("dividend_notice", ("分红", "派息", "股息", "权益分派", "股東回報規劃", "股东回报规划", "利润分配", "利潤分配")),
    ("debt_financing", ("公司债", "公司債", "募集说明书", "评级报告", "跟踪评级", "付息", "回售", "票面利率", "超短期融资券", "中期票据", "票據", "债项", "债券", "債券", "摘牌公告")),
]

METADATA_ONLY_CATEGORIES = {"debt_financing", "other"}
CN_YEAR_MAP = str.maketrans("零〇一二三四五六七八九", "00123456789")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dec_str(val: Any) -> str:
    d = Decimal(str(val))
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _merge_iso_windows(existing: list[list[str]], added: list[tuple[str, str]]) -> list[list[str]]:
    pairs: list[tuple[date, date]] = []
    for item in existing or []:
        if len(item) == 2:
            pairs.append((date.fromisoformat(str(item[0])), date.fromisoformat(str(item[1]))))
    for a, b in added or []:
        pairs.append((date.fromisoformat(str(a)), date.fromisoformat(str(b))))
    if not pairs:
        return []
    ordered = sorted((min(s, e), max(s, e)) for s, e in pairs)
    merged: list[list[date]] = [[ordered[0][0], ordered[0][1]]]
    for s, e in ordered[1:]:
        if s <= merged[-1][1] + timedelta(days=1):
            if e > merged[-1][1]:
                merged[-1][1] = e
        else:
            merged.append([s, e])
    return [[a.isoformat(), b.isoformat()] for a, b in merged]


def _update_coverage_file(
    mkt_dir: Path,
    sid: str,
    *,
    bars_ok: bool,
    ca_ok: bool,
    added_fr_windows: list[tuple[str, str]],
    added_ann_windows: list[tuple[str, str]],
    updated_at: str,
) -> None:
    cov_path = mkt_dir / "coverage.json"
    prev: dict[str, Any] = {}
    if cov_path.is_file():
        try:
            prev = json.loads(cov_path.read_text(encoding="utf-8"))
        except Exception:
            prev = {}
    payload = {
        "schema_version": 1,
        "security_id": sid,
        "updated_at": updated_at,
        "daily_bars": "full_history" if bars_ok else prev.get("daily_bars", "missing"),
        "corporate_actions": "full_history" if ca_ok else prev.get("corporate_actions", "missing"),
        "financial_reports_windows": _merge_iso_windows(
            prev.get("financial_reports_windows") or [], added_fr_windows
        ),
        "announcements_windows": _merge_iso_windows(
            prev.get("announcements_windows") or [], added_ann_windows
        ),
    }
    _save_json(cov_path, payload)


def _clean_title(raw: str) -> str:
    text = re.sub(r"<[^>]+>", "", raw or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _em_secid(exchange: str, code: str) -> str:
    if exchange == "SSE":
        return f"1.{code}"
    if exchange in ("SZSE", "BSE"):
        return f"0.{code}"
    if exchange == "HKEX":
        return f"116.{code}"
    raise ValueError(f"Unsupported exchange: {exchange}")


def _yahoo_hk_symbol(code: str) -> str:
    return f"{int(code):04d}.HK"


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


def _request_with_retry(
    cli: httpx.Client,
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    data: dict[str, Any] | None = None,
    timeout: float = 30.0,
    retries: int = 3,
) -> httpx.Response:
    last_exc: Exception | None = None
    for attempt in range(retries):
        CIRCUIT_BREAKER.check_aborted()
        try:
            resp = cli.request(
                method,
                url,
                headers={**headers, "Connection": "close"},
                data=data,
                timeout=timeout,
            )
            if resp.status_code in (429, 403):
                CIRCUIT_BREAKER.record_rate_limit(resp.status_code, url)
                CIRCUIT_BREAKER.check_aborted()
                raise RateLimitHitError(f"HTTP {resp.status_code} (0 retry): {url}")
            resp.raise_for_status()
            return resp
        except httpx.HTTPError as exc:
            last_exc = exc
            CIRCUIT_BREAKER.check_aborted()
            if attempt + 1 < retries:
                time.sleep(1.0 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def fetch_daily_bars_tencent(cli: httpx.Client, exchange: str, code: str) -> list[dict[str, Any]]:
    """兜底：从腾讯 kline/kline 按 2 年切片拉取纯不复权日线。"""
    sym = _tencent_symbol(exchange, code)
    is_a_share = exchange in ("SSE", "SZSE", "BSE")
    bars_by_date: dict[str, dict[str, Any]] = {}
    end_year_max = datetime.now(tz=TZ_CN).year
    for start_y in range(1990, end_year_max + 1, 2):
        end_y = min(start_y + 1, end_year_max)
        url = f"https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param={sym},day,{start_y}-01-01,{end_y}-12-31,640"
        resp = _request_with_retry(cli, "GET", url, headers={"User-Agent": UA})
        data_node = (resp.json().get("data") or {}).get(sym) or {}
        rows = data_node.get("day") or data_node.get("qfqday") or []
        for row in rows:
            if len(row) < 6:
                continue
            trade_date = str(row[0])[:10]
            raw_vol = Decimal(str(row[5]))
            # 腾讯对科创板(688xxx)直接返回“股”，主板/创业板返回“手(100股)”
            shares_vol = raw_vol * Decimal(100) if (is_a_share and not code.startswith("688")) else raw_vol
            bars_by_date[trade_date] = {
                "trade_date": trade_date,
                "open": _dec_str(row[1]),
                "close": _dec_str(row[2]),
                "high": _dec_str(row[3]),
                "low": _dec_str(row[4]),
                "volume": _dec_str(shares_vol),
                "amount": None,
            }
        time.sleep(0.15)
    return [bars_by_date[d] for d in sorted(bars_by_date)]


def fetch_daily_bars_yahoo_hk(cli: httpx.Client, code: str) -> list[dict[str, Any]]:
    """兜底：从 Yahoo Finance 拉取港股上市首日至今全量不复权日线。"""
    sym = _yahoo_hk_symbol(code)
    now_ts = int(time.time())
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1=631152000&period2={now_ts}&interval=1d"
    resp = _request_with_retry(cli, "GET", url, headers={"User-Agent": UA})
    res = ((resp.json().get("chart") or {}).get("result") or [{}])[0]
    ts_list = res.get("timestamp") or []
    quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    vols = quote.get("volume") or []
    bars_by_date: dict[str, dict[str, Any]] = {}
    for i, ts in enumerate(ts_list):
        if i >= len(closes) or closes[i] is None or opens[i] is None:
            continue
        trade_date = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        bars_by_date[trade_date] = {
            "trade_date": trade_date,
            "open": _dec_str(round(float(opens[i]), 4)),
            "high": _dec_str(round(float(highs[i]), 4)),
            "low": _dec_str(round(float(lows[i]), 4)),
            "close": _dec_str(round(float(closes[i]), 4)),
            "volume": _dec_str(int(vols[i] or 0)),
            "amount": None,
        }
    return [bars_by_date[d] for d in sorted(bars_by_date)]


def fetch_daily_bars_sina(cli: httpx.Client, exchange: str, code: str) -> list[dict[str, Any]]:
    """兜底：从新浪财经 CN_MarketData.getKLineData 拉取 A 股/北交所纯不复权日线（成交量原始即为股）。"""
    sym = _tencent_symbol(exchange, code)
    url = (
        "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
        f"CN_MarketData.getKLineData?symbol={sym}&scale=240&ma=no&datalen=2000"
    )
    resp = _request_with_retry(
        cli, "GET", url, headers={"User-Agent": UA, "Referer": "https://finance.sina.com.cn/"}
    )
    rows = resp.json() or []
    bars_by_date: dict[str, dict[str, Any]] = {}
    for row in rows:
        td = str(row.get("day") or "")[:10]
        if not td:
            continue
        bars_by_date[td] = {
            "trade_date": td,
            "open": _dec_str(row["open"]),
            "high": _dec_str(row["high"]),
            "low": _dec_str(row["low"]),
            "close": _dec_str(row["close"]),
            "volume": _dec_str(row["volume"]),
            "amount": None,
        }
    return [bars_by_date[d] for d in sorted(bars_by_date)]


_EM_BARS_LOCK = threading.Lock()
_EM_BARS_CONSEC_FAILS = 0
_EM_BARS_DISABLED = True  # 默认跳过高危 push2his.eastmoney.com（仅显式 --enable-em-bars 开启）
_EM_BARS_SKIP_THRESHOLD = 3


def fetch_daily_bars(cli: httpx.Client, exchange: str, code: str) -> tuple[list[dict[str, Any]], str]:
    """拉取上市首日至今全量纯不复权日线（东财单次快探+进程级快跳 -> 腾讯/新浪/Yahoo 自动降级；北交所自动续接 920 新码）。"""
    global _EM_BARS_CONSEC_FAILS, _EM_BARS_DISABLED

    with _EM_BARS_LOCK:
        skip_em = _EM_BARS_DISABLED

    if not skip_em:
        secid = _em_secid(exchange, code)
        end_ymd = datetime.now(tz=TZ_CN).strftime("%Y%m%d")
        url = (
            "https://push2his.eastmoney.com/api/qt/stock/kline/get"
            f"?secid={secid}&fields1=f1,f2,f3,f4,f5,f6"
            "&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
            f"&klt=101&fqt=0&beg=19900101&end={end_ymd}"
        )
        try:
            resp = _request_with_retry(
                cli,
                "GET",
                url,
                headers={"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"},
                retries=1,
            )
            klines = (resp.json().get("data") or {}).get("klines") or []
            if klines:
                with _EM_BARS_LOCK:
                    _EM_BARS_CONSEC_FAILS = 0
                is_a_share = exchange in ("SSE", "SZSE", "BSE")
                bars_by_date: dict[str, dict[str, Any]] = {}
                for row in klines:
                    parts = row.split(",")
                    trade_date = parts[0]
                    raw_vol = Decimal(parts[5])
                    # 防止科创板(688xxx)成交量单位误乘 100
                    shares_vol = raw_vol * Decimal(100) if (is_a_share and not code.startswith("688")) else raw_vol
                    amount_val = _dec_str(parts[6]) if parts[6] not in ("", "-", None) else None
                    bars_by_date[trade_date] = {
                        "trade_date": trade_date,
                        "open": _dec_str(parts[1]),
                        "high": _dec_str(parts[3]),
                        "low": _dec_str(parts[4]),
                        "close": _dec_str(parts[2]),
                        "volume": _dec_str(shares_vol),
                        "amount": amount_val,
                    }
                return [bars_by_date[d] for d in sorted(bars_by_date)], "eastmoney"
        except CircuitBreakerTrippedError:
            raise
        except Exception as exc:
            print(f"  [fallback] 东财日线失败 ({exchange}.{code}): {exc}", flush=True)
            with _EM_BARS_LOCK:
                _EM_BARS_CONSEC_FAILS += 1
                if not _EM_BARS_DISABLED and _EM_BARS_CONSEC_FAILS >= _EM_BARS_SKIP_THRESHOLD:
                    _EM_BARS_DISABLED = True
                    print(
                        f"  [fallback] 东财日线连续失败 {_EM_BARS_CONSEC_FAILS} 次，"
                        "本进程剩余标的自动跳过东财日线，直连备用源。",
                        flush=True,
                    )

    if exchange == "HKEX":
        try:
            bars = fetch_daily_bars_yahoo_hk(cli, code)
            if bars:
                return bars, "yahoo_finance"
        except CircuitBreakerTrippedError:
            raise
        except Exception as exc:
            print(f"  [fallback] Yahoo 日线失败 ({exchange}.{code}): {exc}", flush=True)
    if exchange == "BSE":
        try:
            bars = fetch_daily_bars_sina(cli, exchange, code)
            if bars:
                # 北交所旧码（83/87/88xxxx）若停在 2025-10-08 前，自动探测并合并 920xxx 新码续接日线
                if code.startswith(("83", "87", "88")) and bars[-1]["trade_date"] <= "2025-10-08":
                    new_code = "920" + code[-3:]
                    try:
                        tail_bars = fetch_daily_bars_sina(cli, exchange, new_code)
                        if tail_bars:
                            merged = {b["trade_date"]: b for b in bars}
                            added = 0
                            for tb in tail_bars:
                                if tb["trade_date"] not in merged:
                                    merged[tb["trade_date"]] = tb
                                    added += 1
                            if added > 0:
                                bars = [merged[d] for d in sorted(merged)]
                                print(
                                    f"  [bse-merge] {exchange}.{code} 自动合并新浪 bj{new_code} 日线 +{added} 条 "
                                    f"({bars[0]['trade_date']}~{bars[-1]['trade_date']})",
                                    flush=True,
                                )
                    except CircuitBreakerTrippedError:
                        raise
                    except Exception as exc:
                        print(f"  [bse-merge] 探测 bj{new_code} 失败 ({exchange}.{code}): {exc}", flush=True)
                return bars, "sina"
        except CircuitBreakerTrippedError:
            raise
        except Exception as exc:
            print(f"  [fallback] 新浪北交所日线失败 ({exchange}.{code}): {exc}", flush=True)
    bars = fetch_daily_bars_tencent(cli, exchange, code)
    if not bars and exchange in ("SSE", "SZSE", "BSE"):
        try:
            sina_bars = fetch_daily_bars_sina(cli, exchange, code)
            if sina_bars:
                return sina_bars, "sina"
        except CircuitBreakerTrippedError:
            raise
        except Exception as exc:
            print(f"  [fallback] 新浪兜底日线失败 ({exchange}.{code}): {exc}", flush=True)
    return bars, "tencent"


def fetch_corporate_actions_a(cli: httpx.Client, code: str) -> list[dict[str, Any]]:
    """拉取 A 股历史分红送转并折算为每 1 股 ISO 20022 标准事件。"""
    events: list[dict[str, Any]] = []
    page = 1
    while True:
        url = (
            "https://datacenter-web.eastmoney.com/api/data/v1/get"
            "?reportName=RPT_SHAREBONUS_DET"
            "&columns=SECURITY_CODE,REPORT_DATE,PLAN_NOTICE_DATE,NOTICE_DATE,"
            "EQUITY_RECORD_DATE,EX_DIVIDEND_DATE,PRETAX_BONUS_RMB,"
            "BONUS_IT_RATIO,BONUS_RATIO,IT_RATIO,ASSIGN_PROGRESS,IMPL_PLAN_PROFILE"
            f'&filter=(SECURITY_CODE="{code}")'
            f"&pageNumber={page}&pageSize=50&sortColumns=EX_DIVIDEND_DATE&sortTypes=1"
        )
        resp = _request_with_retry(
            cli, "GET", url, headers={"User-Agent": UA, "Referer": "https://data.eastmoney.com/"}
        )
        res = resp.json().get("result") or {}
        rows = res.get("data") or []
        for r in rows:
            ex_raw = r.get("EX_DIVIDEND_DATE")
            progress = str(r.get("ASSIGN_PROGRESS") or "")
            if not ex_raw or any(w in progress for w in ("预案", "不分配", "股东大会")):
                continue
            ex_date = str(ex_raw)[:10]
            rec_date = str(r["EQUITY_RECORD_DATE"])[:10] if r.get("EQUITY_RECORD_DATE") else None
            ann_raw = r.get("NOTICE_DATE") or r.get("PLAN_NOTICE_DATE")
            ann_date = str(ann_raw)[:10] if ann_raw else None
            desc = str(r.get("IMPL_PLAN_PROFILE") or "").strip()

            cash10 = r.get("PRETAX_BONUS_RMB")
            if cash10 is not None and Decimal(str(cash10)) > 0:
                events.append(
                    {
                        "event_type": "cash_dividend",
                        "ex_date": ex_date,
                        "record_date": rec_date,
                        "pay_date": ex_date,
                        "announced_at": ann_date,
                        "cash_amount": _dec_str(Decimal(str(cash10)) / Decimal(10)),
                        "description": desc,
                        "source": "eastmoney",
                    }
                )
            bonus_it10 = r.get("BONUS_IT_RATIO")
            if bonus_it10 is not None and Decimal(str(bonus_it10)) > 0:
                split_to = Decimal(1) + Decimal(str(bonus_it10)) / Decimal(10)
                events.append(
                    {
                        "event_type": "stock_dividend",
                        "ex_date": ex_date,
                        "record_date": rec_date,
                        "pay_date": ex_date,
                        "announced_at": ann_date,
                        "split_from": "1",
                        "split_to": _dec_str(split_to),
                        "description": desc,
                        "source": "eastmoney",
                    }
                )
        if page >= int(res.get("pages") or 1):
            break
        page += 1
        time.sleep(0.35)
    events.sort(key=lambda e: (e["ex_date"], e["event_type"]))
    return events


def fetch_corporate_actions_hk(cli: httpx.Client, code: str) -> list[dict[str, Any]]:
    """拉取港股全历史分红拆合股事件并映射为 ISO 20022 标准格式。"""
    sym = _yahoo_hk_symbol(code)
    now_ts = int(time.time())
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
        f"?period1=631152000&period2={now_ts}&interval=1d&events=div,splits"
    )
    try:
        resp = _request_with_retry(cli, "GET", url, headers={"User-Agent": UA})
    except CircuitBreakerTrippedError:
        raise
    except Exception as exc:
        print(f"  [warn] Yahoo HK 除权查询失败 ({sym}): {exc}", flush=True)
        return []
    res = ((resp.json().get("chart") or {}).get("result") or [{}])[0]
    ev_node = res.get("events") or {}
    events: list[dict[str, Any]] = []
    for item in (ev_node.get("dividends") or {}).values():
        ex_date = datetime.fromtimestamp(item["date"], tz=timezone.utc).strftime("%Y-%m-%d")
        amt = Decimal(str(item["amount"]))
        if amt > 0:
            events.append(
                {
                    "event_type": "cash_dividend",
                    "ex_date": ex_date,
                    "record_date": None,
                    "pay_date": None,
                    "announced_at": None,
                    "cash_amount": _dec_str(amt),
                    "description": f"Cash dividend {_dec_str(amt)}",
                    "source": "yahoo_finance",
                }
            )
    for item in (ev_node.get("splits") or {}).values():
        ex_date = datetime.fromtimestamp(item["date"], tz=timezone.utc).strftime("%Y-%m-%d")
        events.append(
            {
                "event_type": "split",
                "ex_date": ex_date,
                "record_date": None,
                "pay_date": None,
                "announced_at": None,
                "split_from": _dec_str(item["denominator"]),
                "split_to": _dec_str(item["numerator"]),
                "description": str(item.get("splitRatio") or f"{item['numerator']}:{item['denominator']}"),
                "source": "yahoo_finance",
            }
        )
    events.sort(key=lambda e: (e["ex_date"], e["event_type"]))
    return events


def _download_pdf(
    cli: httpx.Client, url: str, dest: Path, referer: str, max_bytes: int | None = None
) -> int | None:
    if dest.is_file() and dest.stat().st_size >= 1024:
        with dest.open("rb") as f:
            if f.read(4) == b"%PDF":
                sz = dest.stat().st_size
                if max_bytes is not None and sz > max_bytes:
                    dest.unlink()
                    return None
                return sz
    dest.parent.mkdir(parents=True, exist_ok=True)
    resp = _request_with_retry(
        cli, "GET", url, headers={"User-Agent": UA, "Referer": referer}, timeout=60.0
    )
    data = resp.content
    if len(data) < 1024 or not data.startswith(b"%PDF"):
        raise RuntimeError(f"PDF 校验失败: url={url}, bytes={len(data)}, head={data[:16]!r}")
    if max_bytes is not None and len(data) > max_bytes:
        return None
    dest.write_bytes(data)
    return len(data)


def _infer_a_report_meta(title: str, pub_date: str) -> tuple[str, str] | None:
    skip_words = ("摘要", "英文", "更正", "取消", "提示性", "补充", "审计报告", "财务报告", "社会责任", "可持续发展", "说明", "公告")
    if any(w in title for w in skip_words):
        return None
    m_year = re.search(r"(20\d{2})", title)
    year = m_year.group(1) if m_year else pub_date[:4]
    if "第一季度报告" in title or "一季度报告" in title:
        pe, rt = f"{year}-03-31", "Q1"
    elif "半年度报告" in title or "中期报告" in title:
        pe, rt = f"{year}-06-30", "HY"
    elif "第三季度报告" in title or "三季度报告" in title:
        pe, rt = f"{year}-09-30", "Q3"
    elif "年度报告" in title or "年报" in title:
        pe, rt = f"{year}-12-31", "FY"
    else:
        return None
    return (pe, rt) if pub_date >= pe else None


def fetch_reports_cninfo(
    cli: httpx.Client,
    exchange: str,
    code: str,
    org_id: str,
    reports_dir: Path,
    *,
    report_start: str,
    report_end: str,
) -> list[dict[str, Any]]:
    column = "sse" if exchange == "SSE" else ("szse" if exchange == "SZSE" else "bj")
    headers = {
        "User-Agent": UA,
        "Referer": "https://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search",
        "X-Requested-With": "XMLHttpRequest",
    }
    raw_anns: list[dict[str, Any]] = []
    page = 1
    while True:
        resp = _request_with_retry(
            cli,
            "POST",
            "https://www.cninfo.com.cn/new/hisAnnouncement/query",
            headers=headers,
            data={
                "pageNum": str(page),
                "pageSize": "30",
                "column": column,
                "tabName": "fulltext",
                "stock": f"{code},{org_id}",
                "category": "category_ndbg_szsh;category_bndbg_szsh;category_yjdbg_szsh;category_sjdbg_szsh",
                "seDate": f"{report_start}~{report_end}",
                "isHLtitle": "false",
            },
        )
        payload = resp.json()
        raw_anns.extend(payload.get("announcements") or [])
        if not payload.get("hasMore") or page >= 15:
            break
        page += 1
        time.sleep(0.45)

    seen: set[tuple[str, str, str]] = set()
    records: list[dict[str, Any]] = []
    for ann in raw_anns:
        adj = str(ann.get("adjunctUrl") or "").strip()
        if not adj.lower().endswith(".pdf"):
            continue
        title = _clean_title(str(ann.get("announcementTitle") or ""))
        pub_date = datetime.fromtimestamp(int(ann["announcementTime"]) / 1000.0, tz=TZ_CN).strftime("%Y-%m-%d")
        meta = _infer_a_report_meta(title, pub_date)
        if not meta:
            continue
        period_end, rtype = meta
        key = (pub_date, period_end, rtype)
        if key in seen:
            continue
        seen.add(key)

        pdf_url = "https://static.cninfo.com.cn/" + adj.lstrip("/")
        rel_pdf = f"{pub_date}/{period_end}_{rtype}.pdf"
        _download_pdf(cli, pdf_url, reports_dir / rel_pdf, headers["Referer"])
        records.append(
            {
                "published_at": pub_date,
                "period_end": period_end,
                "report_type": rtype,
                "title": title,
                "source": "cninfo",
                "source_url": pdf_url,
                "local_pdf": rel_pdf,
            }
        )
        time.sleep(0.4)

    records.sort(key=lambda r: (r["published_at"], r["period_end"]), reverse=True)
    return records


def _infer_hk_report_meta(title: str, pub_date: str, is_formal: bool) -> tuple[str, str] | None:
    skip_words = (
        "環境", "社会", "社會", "管治", "ESG", "代表委任", "股東", "通函",
        "選擇", "語言", "更正", "澄清", "發佈會", "发布会", "董事會會議", "董事会会议",
        "補充", "补充", "英文",
    )
    if any(w in title for w in skip_words):
        return None
    norm = title.translate(CN_YEAR_MAP)
    m_year = re.search(r"(20\d{2})", norm)
    year = m_year.group(1) if m_year else pub_date[:4]
    if is_formal:
        if "年報" in title or "年度報告" in title:
            pe, rt = f"{year}-12-31", "FY"
        elif "中期報告" in title or "半年報告" in title or "中報" in title:
            pe, rt = f"{year}-06-30", "HY"
        else:
            return None
    else:
        if ("全年業績" in title or "年度業績" in title) and ("公告" in title or "公佈" in title or "公布" in title):
            pe, rt = f"{year}-12-31", "RESULTS_FY"
        elif "中期業績" in title and ("公告" in title or "公佈" in title or "公布" in title):
            pe, rt = f"{year}-06-30", "RESULTS_HY"
        else:
            return None
    return (pe, rt) if pub_date >= pe else None


def fetch_reports_hkex(
    cli: httpx.Client, stock_id: str, reports_dir: Path, *, report_start: str, report_end: str
) -> list[dict[str, Any]]:
    headers = {
        "User-Agent": UA,
        "Referer": "https://www1.hkexnews.hk/search/titlesearch.xhtml?lang=zh",
    }
    from_d = report_start.replace("-", "")
    to_d = report_end.replace("-", "")

    def _query(t1code: str, row_range: int) -> list[dict[str, Any]]:
        url = (
            "https://www1.hkexnews.hk/search/titleSearchServlet.do"
            f"?sortDir=0&sortByOptions=DateTime&category=0&market=SEHK&stockId={stock_id}"
            f"&documentType=-1&fromDate={from_d}&toDate={to_d}&title=&searchType=1"
            f"&t1code={t1code}&t2Gcode=-2&t2code=-2&rowRange={row_range}&lang=ZH"
        )
        resp = _request_with_retry(cli, "GET", url, headers=headers)
        raw = resp.json().get("result")
        return json.loads(raw) if isinstance(raw, str) else (raw or [])

    formal_rows = _query("40000", 60)
    time.sleep(0.5)
    ann_rows = _query("10000", 180)

    seen: set[tuple[str, str, str]] = set()
    records: list[dict[str, Any]] = []
    for is_formal, rows in [(True, formal_rows), (False, ann_rows)]:
        for item in rows:
            title = _clean_title(str(item.get("TITLE") or ""))
            dt_str = str(item.get("DATE_TIME") or "").strip()
            m_dt = re.match(r"(\d{2})/(\d{2})/(\d{4})(?:\s+(\d{2}:\d{2}))?", dt_str)
            if not m_dt:
                continue
            pub_date = f"{m_dt.group(3)}-{m_dt.group(2)}-{m_dt.group(1)}"
            pub_dt_iso = f"{pub_date} {m_dt.group(4)}" if m_dt.group(4) else pub_date
            meta = _infer_hk_report_meta(title, pub_date, is_formal=is_formal)
            if not meta:
                continue
            period_end, rtype = meta
            key = (pub_date, period_end, rtype)
            if key in seen:
                continue
            seen.add(key)

            file_link = str(item.get("FILE_LINK") or "")
            if not file_link.lower().endswith(".pdf"):
                continue
            pdf_url = "https://www1.hkexnews.hk" + file_link
            rel_pdf = f"{pub_date}/{period_end}_{rtype}.pdf"
            _download_pdf(cli, pdf_url, reports_dir / rel_pdf, headers["Referer"])
            records.append(
                {
                    "published_at": pub_date,
                    "published_datetime": pub_dt_iso,
                    "period_end": period_end,
                    "report_type": rtype,
                    "title": title,
                    "source": "hkexnews",
                    "source_url": pdf_url,
                    "local_pdf": rel_pdf,
                }
            )
            time.sleep(0.45)

    records.sort(key=lambda r: (r["published_at"], r["period_end"]), reverse=True)
    return records


def _parse_hkex_tags(short_text: str) -> list[str]:
    cleaned = _clean_title(short_text)
    if not cleaned:
        return []
    tags: list[str] = []
    head, _, rest = cleaned.partition("-")
    if head.strip():
        tags.append(head.strip())
    m = re.search(r"\[([^\]]+)\]", rest)
    if m:
        for part in m.group(1).split("/"):
            p = part.strip()
            if p and p not in tags:
                tags.append(p)
    return tags


def _is_periodic_or_noise(title: str, tags: list[str], existing_report_urls: set[str], url: str) -> bool:
    if url in existing_report_urls:
        return True
    combined = title + " " + " ".join(tags)
    if any(p in title for p in PERIODIC_REPORT_PATTERNS):
        if not any(k in title for k in ("三個月業績", "九個月業績", "季度業績")):
            return True
    if any(p in combined for p in ADMIN_NOISE_PATTERNS):
        if "回購股份" in combined or "購回股份" in combined:
            return False
        return True
    return False


def _classify_announcement(title: str, tags: list[str]) -> str:
    combined = " ".join(tags) + " " + title
    for cat, kws in CATEGORY_RULES:
        if any(kw in combined for kw in kws):
            return cat
    return "other"


def fetch_announcements_cninfo(
    cli: httpx.Client,
    exchange: str,
    code: str,
    org_id: str,
    existing_report_urls: set[str],
    *,
    ann_start: str,
    ann_end: str,
) -> list[dict[str, Any]]:
    column = "sse" if exchange == "SSE" else ("szse" if exchange == "SZSE" else "bj")
    url = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
    headers = {
        "User-Agent": UA,
        "Referer": "https://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search",
        "X-Requested-With": "XMLHttpRequest",
    }
    by_id: dict[str, dict[str, Any]] = {}
    page = 1
    while True:
        form = {
            "pageNum": str(page),
            "pageSize": "30",
            "column": column,
            "tabName": "fulltext",
            "stock": f"{code},{org_id}",
            "seDate": f"{ann_start}~{ann_end}",
            "category": "",
            "searchkey": "",
            "isHLtitle": "false",
        }
        payload = _request_with_retry(cli, "POST", url, headers=headers, data=form).json()
        anns = payload.get("announcements") or []
        if not anns:
            break
        for item in anns:
            adj_url = str(item.get("adjunctUrl") or "").strip()
            if not adj_url.lower().endswith(".pdf"):
                continue
            pdf_url = "https://static.cninfo.com.cn/" + adj_url.lstrip("/")
            title = _clean_title(str(item.get("announcementTitle") or ""))
            ann_id = str(item.get("announcementId") or "").strip()
            if not ann_id or not title:
                continue
            if _is_periodic_or_noise(title, [], existing_report_urls, pdf_url):
                continue
            dt = datetime.fromtimestamp(int(item["announcementTime"]) / 1000.0, tz=TZ_CN)
            by_id[ann_id] = {
                "announcement_id": ann_id,
                "published_at": dt.strftime("%Y-%m-%d"),
                "published_datetime": dt.strftime("%Y-%m-%d %H:%M"),
                "category": _classify_announcement(title, []),
                "title": title,
                "exchange_tags": [],
                "source": "cninfo",
                "source_urls": [pdf_url],
                "local_pdf": None,
            }
        if not payload.get("hasMore") or page >= 30:
            break
        page += 1
        time.sleep(0.4)
    return list(by_id.values())


def fetch_announcements_hkex(
    cli: httpx.Client,
    stock_id: str,
    existing_report_urls: set[str],
    *,
    ann_start: str,
    ann_end: str,
) -> list[dict[str, Any]]:
    headers = {
        "User-Agent": UA,
        "Referer": "https://www1.hkexnews.hk/search/titlesearch.xhtml?lang=zh",
    }
    from_str = ann_start.replace("-", "")
    to_str = ann_end.replace("-", "")
    by_id: dict[str, dict[str, Any]] = {}
    for t1code in ("10000", "50000", "20000"):
        url = (
            "https://www1.hkexnews.hk/search/titleSearchServlet.do"
            f"?sortDir=0&sortByOptions=DateTime&category=0&market=SEHK"
            f"&stockId={stock_id}&documentType=-1&fromDate={from_str}&toDate={to_str}"
            f"&title=&searchType=1&t1code={t1code}&t2Gcode=-2&t2code=-2"
            "&rowRange=200&lang=ZH"
        )
        payload = _request_with_retry(cli, "GET", url, headers=headers).json()
        raw = payload.get("result")
        rows = json.loads(raw) if isinstance(raw, str) else (raw or [])
        for item in rows:
            file_link = str(item.get("FILE_LINK") or "").strip()
            if not file_link.lower().endswith(".pdf"):
                continue
            pdf_url = "https://www1.hkexnews.hk" + file_link
            news_id = str(item.get("NEWS_ID") or "").strip()
            title = _clean_title(str(item.get("TITLE") or ""))
            tags = _parse_hkex_tags(str(item.get("SHORT_TEXT") or ""))
            if not news_id or not title:
                continue
            if _is_periodic_or_noise(title, tags, existing_report_urls, pdf_url):
                continue
            dt = datetime.strptime(str(item.get("DATE_TIME") or "").strip(), "%d/%m/%Y %H:%M")
            by_id[news_id] = {
                "announcement_id": news_id,
                "published_at": dt.strftime("%Y-%m-%d"),
                "published_datetime": dt.strftime("%Y-%m-%d %H:%M"),
                "category": _classify_announcement(title, tags),
                "title": title,
                "exchange_tags": tags,
                "source": "hkexnews",
                "source_urls": [pdf_url],
                "local_pdf": None,
            }
        time.sleep(0.45)
    return list(by_id.values())


def process_company(
    cli: httpx.Client,
    scenario_root: Path,
    comp: dict[str, Any],
    *,
    report_start: str,
    report_end: str,
    ann_start: str,
    ann_end: str,
    extend_window: bool = False,
    company_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cid = int(comp["company_id"])
    dir_name = comp["dir_name"]
    canonical_name = comp["canonical_name"]
    comp_dir = scenario_root / "companies" / dir_name
    updated_at = _utc_now()
    market_reports: list[dict[str, Any]] = []

    comp_repo = LocalCompanyRepository(scenario_root)
    mkt_repo = LocalMarketDataRepository(scenario_root)
    fr_repo = LocalFinancialReportRepository(scenario_root)
    ann_repo = LocalAnnouncementRepository(scenario_root)

    for sec in comp["securities"]:
        sid = sec["security_id"]
        ex = sec["exchange"]
        code = sec["code"]
        mkt_plan: dict[str, Any] | None = None
        if company_plan is not None:
            mkt_plan = (company_plan.get("markets") or {}).get(sid)
            if mkt_plan is None:
                print(f"\n>>> [{dir_name}] {sid} ({canonical_name}) [plan: already satisfied, skipped]", flush=True)
                continue
        mkt_dir = comp_dir / "markets" / sid
        mkt_dir.mkdir(parents=True, exist_ok=True)
        warnings: list[str] = []
        print(f"\n>>> [{dir_name}] {sid} ({canonical_name})", flush=True)

        # 1. 不复权日线（断点复用）
        bars_path = mkt_dir / "daily_bars.jsonl"
        bar_source = "reused"
        if bars_path.is_file() and bars_path.stat().st_size > 200:
            bars = [json.loads(ln) for ln in bars_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        else:
            bars, bar_source = fetch_daily_bars(cli, ex, code)
            bars_path.write_text(
                "\n".join(json.dumps(b, ensure_ascii=False) for b in bars) + ("\n" if bars else ""),
                encoding="utf-8",
            )
            time.sleep(0.4)
        bars_range = f"{bars[0]['trade_date']}~{bars[-1]['trade_date']}" if bars else "EMPTY"
        print(f"  bars ({bar_source}): {len(bars)} ({bars_range})", flush=True)

        # 2. ISO 20022 除权事件（断点复用）
        actions_path = mkt_dir / "corporate_actions.json"
        if actions_path.is_file() and actions_path.stat().st_size > 50:
            actions = json.loads(actions_path.read_text(encoding="utf-8")).get("events") or []
        else:
            actions = (
                fetch_corporate_actions_a(cli, code)
                if ex in ("SSE", "SZSE", "BSE")
                else fetch_corporate_actions_hk(cli, code)
            )
            _save_json(
                actions_path,
                {
                    "schema_version": 1,
                    "security_id": sid,
                    "currency": sec["currency"],
                    "updated_at": updated_at,
                    "events": actions,
                },
            )
            time.sleep(0.4)
        print(f"  corporate_actions: {len(actions)}", flush=True)

        # 3. 定期财报原件 PDF（支持 --plan-file 多段区间精准合并 / --extend-window / 断点复用）
        reports_dir = mkt_dir / "financial_reports"
        fr_index_path = reports_dir / "index.json"
        has_fr_index = fr_index_path.is_file() and fr_index_path.stat().st_size > 50
        if mkt_plan is not None:
            fr_fetch_windows = [(str(a), str(b)) for a, b in (mkt_plan.get("fr_windows") or [])]
        else:
            fr_fetch_windows = [(report_start, report_end)] if (not has_fr_index or extend_window) else []

        old_reports = (
            json.loads(fr_index_path.read_text(encoding="utf-8")).get("reports") or []
            if has_fr_index
            else []
        )
        if not fr_fetch_windows:
            reports = old_reports
            if not has_fr_index:
                reports_dir.mkdir(parents=True, exist_ok=True)
                _save_json(
                    fr_index_path,
                    {
                        "schema_version": 1,
                        "company_id": cid,
                        "security_id": sid,
                        "canonical_name": canonical_name,
                        "updated_at": updated_at,
                        "reports": [],
                    },
                )
        else:
            reports_dir.mkdir(parents=True, exist_ok=True)
            fetched_reports: list[dict[str, Any]] = []
            for w_start, w_end in fr_fetch_windows:
                seg = (
                    fetch_reports_cninfo(
                        cli, ex, code, sec["cninfo_org_id"], reports_dir,
                        report_start=w_start, report_end=w_end,
                    )
                    if ex in ("SSE", "SZSE", "BSE")
                    else fetch_reports_hkex(
                        cli, sec["hkex_stock_id"], reports_dir,
                        report_start=w_start, report_end=w_end,
                    )
                )
                fetched_reports.extend(seg)
                time.sleep(0.35)

            seen_fr: dict[tuple[str, str, str, str], dict[str, Any]] = {}
            for r in old_reports:
                k = (str(r.get("source_url") or ""), str(r.get("published_at") or ""), str(r.get("period_end") or ""), str(r.get("report_type") or ""))
                seen_fr[k] = r
            added_fr = 0
            for r in fetched_reports:
                k = (str(r.get("source_url") or ""), str(r.get("published_at") or ""), str(r.get("period_end") or ""), str(r.get("report_type") or ""))
                if k not in seen_fr:
                    seen_fr[k] = r
                    added_fr += 1
            reports = sorted(
                seen_fr.values(),
                key=lambda r: (str(r.get("published_at") or ""), str(r.get("period_end") or ""), str(r.get("report_type") or "")),
                reverse=True,
            )
            _save_json(
                fr_index_path,
                {
                    "schema_version": 1,
                    "company_id": cid,
                    "security_id": sid,
                    "canonical_name": canonical_name,
                    "updated_at": updated_at,
                    "reports": reports,
                },
            )
            if old_reports:
                print(f"  financial_reports (merged +{added_fr}, segs={len(fr_fetch_windows)}): {len(reports)} PDFs", flush=True)
        existing_report_urls = {r["source_url"] for r in reports if r.get("source_url")}
        if not (old_reports and fr_fetch_windows):
            print(f"  financial_reports: {len(reports)} PDFs", flush=True)

        # 4. 其他法定公告 10+2 分级落盘（支持 --plan-file 多段区间精准合并 / --extend-window / 断点复用）
        ann_dir = mkt_dir / "announcements"
        ann_index_path = ann_dir / "index.json"
        has_ann_index = ann_index_path.is_file() and ann_index_path.stat().st_size > 50
        if mkt_plan is not None:
            ann_fetch_windows = [(str(a), str(b)) for a, b in (mkt_plan.get("ann_windows") or [])]
        else:
            ann_fetch_windows = [(ann_start, ann_end)] if (not has_ann_index or extend_window) else []

        old_anns = (
            json.loads(ann_index_path.read_text(encoding="utf-8")).get("announcements") or []
            if has_ann_index
            else []
        )
        if not ann_fetch_windows:
            announcements = old_anns
            if not has_ann_index:
                ann_dir.mkdir(parents=True, exist_ok=True)
                _save_json(
                    ann_index_path,
                    {
                        "schema_version": 1,
                        "company_id": cid,
                        "security_id": sid,
                        "canonical_name": canonical_name,
                        "updated_at": updated_at,
                        "announcements": [],
                    },
                )
        else:
            old_by_id = {str(a["announcement_id"]): a for a in old_anns}
            ann_dir.mkdir(parents=True, exist_ok=True)
            fetched_anns_by_id: dict[str, dict[str, Any]] = {}
            for w_start, w_end in ann_fetch_windows:
                seg = (
                    fetch_announcements_cninfo(
                        cli, ex, code, sec["cninfo_org_id"], existing_report_urls,
                        ann_start=w_start, ann_end=w_end,
                    )
                    if ex in ("SSE", "SZSE", "BSE")
                    else fetch_announcements_hkex(
                        cli, sec["hkex_stock_id"], existing_report_urls,
                        ann_start=w_start, ann_end=w_end,
                    )
                )
                for rec in seg:
                    aid = str(rec["announcement_id"])
                    if aid not in old_by_id and aid not in fetched_anns_by_id:
                        fetched_anns_by_id[aid] = rec
                time.sleep(0.35)

            truly_new = list(fetched_anns_by_id.values())
            truly_new.sort(
                key=lambda r: (r["published_at"], r.get("published_datetime") or "", r["announcement_id"]),
                reverse=True,
            )
            referer = "https://www1.hkexnews.hk/" if ex == "HKEX" else "https://www.cninfo.com.cn/"
            for rec in truly_new:
                if rec["category"] in METADATA_ONLY_CATEGORIES:
                    rec["local_pdf"] = None
                    continue
                rel_pdf = f"{rec['published_at']}/{rec['announcement_id']}_{rec['category']}.pdf"
                try:
                    sz = _download_pdf(
                        cli, rec["source_urls"][0], ann_dir / rel_pdf, referer, max_bytes=MAX_ANN_PDF_BYTES,
                    )
                    if sz is None:
                        rec["local_pdf"] = None
                        warnings.append(f"oversized_pdf:{rec['announcement_id']}")
                    else:
                        rec["local_pdf"] = rel_pdf
                except CircuitBreakerTrippedError:
                    raise
                except Exception as exc:
                    rec["local_pdf"] = None
                    warnings.append(f"pdf_download_failed:{rec['announcement_id']}:{exc}")
                time.sleep(0.25)

            announcements = list(old_by_id.values()) + truly_new
            announcements.sort(
                key=lambda r: (r["published_at"], r.get("published_datetime") or "", r["announcement_id"]),
                reverse=True,
            )
            _save_json(
                ann_index_path,
                {
                    "schema_version": 1,
                    "company_id": cid,
                    "security_id": sid,
                    "canonical_name": canonical_name,
                    "updated_at": updated_at,
                    "announcements": announcements,
                },
            )
        ann_pdfs = sum(1 for a in announcements if a.get("local_pdf"))
        print(
            f"  announcements: {len(announcements)} total, {ann_pdfs} PDFs, "
            f"cats={dict(Counter(a['category'] for a in announcements).most_common(5))}",
            flush=True,
        )

        # 5. 正式仓储读回验收
        sec_coord = SecurityCoord(exchange=Exchange(ex), code=code)
        company_entity = comp_repo.get_company_by_security(sec_coord)
        assert company_entity is not None, f"Company not found in companies.json for {sid}"
        loaded_bars = mkt_repo.list_daily_bars(company_entity, sec_coord)
        loaded_ca = mkt_repo.get_corporate_actions(company_entity, sec_coord)
        loaded_fr = fr_repo.get_report_catalog(company_entity, sec_coord)
        loaded_ann = ann_repo.get_announcement_catalog(company_entity, sec_coord)
        assert loaded_ca is not None and loaded_fr is not None and loaded_ann is not None

        for r in loaded_fr.reports:
            p = reports_dir / r.local_pdf
            assert p.is_file() and p.stat().st_size >= 1024 and p.read_bytes()[:4] == b"%PDF", f"Bad FR PDF: {p}"
        for a in loaded_ann.announcements:
            if a.local_pdf is not None:
                p = ann_dir / a.local_pdf
                assert (
                    p.is_file()
                    and 1024 <= p.stat().st_size <= MAX_ANN_PDF_BYTES
                    and p.read_bytes()[:4] == b"%PDF"
                ), f"Bad ANN PDF: {p}"

        # 6. 验收通过后原子合并更新 markets/<SID>/coverage.json 水位线
        _update_coverage_file(
            mkt_dir,
            sid,
            bars_ok=bars_path.is_file() and bars_path.stat().st_size > 200,
            ca_ok=actions_path.is_file() and actions_path.stat().st_size > 50,
            added_fr_windows=fr_fetch_windows,
            added_ann_windows=ann_fetch_windows,
            updated_at=updated_at,
        )

        market_reports.append(
            {
                "security_id": sid,
                "bar_source": bar_source,
                "bars_count": len(loaded_bars),
                "bars_range": bars_range,
                "actions_count": len(loaded_ca.events),
                "reports_count": len(loaded_fr.reports),
                "announcements_count": len(loaded_ann.announcements),
                "announcements_pdfs": ann_pdfs,
                "warnings": warnings,
                "repo_verified": True,
            }
        )

    return {
        "company_id": cid,
        "dir_name": dir_name,
        "canonical_name": canonical_name,
        "markets": market_reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="分片拉取场景底库并执行正式仓储读回验收。")
    parser.add_argument("--workspace", type=Path, default=REPO_ROOT, help="工作区根目录")
    parser.add_argument("--shards-file", type=Path, help="分片清单 JSON 路径（配合 --shard 使用）")
    parser.add_argument("--shard", type=int, help="分片编号（从 1 开始）")
    parser.add_argument("--company-ids", type=str, help="逗号分隔的 company_id 列表（定向重试用）")
    parser.add_argument("--plan-file", type=Path, help="由 plan_scenario_fetch.py 生成的精确多区间差集计划 fetch_plan.json")
    parser.add_argument("--reports-dir", type=Path, required=True, help="分片验收报告输出目录（建议在 .tmp/<batch>/reports）")
    parser.add_argument("--report-start", default="2019-01-01", help="财报拉取起始日期 YYYY-MM-DD")
    parser.add_argument("--report-end", default="2022-05-01", help="财报拉取截止日期 YYYY-MM-DD")
    parser.add_argument("--ann-start", default="2021-01-01", help="公告拉取起始日期 YYYY-MM-DD")
    parser.add_argument("--ann-end", default="2022-05-01", help="公告拉取截止日期 YYYY-MM-DD")
    parser.add_argument("--extend-window", action="store_true", help="增量续窗模式：保留已有日线/除权与 PDF，仅追加合并指定日期区间的新增财报与公告")
    parser.add_argument("--workers", type=int, default=1, help="并发线程数（默认 1，外部免费接口建议 2~3）")
    parser.add_argument("--max-rate-limit-hits", type=int, default=3, help="累计命中 HTTP 429/403 达此阈值即硬熔断（默认 3）")
    parser.add_argument("--max-consecutive-failures", type=int, default=5, help="连续失败公司数达此阈值即硬熔断（默认 5）")
    parser.add_argument("--enable-em-bars", action="store_true", help="显式启用高危东财 push2his 日线探测（默认禁用，遵循 scenario-api-standards）")
    args = parser.parse_args()

    global _EM_BARS_DISABLED, _EM_BARS_CONSEC_FAILS
    _EM_BARS_CONSEC_FAILS = 0
    _EM_BARS_DISABLED = not bool(args.enable_em_bars)

    CIRCUIT_BREAKER.configure(
        max_rate_limit_hits=args.max_rate_limit_hits,
        max_consecutive_failures=args.max_consecutive_failures,
    )

    scenario_root = args.workspace.resolve() / "data" / "scenario"
    registry = json.loads((scenario_root / "companies.json").read_text(encoding="utf-8"))

    plan_companies: dict[str, Any] | None = None
    if args.plan_file:
        plan_companies = json.loads(args.plan_file.read_text(encoding="utf-8")).get("companies") or {}

    if args.shard is not None:
        if not args.shards_file:
            raise SystemExit("使用 --shard 时必须同时指定 --shards-file")
        shards = json.loads(args.shards_file.read_text(encoding="utf-8"))
        cids = [int(x) for x in shards[str(args.shard)]]
        out_name = f"shard_{args.shard}.json"
    elif args.company_ids:
        cids = [int(x.strip()) for x in args.company_ids.split(",") if x.strip()]
        out_name = (
            f"custom_{cids[0]}_to_{cids[-1]}_n{len(cids)}.json"
            if len(cids) > 8
            else f"custom_{'_'.join(str(x) for x in cids)}.json"
        )
    elif plan_companies is not None:
        cids = sorted(int(k) for k in plan_companies.keys())
        out_name = f"plan_n{len(cids)}.json"
    else:
        raise SystemExit("必须指定 --shard、--company-ids 或 --plan-file")

    args.reports_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    skipped_due_to_abort: list[int] = []

    def _run_one(cid: int) -> tuple[dict[str, Any] | None, dict[str, Any] | None, bool]:
        if CIRCUIT_BREAKER.is_tripped:
            return None, None, True
        comp = registry["records"][str(cid)]
        try:
            with httpx.Client(timeout=30.0, follow_redirects=True) as cli:
                res = process_company(
                    cli,
                    scenario_root,
                    comp,
                    report_start=args.report_start,
                    report_end=args.report_end,
                    ann_start=args.ann_start,
                    ann_end=args.ann_end,
                    extend_window=args.extend_window,
                    company_plan=plan_companies.get(str(cid)) if plan_companies is not None else None,
                )
            CIRCUIT_BREAKER.record_company_success()
            return res, None, False
        except CircuitBreakerTrippedError as exc:
            print(f"!!! ABORTED [{cid} {comp['canonical_name']}]: {exc}", flush=True)
            return None, None, True
        except Exception as exc:
            print(f"!!! ERROR [{cid} {comp['canonical_name']}]: {exc}", flush=True)
            CIRCUIT_BREAKER.record_company_failure(cid, comp["canonical_name"], str(exc))
            return None, {"company_id": cid, "canonical_name": comp["canonical_name"], "error": str(exc)}, False

    workers = max(1, int(args.workers))
    if workers == 1:
        for cid in cids:
            if CIRCUIT_BREAKER.is_tripped:
                skipped_due_to_abort.append(cid)
                continue
            res, err, aborted = _run_one(cid)
            if aborted:
                skipped_due_to_abort.append(cid)
            elif res is not None:
                results.append(res)
            elif err is not None:
                errors.append(err)
    else:
        print(f"Starting ThreadPoolExecutor with max_workers={workers} for {len(cids)} companies...", flush=True)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(_run_one, cid): cid for cid in cids}
            for fut in as_completed(futs):
                cid = futs[fut]
                if fut.cancelled():
                    skipped_due_to_abort.append(cid)
                    continue
                res, err, aborted = fut.result()
                if aborted:
                    skipped_due_to_abort.append(cid)
                elif res is not None:
                    results.append(res)
                elif err is not None:
                    errors.append(err)
                if CIRCUIT_BREAKER.is_tripped:
                    for pending_fut in futs:
                        pending_fut.cancel()
        results.sort(key=lambda r: int(r["company_id"]))
        errors.sort(key=lambda e: int(e["company_id"]))
        skipped_due_to_abort.sort()

    cb_summary = CIRCUIT_BREAKER.summary()
    report = {
        "generated_at": _utc_now(),
        "shard": args.shard,
        "company_ids": cids,
        "succeeded": len(results),
        "failed": len(errors),
        "skipped_due_to_abort": skipped_due_to_abort,
        "circuit_breaker": cb_summary,
        "results": results,
        "errors": errors,
    }
    out_path = args.reports_dir / out_name
    _save_json(out_path, report)
    print(
        f"\n=== WORKER FINISHED: succeeded={len(results)}, failed={len(errors)}, "
        f"aborted_skipped={len(skipped_due_to_abort)}, cb_tripped={cb_summary['tripped']} -> {out_path} ===",
        flush=True,
    )
    if cb_summary["tripped"]:
        sys.exit(CIRCUIT_BREAKER_EXIT_CODE)
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
