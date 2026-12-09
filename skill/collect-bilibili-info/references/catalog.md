# 投稿目录

每个 UP 主使用一份 UTF-8 文件 `data/<slug>/bilibili/video_subtitle/submissions.json`，供 Vibe Coding 工具读取。列出投稿、按序号选期和续做上一批时，默认读取这份文件。开始批次时固定 `snapshot_at` 和所选序号对应的 BV。经过几天本身不触发刷新。

| 位置 | 字段及含义 |
|---|---|
| 目录 | `schema_version`（当前为 1）、`mid`、`author_name`、`source_url`、`order`（`pubdate_desc`）、`snapshot_at`（列表获取时间，带时区）、`platform_total`（平台总数，不能确认填 null）、`complete`、`submissions`（有序数组）。可用 `source` 记录列表来源、翻页终点和总数差异。 |
| 每条投稿 | `rank`（本快照内可见投稿从 1 开始的顺序）、`bvid`（保留大小写）、`title`、`published_at`（带时区）、`source_url`、`duration_seconds`（总时长，未知填 null）、`pages_checked_at`（分 P 核对时间，未知填 null）、`pages`。 |
| 分 P | `pages` 未取得时填 null；取得整条视频的分 P 列表后按页号保存 `page`、`cid`、`part_title`、`duration_seconds`。单 P 也保留 CID。 |

- **初始化**：先核对 UID，优先采用同一 UP 主、顺序和日期可追溯的本地列表快照。需要联网时，使用 Valkyrie 的 `BilibiliFetcher(session_dir=Path(".sessions"))`，调用 `list_creator_videos` 获取投稿，串行分页至末页或所需范围。保留平台倒序，同发布时间沿用平台返回顺序，跨页按 BV 去重。记录末页和计数证据；未走完分页、分页漂移或总数有无法解释的差异时标 `complete: false` 并注明覆盖情况。未取得的序号标“未取得”。用该博主的 `bilibili/material.json` 核对 BV 与 CID 的本地覆盖，以投稿快照为序号来源。
- **补充分 P 详情**。选中 BV 的 `pages` 缺失时，先找同一作者和 BV 可追溯的本地完整详情，核对发布时间、页号、CID、分 P 标题和时长。只有已有详情不足、来源冲突或用户要求线上复核时，才查询该 BV。核对来源账号（含联合投稿的 staff）后更新整条 `pages`、投稿总时长和 `pages_checked_at`。复用旧快照时沿用详情的采集时间，未知填 null。保留列表的序号和 `snapshot_at`。
- **手动刷新**：用户要求刷新或核对线上投稿变化时，取得新的列表快照，按 BV 对比新增、当前不再列出、改名和序号变化。对保留的 BV 继承已有分 P 明细和核对时间。普通采集只使用当批已固定的 BV；按序号续做时核对上批快照时间和边界 BV，若目录已刷新则明确编号依据。
- **写入**：向同目录暂存文件写出候选 JSON 并读回，检查 UID、BV 唯一、序号连续、发布时间顺序和所含分 P 的页号/CID。持工作区写锁重新核对当前版本，合并并发补录的详情，再原子替换。刷新中断或新快照覆盖不可靠时保留旧目录。接口提示频率限制或风控时停止本次刷新；用登录状态接口单独确认会话是否过期。
