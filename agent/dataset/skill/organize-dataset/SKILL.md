---
name: organize-dataset
description: 整理证券投资博主的 Bilibili 视频资料。按已校对的字幕整理或迁移场景稿，或从用户指定的正式场景稿制作判断问答数据集（支持最新 dataset_v2 直写 dataset/ 流程与已弃用的 dataset_v1 历史留档流程）。
---

# 数据集整理

按用户要求选择子流程，每个视频分 P 单独处理。新制与重修判断数据集须严格遵守全局规范[数字人判断评测数据集设计规范](../../../../docs/spec/数字人判断评测数据集设计规范.md)：既忠实对齐真实博主的认知演进与客观原话时间戳出处，又将博主单向视频独白转化为面向真实投资者的实战决策问诊（覆盖定价与下行空间、建仓比例与后手预留、跨股择优、管理层治理排雷、止损纪律及宏观总仓位配置），严防数据泄露与分布过拟合。

- [整理或迁移场景稿](references/scenario.md)。按话题分段并标记公司，为旧稿补齐时间区间，或在加工稿修订后同步场景稿。交付同一分 P 的 `chunk_by_scenario.json`。
- [制作判断数据集 v2（当前推荐）](references/dataset_v2.md)。读取 `data/` 中用户指定的四字段场景稿，按三层信息边界与防泄露防过拟合准则提取实战决策题面、博主判断、原话和结构化评分点，直接发布至 `dataset/<slug>/dataset_v2/<BV>/<CID>/` 并装配全局索引 `dataset/<slug>/dataset_v2.json`；若需为 `v0.2.x` 状态机生成 10~15 期合并宏观步索引，直接运行 `build_dataset_v2_index.py --macro --force` 生成零正文冗余的 `dataset/<slug>/dataset_v2_macro.json`（保留 `dataset_v2.json` 与全部单视频文件零改动）。
- [生成视频场景背景索引（`scenario_background` v2）](references/scenario_background.md)。调用确定性脚本 [generate_scenario_background.py](scripts/generate_scenario_background.py)（0 语义加工、0 大模型 Token），基于 `data/scenario/` 为指定范围的视频生成与数据集版本平级解耦的 `dataset/<slug>/scenario_background/{index.json, <BV>/<CID>/manifest.json, <BV>/<CID>/companies/<dir_name>.json}`（股价仅存索引锚点由实验 MCP 实时计算，财报/公告通过 `doc_id` 与服务端 PDF 白名单隔离防泄露）。
- [制作判断数据集 v1（已弃用 · 历史留档）](references/dataset_v1.md)。保留原向 `data/` 同目录写入 `dataset.json` 再拷贝导出快照的历史流程，仅用于回溯核查存量 v1 产物，新任务禁止使用。
