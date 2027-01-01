# 如何使用项目内的 skill

本目录集中存放 Valkyrie 的项目级 skill。先按用户要得到的结果选择入口，再阅读对应的 `SKILL.md`。表中的 `data/` 和 `prompt/` 均相对于本次任务的工作区根目录。

执行时使用 Valkyrie 的 Python 环境、项目内脚本和 [integration](../integration/) 接入能力。依赖缺失时，在 Valkyrie 中按[安装说明](../README.md#通用能力接入)补齐。材料加工默认由本地宿主执行；任务明确需要直接调用模型 API 时，使用 `integration.llm.create_configured_chat_backend(project_root=...)`，传入 Valkyrie 根目录。

| 用户要做的事 | 入口 | 完成条件 |
| --- | --- | --- |
| 查阅本地资料布局、各层契约、盘点覆盖或标记无需处理的条目 | [本地资料规范与管理](manage-local-data/SKILL.md) | 依据统一的数据契约定位目录文件、区分跳过项（`processing`）或持锁完成打标与读回。 |
| 委派、复用或并行执行规范化任务 | [Vibe Coding 执行规范](vibe-coding-execution/SKILL.md) | 主代理逐项核对请求范围，完成正式归档和读回，在窗口交付结果及未完成项的原因。 |
| 创建数字人、核对来源账号或更新显示名 | [维护数字人](maintain-avatar/SKILL.md) | 在 `data/avatar.json` 核对登记结果，取得稳定的 `avatar_id` 和目录名 `slug`。 |
| 采集网页文章、帖子或指定合集 | [采集网页](collect-webpage/SKILL.md) | 按来源核对正文和图片，按任务要求交付 Markdown 或登记资料并读回。 |
| 确认平台标记含义、转换正文或补回遗漏的格式 | [媒体渲染](render-media/SKILL.md) | 对照来源验证各标记的范围，保留正文和资源引用。 |
| 根据 BV 号或链接查询投稿信息、采集原始字幕或转写音频 | [采集 Bilibili 信息](../ingestion/skill/collect-bilibili-info/SKILL.md) | 只查投稿信息时，返回来源信息即可。采集字幕时，登记并读回原稿，返回 `avatar_id`、`material_id` 和原稿路径。 |
| 加工 Bilibili 字幕、按原稿区间重整或按反馈局部修订加工稿 | [加工材料](../ingestion/skill/process-material/SKILL.md) | 按任务选择对应子流程，正式采用后通过 `get_processed_material` 读回核对。 |
| 按公司等场景整理已加工的字幕或迁移旧场景稿 | [场景稿整理](../agent/dataset/skill/organize-dataset/references/scenario.md) | 逐块按视频起止时间读回，正文与覆盖的加工段逐字一致，公司归属完成定点验收。 |
| 从用户指定的带时间场景稿制作判断题与评分点（推荐 v2，直写 `dataset/`） | [判断数据集制作 v2](../agent/dataset/skill/organize-dataset/references/dataset_v2.md)（历史归档：[v1](../agent/dataset/skill/organize-dataset/references/dataset_v1.md)） | 直写发布至 `dataset/<slug>/dataset_v2/<BV>/<CID>/` 并正式读回，逐题核对实战问诊题面、作者判断、评分点与场景稿区间。 |
| 按冻结数据集的 step 顺序编排数字人双轨并发训练、盲测、越界监控与熔断停批 | [数字人滚动训练与隔离编排](../agent/skill/train-avatar/SKILL.md) | 主代理零业务上下文调度子代理、逐个完成 `audit_subagent.py` 越界审计，持久化推进至 `COMPLETED` 或确定性熔断终态。 |
| 在单步训练沙箱内从当步资料构建或增量迭代数字人本体 Skill 包 | 按三段式实验版本存放在 `../agent/training/skill`（当前最新：[v0.1.0](../agent/training/skill/v0/v0_1/v0_1_0/distill-avatar/SKILL.md) · 历史基线：[v0.0.5](../agent/training/skill/v0/v0_0/v0_0_5/distill-avatar/SKILL.md)） | 在 `steps/step_XXXX/workspace/` 内完成去实体化抽象提炼或增量更新，并提交候选版本封存。 |
| 对已完成或熔断的训练实验做全链路复盘分析，或结合业界调研规划下一代版本迭代 | [实验复盘与迭代规划](../agent/skill/review-experiment/SKILL.md) | 先运行确定性统计脚本取得全量底表并附端到端真实 Case 归档至 `agent/training/docs/v<X>_<Y>_x/experiment/`；迭代规划须完成业界调研与版本定级并归档至 `agent/training/docs/v<X>_<Y>_x/release/` 等待用户审批。 |
| 迭代训练状态机、隔离沙箱或背景 MCP 后执行红队防泄露校验与低成本端到端冒烟准出 | [数字人训练实验规范](../agent/skill/train-lab-standard/SKILL.md) | 逐项跑通 9 类红队越界拦截探针与基于 `valkyrie-subagent` 的低成本真实 API 冒烟测试，清理临时实验目录并交付可追溯轨迹报告。 |

## Skill 脚本的演进

迭代初期，单个 Skill 专用的小脚本可以放在自己的 `scripts/` 中，使用 Valkyrie 项目级 uv 依赖和 Python 环境。Skill 增长时，检查是否出现重复实现、多个 Skill 需要同一段代码、跨 Skill 拼接导入路径，或脚本已经承担稳定的业务职责。出现这些情况时，评估将对应函数或模块迁入项目代码。

按职责选择归属。可独立使用的平台读取和格式转换归 `integration`，资料索引、入库和采集验收归 `ingestion`，跨流程的文件操作和执行基础设施归 `core`。Skill 可保留任务专用入口和操作说明，通过正常的包导入调用项目实现。迁移时一并更新调用方、命令示例与根项目 uv 配置中受影响的依赖，并验证原有批次能够恢复。

## 所有 Skill 都按无状态服务设计

像 Spring 中无状态的服务层 Bean 一样，同一份 Skill 可以服务不同博主和批次。Skill 可以定义状态的结构、存放位置、读写时机和恢复规则，也可以提供执行这些规则的脚本。每次调用通过参数取得工作区及任务标识，读取外部状态；需要跨调用保留的信息必须写回工作区。不得把某次执行的状态写进 `skill/`，也不得依赖上一次聊天的上下文才能继续工作。

Skill 及其参考文件写可复用的流程、参数和默认值。某次扫描的命中数、涉及文件数、候选清单和测试结果放在该批记录或交付报告中。

- **正式资料**先确定博主、渠道和资料类型，存储布局、各层契约与 `processing` 跳过标记均以[本地资料规范与管理](manage-local-data/SKILL.md)为唯一真值。`data/<slug>/<渠道>/material.json` 保存该渠道的资料 ID 与相对渠道目录的正式路径；视频字幕的 `video_subtitle/submissions.json` 保存投稿顺序、分 P 来源信息与跳过标记。盘点和选期时遇到 `processing.status == "skipped"` 单列跳过、不计入缺口。
- **批次状态**由工作区的 `logs/vibe-coding/<批次ID>/` 持有，包括本次任务清单、派工进度、耗时和验收结果。如何维护与恢复这些状态，统一由 [Vibe Coding 执行规范的批次状态协议](vibe-coding-execution/references/batches.md) 定义，其他 Skill 复用这份协议。

## 运行复盘与 Skill 迭代

本项目的流程定义集中在项目根目录 `skill/`，包括本文件、各 Skill 的说明、参考协议和随附脚本。执行普通任务时，主代理和子代理均将该目录视为只读。用户授权的任务可以按现有流程更新 `data/` 中的资料与索引、`prompt/` 中的业务提示词，以及 `logs/` 中的批次记录。一般流程缺口在批末提出修改建议，重大问题立即按[停批规则](vibe-coding-execution/SKILL.md#异常处理与停批)停止任务并向用户反馈。修改流程须经用户明确批准。

每次修改前通读受影响的 Skill、共用协议和调用方，沿着选期、执行、恢复、验收和报告检查同一条规则的所有表述。优先改写原规则，合并重复说明，移除与新流程冲突的旧口径。修改后对照实际脚本入口和存储字段，验证正常完成、中断续做及跨 Skill 交付的条件一致。

## 多个 skill 如何交接

网页采集将正文 HTML 和最终 URL 交给媒体渲染，再接收 Markdown 并负责资源、登记和读回。修复已有图文时沿用原索引定位来源，只改需要修正的文件。读取已有图文时直接使用 `get_material`，无需再次渲染。B 站字幕沿用原采集和加工流程。

- **首次采集某位博主**时，先按来源账号核对登记。已有记录就沿用其 ID 和 slug；需要新建时，先执行“维护数字人”，再用登记结果采集投稿。
- **采集并整理一期字幕**时，先执行“采集 Bilibili 信息”。原稿读回成功后，将返回的 `avatar_id` 和 `material_id` 原样传给“加工材料”。用户只要求采集时，交付原稿即完成。
- **重新加工已有材料**时，直接执行“加工材料”，按资料索引中的 `raw_file` 读取原稿。若原稿缺失，报告对应的资料 ID 和路径；补齐后沿用同一资料 ID 继续加工。
- **整理任何场景块时发现公司名疑似误识**，先查公司档案及语境，按需搜索交易所披露或发行人公告。确认字幕有误时，带 BV、CID、视频起止时间、原句和核实依据进入[再加工](../ingestion/skill/process-material/references/reprocessing.md)。修复并读回加工稿后，按需更新公司档案，再从该时间范围的加工段提取正文并复核相邻场景块。
- **只查询已有资料**时，单博主任务用 `--avatar-id` 启动绑定该博主的只读 MCP。查询时填写 `avatar_id`、`platform` 和 `content_type`。用 `list_materials` 查询平铺目录，用 `list_series_materials` 查询指定系列并传入 `series_id`，用 `get_material` 加 `material_id` 读取一份字幕或图文。后续页沿用当前查询并传入上页的 `next_cursor`。字幕加工脚本仍可通过原工具 `get_processed_material` 验收。

每个 B 站分 P 以 BV + CID 唯一定位，单 P 也有 CID。`material_id` 归属博主的渠道，目录按发布时间从新到旧、同一投稿内按 `page` 升序。原稿和加工稿保存在 `data/<slug>/bilibili/video_subtitle/materials/<BV>/<CID>/`。批次入口依据冻结的博主、UID、BV 和 CID 解析当前路径，历史清单仍可读回。
