---
name: collect-bilibili-subtitle
description: 按已登记博主采集一期 Bilibili 字幕，保存原始 SRT、加工 JSON 并登记资料 ID，供 Valkyrie 查询。
---

# 采集并整理一期字幕

1. 从用户指定的工作区读取 `data/avatar.json`，以数字人 ID 取得来源账号和 slug，核对目标 BV 号的投稿者。先查 `data/material.json`；相同作者、平台、BV 和分 P 沿用既有资料 ID。文件命名和来源键须唯一；目前仓储布局按单 P 视频组织，遇到多 P 先确认目标与落盘约定。
2. 优先取得用户提供的字幕或平台可用字幕。需转写时，把音轨保存到本地，由宿主调用可用的 FFmpeg、Whisper 等工具；将 `prompt/<slug>/transcription/glossary.md` 中适用的标准写法用于转写。保留原始 SRT 和时间码。
3. 校对时读取可用的 `prompt/<slug>/proofreading.md`。按原顺序处理整份原稿，允许合并相邻段落，沿用相应原始段落的首尾时间。每个加工段仅保存 `start_time`、`end_time` 和 `text`；整期关键词放在 `global_keywords`。
4. 在 `data/<slug>/bilibili/srt/<BV>.srt` 和 `processed/<BV>.json` 分别保存产物，加工稿顶层为 `bvid`、`title`、`sections` 和 `global_keywords`。检查 BV 号、时间、正文和覆盖情况后提交文件。只有原稿时也可登记，`processed_file` 为 null。
5. 在 `data/material.json` 的 `records` 中登记资料。记录包含整数 `author_id`、`platform`（bilibili）、`source_key`（BV 号）、`title`、`source_url`、`published_at`、`created_at`、`updated_at`、`raw_file` 和 `processed_file`。时间采用带时区的 ISO 8601，未知发布时间为 null。文件指针为相对 data 目录的路径，如 `shi_shi_ji_jiu_cai/bilibili/processed/BV....json`。
6. 写入任务串行更新索引。取得工作区写入锁后重读已有记录，新增资料使用并递增 `next_id`。通过同目录临时文件及原子替换先提交稿件，再发布索引。返回数字人 ID 和资料 ID，加工完成后用 `get_processed_material` 独立读回核对。
