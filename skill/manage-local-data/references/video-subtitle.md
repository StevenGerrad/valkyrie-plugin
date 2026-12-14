# 视频字幕数据规范

本文档定义视频字幕类资料的平台无关存储布局、四层衍生数据契约、目录快照字段及 B 站渠道映射。

## 平台无关的目录与五类文件

视频字幕类资料以**单个视频分片（分 P）**为最小独立处理单元。每个分 P 独占一个目录，最多包含五类正式文件：

```text
<channel_dir>/
├── material.json                          # 渠道级已入库资料索引（content_type: "subtitle"）
└── video_subtitle/
    ├── submissions.json                   # 全量投稿目录快照（唯一含未采集与 skipped 项的全局清单）
    ├── collections/                       # 平台官方合集/系列快照
    ├── custom_collections/                # 本地自定义系列
    └── materials/<video_id>/<part_id>/    # 单分 P 正式文件目录
        ├── audio.<ext>                    # 完整本地音轨（校验通过后长期保留复用）
        ├── raw.srt                        # 第 1 层：正式原稿字幕
        ├── processed.json                 # 第 2 层：正式加工稿
        ├── chunk_by_scenario.json         # 第 3 层：正式场景稿
        └── dataset.json                   # 第 4 层：正式判断数据集
```

## 四层衍生数据契约与依赖

各层文件严格单向依赖，上游变更后下游须同步验收：

| 层级 | 文件名 | 核心结构与最新版本验收标准 |
| --- | --- | --- |
| **第 1 层：原稿** | `raw.srt` | UTF-8 规范 SRT。单条字幕按 Unicode 字母与数字计数应满足 `≤ 50` 字（超长区间交由原稿再整理细分）；时间码单调递增、无重叠且不越出音轨时长。 |
| **第 2 层：加工稿** | `processed.json` | 含来源身份、标题、`global_keywords`、`sections`（`start_time`、`end_time`、`text`）及 `review_issues`（存放未决疑点，不混入正文）。**最新版必须通过 `validate_processed.py --one-to-one`**，每段起止毫秒与正式 `raw.srt` 1 对 1 对齐。 |
| **第 3 层：场景稿** | `chunk_by_scenario.json` | 按播放顺序排列的 JSON 数组。**最新版为四字段**（每项恰有 `key`、`start_time`、`end_time`、`text`），标签取标准中文公司名（对齐 `data/scenario/company_info.json`）、`账户复盘` 或 `其他内容`，且通过 `scenario_chunks.py` 与当前加工稿逐字一致。<br>*(历史旧版为仅含 `key`、`text` 的二字段数组，无时间区间，不可直接用于制作数据集。)* |
| **第 4 层：判断数据集** | `dataset.json` | 含 `schema_version`（`1`）、`scenario_sha256`（当前正式四字段场景稿的完整字节 SHA-256）及按首个证据块播放顺序排列的 `samples` 数组（空数组 `[]` 表示已完整审核且无合格题目）。须通过 `validate_dataset.py` 校验。 |

## 投稿目录快照

`submissions.json` 是该博主视频字幕渠道的全量投稿清单，用于按序号选期、盘点覆盖与记录无需处理的跳过标记：

| 位置 | 字段及含义 |
| --- | --- |
| 顶层目录 | `schema_version`（当前为 `1`）、`mid`（平台账号 ID）、`author_name`、`source_url`、`order`（`pubdate_desc`）、`snapshot_at`（带时区获取时间）、`platform_total`（平台总数，未知填 `null`）、`complete`、`submissions`（有序数组），可选 `source` 记录来源与翻页信息。 |
| 每条投稿 | `rank`（本快照内从 `1` 开始的顺序，`1` 为最新）、`bvid`（平台视频 ID）、`title`、`published_at`（带时区）、`source_url`、`duration_seconds`（总时长，未知填 `null`）、`pages_checked_at`（分 P 核对时间，未知填 `null`）、`pages`。 |
| 分 P（`pages[]`） | `pages` 未取得时填 `null`；取得后按页号保存 `page`、`cid`、`part_title`、`duration_seconds`（单 P 也保留 `cid`）。**确认无需处理的分 P** 写入可选对象 `processing`（`{"status": "skipped", "reason": "<枚举>"}`），定义见[通用处理跳过标记](../SKILL.md#通用处理跳过标记)。 |

- **入库状态不由 `submissions.json` 维护**：原稿与加工稿是否已入库始终由 `material.json` 指针和实际文件推导；`submissions.json` 仅记录平台目录元数据与 `processing` 跳过标记。

## B 站渠道映射

- 渠道目录：`data/<slug>/bilibili/`，`material.json` 中 `content_type` 为 `"subtitle"`。
- 视频与分 P 定位：`<video_id>` 对应保留大小写的 `bvid`（`source_key`），`<part_id>` 对应 `cid`；单分 P 路径为 `video_subtitle/materials/<BV>/<CID>/`。
- 合集关联：`collections/`（官方合集）与 `custom_collections/`（自定义系列）通过投稿 `bvid` 关联同一渠道 `material.json` 中的字幕资料。
- 同博主未来采集的 B 站动态存放于 `bilibili/dynamic/`，以资料类型区分。
