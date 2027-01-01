"""动态加载并强校验 `integration/subagent/model_profiles.jsonc`（Python 代码零默认值兜底）。"""

from __future__ import annotations

from collections.abc import Iterable
from importlib.resources import files
import json
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, ValidationError

from core.file import read_jsonc

#: 包内默认模型档案配置文件名。
MODEL_PROFILES_FILENAME = "model_profiles.jsonc"


class SubagentConfigurationError(RuntimeError):
    """子代理模型档案或运行护栏配置文件缺失、格式损坏或缺少必需项时抛出。"""


class ModelParamsSpec(BaseModel, frozen=True):
    """单次子代理调用的可选模型采样与扩展超参数。"""

    #: 采样温度（0.0~2.0），留空时沿用供应商默认或思考模式默认。
    temperature: Annotated[float | None, Field(ge=0.0, le=2.0)] = None
    #: 核采样概率阈值（0.0~1.0）。
    top_p: Annotated[float | None, Field(gt=0.0, le=1.0)] = None
    #: 单轮最大输出 Token 数上限。
    max_tokens: Annotated[int | None, Field(strict=True, ge=1, le=65536)] = None
    #: 供应商专属扩展请求体（如 DeepSeek 思考模式开关、Codex reasoning effort）。
    extra_body: dict[str, Any] = Field(default_factory=dict)


class ToolCompactionSpec(BaseModel, frozen=True):
    """面向历史工具返回结果的无损折叠压缩配置（零代码默认值，必须显式提供或来自配置文件）。"""

    #: 是否启用历史大型工具输出自动折叠。
    enabled: bool
    #: 活跃上下文估算量达到窗口上限该比例时触发旧工具输出折叠。
    trigger_ratio: Annotated[float, Field(gt=0.1, le=0.95)]
    #: 始终保持原样不折叠的最近完整交互轮数。
    keep_recent_turns: Annotated[int, Field(strict=True, ge=1, le=20)]
    #: 超过该字符数的早期工具返回值才会被折叠为可逆存根。
    min_tool_chars_to_fold: Annotated[int, Field(strict=True, ge=200, le=50000)]


class ToolCompactionOverrideSpec(BaseModel, frozen=True):
    """面向调用方单次任务的可选增量压缩覆盖配置（未传字段从 `model_profiles.jsonc` 读取）。"""

    enabled: bool | None = None
    trigger_ratio: Annotated[float | None, Field(gt=0.1, le=0.95)] = None
    keep_recent_turns: Annotated[int | None, Field(strict=True, ge=1, le=20)] = None
    min_tool_chars_to_fold: Annotated[int | None, Field(strict=True, ge=200, le=50000)] = None


class SubagentRuntimeDefaultsSpec(BaseModel, frozen=True):
    """外部沙箱子代理默认运行护栏规格（零代码默认值，必须全部在配置文件中声明）。"""

    #: 最大内部工具调用循环轮次。
    max_turns: Annotated[int, Field(strict=True, ge=1, le=50)]
    #: 单次子代理任务总超时秒数上限。
    timeout_seconds: Annotated[float, Field(gt=1.0, le=1800.0)]
    #: 未指定输出目录时的默认工作区相对路径。
    output_dir: Annotated[str, Field(min_length=1, max_length=256)]
    #: 历史工具输出自动折叠压缩配置。
    compaction: ToolCompactionSpec


class ModelProfileSpec(BaseModel, frozen=True):
    """预置模型档案（含规范全称、执行通道、真实模型 ID、推理参数与上下文上限，零隐式默认值）。"""

    #: 预设档案唯一编码（如 `deepseek_v4_1_1214_flash_thinking`）。
    profile_code: Annotated[str, Field(min_length=1, max_length=128)]
    #: 规范全称（含底层真实版本与推理档位，用于实验冻结留痕与历史复盘溯源）。
    canonical_model_name: Annotated[str, Field(min_length=1, max_length=256)]
    #: 执行通道枚举。
    channel: Literal["external_api", "codex_cli", "antigravity_host"]
    #: 供应商标识（如 `deepseek`、`codex`、`antigravity_host`、`tokenhub`）。
    provider: Annotated[str, Field(min_length=1, max_length=64)]
    #: 真实传入 API / CLI / 宿主 `invoke_subagent` 的模型 ID。
    model: Annotated[str, Field(min_length=1, max_length=128)]
    #: 约定好的采样与扩展参数。
    params: ModelParamsSpec
    #: 该模型的上下文窗口 Token 上限估算值（用于工具输出折叠压缩水位线）。
    context_limit_tokens: Annotated[int, Field(strict=True, ge=4096)]
    #: 档案用途说明。
    description: Annotated[str, Field(min_length=1, max_length=500)]


