---
name: train-lab-standard
description: 数字人训练实验体系（状态机、多态策略、伴生客观背景、隔离沙箱与训练 MCP）的工程实验规范与准出标准。首版重点固化红队防数据泄露验证矩阵与低成本真实 API 端到端冒烟流程，不承接通用代码规范（归 dev-standard）或通用文献调研规范。
---

# 数字人训练实验规范 (`train-lab-standard`)

本 Skill 归属 `agent/skill/`，专门服务于**数字人训练实验设施本身的设计、改造与上线前验收**（区别于驱动单次实验运行的 [train-avatar](../train-avatar/SKILL.md) 与做实验后分析的 [review-experiment](../review-experiment/SKILL.md)）。

> **职责边界声明**：
> - 本规范**仅管辖数字人训练实验工程域**（状态机多版本演进、零泄露沙箱隔离、伴生背景与 PDF 分页门禁、多通道外部子代理联调与冒烟准出）。
> - 通用软件工程与 Python 代码规范遵循个人全局 `dev-standard`；通用业界饱和文献调研规范另行沉淀，不在本 Skill 混杂。
> - 本 Skill 目录采用模块化结构，首版先落地以下两份核心硬规范，后续实验域标准（如跨版本对照实验基线口径、长程实验存档标准等）按需扩充至 `references/`。

## 核心子规范索引

| 规范模块 | 适用时机 | 必读细则 |
| --- | --- | --- |
| **红队防数据泄露验证规范** | 每次新增或修改训练状态机节点、令牌角色、沙箱权限、`agent/dataset` 背景或 PDF 代理工具后 | [红队防数据泄露验证规范](references/red-team-anti-leakage.md) |
| **低成本真实 API 端到端冒烟规范** | 每次完成新状态机、新策略族、新背景工具或新子代理通道编码后、启动正式高成本实验前 | [低成本真实 API 端到端冒烟规范](references/low-cost-e2e-smoke.md) |

## 训练实验上线前硬准出检查表（五项全绿方可正式开跑）

1. **单元测试零回归**：`agent/test/` 与 `integration/test/` 全量通过，含 `agent/dataset` 零反向依赖 AST 校验、冻结数据集时间单调性校验、时间桶分片校验、175 期伴生快照兼容性及旧版 `v0_0_x` 零破坏校验。
2. **协议级 stdio 验活**：通过真实 `mcp.Client` 分别拉起 `valkyrie-dataset`、`valkyrie-training-v0-1`（含 `--mode control|worker`）与 `valkyrie-subagent` 独立 stdio 进程，核对工具注册清单、MCP v2 `input_schema` 完整性及非空参数回显。
3. **红队 10 类越界探针全部硬拦截**：按 [红队防数据泄露验证规范](references/red-team-anti-leakage.md) 逐项执行正反探测，确认秒级 `max_as_of`、盘中 `T-1`、盘后公告过滤、未来更名/换号/IPO 屏蔽及文件沙箱隔离均确定性生效。
4. **低成本真实 API 端到端跑通**：按 [低成本真实 API 端到端冒烟规范](references/low-cost-e2e-smoke.md)，使用三通道低成本档（DeepSeek-V4.1-1214-Flash / 本地 Codex `codex_gpt_6_1_terra_low` 或 `codex_gpt_6_luna_low` / Gemini 4 宿主 `Low` 或 `Flash`）在真实冻结数据集与真实大 PDF 上跑通重度分页读取、工具折叠压缩与完整状态机闭环，且临时实验目录彻底清理回滚。
5. **常驻 MCP 重启核对**：若本次改动了任何本地 MCP 服务端代码，上线正式实验前必须提示用户在客户端刷新重启常驻 MCP，并在 `init_experiment` 首调立即核对返回体中的 `state_machine_version`、`skill_version` 与策略编码无漂移。
