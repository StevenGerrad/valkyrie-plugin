---
name: collect-market-macro-info
description: 专职采集与验收证券投资场景中「非公司层面（L3/L4）」的客观市场与宏观背景数据，涵盖 Phase 1C-1 宽基大盘指数（含交易所成交额与指数公司官方原始 PE/PB/股息率）、全市场官方资金面（两融汇总与沪深港通）、核心利率与汇率（及未来 Phase 1C-2 月度宏观统计、Phase 1D 一手政策、Phase 2 大宗商品）。所有外部接口调用必须先遵守 scenario-api-standards 规范。
---

# 采集市场与宏观客观信息

本 Skill 专职负责工作区 `data/scenario/market/` 与 `data/scenario/macro/` 下**非公司层面**的客观市场环境数据采集与落盘。公司与个股层面请使用 [collect-company-info](../collect-company-info/SKILL.md)。

> [!IMPORTANT]
> **强制前置依赖**：本 Skill 发起任何外部网络请求前，必须先遵守 [场景外部 API 使用规范与反爬账本](../scenario-api-standards/SKILL.md)（首选 Tier 1 官方正式开放 API，Tier 2/3 网页内部接口严格遵守单厂商 `concurrency=1` 与最小间隔，拉全历史后永久本地缓存）。

---

## 四条不可违背的采集与存储红线

1. **只存最原始客观事实，严禁落盘加工派生指标**：
   - 大盘指数只存原始点位（OHLC）、成交量、成交额及指数公司官方发布的每日原始 `PE / PB / 股息率`；
   - **严禁落盘「估值分位」「均线」「股债性价比」等回溯派生指标**（必须由 `ScenarioReadService` 按 `as_of` 在内存实时计算，否则会引入严重的未来函数泄露）。
2. **严拒市场情绪与软件伪指标**：
   - 全市场资金面仅采交易所官方盘后流水（沪深港通 4 通道、A 股全市场两融汇总）；
   - **严禁**采集私营软件自算的“主力资金净流入”、游资龙虎榜、涨停连板数与情绪打分。
3. **严格 Point-in-Time 时间锁与客观规则边界**：
   - 所有记录按日期严格升序去重；
   - 交易所规则变更必须如实记录（如 `2024-08-19` 起沪深交易所停止披露北向每日净买入，此后该字段如实落盘 `null`，严禁伪造或估算）。
4. **分期推进边界**：
   - **Phase 1C-1（当前主力）**：15 条宽基指数（A 股 9 + 港股 3 + 美股 3）+ 2 组全市场官方资金面（互联互通 + 两融）+ 4 组核心利率（LPR / 中债 / 美联储 EFFR 目标利率 / 美债）+ 汇率与美元指数（全量预计仅 ~10–20 MB）。
   - **Phase 1C-2 / 1D / Phase 2（延后预留）**：国家统计局月度宏观读数、一手官方政策原文、国内外期货与大宗商品。

---

## 按任务查阅参考手册

| 本次要做什么 | 参考文档 |
| --- | --- |
| **查阅外部 API 公开性分级、官方文档网址、单厂并发红线与反爬日志（必读依赖）** | [场景外部 API 使用规范](../scenario-api-standards/SKILL.md) |
| **查阅 `data/scenario/{market,macro}/` 厂商无关落盘格式与字段契约（必读 SSOT）** | [市场与宏观本地存储格式契约](references/storage-schema.md) |
| 拉取 15 条核心宽基指数（含中证官方成交额与原始 PE）、全市场两融与沪深港通流水 | [大盘指数与全市场资金面拉取手册](references/indices-and-market-flows.md) |
| 拉取中国 LPR、中债、纽约联储 EFFR/目标利率、美国财政部美债、ECB 汇率与美元指数 | [利率与汇率拉取手册](references/rates-and-fx.md) |
| 查阅延后阶段的调研备忘（Phase 1C-2 月度宏观统计 / 1D 政策 / Phase 2 期货大宗） | [延后阶段（统计/政策/商品）调研备忘](references/future-phases-notes.md) |

---

## 内置可复用脚本（`scripts/`）

| 脚本 | 职责 | 典型用法 |
| --- | --- | --- |
| [fetch_market_indices.py](scripts/fetch_market_indices.py) | 四厂隔离（`Baostock` + 中证 `csindex` + Yahoo + 腾讯港股指数，单厂 `concurrency=1`）采集 15 条核心宽基指数日线、成交额与 7 条中证官方原始 `pe_ttm`，内置 `socket` 超时与双熔断退出码 `42` | `.venv/Scripts/python.exe scenario/skill/collect-market-macro-info/scripts/fetch_market_indices.py` |
| [fetch_market_flows.py](scripts/fetch_market_flows.py) | 单厂串行（东财 `datacenter-web`，`concurrency=1, 0.70s`）采集 A 股两融全市场汇总与沪深港通 4 通道官方流水（严守 `2024-08-19` 北向停披 `null` 边界），内置双熔断退出码 `42` | `.venv/Scripts/python.exe scenario/skill/collect-market-macro-info/scripts/fetch_market_flows.py` |
| [fetch_macro_rates_fx.py](scripts/fetch_macro_rates_fx.py) | 四厂物理隔离（纽约联储 + 美国财政部 + Frankfurter ECB + 东财 `datacenter-web` + Yahoo DXY，单厂 `concurrency=1`）采集 4 组核心利率与 2 组汇率/美元指数，内置双熔断退出码 `42` | `.venv/Scripts/python.exe scenario/skill/collect-market-macro-info/scripts/fetch_macro_rates_fx.py` |

## 标准采集与验收流程（4 步 SOP）

1. **确认目标范围与接口配额**：核对 [storage-schema.md](references/storage-schema.md) 契约及 [scenario-api-standards](../scenario-api-standards/SKILL.md) 单厂并发上限（全量非公司接口均设为 `max_concurrency = 1`）。
2. **一次性拉全历史并按厂商礼貌控速**：优先直连 Tier 1 官方接口（纽约联储、美国财政部、Frankfurter、Baostock），低频串行拉取 Tier 2/3（中证官网、东财 `datacenter-web`、Yahoo）。
3. **标准化清洗与十进制序列化**：所有价格、点位、金额、收益率、汇率均以十进制字符串落盘（金额统一“元/港元”，收益率统一百分比数值如 `"1.5641"` 代表 `1.5641%`），严格按日期升序去重。
4. **读回校验与增量维护**：校验日期单调升序、关键历史拐点抽查（如 2022–2024 美联储加息区间、2024-08-19 北向净买停披边界），后续仅按最新日期做轻量增量追加。