class SubagentCatalogConfig(BaseModel, frozen=True):
    """`model_profiles.jsonc` 顶层强校验配置模型（零代码默认值）。"""

    schema_version: Annotated[int, Field(strict=True, ge=1)]
    runtime_defaults: SubagentRuntimeDefaultsSpec
    codex_registered_models: list[Annotated[str, Field(min_length=1)]]
    profiles: dict[str, ModelProfileSpec]


def default_model_profiles_path() -> Path:
    """定位包内默认 `model_profiles.jsonc` 的绝对路径。"""
    return Path(str(files(__package__).joinpath(MODEL_PROFILES_FILENAME)))


def load_subagent_config(config_path: Path | None = None) -> SubagentCatalogConfig:
    """实时从磁盘读取并严格校验 `model_profiles.jsonc`（禁止任何代码级默认兜底）。

    :param config_path: 可选显式配置文件路径；为空时读取包内默认 `model_profiles.jsonc`。
    :returns: 强校验通过的 `SubagentCatalogConfig`。
    :raises SubagentConfigurationError: 配置文件不存在、JSONC 语法错误或缺少任意必需字段。
    """
    target = config_path if config_path is not None else default_model_profiles_path()
    if not target.exists() or not target.is_file():
        raise SubagentConfigurationError(
            f"子代理模型档案配置文件不存在：{target}（禁止代码硬编码兜底）",
        )
    try:
        raw = read_jsonc(target)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise SubagentConfigurationError(
            f"读取或解析子代理配置文件失败（{target}）：{exc}",
        ) from exc

    if not isinstance(raw, dict):
        raise SubagentConfigurationError(f"子代理配置文件根节点必须为 JSON 对象：{target}")

    raw_profiles = raw.get("profiles")
    if not isinstance(raw_profiles, dict) or not raw_profiles:
        raise SubagentConfigurationError(f"子代理配置文件缺少非空 profiles 映射：{target}")

    enriched_profiles: dict[str, Any] = {}
    for code, entry in raw_profiles.items():
        if not isinstance(entry, dict):
            raise SubagentConfigurationError(f"档案 '{code}' 必须为 JSON 对象：{target}")
        enriched_profiles[code] = {"profile_code": code, **entry}

    payload = dict(raw)
    payload["profiles"] = enriched_profiles
    try:
        return SubagentCatalogConfig.model_validate(payload)
    except ValidationError as exc:
        raise SubagentConfigurationError(
            f"子代理配置文件校验失败（{target}，缺少必需字段或类型非法）：{exc}",
        ) from exc


def get_model_profile(
    profile_code: str,
    *,
    config_path: Path | None = None,
) -> ModelProfileSpec:
    """按档案编码查询单个模型档案，未登记时立即报错。

    :param profile_code: 模型档案编码。
    :param config_path: 可选自定义配置文件路径。
    :returns: 对应的 `ModelProfileSpec`。
    :raises SubagentConfigurationError: 档案不存在或配置文件异常。
    """
    catalog = load_subagent_config(config_path)
    spec = catalog.profiles.get(profile_code)
    if spec is None:
        available = ", ".join(sorted(catalog.profiles))
        raise SubagentConfigurationError(
            f"未登记的模型档案 '{profile_code}'，请检查 {MODEL_PROFILES_FILENAME}（可选：{available}）",
        )
    return spec


def resolve_model_snapshots(
    profile_codes: Iterable[str],
    *,
    config_path: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """将一组模型档案编码展开为可持久化留痕的全称快照字典，任一未知档案立即报错。

    :param profile_codes: 待解析的档案编码集合。
    :param config_path: 可选自定义配置文件路径。
    :returns: `profile_code -> 规范全称与真实模型参数快照` 映射。
    :raises SubagentConfigurationError: 存在未登记的模型档案或配置文件缺失。
    """
    catalog = load_subagent_config(config_path)
    snapshots: dict[str, dict[str, Any]] = {}
    for code in dict.fromkeys(profile_codes):
        spec = catalog.profiles.get(code)
        if spec is None:
            available = ", ".join(sorted(catalog.profiles))
            raise SubagentConfigurationError(
                f"实验配置引用了未登记的模型档案 '{code}'（可选：{available}）",
            )
        snapshots[code] = {
            "profile_code": spec.profile_code,
            "canonical_model_name": spec.canonical_model_name,
            "channel": spec.channel,
            "provider": spec.provider,
            "model": spec.model,
            "params": spec.params.model_dump(),
            "context_limit_tokens": spec.context_limit_tokens,
        }
    return snapshots
