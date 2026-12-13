---
name: organize-dataset
description: 整理证券投资博主的 Bilibili 视频资料。按已校对的字幕整理或迁移场景稿，或从用户指定的正式场景稿制作判断问答数据集。
---

# 数据集整理

按用户要求选择子流程，每个视频分 P 单独处理。

- [整理或迁移场景稿](references/scenario.md)。按话题分段并标记公司，为旧稿补齐时间区间，或在加工稿修订后同步场景稿。交付同一分 P 的 `chunk_by_scenario.json`。
- [制作判断数据集](references/dataset.md)。读取用户指定的带时间场景稿，提取独立题面、博主判断、原话和结构化评分点。交付同一分 P 的 `dataset.json`。
