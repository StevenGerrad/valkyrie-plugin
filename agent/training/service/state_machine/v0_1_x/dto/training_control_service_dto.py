"""定义 `0.1.x` 主代理训练管控服务的无默认强校验配置模型、增量覆盖入参模型与无派生冗余输出 DTO。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent.training.entity.evaluation_entity import (
    ExperimentLedgerEntity,
    GateDecisionKind,
    StepGateDecisionEntity,
)
from agent.training.entity.experiment_entity import (
    EvalTrack,
    ExperimentEntity,
    ExperimentStatus,
    GatePolicyEntity,
    RegressionGateStrategyCode,
    RegressionSampleSizeStrategyCode,
    ShardTokenEntity,
    StepStateEntity,
    StepSubPhase,
    TrackAStatus,
    TrackBStatus,
    ViolationAction,
    WorkerRole,
)
from agent.training.service.state_machine.v0_1_x.dto.v01_policy_model import (
    V01StrategyPolicyEntity,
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
from agent.training.service.strategy.gate.regression_gate.dto.regression_gate_strategy_dto import (
    RegressionGateVerdictResult,
)

type SlugIdentifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$")]
type SkillVersionText = Annotated[
    str, Field(pattern=r"^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$"),
]
type PositiveInt = Annotated[int, Field(strict=True, ge=1)]
type NonNegativeInt = Annotated[int, Field(strict=True, ge=0)]
type UnitIntervalFloat = Annotated[float, Field(ge=0.0, le=1.0)]
type NonEmptyProfileCode = Annotated[str, Field(min_length=1, max_length=128)]


class CoreGatePolicySpec(BaseModel, frozen=True):
    """跨版本共享的核心分片粒度、回归门禁与抽样规模全量生效模型（零代码默认值，必须全部由配置文件提供）。"""

    model_config = ConfigDict(extra="forbid")

    actor_shard_size: Annotated[int, Field(strict=True, ge=1, le=30)]
    judge_shard_size: Annotated[int, Field(strict=True, ge=1, le=20)]
    regression_sample_size: Annotated[int, Field(strict=True, ge=1, le=50)]
    min_effective_questions: Annotated[int, Field(strict=True, ge=1, le=50)]
    min_regression_questions: Annotated[int, Field(strict=True, ge=1, le=50)]
    regression_drop_warmup_steps: Annotated[int, Field(strict=True, ge=0, le=50)]
    forward_pass_score: UnitIntervalFloat
    max_forward_fail_streak: Annotated[int, Field(strict=True, ge=1, le=50)]
    regression_min_score: UnitIntervalFloat
    regression_max_drop: UnitIntervalFloat
    general_window_cap: Annotated[int, Field(strict=True, ge=1, le=500)]
    regression_gate_strategy: RegressionGateStrategyCode
    regression_patience: Annotated[int, Field(strict=True, ge=1, le=20)]
    regression_ema_alpha: Annotated[float, Field(gt=0.0, le=1.0)]
    regression_z_multiplier: Annotated[float, Field(gt=0.0, le=5.0)]
    regression_sigma_floor: Annotated[float, Field(ge=0.005, le=0.50)]
    regression_sigma_ceil: Annotated[float, Field(ge=0.005, le=1.00)]
    regression_sample_size_strategy: RegressionSampleSizeStrategyCode
    regression_base_sample_size: Annotated[int, Field(strict=True, ge=1, le=100)]
    regression_log_growth_factor: Annotated[float, Field(ge=0.0, le=50.0)]
    regression_cochran_target_size: Annotated[int, Field(strict=True, ge=1, le=200)]

    @model_validator(mode="after")
    def _validate_sigma_bounds(self) -> Self:
        """校验动态正态标准差封顶上限不小于保底下限。"""
        if self.regression_sigma_ceil < self.regression_sigma_floor:
            raise ValueError(
                f"regression_sigma_ceil ({self.regression_sigma_ceil}) "
                f"不能小于 regression_sigma_floor ({self.regression_sigma_floor})",
            )
        return self

    def to_entity(self) -> GatePolicyEntity:
        """转换为领域层核心门禁策略值对象。"""
        return GatePolicyEntity(
            actor_shard_size=self.actor_shard_size,
            judge_shard_size=self.judge_shard_size,
            regression_sample_size=self.regression_sample_size,
            min_effective_questions=self.min_effective_questions,
            min_regression_questions=self.min_regression_questions,
            regression_drop_warmup_steps=self.regression_drop_warmup_steps,
            forward_pass_score=self.forward_pass_score,
            max_forward_fail_streak=self.max_forward_fail_streak,
            regression_min_score=self.regression_min_score,
            regression_max_drop=self.regression_max_drop,
            general_window_cap=self.general_window_cap,
            regression_gate_strategy=self.regression_gate_strategy,
            regression_patience=self.regression_patience,
            regression_ema_alpha=self.regression_ema_alpha,
            regression_z_multiplier=self.regression_z_multiplier,
            regression_sigma_floor=self.regression_sigma_floor,
            regression_sigma_ceil=self.regression_sigma_ceil,
            regression_sample_size_strategy=self.regression_sample_size_strategy,
            regression_base_sample_size=self.regression_base_sample_size,
            regression_log_growth_factor=self.regression_log_growth_factor,
            regression_cochran_target_size=self.regression_cochran_target_size,
        )

    @classmethod
    def from_entity(cls, entity: GatePolicyEntity) -> Self:
        """从领域层核心门禁策略实体构造全量规格模型。"""
        return cls(
            actor_shard_size=entity.actor_shard_size,
            judge_shard_size=entity.judge_shard_size,
            regression_sample_size=entity.regression_sample_size,
            min_effective_questions=entity.min_effective_questions,
            min_regression_questions=entity.min_regression_questions,
            regression_drop_warmup_steps=entity.regression_drop_warmup_steps,
            forward_pass_score=entity.forward_pass_score,
            max_forward_fail_streak=entity.max_forward_fail_streak,
            regression_min_score=entity.regression_min_score,
            regression_max_drop=entity.regression_max_drop,
            general_window_cap=entity.general_window_cap,
            regression_gate_strategy=entity.regression_gate_strategy,
            regression_patience=entity.regression_patience,
            regression_ema_alpha=entity.regression_ema_alpha,
            regression_z_multiplier=entity.regression_z_multiplier,
            regression_sigma_floor=entity.regression_sigma_floor,
            regression_sigma_ceil=entity.regression_sigma_ceil,
            regression_sample_size_strategy=entity.regression_sample_size_strategy,
            regression_base_sample_size=entity.regression_base_sample_size,
            regression_log_growth_factor=entity.regression_log_growth_factor,
            regression_cochran_target_size=entity.regression_cochran_target_size,
        )


class CoreGatePolicyOverrideSpec(BaseModel, frozen=True):
    """面向 `init_experiment` 的核心门禁增量覆盖入参（仅传需覆盖字段，其余严格从默认 JSONC 读取）。"""

    model_config = ConfigDict(extra="forbid")

    actor_shard_size: Annotated[int | None, Field(strict=True, ge=1, le=30)] = None
    judge_shard_size: Annotated[int | None, Field(strict=True, ge=1, le=20)] = None
    regression_sample_size: Annotated[int | None, Field(strict=True, ge=1, le=50)] = None
    min_effective_questions: Annotated[int | None, Field(strict=True, ge=1, le=50)] = None
    min_regression_questions: Annotated[int | None, Field(strict=True, ge=1, le=50)] = None
    regression_drop_warmup_steps: Annotated[int | None, Field(strict=True, ge=0, le=50)] = None
    forward_pass_score: UnitIntervalFloat | None = None
    max_forward_fail_streak: Annotated[int | None, Field(strict=True, ge=1, le=50)] = None
    regression_min_score: UnitIntervalFloat | None = None
    regression_max_drop: UnitIntervalFloat | None = None
    general_window_cap: Annotated[int | None, Field(strict=True, ge=1, le=500)] = None
    regression_gate_strategy: RegressionGateStrategyCode | None = None
    regression_patience: Annotated[int | None, Field(strict=True, ge=1, le=20)] = None
    regression_ema_alpha: Annotated[float | None, Field(gt=0.0, le=1.0)] = None
    regression_z_multiplier: Annotated[float | None, Field(gt=0.0, le=5.0)] = None
    regression_sigma_floor: Annotated[float | None, Field(ge=0.005, le=0.50)] = None
    regression_sigma_ceil: Annotated[float | None, Field(ge=0.005, le=1.00)] = None
    regression_sample_size_strategy: RegressionSampleSizeStrategyCode | None = None
    regression_base_sample_size: Annotated[int | None, Field(strict=True, ge=1, le=100)] = None
    regression_log_growth_factor: Annotated[float | None, Field(ge=0.0, le=50.0)] = None
    regression_cochran_target_size: Annotated[int | None, Field(strict=True, ge=1, le=200)] = None

    def to_override_dict(self) -> dict[str, Any]:
        """仅导出调用方显式传入的非空覆盖字段。"""
        return self.model_dump(mode="json", exclude_none=True)


class V01StrategyPolicySpec(BaseModel, frozen=True):
    """`0.1.x` 状态机专属的 7 族节点策略与全节点模型绑定全量生效模型（零代码默认值）。"""

    model_config = ConfigDict(extra="forbid")

    regression_selector_strategy: RegressionSelectorStrategyCode
    eval_execution_strategy: EvalExecutionStrategyCode
    judge_execution_strategy: JudgeExecutionStrategyCode
    repair_feedback_strategy: RepairFeedbackStrategyCode
    candidate_evolution_strategy: CandidateEvolutionStrategyCode
    consolidation_trigger_strategy: ConsolidationTriggerStrategyCode
    consolidation_gate_strategy: ConsolidationGateStrategyCode
    quota_fallback_strategy: QuotaFallbackStrategyCode
    eval_repeat_k: Annotated[int, Field(strict=True, ge=1, le=5)]
    eval_disagreement_threshold: UnitIntervalFloat
    eval_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1)]
    judge_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1)]
    extractor_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1)]
    trainer_model_profile: NonEmptyProfileCode
    repairer_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1)]
    consolidator_model_profile: NonEmptyProfileCode
    fallback_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1)]
    quota_cooldown_minutes: Annotated[int, Field(strict=True, ge=0, le=10080)]
    orchestrator_model_name: Annotated[str, Field(min_length=1, max_length=256)]
    repair_trigger_score: UnitIntervalFloat
    repair_max_failed_questions: Annotated[int, Field(strict=True, ge=1, le=20)]
    repair_anchor_count: Annotated[int, Field(strict=True, ge=0, le=10)]
    candidate_parallel_k: Annotated[int, Field(strict=True, ge=1, le=4)]
    sleep_interval_steps: Annotated[int, Field(strict=True, ge=1, le=50)]
    consolidation_size_chars_threshold: Annotated[int, Field(strict=True, ge=1000, le=500000)]
    consolidation_max_new_misses: Annotated[int, Field(strict=True, ge=0, le=10)]
    consolidation_verify_sample_size: Annotated[int, Field(strict=True, ge=1, le=50)]
    fat_rule_chars_warning: Annotated[int, Field(strict=True, ge=200, le=10000)]
    fat_rule_subclauses_warning: Annotated[int, Field(strict=True, ge=1, le=20)]
    workflow_max_rules_warning: Annotated[int, Field(strict=True, ge=3, le=100)]
    workflow_max_chars_warning: Annotated[int, Field(strict=True, ge=1000, le=100000)]
    timeline_window_chars_warning: Annotated[int, Field(strict=True, ge=300, le=10000)]
    symmetric_arb_judge_on_same_family: bool

    def to_entity(self) -> V01StrategyPolicyEntity:
        """转换为 `0.1.x` 专属策略值对象。"""
        return V01StrategyPolicyEntity(
            regression_selector_strategy=self.regression_selector_strategy,
            eval_execution_strategy=self.eval_execution_strategy,
            judge_execution_strategy=self.judge_execution_strategy,
            repair_feedback_strategy=self.repair_feedback_strategy,
            candidate_evolution_strategy=self.candidate_evolution_strategy,
            consolidation_trigger_strategy=self.consolidation_trigger_strategy,
            consolidation_gate_strategy=self.consolidation_gate_strategy,
            quota_fallback_strategy=self.quota_fallback_strategy,
            eval_repeat_k=self.eval_repeat_k,
            eval_disagreement_threshold=self.eval_disagreement_threshold,
            eval_model_profiles=tuple(self.eval_model_profiles),
            judge_model_profiles=tuple(self.judge_model_profiles),
            extractor_model_profiles=tuple(self.extractor_model_profiles),
            trainer_model_profile=self.trainer_model_profile,
            repairer_model_profiles=tuple(self.repairer_model_profiles),
            consolidator_model_profile=self.consolidator_model_profile,
            fallback_model_profiles=tuple(self.fallback_model_profiles),
            quota_cooldown_minutes=self.quota_cooldown_minutes,
            orchestrator_model_name=self.orchestrator_model_name,
            repair_trigger_score=self.repair_trigger_score,
            repair_max_failed_questions=self.repair_max_failed_questions,
            repair_anchor_count=self.repair_anchor_count,
            candidate_parallel_k=self.candidate_parallel_k,
            sleep_interval_steps=self.sleep_interval_steps,
            consolidation_size_chars_threshold=self.consolidation_size_chars_threshold,
            consolidation_max_new_misses=self.consolidation_max_new_misses,
            consolidation_verify_sample_size=self.consolidation_verify_sample_size,
            fat_rule_chars_warning=self.fat_rule_chars_warning,
            fat_rule_subclauses_warning=self.fat_rule_subclauses_warning,
            workflow_max_rules_warning=self.workflow_max_rules_warning,
            workflow_max_chars_warning=self.workflow_max_chars_warning,
            timeline_window_chars_warning=self.timeline_window_chars_warning,
            symmetric_arb_judge_on_same_family=self.symmetric_arb_judge_on_same_family,
        )

    @classmethod
    def from_entity(cls, entity: V01StrategyPolicyEntity) -> Self:
        """从 `0.1.x` 专属策略实体构造分组规格模型。"""
        return cls(
            regression_selector_strategy=entity.regression_selector_strategy,
            eval_execution_strategy=entity.eval_execution_strategy,
            judge_execution_strategy=entity.judge_execution_strategy,
            repair_feedback_strategy=entity.repair_feedback_strategy,
            candidate_evolution_strategy=entity.candidate_evolution_strategy,
            consolidation_trigger_strategy=entity.consolidation_trigger_strategy,
            consolidation_gate_strategy=entity.consolidation_gate_strategy,
            quota_fallback_strategy=entity.quota_fallback_strategy,
            eval_repeat_k=entity.eval_repeat_k,
            eval_disagreement_threshold=entity.eval_disagreement_threshold,
            eval_model_profiles=list(entity.eval_model_profiles),
            judge_model_profiles=list(entity.judge_model_profiles),
            extractor_model_profiles=list(entity.extractor_model_profiles),
            trainer_model_profile=entity.trainer_model_profile,
            repairer_model_profiles=list(entity.repairer_model_profiles),
            consolidator_model_profile=entity.consolidator_model_profile,
            fallback_model_profiles=list(entity.fallback_model_profiles),
            quota_cooldown_minutes=entity.quota_cooldown_minutes,
            orchestrator_model_name=entity.orchestrator_model_name,
            repair_trigger_score=entity.repair_trigger_score,
            repair_max_failed_questions=entity.repair_max_failed_questions,
            repair_anchor_count=entity.repair_anchor_count,
            candidate_parallel_k=entity.candidate_parallel_k,
            sleep_interval_steps=entity.sleep_interval_steps,
            consolidation_size_chars_threshold=entity.consolidation_size_chars_threshold,
            consolidation_max_new_misses=entity.consolidation_max_new_misses,
            consolidation_verify_sample_size=entity.consolidation_verify_sample_size,
            fat_rule_chars_warning=entity.fat_rule_chars_warning,
            fat_rule_subclauses_warning=entity.fat_rule_subclauses_warning,
            workflow_max_rules_warning=entity.workflow_max_rules_warning,
            workflow_max_chars_warning=entity.workflow_max_chars_warning,
            timeline_window_chars_warning=entity.timeline_window_chars_warning,
            symmetric_arb_judge_on_same_family=entity.symmetric_arb_judge_on_same_family,
        )


class V01StrategyPolicyOverrideSpec(BaseModel, frozen=True):
    """面向 `init_experiment` 的 `0.1.x` 专属策略增量覆盖入参（未传项严格从默认 JSONC 读取）。"""

    model_config = ConfigDict(extra="forbid")

    regression_selector_strategy: RegressionSelectorStrategyCode | None = None
    eval_execution_strategy: EvalExecutionStrategyCode | None = None
    judge_execution_strategy: JudgeExecutionStrategyCode | None = None
    repair_feedback_strategy: RepairFeedbackStrategyCode | None = None
    candidate_evolution_strategy: CandidateEvolutionStrategyCode | None = None
    consolidation_trigger_strategy: ConsolidationTriggerStrategyCode | None = None
    consolidation_gate_strategy: ConsolidationGateStrategyCode | None = None
    quota_fallback_strategy: QuotaFallbackStrategyCode | None = None
    eval_repeat_k: Annotated[int | None, Field(strict=True, ge=1, le=5)] = None
    eval_disagreement_threshold: UnitIntervalFloat | None = None
    eval_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1)] | None = None
    judge_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1)] | None = None
    extractor_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1)] | None = None
    trainer_model_profile: NonEmptyProfileCode | None = None
    repairer_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1)] | None = None
    consolidator_model_profile: NonEmptyProfileCode | None = None
    fallback_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1)] | None = None
    quota_cooldown_minutes: Annotated[int | None, Field(strict=True, ge=0, le=10080)] = None
    orchestrator_model_name: Annotated[str | None, Field(min_length=1, max_length=256)] = None
    repair_trigger_score: UnitIntervalFloat | None = None
    repair_max_failed_questions: Annotated[int | None, Field(strict=True, ge=1, le=20)] = None
    repair_anchor_count: Annotated[int | None, Field(strict=True, ge=0, le=10)] = None
    candidate_parallel_k: Annotated[int | None, Field(strict=True, ge=1, le=4)] = None
    sleep_interval_steps: Annotated[int | None, Field(strict=True, ge=1, le=50)] = None
    consolidation_size_chars_threshold: (
        Annotated[int | None, Field(strict=True, ge=1000, le=500000)]
    ) = None
    consolidation_max_new_misses: Annotated[int | None, Field(strict=True, ge=0, le=10)] = None
    consolidation_verify_sample_size: Annotated[int | None, Field(strict=True, ge=1, le=50)] = None
    fat_rule_chars_warning: Annotated[int | None, Field(strict=True, ge=200, le=10000)] = None
    fat_rule_subclauses_warning: Annotated[int | None, Field(strict=True, ge=1, le=20)] = None
    workflow_max_rules_warning: Annotated[int | None, Field(strict=True, ge=3, le=100)] = None
    workflow_max_chars_warning: Annotated[int | None, Field(strict=True, ge=1000, le=100000)] = None
    timeline_window_chars_warning: Annotated[int | None, Field(strict=True, ge=300, le=10000)] = None
    symmetric_arb_judge_on_same_family: bool | None = None

    def to_override_dict(self) -> dict[str, Any]:
        """仅导出调用方显式传入的非空覆盖字段。"""
        return self.model_dump(mode="json", exclude_none=True)


class InitExperimentParam(BaseModel, frozen=True):
    """创建 `0.1.x` 滚动训练实验的增量覆盖入参（所有省略项严格从 `default_experiment_config.jsonc` 解析）。"""

    #: 新实验唯一标识。
    experiment_id: SlugIdentifier
    #: 可选驱动 Skill 三段式版本号覆盖（省略时取默认 JSONC）。
    skill_version: SkillVersionText | None = None
    #: 可选冷启动热身截止步号覆盖（省略时取默认 JSONC）。
    warmup_end_step: NonNegativeInt | None = None
    #: 可选规划推进最大步号覆盖（省略时取默认 JSONC，仍为 null 则跑完数据集全步）。
    max_step: PositiveInt | None = None
    #: 可选跨版本核心门禁与抽样增量覆盖字段。
    core_policy: CoreGatePolicyOverrideSpec | CoreGatePolicySpec | None = None
    #: 可选 `0.1.x` 专属节点策略与全节点模型绑定增量覆盖字段。
    v01_policy: V01StrategyPolicyOverrideSpec | V01StrategyPolicySpec | None = None

    def get_experiment_index(self) -> str:
        """读取新实验标识索引。"""
        return self.experiment_id


class DefaultExperimentConfigDetail(BaseModel, frozen=True):
    """只读返回 `v0.1.x` 外置默认业务配置文件实时内容、展开模型全称快照与全部策略枚举选项。"""

    #: 默认业务配置文件路径。
    default_config_path: str
    #: 模型档案配置文件路径。
    model_profiles_path: str
    #: 绑定的状态机系列版本号。
    state_machine_version: str
    #: 默认驱动 Skill 三段式版本号。
    skill_version: str
    #: 默认冷启动热身截止步号。
    warmup_end_step: int
    #: 默认规划最大步号（null 表示全量）。
    max_step: int | None
    #: 默认核心分片、门禁与抽样策略全量配置。
    core_policy: CoreGatePolicySpec
    #: 默认 `0.1.x` 七族策略与全节点中等档模型绑定全量配置。
    v01_policy: V01StrategyPolicySpec
    #: 默认配置引用到的全部模型档案规范全称快照。
    resolved_model_snapshots: dict[str, dict[str, Any]]
    #: 外置 `model_profiles.jsonc` 中的子代理运行护栏默认配置。
    subagent_runtime_defaults: dict[str, Any]
    #: 全部 9 族策略的可选枚举编码清单（供阶段 0 审核全量展示）。
    available_strategy_options: dict[str, list[str]]


class PrepareStepParam(BaseModel, frozen=True):
    """初始化当前训练步工作区并签发双轨初始令牌的入参模型。"""

    expected_revision: PositiveInt


class ReportViolationParam(BaseModel, frozen=True):
    """上报越界子代理审计结论的业务入参。"""

    expected_revision: PositiveInt
    violation_reason: Annotated[str, Field(min_length=1, max_length=2000)]


class RebindQuotaFallbackParam(BaseModel, frozen=True):
    """当某通道触发真额度耗尽/429 限流时，请求将活跃令牌自动切换至健康兜底模型的业务入参。"""

    expected_revision: PositiveInt
    quota_error: Annotated[str, Field(min_length=1, max_length=2000)]


class EvaluateStepGateParam(BaseModel, frozen=True):
    """触发当前训练步独立持久化门禁裁决的入参模型。"""

    expected_revision: PositiveInt


class ActiveTokenInfo(BaseModel, frozen=True):
    """交付主代理用于派发 `0.1.x` 七角色子代理与越界审计的活跃令牌元数据，实现 `DispatchTokenIndex`。"""

    dispatch_token: str
    role: WorkerRole
    shard_id: str
    attempt: int
    target_generation_id: str
    allowed_read_dir: str | None
    allowed_write_dir: str | None
    candidate_id: str = "main"
    pass_index: int = 1
    model_profile: str = ""
    requested_model_profile: str = ""
    fallback_reason: str | None = None
    repair_operator: str = ""
    eval_track: EvalTrack | None = None
    allowed_seqs: list[int] = Field(default_factory=list)
    max_as_of: str | None = None

    def get_dispatch_token_index(self) -> str:
        """读取派工令牌标识。"""
        return self.dispatch_token

    @classmethod
    def from_entity(
        cls,
        token: ShardTokenEntity,
        *,
        allowed_read_dir: str | None,
        allowed_write_dir: str | None,
        max_as_of: str | None = None,
    ) -> Self:
        """将领域令牌实体投影为主代理派工 DTO。"""
        eff_track: EvalTrack | None = token.eval_track_override
        if eff_track is None and token.role in (
            WorkerRole.A1_FORWARD_ACTOR,
            WorkerRole.A2_FORWARD_JUDGE,
            WorkerRole.B2_REGRESSION_ACTOR,
            WorkerRole.B3_REGRESSION_JUDGE,
        ):
            eff_track = token.role.eval_track()
        return cls(
            dispatch_token=token.token,
            role=token.role,
            shard_id=token.shard_id,
            attempt=token.attempt,
            target_generation_id=token.target_generation_id,
            allowed_read_dir=allowed_read_dir,
            allowed_write_dir=allowed_write_dir,
            candidate_id=token.candidate_id,
            pass_index=token.pass_index,
            model_profile=token.model_profile,
            requested_model_profile=token.requested_model_profile or token.model_profile,
            fallback_reason=token.fallback_reason,
            repair_operator=token.repair_operator,
            eval_track=eff_track,
            allowed_seqs=sorted({k.seq for k in token.keys}),
            max_as_of=max_as_of,
        )


class CurrentStepProgressInfo(BaseModel, frozen=True):
    """`0.1.x` 当前训练步双轨/子阶段状态与待派发活跃令牌摘要。"""

    step: int
    parent_generation_id: str | None
    candidate_generation_id: str
    workspace_dir: str
    track_a_status: TrackAStatus
    track_b_status: TrackBStatus
    active_tokens: list[ActiveTokenInfo]
    sub_phase: StepSubPhase = StepSubPhase.NORMAL
    candidate_ids: list[str] = Field(default_factory=lambda: ["main"])
    selected_candidate_id: str = "main"

    @classmethod
    def from_entity(
        cls,
        step_state: StepStateEntity,
        *,
        workspace_dir: str,
        sandbox_resolver: Callable[[ShardTokenEntity], tuple[str | None, str | None]],
        max_as_of_resolver: Callable[[ShardTokenEntity], str | None] | None = None,
    ) -> Self:
        """从单步状态实体与沙箱路径解析器构造当前步进度 DTO。"""
        active_items: list[ActiveTokenInfo] = []
        for tok in step_state.list_issued_tokens():
            r_dir, w_dir = sandbox_resolver(tok)
            cutoff = max_as_of_resolver(tok) if max_as_of_resolver is not None else None
            active_items.append(
                ActiveTokenInfo.from_entity(
                    tok, allowed_read_dir=r_dir, allowed_write_dir=w_dir, max_as_of=cutoff,
                ),
            )
        return cls(
            step=step_state.step,
            parent_generation_id=step_state.parent_generation_id,
            candidate_generation_id=step_state.candidate_generation_id,
            workspace_dir=workspace_dir,
            track_a_status=step_state.track_a_status,
            track_b_status=step_state.track_b_status,
            active_tokens=active_items,
            sub_phase=step_state.sub_phase,
            candidate_ids=list(step_state.candidate_ids),
            selected_candidate_id=step_state.selected_candidate_id,
        )


class ExperimentStatusDetail(BaseModel, frozen=True):
    """交付主代理的 `0.1.x` 实验全局状态、账本指标与分组策略配置详情。"""

    experiment_id: str
    avatar_id: int
    dataset_id: str
    state_machine_version: str
    skill_version: str
    status: ExperimentStatus
    warmup_end_step: int
    max_step: int
    current_step: int
    active_generation_id: str | None
    consecutive_forward_failures: int
    best_regression_score: float | None
    regression_breach_streak: int = 0
    regression_dynamic_threshold: float | None = None
    failure_reason: str | None
    core_policy: CoreGatePolicySpec
    v01_policy: V01StrategyPolicySpec
    resolved_model_snapshots: dict[str, dict[str, Any]] = Field(default_factory=dict)
    exhausted_profiles: dict[str, str] = Field(default_factory=dict)
    experiment_config_path: str | None = None
    step_progress: CurrentStepProgressInfo | None
    revision: int
    updated_at: datetime

    @classmethod
    def from_entity(
        cls,
        entity: ExperimentEntity,
        ledger: ExperimentLedgerEntity,
        step_state: StepStateEntity | None = None,
        *,
        core_policy: CoreGatePolicySpec,
        v01_policy: V01StrategyPolicySpec,
        resolved_model_snapshots: dict[str, dict[str, Any]] | None = None,
        experiment_config_path: str | None = None,
        workspace_dir: str | None = None,
        sandbox_resolver: Callable[[ShardTokenEntity], tuple[str | None, str | None]] | None = None,
        max_as_of_resolver: Callable[[ShardTokenEntity], str | None] | None = None,
        regression_verdict: RegressionGateVerdictResult | None = None,
    ) -> Self:
        """从实验主实体、历史账本实体与严格解析后的生效配置构造 `0.1.x` 状态详情 DTO。"""
        progress: CurrentStepProgressInfo | None = None
        if step_state is not None and workspace_dir is not None and sandbox_resolver is not None:
            progress = CurrentStepProgressInfo.from_entity(
                step_state,
                workspace_dir=workspace_dir,
                sandbox_resolver=sandbox_resolver,
                max_as_of_resolver=max_as_of_resolver,
            )
        gate_entity = core_policy.to_entity()
        return cls(
            experiment_id=entity.experiment_id,
            avatar_id=entity.avatar_id,
            dataset_id=entity.dataset_id,
            state_machine_version=entity.state_machine_version,
            skill_version=entity.skill_version,
            status=entity.status,
            warmup_end_step=entity.warmup_end_step,
            max_step=entity.max_step,
            current_step=entity.current_step,
            active_generation_id=entity.active_generation_id,
            consecutive_forward_failures=ledger.consecutive_forward_failures(gate_entity),
            best_regression_score=ledger.best_regression_score(gate_entity),
            regression_breach_streak=(
                regression_verdict.regression_breach_streak
                if regression_verdict is not None
                else 0
            ),
            regression_dynamic_threshold=(
                regression_verdict.dynamic_threshold
                if regression_verdict is not None
                else None
            ),
            failure_reason=entity.failure_reason,
            core_policy=core_policy,
            v01_policy=v01_policy,
            resolved_model_snapshots=dict(resolved_model_snapshots or {}),
            exhausted_profiles=dict(entity.exhausted_profiles),
            experiment_config_path=experiment_config_path,
            step_progress=progress,
            revision=entity.revision,
            updated_at=entity.updated_at,
        )


class ViolationResolutionDetail(BaseModel, frozen=True):
    """越界违规子代理核销与单分片重签或熔断处置结果 DTO。"""

    action: ViolationAction
    experiment_status: ExperimentStatus
    revision: int
    replacement_token: ActiveTokenInfo | None
    reason: str


class QuotaFallbackRebindDetail(BaseModel, frozen=True):
    """额度耗尽熔断后将令牌无缝重绑至健康兜底模型的回执 DTO。"""

    rebound: bool
    requested_model_profile: str
    actual_model_profile: str
    replacement_token: ActiveTokenInfo
    exhausted_profiles: dict[str, str]
    revision: int
    reason: str


class StepGateDecisionDetail(BaseModel, frozen=True):
    """`0.1.x` 单步独立持久化门禁裁决结果 DTO。"""

    step: int
    decision: GateDecisionKind
    experiment_status: ExperimentStatus
    current_step: int
    active_generation_id: str | None
    promoted_skill_dir: str | None
    forward_score: float | None
    forward_effective_questions: int
    regression_score: float | None
    regression_effective_questions: int
    consecutive_forward_failures: int
    regression_breach_streak: int = 0
    regression_dynamic_threshold: float | None = None
    reason: str | None
    revision: int

    @classmethod
    def from_entity(
        cls,
        gate: StepGateDecisionEntity,
        experiment: ExperimentEntity,
        ledger: ExperimentLedgerEntity,
        *,
        promoted_skill_dir: str | None = None,
        regression_verdict: RegressionGateVerdictResult | None = None,
    ) -> Self:
        """从单步门禁裁决实体、实验主实体与历史账本构造裁决详情 DTO。"""
        return cls(
            step=gate.step,
            decision=gate.decision,
            experiment_status=experiment.status,
            current_step=experiment.current_step,
            active_generation_id=experiment.active_generation_id,
            promoted_skill_dir=promoted_skill_dir,
            forward_score=gate.forward_score,
            forward_effective_questions=gate.forward_effective_questions,
            regression_score=gate.regression_score,
            regression_effective_questions=gate.regression_effective_questions,
            consecutive_forward_failures=ledger.consecutive_forward_failures(
                experiment.gate_policy,
            ),
            regression_breach_streak=(
                regression_verdict.regression_breach_streak
                if regression_verdict is not None
                else 0
            ),
            regression_dynamic_threshold=(
                regression_verdict.dynamic_threshold
                if regression_verdict is not None
                else None
            ),
            reason=gate.reason,
            revision=experiment.revision,
        )
