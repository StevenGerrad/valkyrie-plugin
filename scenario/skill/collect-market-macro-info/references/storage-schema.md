# 市场与宏观本地存储格式契约（厂商无关 · Phase 1C-1）

本手册是工作区 `data/scenario/market/` 与 `data/scenario/macro/` 的**唯一本地存储格式规范（SSOT）**，完全不感知具体外部厂商，所有数据须清洗映射为以下标准 JSON / JSONL 格式落盘。

---

## 1. 目录拓扑

```text
data/scenario/
├── market/
│   ├── indices.json                           # 宽基指数注册总表（15 条核心指数）
│   ├── indices/
│   │   └── <INDEX_ID>/                        # 如 CSI.000300、SSE.000001、HKEX.HSI、US.SPX
│   │       ├── daily_bars.jsonl               # 纯原始日线点位 + 成交量 + 成交额（按 trade_date 升序）
│   │       └── daily_valuation.jsonl          # 指数公司官方每日原始 PE/PB/股息率（严禁存分位数）
│   └── flows/
│       ├── cn_margin_daily.jsonl              # A 股全市场两融官方汇总（按 trade_date 升序）
│       └── hsgt_daily.jsonl                   # 沪深港通 4 通道官方每日流水（按 trade_date 升序）
└── macro/
    ├── rates/
    │   ├── cn_lpr.jsonl                       # 中国 LPR 1Y / 5Y（按 effective_date 升序）
    │   ├── cn_gov_bond_yield.jsonl            # 中债国债收益率曲线 2Y/5Y/10Y/30Y（按 trade_date 升序）
    │   ├── us_fed_effr.jsonl                  # 美联储 EFFR 与联邦基金目标利率区间（按 effective_date 升序）
    │   └── us_treasury_yield.jsonl            # 美国财政部每日国债收益率曲线 3M/2Y/5Y/10Y/30Y
    └── fx/
        ├── fx_rates_daily.jsonl               # USD/CNY、USD/HKD、HKD/CNY、EUR/USD、USD/JPY
        └── dxy_daily.jsonl                    # 美元指数 DXY 日线
```

---

## 2. 标准文件精确字段契约

### 2.1 指数注册表：`market/indices.json`
```json
{
  "schema_version": 1,
  "updated_at": "2027-01-01T15:00:00+00:00",
  "indices": {
    "CSI.000300": {
      "index_id": "CSI.000300",
      "code": "000300",
      "name": "沪深300",
      "market": "CN",
      "currency": "CNY",
      "provider": "csindex",
      "has_official_valuation": true
    }
  }
}
```

### 2.2 指数原始日线：`market/indices/<INDEX_ID>/daily_bars.jsonl`
每行一条 UTF-8 JSON，按 `trade_date` 严格升序去重：
```json
{"trade_date": "2024-01-02", "open": "3426.27", "high": "3426.27", "low": "3386.35", "close": "3386.35", "volume": "11618072600", "amount": "184096000000"}
```
- `open` / `high` / `low` / `close`：十进制字符串（指数点位）。
- `volume`：十进制字符串（统一为“股”，缺失为 `null`）。
- `amount`：十进制字符串（统一为交易币种“元/港元/美元”，非“亿元”，缺失为 `null`）。**上证综指 (`SSE.000001`) + 深证成指 (`SZSE.399001`) 的 `amount` 之和即为沪深两市当日总成交额。**

### 2.3 指数官方原始估值：`market/indices/<INDEX_ID>/daily_valuation.jsonl`
```json
{"trade_date": "2024-01-02", "pe_ttm": "10.57", "pb": null, "dividend_yield": null, "source": "csindex"}
```
- **严禁落盘任何估值分位数或股债性价比**：分位数（近 3/5/10 年）与股债性价比（`100 / pe_ttm - cn_10y`）一律由服务层按 `as_of` 在内存中实时计算。

### 2.4 A 股全市场两融汇总：`market/flows/cn_margin_daily.jsonl`
```json
{"trade_date": "2026-12-30", "margin_balance": "2151016509806", "short_balance": "29918195261", "total_balance": "2180934705067", "float_market_cap": "86840236528707.69", "currency": "CNY"}
```
- 所有金额统一折算为“元”（十进制字符串）。

### 2.5 沪深港通每日官方流水：`market/flows/hsgt_daily.jsonl`
```json
{"trade_date": "2026-12-31", "channel": "southbound_sh", "currency": "HKD", "buy_amount": "18679000000", "sell_amount": "12793370000", "total_turnover": "31472370000", "net_buy_amount": "5885630000"}
```
- `channel` 枚举：`northbound_sh`（沪股通 `001`）、`northbound_sz`（深股通 `003`）、`southbound_sh`（港股通沪 `002`）、`southbound_sz`（港股通深 `004`）。
- 金额统一折算为对应通道结算币种的“元/港元”；`2024-08-19` 起北向 `buy_amount` / `sell_amount` / `net_buy_amount` 官方停披，如实落盘 `null`，保留 `total_turnover`。

### 2.6 利率序列：`macro/rates/*.jsonl`
收益率与利率统一使用**百分比十进制字符串**（如 `"3.5"` 表示 `3.5%`）：
- `cn_lpr.jsonl`：`{"effective_date": "2026-12-21", "lpr_1y": "3", "lpr_5y": "3.5"}`
- `cn_gov_bond_yield.jsonl`：`{"trade_date": "2026-12-31", "y2": "1.1021", "y5": "1.2637", "y10": "1.5641", "y30": "1.9093"}`
- `us_fed_effr.jsonl`：`{"effective_date": "2026-12-30", "effr": "4.14", "target_rate_lower": "4.00", "target_rate_upper": "4.25"}`
- `us_treasury_yield.jsonl`：`{"trade_date": "2024-12-31", "m3": "4.37", "y2": "4.25", "y5": "4.38", "y10": "4.58", "y30": "4.78"}`

### 2.7 汇率与美元指数：`macro/fx/*.jsonl`
- `fx_rates_daily.jsonl`：`{"trade_date": "2026-12-31", "usd_cny": "6.6665", "usd_hkd": "7.8432", "eur_usd": "1.058503", "usd_jpy": "162.6", "source": "frankfurter_ecb"}`（仅存 ECB 原始汇率，交叉汇率 `hkd_cny = usd_cny / usd_hkd` 由服务层按需内存实时计算）
- `dxy_daily.jsonl`：`{"trade_date": "2026-12-31", "open": "...", "high": "...", "low": "...", "close": "..."}`
