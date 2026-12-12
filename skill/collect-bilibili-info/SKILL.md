---
name: collect-bilibili-info
description: 初始化、读取或手动刷新已登记 UP 主的 Bilibili 投稿与视频栏目目录，按 BV 查询合集、系列和小节归属，按投稿快照序号盘点原稿覆盖。支持采集字幕、保存音频、首次转写以及按字数阈值再整理本地原稿。
---

# 采集 Bilibili 信息

在本次工作区根目录运行 Valkyrie 自带的采集脚本，使用 Valkyrie 的项目 Python。B 站读取由 `integration.fetcher.bilibili` 提供，会话取自当前工作区的 `.sessions/bilibili.json`。首次转写默认使用 Valkyrie 根环境的 SeACo 转写器，加载当前博主的转写词表。按用户请求读取对应说明。

| 用户要做什么 | 执行说明 |
|---|---|
| 初始化、核对或刷新投稿快照，补全指定 BV 的分 P | [投稿目录](references/catalog.md) |
| 查询 BV 所属合集、小节或系列，维护自定义系列 | [视频合集与系列](references/collection.md) |
| 盘点覆盖、按序号或 BV 采集字幕、继续中断的批次 | [字幕采集流程](references/collection-workflow.md) |
| 从音轨首次转写，配置 CPU 模型、博主词表或分块缓存 | [本地音频首次转写](references/transcription.md) |
| 按字数筛查已归档的原稿，重转写并细分过长的字幕项 | [原稿再整理](references/raw-reorganization.md) |
| 汇总单 P、多 P 的原稿覆盖、耗时和正式文件 | [最终报告](references/report.md) |

采集前核对 `avatar_id` 和 B 站 UID。字幕写入 `data/<slug>/bilibili/video_subtitle/materials/`，每个 BV + CID 独立登记到该博主的 `bilibili/material.json` 并读回原稿。采集批次遵循[批次状态协议](../vibe-coding-execution/references/batches.md)。用户同时要求整理字幕时，将该博主已就绪的原稿交给[加工材料](../process-material/SKILL.md)。
