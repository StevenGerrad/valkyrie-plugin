"""实现 `0.1.x` 状态机两级业务配置解析器（实验配置优先 → 默认 JSONC 兜底 → 零代码兜底强报错）。"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
import json
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agent.common.errors import ConfigurationError
from agent.training.entity.experiment_entity import (
    RegressionGateStrategyCode,
    RegressionSampleSizeStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.dto.training_control_service_dto import (
    CoreGatePolicySpec,
    DefaultExperimentConfigDetail,
    NonNegativeInt,
    PositiveInt,
    SkillVersionText,
    V01StrategyPolicySpec,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.dto.consolidation_gate_strategy_dto import (
    ConsolidationGateStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.dto.consolidation_trigger_strategy_dto import (
    ConsolidationTriggerStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.dto.eval_execution_strategy_dto import (
    EvalExecutionStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.dto.judge_execution_strategy_dto import (
    JudgeExecutionStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.regression_selector.dto.regression_selector_strategy_dto import (
    RegressionSelectorStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateEvolutionStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.dto.quota_fallback_strategy_dto import (
    QuotaFallbackStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.dto.repair_feedback_strategy_dto import (
    RepairFeedbackStrategyCode,
)
from core.file import read_jsonc
from integration.subagent.config_loader import (
    SubagentConfigurationError,
    default_model_profiles_path,
    load_subagent_config,
    resolve_model_snapshots,
)

#: `0.1.x` 状态机默认业务配置文件名（支持 `//` 与 `/* ... */` 注释）。
DEFAULT_EXPERIMENT_CONFIG_FILENAME = "default_experiment_config.jsonc"


class _FullV01ExperimentConfigSchema(BaseModel, frozen=True):
    """用于严格校验合并后全量配置的内部 Pydantic 模型（所有字段均无代码默认值）。"""

    model_config = ConfigDict(extra="ignore")

    schema_version: Annotated[int, Field(strict=True, ge=1)]
    state_machine_version: Annotated[str, Field(min_length=1, max_length=32)]
    skill_version: SkillVersionText
    warmup_end_step: NonNegativeInt
    max_step: PositiveInt | None
    core_policy: CoreGatePolicySpec
    v01_policy: V01StrategyPolicySpec


@dataclass(frozen=True)
class ResolvedV01ExperimentConfig:
    """经过两级合并与强校验后的 `0.1.x` 完整生效实验配置与模型全称快照。"""

    schema_version: int
    state_machine_version: str
    skill_version: str
    warmup_end_step: int
    max_step: int | None
    core_policy: CoreGatePolicySpec
    v01_policy: V01StrategyPolicySpec
    resolved_model_snapshots: dict[str, dict[str, Any]]
    subagent_runtime_defaults: dict[str, Any]
    overrides_from_default: dict[str, Any]

    def to_persisted_dict(self, *, effective_max_step: int | None = None) -> dict[str, Any]:
        """序列化为写入实验目录 `experiment_config.json` 的全量只读配置快照。"""
        return {
            "schema_version": self.schema_version,
            "state_machine_version": self.state_machine_version,
            "skill_version": self.skill_version,
            "warmup_end_step": self.warmup_end_step,
            "max_step": effective_max_step if effective_max_step is not None else self.max_step,
            "core_policy": self.core_policy.model_dump(mode="json"),
            "v01_policy": self.v01_policy.model_dump(mode="json"),
            "subagent_runtime_defaults": dict(self.subagent_runtime_defaults),
            "resolved_model_snapshots": dict(self.resolved_model_snapshots),
            "overrides_from_default": dict(self.overrides_from_default),
        }


def default_experiment_config_path() -> Path:
    """定位 `v0.1.x` 包内默认业务配置文件 `default_experiment_config.jsonc` 绝对路径。"""
    return Path(str(files(__package__).joinpath(DEFAULT_EXPERIMENT_CONFIG_FILENAME)))


def available_v01_strategy_options() -> dict[str, list[str]]:
    """收集 `v0.1.x` 全部 10 族多态策略的完整可选枚举值列表。"""
    return {
        "regression_gate_strategy": [c.value for c in RegressionGateStrategyCode],
        "regression_sample_size_strategy": [c.value for c in RegressionSampleSizeStrategyCode],
        "regression_selector_strategy": [c.value for c in RegressionSelectorStrategyCode],
        "eval_execution_strategy": [c.value for c in EvalExecutionStrategyCode],
        "judge_execution_strategy": [c.value for c in JudgeExecutionStrategyCode],
        "repair_feedback_strategy": [c.value for c in RepairFeedbackStrategyCode],
        "candidate_evolution_strategy": [c.value for c in CandidateEvolutionStrategyCode],
        "consolidation_trigger_strategy": [c.value for c in ConsolidationTriggerStrategyCode],
        "consolidation_gate_strategy": [c.value for c in ConsolidationGateStrategyCode],
        "quota_fallback_strategy": [c.value for c in QuotaFallbackStrategyCode],
    }


def _deep_merge_dicts(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    """对两层嵌套业务配置字典做非破坏性深合并（overlay 优先级高于 base）。"""
    merged = dict(base)
    for key, val in overlay.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge_dicts(merged[key], val)
        else:
            merged[key] = val
    return merged


def _compute_diff_from_default(
    default_raw: dict[str, Any],
    effective_raw: dict[str, Any],
) -> dict[str, Any]:
    """计算生效配置相对默认业务配置文件的增量差异，便于实验留痕与对比。"""
    diff: dict[str, Any] = {}
    compare_keys = ("skill_version", "warmup_end_step", "max_step", "core_policy", "v01_policy")
    for key in compare_keys:
        eff_val = effective_raw.get(key)
        def_val = default_raw.get(key)
        if isinstance(eff_val, dict) and isinstance(def_val, dict):
            sub_diff = {
                k: v for k, v in eff_val.items() if def_val.get(k) != v
            }
            if sub_diff:
                diff[key] = sub_diff
        elif eff_val != def_val:
            diff[key] = eff_val
    return diff


def load_raw_default_experiment_config(
    default_config_path: Path | None = None,
) -> dict[str, Any]:
    """实时从磁盘读取 `default_experiment_config.jsonc` 原始字典（缺失或语法错误立即报错）。

    :param default_config_path: 可选显式默认配置文件路径；为空时读取包内默认文件。
    :returns: 解析后的字典对象。
    :raises ConfigurationError: 默认配置文件不存在或 JSONC 语法损坏。
    """
    target = (
        default_config_path
        if default_config_path is not None
        else default_experiment_config_path()
    )
    if not target.exists() or not target.is_file():
        raise ConfigurationError(
            f"v0.1.x 默认业务配置文件不存在：{target}（禁止代码硬编码兜底）",
        )
    try:
        raw = read_jsonc(target)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise ConfigurationError(
            f"读取或解析默认业务配置文件失败（{target}）：{exc}",
        ) from exc
    if not isinstance(raw, dict):
        raise ConfigurationError(f"默认业务配置文件根节点必须为 JSON 对象：{target}")
    return raw


def resolve_v01_experiment_config(
    *,
    experiment_config_raw: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
    default_config_path: Path | None = None,
    model_profiles_path: Path | None = None,
) -> ResolvedV01ExperimentConfig:
    """按「实验配置优先 → 默认 JSONC 兜底 → 零代码兜底强校验」解析 `0.1.x` 完整生效配置。

    合并优先级（高 → 低）：`overrides`（本次 `init_experiment` 增量覆盖）
    > `experiment_config_raw`（实验目录 `experiment_config.json`）
    > `default_experiment_config.jsonc`（状态机版本默认配置文件）。
    三层合并后若仍缺少任意一个必需配置项，或引用了未登记模型档案，立即抛出 `ConfigurationError`。

    :param experiment_config_raw: 可选实验工作区已落盘配置字典（可为全量或增量）。
    :param overrides: 可选本次初始化显式覆盖字典。
    :param default_config_path: 可选默认配置文件路径（便于单测隔离）。
    :param model_profiles_path: 可选模型档案配置文件路径（便于单测隔离）。
    :returns: 完整校验通过的 `ResolvedV01ExperimentConfig`。
    :raises ConfigurationError: 配置文件缺失、缺任一必需项或引用未登记模型档案。
    """
    default_raw = load_raw_default_experiment_config(default_config_path)
    merged = dict(default_raw)
    if experiment_config_raw is not None:
        if not isinstance(experiment_config_raw, dict):
            raise ConfigurationError("实验配置文件（experiment_config.json）内容必须为 JSON 对象")
        merged = _deep_merge_dicts(merged, experiment_config_raw)
    if overrides is not None:
        merged = _deep_merge_dicts(merged, overrides)

    try:
        validated = _FullV01ExperimentConfigSchema.model_validate(merged)
    except ValidationError as exc:
        raise ConfigurationError(
            f"v0.1.x 实验配置校验失败（缺少必需配置项或取值非法，禁止代码兜底）：{exc}",
        ) from exc

    v01_entity = validated.v01_policy.to_entity()
    try:
        subagent_catalog = load_subagent_config(model_profiles_path)
        model_snapshots = resolve_model_snapshots(
            v01_entity.referenced_model_profiles(),
            config_path=model_profiles_path,
        )
    except SubagentConfigurationError as exc:
        raise ConfigurationError(str(exc)) from exc

    effective_for_diff = {
        "skill_version": validated.skill_version,
        "warmup_end_step": validated.warmup_end_step,
        "max_step": validated.max_step,
        "core_policy": validated.core_policy.model_dump(mode="json"),
        "v01_policy": validated.v01_policy.model_dump(mode="json"),
    }
    diff = _compute_diff_from_default(default_raw, effective_for_diff)

    return ResolvedV01ExperimentConfig(
        schema_version=validated.schema_version,
        state_machine_version=validated.state_machine_version,
        skill_version=validated.skill_version,
        warmup_end_step=validated.warmup_end_step,
        max_step=validated.max_step,
        core_policy=validated.core_policy,
        v01_policy=validated.v01_policy,
        resolved_model_snapshots=model_snapshots,
        subagent_runtime_defaults=subagent_catalog.runtime_defaults.model_dump(mode="json"),
        overrides_from_default=diff,
    )


def get_default_experiment_config_detail(
    *,
    default_config_path: Path | None = None,
    model_profiles_path: Path | None = None,
) -> DefaultExperimentConfigDetail:
    """读取并返回 `v0.1.x` 实时默认业务配置详情（供阶段 0 审核与只读 MCP 工具调用）。"""
    cfg_path = (
        default_config_path
        if default_config_path is not None
        else default_experiment_config_path()
    )
    prof_path = (
        model_profiles_path
        if model_profiles_path is not None
        else default_model_profiles_path()
    )
    resolved = resolve_v01_experiment_config(
        default_config_path=cfg_path,
        model_profiles_path=prof_path,
    )
    return DefaultExperimentConfigDetail(
        default_config_path=cfg_path.as_posix(),
        model_profiles_path=prof_path.as_posix(),
        state_machine_version=resolved.state_machine_version,
        skill_version=resolved.skill_version,
        warmup_end_step=resolved.warmup_end_step,
        max_step=resolved.max_step,
        core_policy=resolved.core_policy,
        v01_policy=resolved.v01_policy,
        resolved_model_snapshots=resolved.resolved_model_snapshots,
        subagent_runtime_defaults=resolved.subagent_runtime_defaults,
        available_strategy_options=available_v01_strategy_options(),
    )
