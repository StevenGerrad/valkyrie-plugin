# 周期睡眠整理重构补丁示范 (`S1_CONSOLIDATOR` · `v0.1.1`)

> 整理期间**不新增外部视频来源**，只需通过 `splits` / `merges` / `upserts`（更新 `derived_from` 与标题）/ `deleted_node_ids` 维护血缘结构，历史证据锚点由底层引擎自动无损继承与冷热分层。

## 1. 拆分胖规则（`splits`，无需重传 `new_sources`）

将臃肿的 `[R-TRD-02]` 拆成 `[R-TRD-02]`（专注底部形态买点）与 `[R-TRD-18]`（专注早盘择时）：
```json
{
  "splits": [
    {
      "source_id": "R-TRD-02",
      "into_ids": ["R-TRD-02", "R-TRD-18"]
    }
  ]
}
```
> 引擎会自动：① 将原 `[R-TRD-02]` 快照归档至 `provenance_archive.json`；② 自动展开上级 `[W-TRD-01].derived_from`；③ 自动从 Markdown 提取最新中文标题并继承最新热锚点保底接地。

## 2. 将超载中文子流程拆出新中文子文件（新建 `[W-TRD-02]`）

例如将 `references/形态结构与仓位执行.md` 拆分为 `references/形态结构与仓位执行.md`（`[W-TRD-01]`）与新建 `references/止盈止损与做T纪律.md`（`[W-TRD-02]`），在 `SKILL.md` 同步更新路由表后提交：
```json
{
  "upserts": [
    {
      "node_id": "W-TRD-01",
      "title": "底部形态与买点确认子流程",
      "derived_from": ["R-TRD-01", "R-TRD-02", "R-TRD-03", "R-TRD-04", "R-TRD-05"]
    },
    {
      "node_id": "W-TRD-02",
      "title": "止盈止损与日内做T纪律子流程",
      "derived_from": ["R-TRD-06", "R-TRD-07", "R-TRD-08", "R-TRD-09"]
    },
    {
      "node_id": "F-MASTER-01",
      "derived_from": ["W-MKT-01", "W-EVT-01", "W-VAL-01", "W-TRD-01", "W-TRD-02"]
    }
  ]
}
```
> 迁入新文件的 `[R-TRD-06]`~`[R-TRD-09]` 无需写进 `upserts`，引擎会自动扫描新文件并把它们的 `doc_path` 同步更新为 `references/止盈止损与做T纪律.md`。
