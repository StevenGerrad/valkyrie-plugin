# 网页图文数据规范

本文档定义静态网页/文章类资料的平台无关存储布局、索引结构、合集树约定及「有知有行」渠道映射。

## 平台无关的目录结构

网页图文类资料以单篇文章/帖子为最小单元，平铺存放于渠道目录的 `materials/` 下，合集树存放在 `collections/`：

```text
<channel_dir>/
├── material.json                       # 渠道级平铺文章索引（content_type: "article"）
├── materials/<site_article_id>/        # 单篇文章目录
│   ├── article.md                      # 含标题、正文、原链接、图注及日期的 Markdown
│   └── assets/                         # 正文包含本地图片时按需建立
└── collections/
    └── <collection_slug>.json          # 合集树快照（如 ezone.json）
```

## 核心文件契约

1. **正文文件（`article.md`）**：
   - UTF-8 Markdown，保存文章标题、正文、原文链接、图注及原发日期；保留来源平台的轻量语义标记（导读、重点等，详见[媒体渲染](../../render-media/SKILL.md)）。
   - 正文图片使用指向本篇 `assets/` 的相对路径；网页评论区与互动计数不在采集范围内。
2. **平铺索引（`material.json`）**：
   - 每条记录标明博主 ID（`author_id`）、渠道（`platform`）、资料类型（`content_type: "article"`）、站点文章 ID、标题、来源链接、相对渠道目录的 Markdown 路径以及 `published_at`（页面标注的发布日期，保留到日并用于列表排序；原发平台日期与链接随原文留在 Markdown 内）。
   - 通过 MCP `get_material` 读取时，`asset_base` 相对工作区根目录，正文图片链接相对该文章目录。
3. **合集树（`collections/<collection_slug>.json`）**：
   - 用嵌套节点表达章、节和其他层级，`children_order` 标明该组直接子节点是否有序，叶子节点引用本渠道的 `material_id`。
   - 若某目录节点经核查确认无需采集/处理，同样复用[通用处理跳过标记](../SKILL.md#通用处理跳过标记)（`processing: {"status": "skipped", "reason": "<枚举>"}`）。

## 渠道映射示例：有知有行

- 渠道目录：`data/<slug>/youzhiyouxing/`（例如 ETF 拯救世界位于 `data/etf_zheng_jiu_shi_jie/youzhiyouxing/`）。
- 官方合集树：`collections/ezone.json`，根节点下依次包含投资理念、投资策略、人生哲学分组。
- 雪球、微博等其他图文来源可各自建立独立 `<platform>/` 渠道目录与 `material.json`，沿用本规范。
