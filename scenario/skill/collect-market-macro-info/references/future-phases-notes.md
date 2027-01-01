# 延后阶段调研备忘（Phase 1C-2 月度统计 / Phase 1D 政策 / Phase 2 商品期货）

以下内容无损迁自原 `macro-rates-fx-and-commodities.md`，当前均按顶层规划延后执行，留档备查。

---

## 1. 中国月度宏观经济统计（Phase 1C-2 · 暂缓）

- **本机实测坑点**：国家统计局官网 `https://data.stats.gov.cn/easyquery.htm` 裸 `httpx` 返回 `HTTP 403 Forbidden`。
- **替代方案**：通过东财数据中心同源宏观序列或 `akshare`（`macro_china_cpi_monthly` / `macro_china_ppi` / `macro_china_pmi` / `macro_china_consumer_goods_retail` / `macro_china_new_house_price`）获取。
- **时间锁防泄露注意**：中国月度宏观统计往往只标统计月份（如 `2021-06`），入库须按统计局常规发布日程（PMI 月底、CPI/PPI 次月 9~10 日、社零/地产次月 15~17 日）赋予保守 `published_at`。

---

## 2. 一手官方宏观政策原文（Phase 1D · 暂缓）

只采官方一手声明与公文原文，严拒二手媒体解读：
- **美联储 FOMC（Tier 1 已实测）**：RSS `https://www.federalreserve.gov/feeds/press_monetary.xml` 与历史归档 `https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm`。
- **中国国务院与央行**：官网存在前端签名/Cookie 防护，后期按实验错题归因精选关键政策节点（如双减、集采、三道红线、国九条、924 组合拳）做轻量级官方事件表与静态归档。

---

## 3. 期货与大宗商品行情（Phase 2 · 暂缓，已本机免 Key 实测）

1. **新浪国内期货主连全历史日线**：
   - `GET https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_CU0=/InnerFuturesNewService.getDailyKLine?symbol=<代码>`（须带 `Referer: https://finance.sina.com.cn/`）。
   - 核心代码：沪铜 `CU0`、沪铝 `AL0`、沪金 `AU0`、螺纹钢 `RB0`、铁矿石 `I0`、焦煤 `JM0`、原油 `SC0`、纯碱 `SA0`、生猪 `LH0`、碳酸锂 `LC0`。
2. **新浪国际大宗商品全历史日线**：
   - `GET https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_XAU=/GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=<代码>`（伦敦金 `XAU`、伦敦银 `XAG`、NYMEX 原油 `CL`、布伦特 `OIL`、LME 铜 `CAD`；注意方法名必须含 `GlobalFuturesService.` 且 JSONP 需去外层括号）。
3. **生意社大宗现货与基差**：`akshare` `futures_spot_price_previous(date="YYYYMMDD")`（2011 年至今，需控速按日遍历）。
