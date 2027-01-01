# 外部 API 反爬事故与解封恢复实测日志

本档案持续记录项目在本机真实拉取过程中遭遇的限流、断连、封禁事件及后续复测解封周期，作为调整 `VendorPacer` 参数与数据源选型的第一手实证依据。

---

## 事件记录表

### [INC-20270101-01] `push2his.eastmoney.com` 多线程触发 TCP 静默断连

- **发生时间**：`2027-01-01 20:54`（北京时间，Step 201..456 Shard 1 批处理启动时）
- **涉及域名与端点**：`https://push2his.eastmoney.com/api/qt/stock/kline/get`
- **触发条件**：`fetch_scenario_worker.py --workers 3` 启动瞬间 3 个线程并发打向 `push2his.eastmoney.com`（请求前 3 只标的 `0602`、`0606`、`0610` 均返回 `200 OK`，从第 4 只 `0614 中国铁建` 起连续触发断连）。
- **报错特征**：`httpx.RemoteProtocolError: Server disconnected without sending a response.`（服务端直接掐断 TCP 连接，**不返回 HTTP `429` 或 `403`**）。
- **影响范围**：
  - **受影响**：仅 `push2his.eastmoney.com` 子域名（导致同批次后续 A/H 股日线降级至腾讯/新浪/Yahoo，造成大部分个股 `amount` 字段为 `null`）；
  - **未受影响**：同属东财的 `datacenter-web.eastmoney.com`（除权、LPR、中美国债、两融、沪深港通）全程保持 `200 OK`；巨潮、港交所披露易、中证官网、腾讯、新浪、Yahoo 全程正常。
- **复测与解封追踪**：
  - `2027-01-01 22:31`（事发后约 1.5 小时）：分别通过系统代理与直连（`trust_env=False`）各发 1 次单请求探测，**均仍立即报 `Server disconnected`**，尚未解封。
  - **后续待补录**：待次日或后续低频单次复测确认恢复正常后，在此补记精确解封时间点、耗时及单线程间隔 `≥ 2.0s` 下是否稳定。
- **整改落地**：
  1. 在 `scenario/skill/collect-company-info/scripts/fetch_scenario_worker.py` 中，默认不再主动探测 `push2his.eastmoney.com`（需显式传 `--enable-em-bars` 才开启），并保留连续 3 次失败进程级快跳；
  2. 后续 A 股历史日线与补全 `amount` 改用 Tier 1 官方协议接口 `Baostock`，大盘指数改用中证指数官网一手接口 `csindex.com.cn`；
  3. 确立「按厂商隔离的分时复用并发协议（`VendorPacer`）」，禁止多线程并发打同一敏感域名。

---

## 新增事件登记模板

```markdown
### [INC-YYYYMMDD-XX] <域名> <事故简述>
- **发生时间**：`YYYY-MM-DD HH:MM`（北京时间）
- **涉及域名与端点**：`...`
- **触发条件**：并发数 / 请求间隔 / 累计请求量
- **报错特征**：HTTP 状态码或底层连接异常
- **影响范围**：受影响域名 vs 正常域名
- **复测与解封追踪**：复测时间点、解封耗时、恢复后的安全参数
- **整改落地**：脚本或规范修改记录
```
