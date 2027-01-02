"""定义 `0.2.x` 主代理训练管控服务的无默认强校验配置模型、增量覆盖入参模型与输出 DTO。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field

from agent.training.entity.evaluation_entity import (
    ExperimentLedgerEntity,
    GateDecisionKind,
    StepGateDecisionEntity,
)
from agent.training.entity.experiment_entity import (
    EvalTrack,
    ExperimentEntity,
    ExperimentStatus,
    ShardTokenEntity,
    StepStateEntity,
    StepSubPhase,
    TrackAStatus,
    TrackBStatus,
    ViolationAction,
    WorkerRole,
)
from agent.training.service.state_machine.v0_1_x.dto.training_control_service_dto import (
    CoreGatePolicyOverrideSpec,
    CoreGatePolicySpec,
    EvaluateStepGateParam,
    NonEmptyProfileCode,
    NonNegativeInt,
    PositiveInt,
    PrepareStepParam,
    RebindQuotaFallbackParam,
    ReportViolationParam,
    SkillVersionText,
    SlugIdentifier,
    UnitIntervalFloat,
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
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateEvolutionStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.dto.quota_fallback_strategy_dto import (
    QuotaFallbackStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.dto.repair_feedback_strategy_dto import (
    RepairFeedbackStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.dto.v02_policy_model import (
    V02StrategyPolicyEntity,
)
from agent.training.service.state_machine.v0_2_x.strategy.audit.leakage_probe.dto.leakage_probe_strategy_dto import (
    LeakageProbeStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.dto.anti_leak_linter_strategy_dto import (
    AntiLeakLinterStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.dto.material_mask_strategy_dto import (
    TrainingMaterialMaskStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.evaluation.forward_sampler.dto.forward_sampler_strategy_dto import (
    ForwardEvalSamplerStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.regression.cluster_selector.dto.cluster_selector_strategy_dto import (
    ClusteredRegressionSelectorStrategyCode,
)


class V02StrategyPolicySpec(BaseModel, frozen=True):
    """`0.2.x` 状态机专属全量生效策略规格模型（零代码默认值，必须全部由外置 JSONC 提供）。"""

    model_config = ConfigDict(extra="forbid")

    training_material_mask_strategy: TrainingMaterialMaskStrategyCode
    anti_leak_linter_strategy: AntiLeakLinterStrategyCode
    extractor_chunk_max_chars: Annotated[int, Field(strict=True, ge=5000, le=120000)]
    extractor_passes_per_chunk: Annotated[int, Field(strict=True, ge=1, le=2)]
    forward_eval_sampler_strategy: ForwardEvalSamplerStrategyCode
    forward_eval_sample_size: Annotated[int, Field(strict=True, ge=4, le=100)]
    clustered_regression_selector_strategy: ClusteredRegressionSelectorStrategyCode
    leakage_probe_strategy: LeakageProbeStrategyCode
    leakage_probe_interval_steps: Annotated[int, Field(strict=True, ge=1, le=50)]
    leakage_probe_sample_size: Annotated[int, Field(strict=True, ge=1, le=10)]
    leakage_probe_model_profile: NonEmptyProfileCode
    eval_execution_strategy: EvalExecutionStrategyCode
    judge_execution_strategy: JudgeExecutionStrategyCode
    repair_feedback_strategy: RepairFeedbackStrategyCode
    candidate_evolution_strategy: CandidateEvolutionStrategyCode
    consolidation_trigger_strategy: ConsolidationTriggerStrategyCode
    consolidation_gate_strategy: ConsolidationGateStrategyCode
    quota_fallback_strategy: QuotaFallbackStrategyCode
    eval_repeat_k: Annotated[int, Field(strict=True, ge=1, le=5)]
    eval_disagreement_threshold: UnitIntervalFloat
    eval_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1, max_length=6)]
    judge_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1, max_length=4)]
    extractor_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1, max_length=4)]
    trainer_model_profile: NonEmptyProfileCode
    repairer_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1, max_length=4)]
    consolidator_model_profile: NonEmptyProfileCode
    fallback_model_profiles: Annotated[list[NonEmptyProfileCode], Field(min_length=1, max_length=8)]
    quota_cooldown_minutes: Annotated[int, Field(strict=True, ge=0, le=10080)]
    orchestrator_model_name: Annotated[str, Field(min_length=1, max_length=128)]
    repair_trigger_step_mean_threshold: UnitIntervalFloat
    repair_min_failed_questions_to_trigger: Annotated[int, Field(strict=True, ge=1, le=20)]
    repair_trigger_score: UnitIntervalFloat
    repair_max_failed_questions: Annotated[int, Field(strict=True, ge=1, le=15)]
    repair_anchor_count: Annotated[int, Field(strict=True, ge=0, le=10)]
    candidate_parallel_k: Annotated[int, Field(strict=True, ge=1, le=4)]
    sleep_interval_steps: Annotated[int, Field(strict=True, ge=1, le=50)]
    consolidation_size_chars_threshold: Annotated[int, Field(strict=True, ge=5000, le=500000)]
    consolidation_max_new_misses: Annotated[int, Field(strict=True, ge=0, le=10)]
    consolidation_verify_sample_size: Annotated[int, Field(strict=True, ge=1, le=30)]
    fat_rule_chars_warning: Annotated[int, Field(strict=True, ge=200, le=5000)]
    fat_rule_subclauses_warning: Annotated[int, Field(strict=True, ge=1, le=15)]
    workflow_max_rules_warning: Annotated[int, Field(strict=True, ge=3, le=50)]
    workflow_max_chars_warning: Annotated[int, Field(strict=True, ge=2000, le=50000)]
    timeline_window_chars_warning: Annotated[int, Field(strict=True, ge=300, le=10000)]
    symmetric_arb_judge_on_same_family: bool

    def to_entity(self) -> V02StrategyPolicyEntity:
        """转换为领域层 `V02StrategyPolicyEntity`。"""
        return V02StrategyPolicyEntity.from_config_dict(self.model_dump(mode="json"))

    @classmethod
    def from_entity(cls, entity: V02StrategyPolicyEntity) -> Self:
        """从领域层实体构造规格模型。"""
        return cls.model_validate(entity.to_config_dict())


class V02StrategyPolicyOverrideSpec(BaseModel, frozen=True):
    """面向 `init_experiment` 的 `v0.2.x` 增量覆盖入参（仅传需覆盖字段）。"""

    model_config = ConfigDict(extra="forbid")

    training_material_mask_strategy: TrainingMaterialMaskStrategyCode | None = None
    anti_leak_linter_strategy: AntiLeakLinterStrategyCode | None = None
    extractor_chunk_max_chars: Annotated[int | None, Field(strict=True, ge=5000, le=120000)] = None
    extractor_passes_per_chunk: Annotated[int | None, Field(strict=True, ge=1, le=2)] = None
    forward_eval_sampler_strategy: ForwardEvalSamplerStrategyCode | None = None
    forward_eval_sample_size: Annotated[int | None, Field(strict=True, ge=4, le=100)] = None
    clustered_regression_selector_strategy: ClusteredRegressionSelectorStrategyCode | None = None
    leakage_probe_strategy: LeakageProbeStrategyCode | None = None
    leakage_probe_interval_steps: Annotated[int | None, Field(strict=True, ge=1, le=50)] = None
    leakage_probe_sample_size: Annotated[int | None, Field(strict=True, ge=1, le=10)] = None
    leakage_probe_model_profile: NonEmptyProfileCode | None = None
    eval_execution_strategy: EvalExecutionStrategyCode | None = None
    judge_execution_strategy: JudgeExecutionStrategyCode | None = None
    repair_feedback_strategy: RepairFeedbackStrategyCode | None = None
    candidate_evolution_strategy: CandidateEvolutionStrategyCode | None = None
    consolidation_trigger_strategy: ConsolidationTriggerStrategyCode | None = None
    consolidation_gate_strategy: ConsolidationGateStrategyCode | None = None
    quota_fallback_strategy: QuotaFallbackStrategyCode | None = None
    eval_repeat_k: Annotated[int | None, Field(strict=True, ge=1, le=5)] = None
    eval_disagreement_threshold: UnitIntervalFloat | None = None
    eval_model_profiles: list[NonEmptyProfileCode] | None = None
    judge_model_profiles: list[NonEmptyProfileCode] | None = None
    extractor_model_profiles: list[NonEmptyProfileCode] | None = None
    trainer_model_profile: NonEmptyProfileCode | None = None
    repairer_model_profiles: list[NonEmptyProfileCode] | None = None
    consolidator_model_profile: NonEmptyProfileCode | None = None
    fallback_model_profiles: list[NonEmptyProfileCode] | None = None
    quota_cooldown_minutes: Annotated[int | None, Field(strict=True, ge=0, le=10080)] = None
    orchestrator_model_name: str | None = None
    repair_trigger_step_mean_threshold: UnitIntervalFloat | None = None
    repair_min_failed_questions_to_trigger: Annotated[int | None, Field(strict=True, ge=1, le=20)] = None
    repair_trigger_score: UnitIntervalFloat | None = None
    repair_max_failed_questions: Annotated[int | None, Field(strict=True, ge=1, le=15)] = None
    repair_anchor_count: Annotated[int | None, Field(strict=True, ge=0, le=10)] = None
    candidate_parallel_k: Annotated[int | None, Field(strict=True, ge=1, le=4)] = None
    sleep_interval_steps: Annotated[int | None, Field(strict=True, ge=1, le=50)] = None
    consolidation_size_chars_threshold: Annotated[int | None, Field(strict=True, ge=5000, le=500000)] = None
    consolidation_max_new_misses: Annotated[int | None, Field(strict=True, ge=0, le=10)] = None
    consolidation_verify_sample_size: Annotated[int | None, Field(strict=True, ge=1, le=30)] = None
    fat_rule_chars_warning: Annotated[int | None, Field(strict=True, ge=200, le=5000)] = None
    fat_rule_subclauses_warning: Annotated[int | None, Field(strict=True, ge=1, le=15)] = None
    workflow_max_rules_warning: Annotated[int | None, Field(strict=True, ge=3, le=50)] = None
    workflow_max_chars_warning: Annotated[int | None, Field(strict=True, ge=2000, le=50000)] = None
    timeline_window_chars_warning: Annotated[int | None, Field(strict=True, ge=300, le=10000)] = None
    symmetric_arb_judge_on_same_family: bool | None = None

    def to_sparse_dict(self) -> dict[str, Any]:
        """仅导出显式非空覆盖字段。"""
        return self.model_dump(mode="json", exclude_none=True)


class InitV02ExperimentParam(BaseModel, frozen=True):
    """初始化 `0.2.x` 数字人滚动训练实验的业务入参模型。"""

    model_config = ConfigDict(extra="forbid")

    experiment_id: SlugIdentifier
    skill_version: SkillVersionText | None = None
    avatar_blueprint_version: SkillVersionText | None = None
    warmup_end_step: NonNegativeInt | None = None
    max_step: PositiveInt | None = None
    core_policy: CoreGatePolicyOverrideSpec | None = None
    v02_policy: V02StrategyPolicyOverrideSpec | None = None


class DefaultV02ExperimentConfigDetail(BaseModel, frozen=True):
    """返回给阶段 0 审核的 `v0.2.x` 实时默认业务配置详情 DTO。"""

    default_config_path: str
    model_profiles_path: str
    state_machine_version: str
    skill_version: str
    avatar_blueprint_version: str
    warmup_end_step: int
    max_step: int | None
    core_policy: CoreGatePolicySpec
    v02_policy: V02StrategyPolicySpec
    resolved_model_snapshots: dict[str, dict[str, Any]]
    subagent_runtime_defaults: dict[str, Any]
    available_strategy_options: dict[str, list[str]]


class V02ActiveTokenInfo(BaseModel, frozen=True):
    """`v0.2.x` 单条待执行派工令牌摘要 DTO（含 `extra_read_dirs` 轻耦合蓝图读权限声明）。"""

    token: str
    role: WorkerRole
    shard_id: str
    attempt: int
    target_generation_id: str
    question_count: int
    allowed_read_dir: str | None
    allowed_write_dir: str | None
    extra_read_dirs: list[str] = Field(default_factory=list)
    candidate_id: str = "main"
    pass_index: int = 1
    model_profile: str = ""
    requested_model_profile: str = ""
    fallback_reason: str | None = None
    repair_operator: str = ""
    eval_track_override: EvalTrack | None = None
    max_as_of: str | None = None
    unit_seqs: list[int] = Field(default_factory=list)

    @classmethod
    def from_entity(
        cls,
        entity: ShardTokenEntity,
        *,
        allowed_read_dir: str | None,
        allowed_write_dir: str | None,
        extra_read_dirs: list[str] | None = None,
        max_as_of: str | None = None,
    ) -> Self:
        """从领域层令牌实体构造 `v0.2.x` 派工摘要 DTO。"""
        return cls(
            token=entity.token,
            role=entity.role,
            shard_id=entity.shard_id,
            attempt=entity.attempt,
            target_generation_id=entity.target_generation_id,
            question_count=len(entity.keys),
            allowed_read_dir=allowed_read_dir,
            allowed_write_dir=allowed_write_dir,
            extra_read_dirs=list(extra_read_dirs or []),
            candidate_id=entity.candidate_id,
            pass_index=entity.pass_index,
            model_profile=entity.model_profile,
            requested_model_profile=entity.requested_model_profile or entity.model_profile,
            fallback_reason=entity.fallback_reason,
            repair_operator=entity.repair_operator,
            eval_track_override=entity.eval_track_override,
            max_as_of=max_as_of,
            unit_seqs=list(entity.unit_seqs),
        )


class V02ExperimentStatusDetail(BaseModel, frozen=True):
    """`v0.2.x` 实验全局状态与活跃派工令牌详情 DTO。"""

    experiment_id: str
    avatar_id: int
    dataset_id: str
    state_machine_version: str
    skill_version: str
    avatar_blueprint_version: str
    professor_catalog_path: str
    status: ExperimentStatus
    warmup_end_step: int
    max_step: int
    current_step: int
    active_generation_id: str | None
    failure_reason: str | None
    revision: int
    core_policy: CoreGatePolicySpec
    v02_policy: V02StrategyPolicySpec
    experiment_config_path: str
    resolved_model_snapshots: dict[str, dict[str, Any]]
    exhausted_profiles: dict[str, str]
    track_a_status: TrackAStatus | None
    track_b_status: TrackBStatus | None
    sub_phase: StepSubPhase | None
    active_tokens: list[V02ActiveTokenInfo]
    leakage_probe_report: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime


class V02StepGateDecisionDetail(BaseModel, frozen=True):
    """`v0.2.x` 单步门禁裁决返回 DTO（含里程碑步 V1 防时光机三维体检报告）。"""

    step: int
    decision: GateDecisionKind
    experiment_status: ExperimentStatus
    current_step: int
    revision: int
    generation_id: str | None
    promoted_skill_dir: str | None
    forward_score: float | None
    forward_effective_questions: int
    regression_score: float | None
    regression_effective_questions: int
    reason: str | None
    leakage_probe_report: dict[str, Any] | None = None
    decided_at: datetime

    @classmethod
    def from_entity(
        cls,
        gate: StepGateDecisionEntity,
        exp: ExperimentEntity,
        ledger: ExperimentLedgerEntity,
        *,
        promoted_skill_dir: str | None = None,
        leakage_probe_report: dict[str, Any] | None = None,
    ) -> Self:
        """从门禁裁决实体与实验主实体组装输出 DTO。"""
        _ = ledger
        return cls(
            step=gate.step,
            decision=gate.decision,
            experiment_status=exp.status,
            current_step=exp.current_step,
            revision=exp.revision,
            generation_id=gate.generation_id,
            promoted_skill_dir=promoted_skill_dir,
            forward_score=gate.forward_score,
            forward_effective_questions=gate.forward_effective_questions,
            regression_score=gate.regression_score,
            regression_effective_questions=gate.regression_effective_questions,
            reason=gate.reason,
            leakage_probe_report=leakage_probe_report,
            decided_at=gate.decided_at,
        )


class V02ViolationResolutionDetail(BaseModel, frozen=True):
    """`v0.2.x` 越界违规处置返回 DTO。"""

    action: ViolationAction
    experiment_status: ExperimentStatus
    revision: int
    replacement_token: V02ActiveTokenInfo | None
    reason: str


class V02QuotaFallbackRebindDetail(BaseModel, frozen=True):
    """`v0.2.x` 额度耗尽自动熔断重绑返回 DTO。"""

    rebound: bool
    requested_model_profile: str
    actual_model_profile: str
    replacement_token: V02ActiveTokenInfo
    exhausted_profiles: dict[str, str]
    revision: int
    reason: str


__all__ = [
    "CoreGatePolicyOverrideSpec",
    "CoreGatePolicySpec",
    "DefaultV02ExperimentConfigDetail",
    "EvaluateStepGateParam",
    "InitV02ExperimentParam",
    "PrepareStepParam",
    "RebindQuotaFallbackParam",
    "ReportViolationParam",
    "V02ActiveTokenInfo",
    "V02ExperimentStatusDetail",
    "V02QuotaFallbackRebindDetail",
    "V02StepGateDecisionDetail",
    "V02StrategyPolicyOverrideSpec",
    "V02StrategyPolicySpec",
    "V02ViolationResolutionDetail",
]
