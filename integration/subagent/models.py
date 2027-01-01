"""定义通用沙箱子代理（`integration/subagent`）的入参、出参、权限策略与配置文件解析辅助。"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, Field, model_validator

from .config_loader import (
    ModelParamsSpec,
    ModelProfileSpec,
    SubagentCatalogConfig,
    SubagentConfigurationError,
    SubagentRuntimeDefaultsSpec,
    ToolCompactionOverrideSpec,
    ToolCompactionSpec,
    default_model_profiles_path,
    get_model_profile,
    load_subagent_config,
    resolve_model_snapshots,
)


class SubagentStatus(StrEnum):
    """子代理单次会话执行状态枚举。"""

    #: 正在执行多轮循环。
    RUNNING = "RUNNING"
    #: 正常生成最终回复并结束。
    COMPLETED = "COMPLETED"
    #: 达到最大工具轮次上限后终止。
    MAX_TURNS_REACHED = "MAX_TURNS_REACHED"
    #: 因模型调用、权限配置或运行时错误失败。
    FAILED = "FAILED"


class BatchStatus(StrEnum):
    """并发子代理批次执行状态枚举。"""

    #: 批次内仍有子代理正在运行。
    RUNNING = "RUNNING"
    #: 批次内全部子代理已结束（含单项失败）。
    COMPLETED = "COMPLETED"


class FsPolicySpec(BaseModel, frozen=True):
    """子代理物理文件系统沙箱权限策略。"""

    #: 静态允许只读访问的工作区相对目录列表（空列表表示默认禁止任何静态文件读取）。
    read_roots: list[str] = Field(default_factory=list)
    #: 静态允许读写访问的工作区相对目录列表（空列表表示严格只读，不暴露写文件工具）。
    write_roots: list[str] = Field(default_factory=list)
    #: 即使位于允许目录内也硬拦截的路径通配符黑名单（如 `**/provenance*.json`）。
    deny_globs: list[str] = Field(default_factory=list)
    #: 是否允许自动把下游白名单 MCP 返回的本地文件路径加入动态只读单文件白名单（防绕过时间锁）。
    allow_mcp_returned_files: bool = False
    #: 动态放行的 MCP 返回文件必须落在此目录前缀列表内（为空时默认允许工作区内任意非敏感路径）。
    mcp_returned_file_roots: list[str] = Field(default_factory=list)


class SubagentRunSpec(BaseModel, frozen=True):
    """启动单个隔离沙箱子代理的完整任务规格（未传的运行护栏严格从 `model_profiles.jsonc` 读取，无代码兜底）。"""

    #: 可选可读会话标识；省略时自动生成唯一 ID。
    session_id: Annotated[str | None, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")] = None
    #: 可选预置模型档案编码（如 `deepseek_v4_1_1214_flash_thinking`），与 `provider/model` 可叠加覆盖。
    profile: str | None = None
    #: 可选显式供应商标识（如 `deepseek`、`codex`、`tokenhub`）。
    provider: str | None = None
    #: 可选显式模型标识（如 `deepseek-flash`、`gpt-6.1-terra`）。
    model: str | None = None
    #: 可选模型超参数覆盖（温度、top_p、max_tokens、extra_body）。
    model_params: ModelParamsSpec | None = None
    #: 子代理系统提示词（角色定义与业务契约）。
    system_prompt: Annotated[str, Field(min_length=1)]
    #: 本次委派给子代理的具体任务指令。
    task_prompt: Annotated[str, Field(min_length=1)]
    #: 过程轨迹与会话状态落盘目录（相对工作区根；为空时从 `model_profiles.jsonc` 读取）。
    output_dir: str | None = None
    #: 物理文件系统沙箱权限策略。
    fs_policy: FsPolicySpec = Field(default_factory=FsPolicySpec)
    #: 允许桥接调用的下游 MCP 服务及工具白名单（严禁包含 `valkyrie-subagent` 自身）。
    allowed_mcp_tools: dict[str, list[str]] = Field(default_factory=dict)
    #: 下游 MCP 调用参数硬护栏（如 `{"valkyrie-dataset": {"max_as_of": "2021-07-15T15:00:00+08:00"}}`）。
    mcp_arg_guards: dict[str, dict[str, Any]] = Field(default_factory=dict)
    #: 可选最大内部工具调用循环轮次覆盖；为空时从 `model_profiles.jsonc` 读取。
    max_turns: Annotated[int | None, Field(strict=True, ge=1, le=50)] = None
    #: 可选模型上下文窗口 Token 上限覆盖值。
    context_limit_tokens: Annotated[int | None, Field(strict=True, ge=4096)] = None
    #: 可选历史工具输出自动折叠压缩覆盖配置；为空时从 `model_profiles.jsonc` 读取。
    compaction: ToolCompactionOverrideSpec | ToolCompactionSpec | None = None
    #: 可选单次子代理任务总超时秒数上限覆盖；为空时从 `model_profiles.jsonc` 读取。
    timeout_seconds: Annotated[float | None, Field(gt=1.0, le=1800.0)] = None

    @model_validator(mode="after")
    def _reject_recursive_subagent(self) -> SubagentRunSpec:
        """硬性拦截任何试图递归挂载自身子代理 MCP 的配置。

        :returns: 校验通过的任务规格。
        :raises ValueError: 白名单中包含 `valkyrie-subagent` 自身。
        """
        for server_name in self.allowed_mcp_tools:
            if server_name.strip().lower() in {"valkyrie-subagent", "subagent"}:
                raise ValueError("安全红线：禁止子代理递归挂载或调用 valkyrie-subagent 自身")
        return self


class TokenUsageSummary(BaseModel, frozen=True):
    """子代理整个会话累计消耗的 Token 统计。"""

    #: 累计输入 Token 数。
    prompt_tokens: int = 0
    #: 累计输出 Token 数。
    completion_tokens: int = 0
    #: 累计总 Token 数。
    total_tokens: int = 0
    #: 累计命中前缀缓存的输入 Token 数。
    cache_hit_tokens: int = 0


class SandboxDenialRecord(BaseModel, frozen=True):
    """记录一次被沙箱硬拦截的越界读取、写入或参数违规尝试。"""

    #: 发生违规拦截的循环轮次（1 基）。
    turn: int
    #: 违规调用的工具名。
    tool_name: str
    #: 试图访问的路径或非法参数摘要。
    target: str
    #: 沙箱拒绝原因。
    reason: str


class SubagentRunResult(BaseModel, frozen=True):
    """单次子代理运行或续聊完成后返回给主代理的结构化回执。"""

    #: 本次会话唯一标识（可用于 `continue_subagent` 续聊）。
    session_id: str
    #: 最终执行状态枚举。
    status: SubagentStatus
    #: 实际使用的模型供应商标识。
    provider: str
    #: 实际使用的 API / CLI 模型标识。
    model: str
    #: 规范模型全称（含底层真实版本与推理档位，便于历史复盘溯源）。
    canonical_model_name: str = ""
    #: 子代理最终一轮回复的纯文本正文。
    final_output: str
    #: 实际消耗的模型交互轮次。
    turns_used: int
    #: 累计 Token 与缓存命中统计。
    usage: TokenUsageSummary
    #: 各工具被成功调用的次数统计。
    tool_counts: dict[str, int]
    #: 触发历史工具输出折叠的次数。
    compaction_events: int
    #: 被沙箱硬拦截的越界尝试列表（空列表表示零违规）。
    sandbox_denials: list[SandboxDenialRecord]
    #: 逐轮完整过程日志 `.jsonl` 路径（相对工作区）。
    trace_path: str
    #: 会话汇总元数据 `.meta.json` 路径（相对工作区）。
    meta_path: str
    #: 过程输出目录（相对工作区，续聊时原样传回）。
    output_dir: str
    #: 耗时秒数。
    duration_seconds: float
    #: 失败时的简要错误说明，成功时为空。
    error: str | None = None


class BatchStatusDetail(BaseModel, frozen=True):
    """并发子代理批次的状态与逐项执行结果详情。"""

    #: 并发批次唯一标识。
    batch_id: str
    #: 批次整体状态（运行中或全部完成）。
    status: BatchStatus
    #: 批次总任务数。
    total: int
    #: 已完成任务数（含成功与单项失败）。
    completed: int
    #: 单项失败任务数。
    failed: int
    #: 按输入顺序排列的逐项结果（未完成项为 None）。
    results: list[SubagentRunResult | None]


class RegisteredModelCatalogDetail(BaseModel, frozen=True):
    """对外展示的已接入厂商模型、规范全称档案目录与默认运行护栏（不含任何密钥）。"""

    #: 已在 `integration/config.toml` 与 `model_profiles.jsonc` 登记的 `(provider, model)` 组合。
    models: list[dict[str, str]]
    #: 外置 `model_profiles.jsonc` 中的全部规范全称模型档案。
    profiles: list[ModelProfileSpec]
    #: 外置 `model_profiles.jsonc` 中的子代理运行护栏默认配置。
    runtime_defaults: SubagentRuntimeDefaultsSpec


def resolve_runtime_settings(
    spec: SubagentRunSpec,
    *,
    config_path: Path | None = None,
) -> tuple[int, float, str, ToolCompactionSpec]:
    """合并单次任务覆盖项与 `model_profiles.jsonc` 中的运行护栏默认配置（零代码兜底）。

    :param spec: 单次子代理任务规格。
    :param config_path: 可选自定义模型档案配置文件路径。
    :returns: `(max_turns, timeout_seconds, output_dir, compaction)` 四元组。
    :raises SubagentConfigurationError: 外置配置文件缺失或缺少必需项。
    """
    defaults = load_subagent_config(config_path).runtime_defaults
    max_turns = spec.max_turns if spec.max_turns is not None else defaults.max_turns
    timeout_seconds = (
        spec.timeout_seconds if spec.timeout_seconds is not None else defaults.timeout_seconds
    )
    output_dir = (
        spec.output_dir.strip()
        if (spec.output_dir is not None and spec.output_dir.strip())
        else defaults.output_dir
    )
    if spec.compaction is None:
        compaction = defaults.compaction
    elif isinstance(spec.compaction, ToolCompactionSpec):
        compaction = spec.compaction
    else:
        compaction = ToolCompactionSpec(
            enabled=(
                spec.compaction.enabled
                if spec.compaction.enabled is not None
                else defaults.compaction.enabled
            ),
            trigger_ratio=(
                spec.compaction.trigger_ratio
                if spec.compaction.trigger_ratio is not None
                else defaults.compaction.trigger_ratio
            ),
            keep_recent_turns=(
                spec.compaction.keep_recent_turns
                if spec.compaction.keep_recent_turns is not None
                else defaults.compaction.keep_recent_turns
            ),
            min_tool_chars_to_fold=(
                spec.compaction.min_tool_chars_to_fold
                if spec.compaction.min_tool_chars_to_fold is not None
                else defaults.compaction.min_tool_chars_to_fold
            ),
        )
    return max_turns, timeout_seconds, output_dir, compaction


def resolve_model_selection(
    *,
    profile: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    model_params: ModelParamsSpec | None = None,
    context_limit_tokens: int | None = None,
    config_path: Path | None = None,
) -> tuple[str | None, str | None, str, ModelParamsSpec, int]:
    """从外置 `model_profiles.jsonc` 解析预设档案并合并显式覆盖项（零代码硬编码档案兜底）。

    :param profile: 可选预设档案编码。
    :param provider: 可选显式供应商覆盖。
    :param model: 可选显式模型覆盖。
    :param model_params: 可选显式采样超参覆盖。
    :param context_limit_tokens: 可选窗口上限覆盖。
    :param config_path: 可选自定义配置文件路径。
    :returns: `(provider, model, canonical_model_name, merged_params, context_limit)` 五元组。
    :raises SubagentConfigurationError: 档案未登记、配置文件缺失或误将宿主档案传入外部执行器。
    """
    base_provider = provider
    base_model = model
    canonical_name = ""
    base_params = ModelParamsSpec()
    base_limit: int | None = None

    if profile is not None:
        spec = get_model_profile(profile, config_path=config_path)
        if spec.channel == "antigravity_host":
            raise SubagentConfigurationError(
                f"模型档案 '{profile}'（{spec.canonical_model_name}）属于 Antigravity 宿主原生通道，"
                "请由主代理通过 invoke_subagent 调度，不能经 valkyrie-subagent 外部执行器运行",
            )
        base_provider = provider or spec.provider
        base_model = model or spec.model
        canonical_name = spec.canonical_model_name
        base_params = spec.params
        base_limit = spec.context_limit_tokens

    if model_params is not None:
        merged_extra = dict(base_params.extra_body)
        merged_extra.update(model_params.extra_body)
        base_params = ModelParamsSpec(
            temperature=(
                model_params.temperature
                if model_params.temperature is not None
                else base_params.temperature
            ),
            top_p=model_params.top_p if model_params.top_p is not None else base_params.top_p,
            max_tokens=(
                model_params.max_tokens
                if model_params.max_tokens is not None
                else base_params.max_tokens
            ),
            extra_body=merged_extra,
        )

    if not canonical_name and base_provider and base_model:
        canonical_name = f"{base_provider}/{base_model}"

    final_limit = context_limit_tokens if context_limit_tokens is not None else base_limit
    if final_limit is None:
        if profile is None and (base_provider is None and base_model is None):
            raise SubagentConfigurationError(
                "未指定模型档案（profile）或显式 provider/model，且禁止使用代码硬编码默认模型",
            )
        # 显式仅传 provider+model 且未传 profile 时，从配置中按 (provider, model) 匹配其窗口上限
        catalog = load_subagent_config(config_path)
        for p in catalog.profiles.values():
            if p.provider == base_provider and p.model == base_model:
                final_limit = p.context_limit_tokens
                if not canonical_name or canonical_name == f"{base_provider}/{base_model}":
                    canonical_name = p.canonical_model_name
                break
        if final_limit is None:
            final_limit = 128_000

    return base_provider, base_model, canonical_name, base_params, final_limit


__all__ = [
    "BatchStatus",
    "BatchStatusDetail",
    "FsPolicySpec",
    "ModelParamsSpec",
    "ModelProfileSpec",
    "RegisteredModelCatalogDetail",
    "SandboxDenialRecord",
    "SubagentCatalogConfig",
    "SubagentConfigurationError",
    "SubagentRunResult",
    "SubagentRunSpec",
    "SubagentRuntimeDefaultsSpec",
    "SubagentStatus",
    "TokenUsageSummary",
    "ToolCompactionOverrideSpec",
    "ToolCompactionSpec",
    "default_model_profiles_path",
    "get_model_profile",
    "load_subagent_config",
    "resolve_model_selection",
    "resolve_model_snapshots",
    "resolve_runtime_settings",
]
