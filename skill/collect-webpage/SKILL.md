---
name: collect-webpage
description: 采集静态网页文章、帖子或指定合集，下载正文图片并保存带轻量标记的 Markdown。用于按链接抓取图文、补采遗漏页面或从来源重新核对本地文章。Bilibili 投稿和字幕走 collect-bilibili-info。
---

# 采集网页

1. 确认用户指定的页面、合集或本地资料范围。只要求示例时只处理选中的页面。合集先读[合集与续采](references/collection.md)。
2. 按[单篇采集](references/article.md)获取 HTML，确认页面身份、标题和正文。使用项目根环境，缺依赖时运行 `uv sync --locked --inexact --extra webpage`。
3. 将保留标签的正文和最终 URL 交给[媒体渲染](../render-media/SKILL.md)。保存 Markdown 和本地图片，临时 HTML、候选稿和检查记录集中放在项目根 `.tmp/<任务>/`。
4. 按用户要求交付预览或正式入库。报告成功、未变和失败的数量，附可打开的路径。失败项保留来源和原因，续做时先核验已有结果。

只读本地资料时直接调用 MCP。仅修复已有标记时从原记录取来源 URL，保持材料 ID、路径、合集位置和已有图片不变。
