---
name: scenario-api-standards
description: 场景模块外部金融与宏观数据源的统一调用规范、API 公开性分级账本、按厂商隔离分时复用并发协议与反爬/解封实测档案。所有场景数据采集 Skill（collect-company-info、collect-market-macro-info）调用外部接口前必须先遵守本规范。
---

# 场景外部 API 使用规范与反爬账本

本 Skill 是 `scenario` 模块所有数据采集 Skill（[collect-company-info](../collect-company-info/SKILL.md)、[collect-market-macro-info](../collect-market-macro-info/SKILL.md)）共同依赖的**底层外部接口治理真相源**。它回答四个工程问题：

1. **接口到底是不是正式开放 API？**（有官方说明网址与明文条款，还是网页端私有接口？）
2. **每家厂商允许的并发与请求间隔是多少？**（避免多线程撞穿单一厂商风控）
3. **遇到 HTTP `429/403` 或无状态码 TCP 静默断连怎么处理？**（严禁死磕重试导致 IP 长期封禁）
4. **当前免注册源够不够用，什么时候才需要去注册付费/积分源？**

---

## 一、三层外部 API 公开性与合规分级

所有外部接口严格按**公开性与稳定性**分为三层，选型顺序恒为 **Tier 1 > Tier 2 > Tier 3**：

| 层级 | 定义 | 代表数据源 | 典型风险与治理原则 |
| --- | --- | --- | --- |
| **Tier 1：官方正式开放 API** | 有正式对外文档网址、明文使用条款与限流口径（非网页逆向） | `Baostock`、纽约联储 Markets Data API、美国财政部、Frankfurter（ECB）、美联储 RSS、SEC EDGAR、FRED/ALFRED | **首选主力**；严格遵守官方文档限额与强制请求头（如 SEC `User-Agent`），结果持久化本地绝不重复拉取 |
| **Tier 2：交易所/指数官网前端接口** | 权威一手官方数据，但本质为官网网页后端（无对外 OpenAPI 文档） | 巨潮资讯网、港交所披露易、中证指数官网 `csindex` | **一手原件刚需可用，必须礼貌串行控速**；严禁高并发，遵守分页与时间窗限制 |
| **Tier 3：私营财经站点网页私有接口** | 网页/App 私有接口，无官方文档与 SLA，反爬策略随时收紧 | 东财 `datacenter-web` / `push2his`、Yahoo Finance、腾讯、新浪 | **严格受控或降级兜底**；高危敏感域名（如 `push2his.eastmoney.com`）严禁设为默认主力源 |

---

## 二、按厂商隔离的分时复用并发协议（Per-Vendor Concurrency）

> [!CAUTION]
> **历史教训**：禁止把全局多线程（如 `--workers 3`）无隔离地同时打向同一家敏感厂商（例如 3 线程同时打 `push2his.eastmoney.com` 在第 4 只即触发 TCP 静默断连）。

所有批量采集脚本必须落实 **跨厂商并行、单厂商独立限流** 架构：

1. **按域名/厂商独立配额**：为每个外部厂商维护独立的 `VendorBucket(max_concurrency, min_interval_sec)`：
   - 跨厂商可以同时运行（例如线程 1 拉 `baostock`、线程 2 拉 `cninfo`、线程 3 拉 `hkexnews` / `yahoo`），提升整体吞吐；
   - **单一厂商内部严格遵守其 `max_concurrency`**（绝大多数非公开网页接口为 **`1`**）与最小请求间隔（`0.4s ~ 1.5s`）。
2. **双熔断红线（严禁反复死磕重试）**：
   - **显式限流熔断（退出码 `42`）**：遇到 HTTP `429` 或 `403` **零重试**并记录；累计命中 `3` 次或连续失败 `5` 家标的立即取消待执行队列、落盘局部报告并以退出码 `42` 停批告警。
   - **隐式 TCP 静默断连熔断**：遇到 `RemoteProtocolError: Server disconnected without sending a response` 等无状态码断连，视为对方网关反爬拦截；同一厂商连续断连 `3` 次即在当前进程内对该厂商熔断跳过（绝不继续重试），并将事件登记至 [反爬事故与解封恢复日志](references/incident-and-recovery-log.md)。
3. **一次性拉全历史 + 本地永久缓存**：客观历史数据只拉一次、验收后写入 `coverage.json` / 本地 JSONL，杜绝重复消耗外部额度。

---

## 三、商业/需注册数据源启用评估结论

- **同花顺（iFinD / 金融开放平台）**：**暂不注册**。官方 iFinD 与开放平台主要面向付费机构与企业（需企业资质或数千至数万元年费），个人免费账号无法获取正式历史行情 API。当前阶段所需的 A 股日线与成交额（`Baostock`）、宽基指数成交额与官方 PE（中证官网 + `Baostock`）、资金面（`datacenter-web`）、利率汇率（纽约联储 + 美国财政部 + Frankfurter + `datacenter-web`）均已有免注册替代源且实测可用。
- **FRED / ALFRED API**：免费注册 `FRED_API_KEY` 即可获得官方 `120 req/min` 额度与未修正历史初值；仅在 Phase 1C-2 / 1D 需要美国宏观初值时按需注册。

---

## 四、按需查阅参考档案

| 查阅目标 | 参考文档 |
| --- | --- |
| 查阅 Tier 1 正式开放 API 的官方说明网址、认证要求、明文限额与示例 | [官方正式开放 API 清单](references/official-open-apis.md) |
| 查阅 Tier 2/3 网页内部接口的单厂并发红线、分页/跨度限制与反爬特征 | [网页内部接口与反爬限制账本](references/web-endpoints-and-anti-bot.md) |
| 查阅历史限流/断连事故记录与后续复测解封恢复情况 | [反爬事故与解封恢复日志](references/incident-and-recovery-log.md) |
| 查阅已调研但因**商业付费、机构资质或需申请 AccessKey/积分**而暂不启用的接口档案 | [付费与 Key 门槛暂不启用接口](references/unused-and-rejected/paid-and-key-gated-apis.md) |
| 查阅已实测但因**反爬封禁、口径失真、覆盖残缺或违背客观原则**而弃用/降级的端点档案 | [反爬/失真/弃用端点档案](references/unused-and-rejected/deprecated-or-flawed-endpoints.md) |
