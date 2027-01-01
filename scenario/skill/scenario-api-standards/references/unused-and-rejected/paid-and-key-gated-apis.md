# 暂不启用 / 不可用接口档案：商业付费、机构资质与需申请 AccessKey 类

本档案专门沉淀项目调研过程中**确认需要付费、机构资质或申请 AccessKey / 积分门槛，因而明确决定「暂不启用 / 不采用」**的外部金融数据接口。

> **沉淀目的**：避免后续会话或开发者在不知情的情况下重复调研同一批接口，或误以为其免注册可用；同时明确每个接口的「未来重新评估触发条件」。

---

## 一、商业付费 / 机构资质门槛（个人开发者不可免费使用，明确不采用）

| 厂商 / 平台 | 官方说明网址 | 不可用 / 拒用原因（实测与调研结论） | 当前免费替代方案 | 未来重评触发条件 |
| --- | --- | --- | --- | --- |
| **同花顺 iFinD / 金融开放平台** | `https://quantapi.10jqka.com.cn/`<br/>`https://www.51ifind.com/` | 主要面向付费机构与企业客户，需企业资质认证及数千至数万元/年订阅费；个人免费账号无法获取正式历史行情与财务开放 API | A 股日线/成交额用 `Baostock`（Tier 1）；股本/除权/资金面用 `datacenter-web`；财报公告直连巨潮/披露易 | 仅当项目升级为商业机构版并有采购预算时 |
| **Wind 万得 / 东方财富 Choice 终端 API** | `https://www.wind.com.cn/`<br/>`https://choice.eastmoney.com/` | 机构级高额年费终端授权，绑定机构账号与本地终端进程，个人开发者无法申请 | 同上（全套免费开源 + 交易所一手披露组合） | 不考虑 |
| **聚宽 JQData / 米筐 RQData** | `https://www.joinquant.com/default/index/sdk`<br/>`https://www.ricequant.com/doc/rqdata/` | 商业数据 SDK，个人仅提供极短试用期或极窄历史窗口，长期全量拉取需商业付费订阅 | `Baostock` + 中证官网 + 东财 `datacenter-web` + 巨潮/披露易 | 仅当需要高频分钟线或机构级财务标准化因子时 |
| **中证指数 / 恒生指数商用数据通道（SFTP / 商业 API）** | `https://www.csindex.com.cn/`<br/>`https://www.hsi.com.hk/` | 指数公司正式批量估值（含完整 PB、股息率、成分股权重每日历史）属于商业授权数据，不对个人免费开放 | 中证 7 条核心指数用中证官网前端接口免费获取每日 `pe_ttm`（`peg`）；恒生指数系估值暂留空（`has_official_valuation: false`） | 仅当未来急需港股宽基每日官方 PE/PB/股息率且找到合规免费源或采购授权时 |

---

## 二、需注册账号 / 申请 AccessKey / 积分门槛（当前阶段暂不启用）

| 厂商 / 平台 | 官方说明网址 | 需申请门槛与限制 | 当前免费替代方案 | 未来启用触发条件 |
| --- | --- | --- | --- | --- |
| **Tushare Pro** | `https://tushare.pro/document/2` | 需注册账号获取 Token 并受**积分制/赞助门槛**约束；低积分账号无法拉取全历史复权、股本变动、沪深港通、两融及指数估值，且受每分钟频控限制 | 已由 `Baostock` + 东财 `datacenter-web` + 中证官网 + 巨潮/披露易全免费覆盖，无积分成本 | 若未来 `datacenter-web` 全面封禁且无其他免注册源时作为备选 |
| **FRED / ALFRED API（圣路易斯联储）** | `https://fred.stlouisfed.org/docs/api/fred/` | **官方免费**，但必须注册邮箱申请 `FRED_API_KEY`（限额 `120 req/min`）；不申请 Key 直接裸拉官网 CSV 在本机存在超时不稳定 | Phase 1C-1 所需的美国利率已由免 Key 的纽约联储（EFFR）+ 美国财政部（美债全曲线）完全覆盖，无需注册 | 进入 **Phase 1C-2 / 1D** 需要美国 CPI / 非农 / GDP 历史未修正初值（ALFRED `realtime_start`）时免费申请启用 |
| **Alpha Vantage / Polygon.io / FMP** | `https://www.alphavantage.co/documentation/`<br/>`https://polygon.io/docs/`<br/>`https://site.financialmodelingprep.com/developer/docs` | 均需注册申请 API Key，免费档配额极紧（如每天仅 25 次或 `5 req/min`），且多限制深度财务历史或除权字段 | 美股指数暂用 Yahoo Finance；Phase 2 美股财报与公司事实首选免 Key 的 **SEC EDGAR 官方 REST API** | 仅当 Phase 2 美股需要大规模纯不复权日线且 Yahoo 不足时再按需评估 |
| **AkShare（作为黑盒聚合库）** | `https://akshare.akfamily.xyz/` | 本身免费免 Key，但底层大量接口直接封装了高危网页源（尤其是 `push2his.eastmoney.com`），**隐藏了真实域名与并发风险**，难以做按厂商物理隔离（`VendorPacer`）与精确熔断 | 本项目直接调用底层明确分级的具体端点（Tier 1 优先），显式绑定 `VendorPacer` 与退出码 `42` 双熔断 | 不直接作为批量爬虫黑盒依赖；仅可作为调研接口参数的参考源码 |
