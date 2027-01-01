# Tier 2 & Tier 3：网页内部接口与反爬限制账本

本档案记录所有**无官方对外 OpenAPI 文档**的网站前端/内部接口。调用以下任一接口时，必须严格遵守单厂商并发上限、最小请求间隔与双熔断红线。

---

## 一、Tier 2：交易所与指数公司官网前端接口（一手权威数据）

| 厂商 / 域名 | 核心端点与用途 | 非公开说明 | 单厂并发上限 | 最小请求间隔 | 已知硬限制与反爬特征 |
| --- | --- | --- | :---: | :---: | --- |
| **巨潮资讯网**<br/>`www.cninfo.com.cn` | `POST /new/hisAnnouncement/query`（A 股/北交所财报 PDF 与法定公告）<br/>`GET /new/data/szse_stock.json`（股票 orgId 表） | 交易所法定披露网页后端，无 OpenAPI 文档 | **`≤ 2`**（推荐 `1`） | `0.4s ~ 1.0s` | 单次分页硬限 **`100` 页**（~3,000 条），单次时间窗建议 `≤ 3 年`；高频易触发 HTTP `403`/封 IP；下载 PDF 须带 `Referer: https://www.cninfo.com.cn/` |
| **港交所披露易**<br/>`www1.hkexnews.hk` | `GET /search/prefix.do`（解析 `stockId`，在市 `type=A` / 退市 `type=I`）<br/>`GET /search/titleSearchServlet.do`（港股财报与法定公告） | 港交所网页检索 Servlet，无 OpenAPI 文档 | **`1`** | `0.5s ~ 1.0s` | 对自动化脚本较严，并发易触验证码或断连；下载 PDF 须带 `Referer: https://www1.hkexnews.hk/` |
| **中证指数官网**<br/>`www.csindex.com.cn` | `GET /csindex-home/perf/index-perf`（A 股宽基指数日线、**官方成交额 `tradingValue`** 与 **官方滚动 `peg`**） | 官网前端展示接口（正式商业授权为付费通道） | **`1`** | `≥ 1.5s` | 本机实测 `200 OK`；反爬较敏感，仅用于低频拉取少量核心指数（< 20 次请求即完成全历史缓存），严禁高频轮询 |

---

## 二、Tier 3：私营财经站点网页私有接口（无官方 SLA）

| 厂商 / 域名 | 核心端点与用途 | 风险等级 | 单厂并发上限 | 最小请求间隔 | 反爬特征与本项目严格定位 |
| --- | --- | :---: | :---: | :---: | --- |
| **东方财富数据中心**<br/>`datacenter-web.eastmoney.com` | `GET /api/data/v1/get`：<br/>• `RPT_SHAREBONUS_DET`（A 股除权）<br/>• `RPT_F10_EH_EQUITY`（A 股/北交所全历史股本变动表，含退市 A 股）<br/>• `RPT_HKF10_INFO_EQUITY`（港股全历史股本变动表，含 `NOTICE_DATE` 与 `HK_SHARES`；退市港股可能返回空集）<br/>• `RPTA_WEB_RATE`（中国 LPR）<br/>• `RPTA_WEB_TREASURYYIELD`（中美国债）<br/>• `RPTA_RZRQ_LSHJ`（A 股两融汇总）<br/>• `RPT_MUTUAL_DEAL_HISTORY`（沪深港通） | 中 | **`1`** | `0.5s ~ 1.0s` | 网页私有接口但风控显著弱于 `push2his`；**本机实测（2027-01-01）**：`concurrency=1, min_interval=0.70s` 拆 8 片（片间冷却 40s）连续拉取 **801 只证券（~880 请求）全程 0 报错 / 0 限流**；严禁多线程打压 |
| **东方财富行情网关**<br/>`push2his.eastmoney.com` | `GET /api/qt/stock/kline/get`（个股/指数 K 线） | **极高危（红榜）** | **`1`**（仅限手动开启） | `≥ 2.0s` | **无官方 SLA，多线程或 Python TLS 指纹极易触发无状态码 TCP 静默断连（`RemoteProtocolError`）**。**本项目已停用其作为默认主力日线源**（`fetch_scenario_worker.py` 默认跳过，仅显式传 `--enable-em-bars` 才启用） |
| **Yahoo Finance**<br/>`query1.finance.yahoo.com` | `GET /v8/finance/chart/<symbol>`（港股/美股不复权日线与 `events=div,splits` 除权、恒指/恒科/标普/纳指/美元指数） | 中 | **`1`** | `0.6s ~ 1.0s` | 非官方内部接口，受通用 TOS 约束；高频会返回 HTTP `429` 或临时封 IP；作为港/美股日线与海外指数受控主力源，严守 `concurrency=1` |
| **腾讯财经**<br/>`web.ifzq.gtimg.cn` | • `GET /appstock/app/newfqkline/get`（**新版日线，推荐**：单次支持 `count=2000` 条 ≈ 8 年，覆盖 A/北交所 `920`/港股及退市股；第 9 列 `[8]` 自带原始 `amount` 万元/万港元，须 `×10,000` 转元/港元）<br/>• `GET /appstock/app/kline/kline`（旧版无 `amount`，仅兼容保留） | 中低 | **`1`** | `0.4s ~ 0.8s` | 网页私有接口；作为全市场 `amount` 回填及港股/北交所/退市股日线主力源，必须通过 `VendorPacer` 单厂串行限速 |
| **新浪财经**<br/>`money.finance.sina.com.cn`<br/>`stock2.finance.sina.com.cn` | • `CN_MarketData.getKLineData`（北交所连续日线含 `83/87/88→920` 续接，成交量原始为股，不含 `amount`）<br/>• `InnerFuturesNewService` / `GlobalFuturesService`（二期国内外期货主连） | 中低 | **`1`** | `0.4s ~ 0.8s` | 网页私有接口，须带 `Referer: https://finance.sina.com.cn/`；作为北交所日线主力与二期期货源 |

---

## 三、按厂商隔离并发实现模板（供所有采集脚本遵循）

```python
import threading
import time

class VendorPacer:
    """按外部厂商/域名物理隔离并发数与最小请求间隔，支持跨厂商并行、单厂商串行限速。"""

    def __init__(self, max_concurrency: int = 1, min_interval_sec: float = 0.6) -> None:
        self._sem = threading.Semaphore(max_concurrency)
        self._lock = threading.Lock()
        self._min_interval = min_interval_sec
        self._last_ts = 0.0

    def __enter__(self) -> "VendorPacer":
        self._sem.acquire()
        with self._lock:
            wait = self._min_interval - (time.monotonic() - self._last_ts)
            if wait > 0:
                time.sleep(wait)
            self._last_ts = time.monotonic()
        return self

    def __exit__(self, *args: object) -> None:
        self._sem.release()
```
