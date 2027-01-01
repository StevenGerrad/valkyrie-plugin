---
name: manage-local-data
description: Valkyrie 本地资料存储结构、各层数据契约、处理跳过标记与覆盖率盘点的唯一事实来源。用于查阅本地目录布局与字段规范、按内容形态盘点各层就绪度，或在目录快照中标记/排除无需处理的条目。
---

# 本地资料规范与管理

本 Skill 是本项目**本地资料布局、各层文件契约、跳过标记协议与盘点口径的唯一事实来源（Single Source of Truth）**。采集、加工、场景稿与数据集等业务 Skill 统一引用本规范，不再各自重复定义数据结构与标记语义。

## 工作区全局结构

工作区根目录的 `data/` 保存所有正式资料，按**博主（数字人）→ 来源渠道 → 内容形态**组织：

```text
data/
├── avatar.json                     # 全局博主登记表：next_id、avatar_id、slug、name、source_urls
├── scenario/                       # 跨博主共享的客观证券投资场景底库（唯一 PDF 原件真源）
│   ├── company_info.json           # 历史跨博主核验公司名称表（标准中文名 → 上市记录数组）
│   ├── companies.json              # 场景公司与上市证券总表（递增 company_id、冻结 dir_name、交易所官方 ID）
│   └── companies/<0001_slug>/
│       ├── demands/<slug>.json     # [采集运维] 按博主拆分的需求区间索引与触发视频列表（只读服务不读取）
│       └── markets/<EXCHANGE>.<CODE>/
│           ├── coverage.json       # [采集运维] 纯客观已拉日期区间水位线（不含博主名，只读服务不读取）
│           ├── daily_bars.jsonl    # 上市首日至今纯不复权日线（成交量统一“股”）
│           ├── corporate_actions.json  # ISO 20022 标准除权除息事件（每 1 股口径）
│           ├── financial_reports/  # 交易所一手定期财报原件 PDF 与 index.json
│           └── announcements/      # 交易所一手其他法定公告（10+2 分级，15 MB 单文件上限）与 index.json
└── <slug>/
    └── <platform>/                 # 来源渠道目录（如 bilibili、youzhiyouxing）
        ├── material.json           # 该渠道的正式已入库资料平铺索引（material_id 在渠道内分配）
        └── ...                     # 具体内容形态子目录，见下表参考文档
```

- **索引与指针**：`material.json` 仅登记**已生成正式内容文件**的资料，其 `raw_file`、`processed_file` 等文件路径均相对所属渠道目录（`data/<slug>/<platform>/`）。
- **只读与写入边界**：只读查询已有正式资料时，使用 `valkyrie-mcp --avatar-id <ID>` 的 `list_materials`、`list_series_materials`、`get_material`；任何修改正式资料、索引或目录快照的写操作均须持工作区写锁并原子落盘后读回核验。
- **冻结数据集与场景背景目录 (`dataset/`)**：与 `data/` 同级独立存放，按博主 `<slug>` 组织：
  - 冻结数据集：`dataset/<slug>/<dataset_id>.json` + `dataset/<slug>/<dataset_id>/<BV>/<CID>/{chunk_by_scenario.json, dataset.json}`（如 `common_dataset`、`dataset_v2`），一经导出即为不可变冻结副本；
  - 配套客观场景背景索引（与具体数据集版本平级解耦）：`dataset/<slug>/scenario_background/{index.json, <BV>/<CID>/manifest.json, <BV>/<CID>/companies/<dir_name>.json}`，严格以 `(bvid, cid)` 为主键（无 `seq`），PDF 零拷贝仅通过 `doc_id` 与 `manifest.json` 服务端白名单指向 `data/scenario/`，详见 [场景背景索引规范](../../agent/dataset/skill/organize-dataset/references/scenario_background.md)；`data/scenario/` 底层契约详见 [公司存储格式契约](../../scenario/skill/collect-company-info/references/storage-schema.md) 与 [市场宏观存储格式契约](../../scenario/skill/collect-market-macro-info/references/storage-schema.md)。

## 按内容形态查阅数据规范

数据契约按**内容形态**（而非具体博主或平台）划分；具体平台字段仅作渠道映射说明：

| 内容形态 / 主题 | 必读参考文档 | 适用范围 |
| --- | --- | --- |
| 视频字幕资料 | [视频字幕数据规范](references/video-subtitle.md) | 音轨 → 原稿 → 加工稿 → 场景稿 → 判断数据集四层契约、投稿目录快照及 B 站渠道映射 |
| 网页图文资料 | [网页图文数据规范](references/webpage-article.md) | Markdown 正文、本地图片资源、平铺索引、合集树及有知有行渠道映射 |
| 本地盘点与跳过打标 | [盘点与标记操作规范](references/inventory-and-marking.md) | 全库覆盖率盘点口径、跳过项统计与持锁打标/刷新保留规则 |

## 通用处理跳过标记

对于**平台目录中存在、已核查并确认无需进入内容处理流水线**的条目（如无口播语音的短视频、纯搞笑/通知内容或完全重复投稿），在对应目录快照条目（视频字幕为 `submissions.json` 的分 P 对象 `pages[i]`；网页图文为目录项）上记录可选字段 `processing`。**正常需要处理的条目不写该字段。**

```json
"processing": {
  "status": "skipped",
  "reason": "no_substantive_speech"
}
```

| 字段 | 必填 | 取值与语义 |
| --- | --- | --- |
| `status` | 必填 | 固定枚举 `"skipped"`，表示已确认无需进入原稿、加工稿、场景稿或数据集流程，也不写入 `material.json`。 |
| `reason` | 必填 | 枚举原因码：<br>- `no_substantive_speech`：无有效口播语音（静默、纯音效/音乐、无有效字幕且转写为空）<br>- `non_substantive_content`：无实质投资/业务内容。判定口径：未对具体公司、行业、资产或宏观经济给出实质分析，且无投资方法论或心态框架输出；涵盖搞笑整活、生活开箱/设备展示、审核退回补发划水、比赛活动宣发、频道收入自证、纯办卡/免佣/App 工具攻略。**防误杀原则**：标题玩梗、调侃或边吃边聊但正文含实质个股/估值/宏观/心态分析的视频（如《汉堡之谈》《“福嬛传”》）不得标为该项。<br>- `duplicate`：与其他已收录条目完全重复的内容 |

- **消费原则**：所有选期脚本与业务 Skill 遇到 `processing.status == "skipped"` 时默认跳过不派工，并在盘点报告中单列为“已跳过（`<reason>`）”，不计入未采集或各层缺失缺口。
- **双重记录与全量保留约定**：确认无实质内容后，在 `submissions.json` 标记 `skipped`（`non_substantive_content`），并同步归入自定义系列 `custom_collections/custom-entertainment.json`（标题「无实质内容（无投资知识内容的视频）」）。若此前已入库 `material.json` 与四层文件，保留原记录与文件不删除，以保持全量视频视图完整，正式使用按自定义系列读取。
- **刷新保护**：刷新目录快照继承已有明细时，必须原样保留已有的 `processing` 标记。
