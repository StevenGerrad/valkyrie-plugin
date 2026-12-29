# 视频合集与系列

字幕采集仍从作者的投稿目录选期。需要了解作者如何组织这些投稿时，使用 [video_collections.py](../scripts/catalog/video_collections.py)。在工作区根目录运行：

| 目的 | 命令 |
|---|---|
| 列出本地栏目 | `PY -B ingestion/skill/collect-bilibili-info/scripts/catalog/video_collections.py SLUG` |
| 查看某个 BV 的全部归属 | 在上述命令后加 `--bv BV号`。返回合集或系列的名称、平台 ID，以及命中的小节。 |
| 首次建立或按用户要求刷新 | 在列目录命令后加 `--refresh`。脚本按投稿目录的 UID 串行读取作者栏目、合集小节和系列分页，核对数量后发布快照。网络或风控错误时停止刷新。 |

每位作者的 `collections/_snapshot.json` 位于其 `bilibili/video_subtitle/` 目录下，记录 UID、快照时间、完整性、栏目文件名及摘要。按清单读取 `season-平台ID.json` 和 `series-平台ID.json`。合集按平台顺序保存 `sections[].videos`，平铺系列保存 `videos`，成员只存 BV。标题、投稿序号和分 P 从投稿目录关联。保留所有命中的归属，同一 BV 可出现在多个栏目。仅在该快照完整且文件摘要一致时，将未命中的 BV 标为“未归类”，资料不足时标“归属未知”。普通查询和字幕任务使用本地快照。

## 用户自定义系列

经用户指定，在同一博主的 `bilibili/video_subtitle/custom_collections/custom-名称.json` 保存一份系列。文件名使用小写英文或数字、以连字符分词，顶层 `id` 与文件名去扩展名一致，另存 `title` 和明确入选的 `videos`（BV 数组）。平台刷新只负责平级的 `collections/`。自定义系列由 Vibe Coding 对照该作者的投稿快照维护，核对新增、移除、重复 BV 和标题变体。更新时在工作区写锁内核对旧版本，原子保存并读回。保留已确认的人工增删，遇到范围不明的候选先单列。

史诗级韭菜的 `custom-daily-investment` 收录以“第N日投资记录”“N日投资记录”或“第N&M日投资记录”开头的投稿（N、M 为十进制数字）。后续刷新投稿目录时按此口径检查新增候选。MCP 根据文件中的 BV 筛选已加工资料；通过 `list_series_processed_materials(avatar_id, series_id)` 分页读回，分别核对成员 BV 数与实际可读的分 P 资料数。
