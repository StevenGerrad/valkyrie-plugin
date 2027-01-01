# 知识树重构与血缘补丁 (`provenance_patch`) 标准范例 (`v0.1.1`)

本文件外置给 `B1_TRAINER` 与 `S1_CONSOLIDATOR` 按需查阅，示范如何**安全拆分胖规则**与**新建中文子流程文件**而 100% 保持冷热血缘图零断链。

> 底层引擎承诺：只要在 Markdown 中写出 `[W-*]` / `[R-*]` 节点并在 `provenance_patch` 中声明，引擎会自动递归扫描所有 `references/*.md` 同步 `doc_path` 与最新中文标题，并将退场旧快照无损归入 `provenance_archive.json`。

---

## 范例 A：把臃肿胖规则一拆多（`provenance_patch.splits`）

**触发场景**：`[R-TRD-02]` 被塞成 1,500+ 字大抽屉（混杂了 W 底买点与早盘 9:40 择时）。

1. **Markdown 改写**：在所在中文子文件中保留 `[R-TRD-02]` 专注 W 底买点，新建 `[R-TRD-16]` 承接早盘择时，并在同文件 Mermaid 图中用菱形节点分叉指向两者。
2. **提交 `provenance_patch`**：
```json
{
  "splits": [
    {
      "source_id": "R-TRD-02",
      "into_ids": ["R-TRD-02", "R-TRD-16"]
    }
  ],
  "upserts": [
    {
      "node_id": "R-TRD-02",
      "title": "W底双底验证与长矩形中位配置",
      "new_sources": [
        {
          "ref": "bilibili:BV1example1:1001",
          "locator": "t=120.0-210.0",
          "published_date": "2021-06-15",
          "claim_note": "双底水平验证后中位介入边界"
        }
      ]
    },
    {
      "node_id": "R-TRD-16",
      "title": "早盘9:40至10:00冲高回落择时纪律",
      "new_sources": [
        {
          "ref": "bilibili:BV1example2:1002",
          "locator": "t=310.0-390.0",
          "published_date": "2021-06-18",
          "claim_note": "早盘情绪冲高窗口分批兑现规则"
        }
      ]
    }
  ]
}
```
> 引擎会自动把上级 `[W-TRD-01]` 的 `derived_from` 中原 `R-TRD-02` 展开为 `["R-TRD-02", "R-TRD-16"]`，即使某拆分分支未传入新 `new_sources` 也会自动继承原节点最新热锚点保底接地。

---

## 范例 B：将超载中文子流程拆出新中文文件（新建 `[W-TRD-02]`）

**触发场景**：`references/形态结构与仓位执行.md` 已超过 `12` 条规则或 `8,500` 字，且已清晰分化为“买点形态识别”与“止盈止损与做T纪律”两大独立子域。

1. **文件拆分**：
   - 保留 `references/形态结构与仓位执行.md`（或保留 `[W-TRD-01]` 专注买点与形态结构，含 `[R-TRD-01]`~`[R-TRD-07]`）；
   - 新建 `references/止盈止损与做T纪律.md`，顶部写 `## [W-TRD-02] 止盈止损与日内做T执行子流程` + 独立 Mermaid 子图，迁入 `[R-TRD-08]`~`[R-TRD-13]`；
   - 更新 `SKILL.md` 的 `[F-MASTER-01]` 路由节点与中文目录路由表，增加指向 `references/止盈止损与做T纪律.md` 的行。
2. **提交 `provenance_patch`**（只需声明新的 `[W-TRD-02]`、收缩后的 `[W-TRD-01]` 以及更新 `[F-MASTER-01]` 的 `derived_from`；迁走的 `[R-TRD-08]`~`[R-TRD-13]` 无需重复传 `new_sources`，引擎自动扫描新文件更新它们的 `doc_path`！）：
```json
{
  "upserts": [
    {
      "node_id": "W-TRD-01",
      "title": "形态结构与买点辨析子流程",
      "derived_from": ["R-TRD-01", "R-TRD-02", "R-TRD-03", "R-TRD-04", "R-TRD-05", "R-TRD-06", "R-TRD-07"]
    },
    {
      "node_id": "W-TRD-02",
      "title": "止盈止损与日内做T执行子流程",
      "derived_from": ["R-TRD-08", "R-TRD-09", "R-TRD-10", "R-TRD-11", "R-TRD-12", "R-TRD-13"]
    },
    {
      "node_id": "F-MASTER-01",
      "derived_from": ["W-MKT-01", "W-EVT-01", "W-VAL-01", "W-TRD-01", "W-TRD-02"]
    }
  ]
}
```

---

## 范例 C：同义冗余规则向上合并（`provenance_patch.merges`）

当 `[R-VAL-09]` 与 `[R-VAL-03]` 语义重叠时，在 Markdown 中把要点吸收进 `[R-VAL-03]` 并删去 `[R-VAL-09]`，提交：
```json
{
  "merges": [
    {
      "target_id": "R-VAL-03",
      "merged_from_ids": ["R-VAL-09"]
    }
  ]
}
```
> 引擎会自动将 `[R-VAL-09]` 的全部冷热证据无损过户给 `[R-VAL-03]`，并重写上游 `[W-*]` 的 `derived_from` 指针。
