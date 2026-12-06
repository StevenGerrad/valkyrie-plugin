# 如何使用项目内的 skill

本目录集中存放 Valkyrie 的项目级 skill。先按用户要得到的结果选择入口，再阅读对应的 `SKILL.md`。表中的 `data/` 和 `prompt/` 均相对于本次任务的工作区根目录。

| 用户要做的事 | 入口 | 完成条件 |
| --- | --- | --- |
| 委派、复用或并行执行规范化任务 | [Vibe Coding 执行规范](vibe-coding-execution/SKILL.md) | 按任务交回暂存件，记录模型、用量、耗时和验收结果。 |
| 创建数字人、核对来源账号或更新显示名 | [维护数字人](maintain-avatar/SKILL.md) | 在 `data/avatar.json` 核对登记结果，取得稳定的 `avatar_id` 和目录名 `slug`。 |
| 根据 BV 号或链接查询投稿信息、采集原始字幕或转写音频 | [采集 Bilibili 信息](collect-bilibili-info/SKILL.md) | 只查投稿信息时，返回来源信息即可。采集字幕时，登记并读回原稿，返回 `avatar_id`、`material_id` 和原稿路径。 |
| 整理已采集的材料，或重新校对某一期 | [加工材料](process-material/SKILL.md) | 目前支持 Bilibili 字幕。用 `avatar_id` 和 `material_id` 定位本地原稿，生成加工稿，再通过 `get_processed_material` 读回核对。 |

## 所有 Skill 都按无状态服务设计

像 Spring 中无状态的服务层 Bean 一样，同一份 Skill 可以服务不同博主和批次。Skill 可以定义状态的结构、存放位置、读写时机和恢复规则，也可以提供执行这些规则的脚本。每次调用通过参数取得工作区及任务标识，读取外部状态；需要跨调用保留的信息必须写回工作区。不得把某次执行的状态写进 `skill/`，也不得依赖上一次聊天的上下文才能继续工作。

- **正式资料**由工作区的 `data/` 持有，包括投稿目录、资料索引、原稿和加工稿。查询资料是否存在时，以索引和实际文件为准。
- **批次状态**由工作区的 `logs/web-coding/<批次ID>/` 持有，包括本次任务清单、派工进度、耗时和验收结果。如何维护与恢复这些状态，统一由 [Vibe Coding 执行规范的批次状态协议](vibe-coding-execution/references/batches.md) 定义，其他 Skill 复用这份协议。
- **迭代 Skill** 时，只沉淀下次仍可复用的做法。例如，写明如何读取并发配置、如何计算实际峰值；本次读到的配置值和观测到的峰值归入本批记录。

## 多个 skill 如何交接

- **首次采集某位博主**时，先按来源账号核对登记。已有记录就沿用其 ID 和 slug；需要新建时，先执行“维护数字人”，再用登记结果采集投稿。
- **采集并整理一期字幕**时，先执行“采集 Bilibili 信息”。原稿读回成功后，将返回的 `avatar_id` 和 `material_id` 原样传给“加工材料”。用户只要求采集时，交付原稿即完成。
- **重新加工已有材料**时，直接执行“加工材料”，按资料索引中的 `raw_file` 读取原稿。若原稿缺失，报告对应的资料 ID 和路径；补齐后沿用同一资料 ID 继续加工。
- **只查询已有加工稿**时，直接使用只读 MCP。用 `list_processed_materials` 分页查看目录，用 `get_processed_material` 读取指定数字人的单期加工稿。

每个分 P 以 BV + CID 唯一定位，单 P 也有 CID。每份资料沿用自己的 material_id，目录按发布时间从新到旧、同一投稿内按 page 升序。用列表返回的 next_after_id 翻页；详情按本地 ID 读回。原稿和加工稿保存在 data/<slug>/bilibili/<BV>/<CID>/。
