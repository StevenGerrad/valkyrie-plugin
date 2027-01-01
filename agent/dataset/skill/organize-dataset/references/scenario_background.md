# 生成视频场景背景索引（`scenario_background` v2）

本子流程用于为已整理的博主视频（按 `<BV>/<CID>` 主键）确定性生成配套的客观场景背景索引，供后续训练/评测 MCP 在强制 `as_of` 时间锁下零泄露消费。

> **核心原则**：本流程为 **100% 确定性脚本生成（0 语义加工、0 大模型 Token）**，直接调用 `ScenarioReadServiceImpl` 与本地仓储落盘，**严禁派发子代理做二次总结或预加工技术指标**。

## 1. 目录结构与零冗余契约

```text
dataset/<slug>/scenario_background/
├── index.json                                # 根目录轻量覆盖清单（训练前一键核对步数覆盖度）
└── <BV>/<CID>/
    ├── manifest.json                         # 单期总表（视频锚点 + 生效公司/市场目录 + 服务端 PDF 安全白名单）
    └── companies/
        └── <0001_slug>.json                  # 单公司纯客观索引（零行情数组、零技术指标、零硬盘路径）
```

### 四条不可违背的设计约束
1. **严格去 `seq`，主键只认 `(bvid, cid)`**：`index.json`、`manifest.json`、`companies/*.json` 均不写入 `seq`，彻底与 `common_dataset` / `dataset_v2` / 未来版本解耦。
2. **股价与除权只存纯索引锚点，绝不内联 OHLCV 或派生均线**：
   - `companies/<dir_name>.json` 的 `market_data_ref` 仅记录 `earliest_trade_date`、`latest_trade_date`（`<= as_of`）、`bars_count_up_to_as_of`、`corporate_actions_count_up_to_as_of`。
   - 实验时由受控 MCP 凭 `dispatch_token` 锁死 `as_of` 与 `active_markets` 白名单，直接调用 `ScenarioReadService` 实时计算任意周期与复权口径。
3. **财报与公告按默认窗口固化目录索引**：
   - `financial_reports`：按 `published_at <= as_of` 倒序取每市场最近 **4 份**（A 股覆盖近 1 年完整报告期 `Q1+FY+Q3+HY`）；
   - `announcements`：回溯 `as_of - 90 天 <= published_at <= as_of`，每市场最多 **15 条**（优先保留 10 类核心权益公告，不足再以 `debt_financing`/`other` 补齐）。
4. **`doc_id` 双向隔离业务目录与服务端 PDF 白名单**：
   - `companies/<dir_name>.json` 仅挂 `doc_id`（无本地 PDF 时为 `null`），**严禁出现 `local_pdf_path` 或 `pdf_sha256`**；
   - `manifest.json` 的 `allowed_reference_files` 统一维护 `doc_id → {company_id, security_id, doc_type, published_at, local_pdf_path, pdf_sha256}`（仅服务端校验与分页代读用，不暴露给模型）。
5. **CRSP 时间窗投影与未登记海外股优雅降级**：
   - 生成每期文件时调用 `CompanyDetail.from_entity(comp, as_of=as_of)`，自动按 `as_of` 展示历史简称、历史证券代码与 `market_segment`，并在每个 `markets[]` 节点中写入已按 `as_of` 裁切且遮蔽未来终止日的 `listing_history`、`predecessor_security_id`、`successor_security_id`，彻底屏蔽晚于 `as_of` 的更名、换号、退市与跨板转板剧透；
   - 对暂未入库的美股/海外公司自动记入 `manifest.json["unregistered_companies"]` 并跳过，不阻断 A/H 股背景生成。

## 2. 执行命令与前置条件

- **前置条件**：
  - 公司层：目标视频涉及的全部 A 股/北交所/港股公司已通过 [collect-company-info](../../../../../scenario/skill/collect-company-info/SKILL.md) 拉取并验收落盘至 `data/scenario/companies/`；
  - 市场与宏观层（Phase 1C 演进预留）：后续接入 [collect-market-macro-info](../../../../../scenario/skill/collect-market-macro-info/SKILL.md) 落盘大盘指数、资金面与利率汇率后，`manifest.json` 将按 `as_of` 横向挂载当日客观市场环境锚点（继续保持 0 语义加工、纯脚本生成）。
- **执行命令**（支持按 `--max-step` 或 `--max-seq` 指定范围）：

```powershell
F:/research/project/valkyrie-plugin/.venv/Scripts/python.exe `
  agent/dataset/skill/organize-dataset/scripts/generate_scenario_background.py `
  --slug shi_shi_jiu_cai `
  --dataset-id dataset_v2 `
  --max-step 20
```

## 3. 内置 4 项强制防泄露与完整性断言

脚本在写出每期文件前自动执行以下 4 项硬断言，任一项不通过即直接中止：
1. **严格时间锁**：任意 `latest_trade_date`、财报 `published_at`、公告 `published_at`、白名单条目 `published_at` 均严格 `<= as_of`。
2. **未来上市市场自动屏蔽**：若某关联上市市场截至 `as_of` 无日线、无财报且无公告（如 2021 年时尚未港股上市的 `HKEX.01880`/`HKEX.01276`/`HKEX.09607`/`HKEX.03750`/`HKEX.06936`），自动不写入 `active_markets` 与 `companies/*.json`。
3. **双向引用与零路径泄露**：`companies/*.json` 中所有非空 `doc_id` 与 `manifest.json["allowed_reference_files"]` 键集合完全一致；`companies/*.json` 中不含 `local_pdf_path`、`pdf_sha256`、`seq`。
4. **原件物理与哈希校验**：白名单中每份 PDF 均物理存在、`%PDF` 文件头合法且 `pdf_sha256` 与磁盘文件一致。
