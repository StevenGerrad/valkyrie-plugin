"""定义通用沙箱子代理（`integration/subagent`）的入参、出参、模型档案与权限策略模型。"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, Field, model_validator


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


class ModelParamsSpec(BaseModel, frozen=True):
    """单次子代理调用的可选模型采样与扩展超参数。"""

    #: 采样温度（0.0~2.0），留空时沿用档案默认或供应商默认。
    temperature: Annotated[float | None, Field(ge=0.0, le=2.0)] = None
    #: 核采样概率阈值（0.0~1.0）。
    top_p: Annotated[float | None, Field(gt=0.0, le=1.0)] = None
    #: 单轮最大输出 Token 数上限。
    max_tokens: Annotated[int | None, Field(strict=True, ge=1, le=65536)] = None
    #: 供应商专属扩展请求体（如 DeepSeek 思考模式开关、混元 reasoning_effort）。
    extra_body: dict[str, Any] = Field(default_factory=dict)


class ModelProfileSpec(BaseModel, frozen=True):
    """预置模型档案，将常用厂商、模型与约定超参收拢为稳定短编码。"""

    #: 预设档案唯一编码（如 `deepseek_chat_judge_t0`）。
    profile_code: str
    #: 集中配置中已登记的供应商标识。
    provider: str
    #: 该供应商下已登记的模型标识。
    model: str
    #: 约定好的默认采样与扩展参数。
    params: ModelParamsSpec = Field(default_factory=ModelParamsSpec)
    #: 该模型的上下文窗口 Token 上限估算值（用于工具输出折叠压缩水位线）。
    context_limit_tokens: Annotated[int, Field(strict=True, ge=4096)] = 128_000
    #: 档案用途说明。
    description: str = ""


#: 内置常用模型档案目录（业务方可直接传 `profile` 免手填超参，也可显式传 `provider + model` 覆盖）。
DEFAULT_MODEL_PROFILES: dict[str, ModelProfileSpec] = {
    "deepseek_flash_default": ModelProfileSpec(
        profile_code="deepseek_flash_default",
        provider="deepseek",
        model="deepseek-flash",
        params=ModelParamsSpec(temperature=0.0, max_tokens=8192, extra_body={"thinking": {"type": "disabled"}}),
        context_limit_tokens=128_000,
        description="DeepSeek Flash 轻量高速档（关闭思考，温度 0.0）",
    ),
    "deepseek_flash_judge_t0": ModelProfileSpec(
        profile_code="deepseek_flash_judge_t0",
        provider="deepseek",
        model="deepseek-flash",
        params=ModelParamsSpec(temperature=0.0, max_tokens=8192, extra_body={"thinking": {"type": "disabled"}}),
        context_limit_tokens=128_000,
        description="DeepSeek Flash 独立裁判档（锁死温度 0.0）",
    ),
    "deepseek_chat_default": ModelProfileSpec(
        profile_code="deepseek_chat_default",
        provider="deepseek",
        model="deepseek-chat",
        params=ModelParamsSpec(temperature=0.0, max_tokens=8192),
        context_limit_tokens=128_000,
        description="DeepSeek Chat 标准多轮工具执行档（温度 0.0）",
    ),
    "deepseek_chat_judge_t0": ModelProfileSpec(
        profile_code="deepseek_chat_judge_t0",
        provider="deepseek",
        model="deepseek-chat",
        params=ModelParamsSpec(temperature=0.0, max_tokens=8192),
        context_limit_tokens=128_000,
        description="DeepSeek Chat 高精度独立裁判档（实测温度 0.0 逐点 100% 稳定）",
    ),
    "deepseek_reasoner_default": ModelProfileSpec(
        profile_code="deepseek_reasoner_default",
        provider="deepseek",
        model="deepseek-reasoner",
        params=ModelParamsSpec(max_tokens=8192),
        context_limit_tokens=128_000,
        description="DeepSeek Reasoner 深度推理档（保留内部思考链）",
    ),
    "hy4_flash_default": ModelProfileSpec(
        profile_code="hy4_flash_default",
        provider="tokenhub",
        model="hy4-flash",
        params=ModelParamsSpec(temperature=0.0, max_tokens=4096, extra_body={"reasoning_effort": "no_think"}),
        context_limit_tokens=128_000,
        description="腾讯混元 4 Flash 轻量档（温度 0.0，关闭思考）",
    ),
    "codex_sol_low": ModelProfileSpec(
        profile_code="codex_sol_low",
        provider="codex",
        model="gpt-6-sol",
        params=ModelParamsSpec(extra_body={"effort": "low"}),
        context_limit_tokens=272_000,
        description="本地 Codex CLI GPT-6-Sol 轻量低推理档（冒烟与多模型作答对照）",
    ),
    "codex_sol_medium": ModelProfileSpec(
        profile_code="codex_sol_medium",
        provider="codex",
        model="gpt-6-sol",
        params=ModelParamsSpec(extra_body={"effort": "medium"}),
        context_limit_tokens=272_000,
        description="本地 Codex CLI GPT-6-Sol 均衡档（训练/回补/复测主力）",
    ),
    "codex_sol_high": ModelProfileSpec(
        profile_code="codex_sol_high",
        provider="codex",
        model="gpt-6.2-sol",
        params=ModelParamsSpec(extra_body={"effort": "high"}),
        context_limit_tokens=500_000,
        description="本地 Codex CLI GPT-6.2-Sol 高推理档（复杂蒸馏与回补）",
    ),
    "codex_luna_low": ModelProfileSpec(
        profile_code="codex_luna_low",
        provider="codex",
        model="gpt-6-luna",
        params=ModelParamsSpec(extra_body={"effort": "low"}),
        context_limit_tokens=272_000,
        description="本地 Codex CLI GPT-6-Luna 极速轻量档",
    ),
    "codex_luna_medium": ModelProfileSpec(
        profile_code="codex_luna_medium",
        provider="codex",
        model="gpt-6-luna",
        params=ModelParamsSpec(extra_body={"effort": "medium"}),
        context_limit_tokens=272_000,
        description="本地 Codex CLI GPT-6-Luna 均衡高速档",
    ),
    "codex_astra_high": ModelProfileSpec(
        profile_code="codex_astra_high",
        provider="codex",
        model="gpt-6.3-astra",
        params=ModelParamsSpec(extra_body={"effort": "high"}),
        context_limit_tokens=272_000,
        description="本地 Codex CLI GPT-6.3-Astra 旗舰高阶推理档（疑难整理与深度回补）",
    ),
}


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


class ToolCompactionSpec(BaseModel, frozen=True):
    """面向历史工具返回结果的无损折叠压缩配置（零额外模型调用）。"""

    #: 是否启用历史大型工具输出自动折叠。
    enabled: bool = True
    #: 活跃上下文估算量达到窗口上限该比例时触发旧工具输出折叠。
    trigger_ratio: Annotated[float, Field(gt=0.1, le=0.95)] = 0.65
    #: 始终保持原样不折叠的最近完整交互轮数。
    keep_recent_turns: Annotated[int, Field(strict=True, ge=1, le=20)] = 3
    #: 超过该字符数的早期工具返回值才会被折叠为可逆存根。
    min_tool_chars_to_fold: Annotated[int, Field(strict=True, ge=200, le=50000)] = 1500


class SubagentRunSpec(BaseModel, frozen=True):
    """启动单个隔离沙箱子代理的完整任务规格。"""

    #: 可选可读会话标识；省略时自动生成唯一 ID。
    session_id: Annotated[str | None, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")] = None
    #: 可选预置模型档案编码（如 `deepseek_chat_default`），与 `provider/model` 可叠加覆盖。
    profile: str | None = None
    #: 可选显式供应商标识（如 `deepseek`、`tokenhub`）。
    provider: str | None = None
    #: 可选显式模型标识（如 `deepseek-chat`、`deepseek-flash`）。
    model: str | None = None
    #: 可选模型超参数覆盖（温度、top_p、max_tokens、extra_body）。
    model_params: ModelParamsSpec | None = None
    #: 子代理系统提示词（角色定义与业务契约）。
    system_prompt: Annotated[str, Field(min_length=1)]
    #: 本次委派给子代理的具体任务指令。
    task_prompt: Annotated[str, Field(min_length=1)]
    #: 过程轨迹与会话状态落盘目录（相对工作区根，默认 `logs/subagent`）。
    output_dir: str | None = None
    #: 物理文件系统沙箱权限策略。
    fs_policy: FsPolicySpec = Field(default_factory=FsPolicySpec)
    #: 允许桥接调用的下游 MCP 服务及工具白名单（严禁包含 `valkyrie-subagent` 自身）。
    allowed_mcp_tools: dict[str, list[str]] = Field(default_factory=dict)
    #: 下游 MCP 调用参数硬护栏（如 `{"valkyrie-scenario": {"max_as_of": "2021-07-15"}}`）。
    mcp_arg_guards: dict[str, dict[str, Any]] = Field(default_factory=dict)
    #: 最大内部工具调用循环轮次；设为 `1` 且无工具时即单轮直答（默认 25 轮以充分支持多 PDF 分页查证）。
    max_turns: Annotated[int, Field(strict=True, ge=1, le=50)] = 25
    #: 可选模型上下文窗口 Token 上限覆盖值。
    context_limit_tokens: Annotated[int | None, Field(strict=True, ge=4096)] = None
    #: 历史工具输出自动折叠压缩配置。
    compaction: ToolCompactionSpec = Field(default_factory=ToolCompactionSpec)
    #: 单次子代理任务总超时秒数上限。
    timeout_seconds: Annotated[float, Field(gt=1.0, le=1800.0)] = 300.0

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
    #: 实际使用的模型标识。
    model: str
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
    """对外展示的已接入厂商模型与预设档案清单（不含任何密钥）。"""

    #: 已在 `integration/config.toml` 登记的 `(provider, model)` 组合。
    models: list[dict[str, str]]
    #: 内置预设模型档案详情列表。
    profiles: list[ModelProfileSpec]


def resolve_model_selection(
    *,
    profile: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    model_params: ModelParamsSpec | None = None,
    context_limit_tokens: int | None = None,
) -> tuple[str | None, str | None, ModelParamsSpec, int]:
    """合并预设档案与显式覆盖参数，得出最终供应商、模型、超参及窗口上限。

    :param profile: 可选预设档案编码。
    :param provider: 可选显式供应商覆盖。
    :param model: 可选显式模型覆盖。
    :param model_params: 可选显式采样超参覆盖。
    :param context_limit_tokens: 可选窗口上限覆盖。
    :returns: `(provider, model, merged_params, context_limit)` 四元组。
    :raises ValueError: 指定了未登记的预设档案编码。
    """
    base_provider = provider
    base_model = model
    base_params = ModelParamsSpec()
    base_limit = 128_000

    if profile is not None:
        if profile not in DEFAULT_MODEL_PROFILES:
            available = ", ".join(sorted(DEFAULT_MODEL_PROFILES))
            raise ValueError(f"未知的预设模型档案 '{profile}'，可选：{available}")
        spec = DEFAULT_MODEL_PROFILES[profile]
        base_provider = provider or spec.provider
        base_model = model or spec.model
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

    final_limit = context_limit_tokens if context_limit_tokens is not None else base_limit
    return base_provider, base_model, base_params, final_limit
