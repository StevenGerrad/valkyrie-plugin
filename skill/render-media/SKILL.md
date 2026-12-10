---
name: render-media
description: 将媒体正文中的来源标记映射为轻量 Markdown，或对照原文修复已有材料中的导读、重点、加粗、删除线和引用。用于网页采集时转换正文、解释平台渲染规则及批量补标。当前支持静态网页图文和有知有行文章。
---

# 媒体渲染

接收正文 HTML、来源平台、最终 URL 和可选的已有 Markdown。先读[通用 Markdown 规则](references/markdown.md)，按来源选择补充规则。

| 来源 | 处理方式 |
| --- | --- |
| 有知有行 `youzhiyouxing.cn` | 按[有知有行图文](references/youzhiyouxing.md)识别导读、正文重点和读者划线。 |
| 其他静态网页 | 沿用通用语义。遇到无法判断的样式，保留文字并说明疑点。 |

先在正文副本中规范化来源标签，再用 `integration.converter.convert_html_to_markdown(str(body), base_url=page_url)` 转换。按规则检查结果，将 Markdown、图片对应关系和待核实项交回[采集网页](../collect-webpage/SKILL.md)。只解释标记时无需写文件。

新增平台时，把特有选择器和含义写到本目录的独立参考文件，并在表中增加入口。通用转换器处理标准标签，MCP 原样返回已保存的 Markdown。
