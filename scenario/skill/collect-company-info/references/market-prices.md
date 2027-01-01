# 股价日线拉取手册（A 股 / 北交所 / 港股 / 美股）

## 1. 目标格式与采集粒度

- **只拉取纯不复权日线（Daily Bar / 1D）**：不拉取分时图与分钟图（价值投资不需要盘中高频，且分钟线免费源历史极短、体积暴涨 240 倍）。周线、月线、年线由日线在本地 100% 精确无损合成。
- **目标落盘格式**：严格遵守[本地存储格式与领域契约](storage-schema.md#22-不复权日线股价marketsexchangecodedaily_barsjsonl)（`daily_bars.jsonl`，7 字段：`trade_date, open, high, low, close, volume, amount`；不存涨跌幅、换手率、均价与复权价；成交量统一为“股”，成交额统一为交易币种“元/港元”）。
- **强制外部 API 规范**：所有拉取均须遵守 [scenario-api-standards](../../scenario-api-standards/SKILL.md)（Tier 1 优先 > Tier 3，按厂商物理隔离 `VendorPacer`，**严禁默认调用高危 `push2his.eastmoney.com`**）。

---

## 2. 免费免 Key 可用接口选型（780 家公司 / 812 只证券全量实测验证）

### 2.1 Baostock（Tier 1 官方正式开放 API — **A 股日线与 `amount` 首选主力**）
- **安装与调用**：已预装于 `.venv`，调用 `bs.query_history_k_data_plus("sh.600900" / "sz.000002", "date,open,high,low,close,volume,amount,turn", start_date=..., end_date=..., frequency="d", adjustflag="3")`（`adjustflag="3"` 表示纯不复权）。
- **实测表现（629 只 A 股全历史实测 0 限流）**：
  - 覆盖 A 股 **1990-12-19 开市至今**全历史，单次请求返回全量，服务端自然耗时约 `4~5s/股`；
  - `volume` 原生为**股**（含科创板 `688xxx`，无 100 倍单位陷阱），`amount` 原生为**元（精度至分）**；
  - 推荐配额：`max_concurrency = 1`、`min_interval = 0.25s`（实际吞吐 ~0.2~2 QPS，远低于 20 QPS 安全线）。
- **边界**：覆盖沪深 A 股（不含港股与北交所）；极少数早期停牌/退市日期缺失时按缺失时间窗自动降级腾讯 `newfqkline/get` 兜底。

### 2.2 腾讯财经新版 `newfqkline/get`（Tier 3 — **港股 / 北交所 / 退市股主力与 A 股兜底**）
- **端点**：`GET https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get?param=<代码>,day,<开始日期>,<结束日期>,2000,`（注意末尾逗号保留空复权参数表示不复权）。
- **代码格式**：沪市 `sh600900`、深市 `sz002739`、北交所 `bj920077` / `bj831039`、港股 `hk00700`。
- **返回结构**：`data[代码]["day"]`，每项为 `[0]日期, [1]开盘, [2]收盘, [3]最高, [4]最低, [5]成交量, [6]扩展, [7]盘面换手率(仅验算不落盘), [8]成交额`。
- **关键坑点与单位换算**：
  1. **单次支持 `2,000` 条（约 8 年）**：按 7 年切片循环拉取即可（全面优于旧版 `kline/kline` 640 条无 `amount` 截断）。
  2. **成交额 `[8]` 单位为万元/万港元**：入库必须 `× 10,000` 转为元/港元。
  3. **【高危单位陷阱 · 科创板 `688xxx`】**：腾讯 K 线接口对主板/创业板（`60/00/30`）返回 `volume` 单位为**手（100 股）**，但对支持 200+1 股申报的**科创板（`688xxx`）直接返回「股」**！严禁对 `688xxx` 盲目 `× 100`（曾在 18 只科创板触发 100 倍放大，后由 VWAP 校验拦截并用 Baostock 修复）。
  4. **港股创业板转主板（GEM → Main Board）**：如 `01066 威高股份`、`03613 同仁堂国药`，腾讯仅存转主板后新码阶段成交额，转板前早期 `amount` 自然为 `null`。
- **推荐配额**：`max_concurrency = 1`、`min_interval = 0.60s`。

### 2.3 新浪财经 `CN_MarketData.getKLineData`（Tier 3 — 北交所 `83/87/88→920` 连续日线兜底）
- 用于补齐北交所旧码与新码续接日线（原始 `volume` 单位为股，不含 `amount`），详见 [web-endpoints-and-anti-bot.md](../../scenario-api-standards/references/web-endpoints-and-anti-bot.md)。

### 2.4 Yahoo Finance（**仅作港美股除权事件源，严禁作港股纯不复权日线主力**）
- **实测避坑警示**：Yahoo Finance `indicators.quote[0].close` 已悄悄按**拆股（Splits）与实物分派**做过前复权折算（如腾讯 `0700.HK` 2014-05-14 返回 `94.77` 而非真实盘面 `514`），因此仅用于获取港美股 `events=div,splits` 除权事件。

### 2.5 东方财富 `push2his.eastmoney.com`（**极高危红榜 · 默认禁用**）
- 已于 `[INC-20270101-01]` 证实多线程即触发无状态码 TCP 静默断连（`Server disconnected`）。**禁止作为默认主力源**（`fetch_scenario_worker.py` 默认跳过，仅手动传 `--enable-em-bars` 才启用）。

---

## 3. VWAP 物理区间三级校验防火墙（防 10/100/10000 倍单位错配）

任何写入或回填 `volume` / `amount` 的脚本必须内置每日均价物理校验：
$$\text{VWAP} = \frac{\text{amount}}{\text{volume}}$$
物理上当日成交均价必然落于 `[low, high]` 之间（常规股容差 `[low × 0.90, high × 1.10]`；港股 `< 0.10 HKD` 仙股因报价最小变动单位较大，容差 `[low × 0.85, high × 1.15]`）：

| 偏离日占比（`vwap_outliers / vwap_checked`） | 判定级别 | 处理动作 |
| :---: | :---: | --- |
| **`≤ 2%`** | `ok` | 正常原子写盘 |
| **`2% ~ 5%`** | `warning` | 允许写盘并在报告记 `vwap_warnings` 抽检（常见于 1990s 早期老股如 `SSE.600651`/`SSE.600602` 或早期新三板 `BSE.833819`） |
| **`> 5%`** | `quarantined` | **拒绝写盘并隔离**，报告记 `vwap_quarantined`（可 100% 拦住 10/100/10000 倍单位错配，如科创板 `688xxx` 100 倍 `volume` 陷阱） |

---

## 4. 本地动态复权计算标准公式

本地读取时，基于不复权收盘序列 $P_{\text{raw}}(t)$ 与 `ex_date <= as_of` 的已除权事件，实时计算**等比复权**：

1. **单次除权日的理论除权参考价 $P_{\text{ex}}$**（设前一交易日不复权收盘价为 $P_{t-1}$）：
   - 设当日每 1 股税前现金派息（含实物分派折现值）为 $D$、每 1 股拆合/送转后股数倍数为 $S = \frac{\text{split\_to}}{\text{split\_from}}$（无送转拆股时 $S = 1$）、每 1 股配股数为 $R$、配股价为 $P_{\text{rights}}$：
   $$P_{\text{ex}} = \frac{P_{t-1} - D + R \times P_{\text{rights}}}{S + R}$$
2. **当日复权比例因子与累积复权因子 $F(t)$**：
   - 非除权日 $m_t = 1$；除权日 $m_t = \frac{P_{t-1}}{P_{\text{ex}}}$；
   - 累积复权因子 $F(t) = \prod_{k \le t} m_k$。
3. **三种视图按需实时输出**：
   - **不复权（`none`）**：$P_{\text{raw}}(t)$；
   - **定点等比前复权（`forward_as_of`，锚点日 $T_0 = \text{as\_of}$）**：$P_{\text{qfq}@T_0}(t) = P_{\text{raw}}(t) \times \frac{F(t)}{F(T_0)}$（$t = T_0$ 当日恰好等于真实成交价，且绝不掺入 $T_0$ 之后的未来除权）；
   - **等比后复权（`backward`）**：$P_{\text{hfq}}(t) = P_{\text{raw}}(t) \times F(t)$。
