"""定义 `0.1.x` 主代理训练管控服务的分组结构化超参模型与无派生冗余输出 DTO。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Self

from pydantic import BaseModel, Field, model_validator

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


class CoreGatePolicySpec(BaseModel, frozen=True):
    """跨版本共享的核心分片粒度、回归门禁与抽样规模超参分组模型。"""

    #: 作答子代理（A1/B2）单分片最大题数。
    actor_shard_size: Annotated[int, Field(strict=True, ge=1, le=30)] = 8
    #: 裁判子代理（A2/B3）单分片最大题数。
    judge_shard_size: Annotated[int, Field(strict=True, ge=1, le=20)] = 5
    #: 固定上限策略下的历史回归抽取题数上限。
    regression_sample_size: Annotated[int, Field(strict=True, ge=1, le=50)] = 8
    #: 计入前向失利连击所需的单步最少有效题数。
    min_effective_questions: Annotated[int, Field(strict=True, ge=1, le=50)] = 3
    #: 启动历史回归底线判定所需的最少有效回归题数。
    min_regression_questions: Annotated[int, Field(strict=True, ge=1, le=50)] = 3
    #: 启用历史回归相对退化控制界判定前需累积的已通过回归步数。
    regression_drop_warmup_steps: Annotated[int, Field(strict=True, ge=0, le=50)] = 3
    #: 单步前向盲测合格分数线。
    forward_pass_score: UnitIntervalFloat = 0.10
    #: 允许连续低于前向合格线的最大步数。
    max_forward_fail_streak: Annotated[int, Field(strict=True, ge=1, le=50)] = 3
    #: 训后历史回归测试的绝对最低合格分数线。
    regression_min_score: UnitIntervalFloat = 0.20
    #: 训后历史回归相对基线允许的最大回撤幅度。
    regression_max_drop: UnitIntervalFloat = 0.15
    #: 回归题池非特定公司通用题的滑动窗口容量上限。
    general_window_cap: Annotated[int, Field(strict=True, ge=1, le=500)] = 60
    #: 生效的训后历史回归退化门禁策略唯一编码。
    regression_gate_strategy: RegressionGateStrategyCode = (
        RegressionGateStrategyCode.GAUSSIAN_LCB_PATIENCE
    )
    #: 允许连续跌破动态回归控制下界的最大步数。
    regression_patience: Annotated[int, Field(strict=True, ge=1, le=20)] = 3
    #: EWMA 稳态均值与方差更新的指数平滑系数。
    regression_ema_alpha: Annotated[float, Field(gt=0.0, le=1.0)] = 0.30
    #: 动态正态下控制界标准差倍数 z。
    regression_z_multiplier: Annotated[float, Field(gt=0.0, le=5.0)] = 1.80
    #: 动态正态标准差保底下限 sigma_floor。
    regression_sigma_floor: Annotated[float, Field(ge=0.005, le=0.50)] = 0.05
    #: 动态正态标准差封顶上限 sigma_ceil。
    regression_sigma_ceil: Annotated[float, Field(ge=0.005, le=1.00)] = 0.10
    #: 生效的训后历史回归抽样题数动态策略唯一编码。
    regression_sample_size_strategy: RegressionSampleSizeStrategyCode = (
        RegressionSampleSizeStrategyCode.LOGARITHMIC_GROWTH
    )
    #: 对数增长抽样策略的起步样本基数。
    regression_base_sample_size: Annotated[int, Field(strict=True, ge=1, le=100)] = 12
    #: 对数增长抽样策略的自然对数斜率系数。
    regression_log_growth_factor: Annotated[float, Field(ge=0.0, le=50.0)] = 6.0
    #: Cochran 有限总体修正策略的无限总体目标样本量。
    regression_cochran_target_size: Annotated[int, Field(strict=True, ge=1, le=200)] = 36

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
        """从领域层核心门禁策略实体构造规格模型。"""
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


class V01StrategyPolicySpec(BaseModel, frozen=True):
    """`0.1.x` 状态机专属的 7 族节点策略编码与细调超参分组模型。"""

    #: 盲测评测节点群：回归抽题策略编码。
    regression_selector_strategy: RegressionSelectorStrategyCode = (
        RegressionSelectorStrategyCode.CURRENT_PLUS_IMPACTED_PLUS_RANDOM
    )
    #: 盲测评测节点群：盲测作答并发与仲裁策略编码。
    eval_execution_strategy: EvalExecutionStrategyCode = (
        EvalExecutionStrategyCode.SAME_TIER_ADAPTIVE_2_PLUS_1
    )
    #: 盲测评测节点群：独立裁判执行策略编码。
    judge_execution_strategy: JudgeExecutionStrategyCode = (
        JudgeExecutionStrategyCode.SUBAGENT_API_T0_SINGLE
    )
    #: R1 回补节点：回归错题回补策略编码。
    repair_feedback_strategy: RepairFeedbackStrategyCode = (
        RepairFeedbackStrategyCode.MINIBATCH_ANCHORED_PATCH
    )
    #: B1/R1 演化节点：候选分支并行演化策略编码。
    candidate_evolution_strategy: CandidateEvolutionStrategyCode = (
        CandidateEvolutionStrategyCode.CONDITIONAL_LOCAL_PARETO_K2
    )
    #: S1 周期整理节点：整理触发策略编码。
    consolidation_trigger_strategy: ConsolidationTriggerStrategyCode = (
        ConsolidationTriggerStrategyCode.PERIODIC_SLEEP
    )
    #: S1 周期整理节点：等价验收门禁策略编码。
    consolidation_gate_strategy: ConsolidationGateStrategyCode = (
        ConsolidationGateStrategyCode.MEAN_NON_DEGRADING_ZERO_NEW_MISS
    )
    #: 单模型固定重复次数（供 `single_model_fixed_k` 使用）。
    eval_repeat_k: Annotated[int, Field(strict=True, ge=1, le=5)] = 2
    #: `same_tier_adaptive_2_plus_1` 触发第 3 遍仲裁的单题分差阈值。
    eval_disagreement_threshold: UnitIntervalFloat = 0.25
    #: 多模型/混跑评测模型档案列表。
    eval_model_profiles: list[str] = Field(default_factory=list)
    #: 独立裁判执行策略模型档案列表。
    judge_model_profiles: list[str] = Field(
        default_factory=lambda: ["deepseek_chat_judge_t0"],
    )
    #: 单题回归得分低于该阈值时纳入 R1 回补错题。
    repair_trigger_score: UnitIntervalFloat = 0.50
    #: 单轮 R1 回补最多抽取的错题数。
    repair_max_failed_questions: Annotated[int, Field(strict=True, ge=1, le=20)] = 5
    #: 单轮 R1 回补抽取的守门好题数量。
    repair_anchor_count: Annotated[int, Field(strict=True, ge=0, le=10)] = 3
    #: 多候选并发演化路数 K。
    candidate_parallel_k: Annotated[int, Field(strict=True, ge=1, le=4)] = 2
    #: 周期睡眠整理步数间隔。
    sleep_interval_steps: Annotated[int, Field(strict=True, ge=1, le=50)] = 6
    #: 字数阈值触发整理时的知识库正文总字符上限。
    consolidation_size_chars_threshold: Annotated[
        int, Field(strict=True, ge=1000, le=500000),
    ] = 45_000
    #: 整理验收允许的最大新增错题数。
    consolidation_max_new_misses: Annotated[int, Field(strict=True, ge=0, le=10)] = 0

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
            eval_repeat_k=self.eval_repeat_k,
            eval_disagreement_threshold=self.eval_disagreement_threshold,
            eval_model_profiles=tuple(self.eval_model_profiles),
            judge_model_profiles=tuple(self.judge_model_profiles),
            repair_trigger_score=self.repair_trigger_score,
            repair_max_failed_questions=self.repair_max_failed_questions,
            repair_anchor_count=self.repair_anchor_count,
            candidate_parallel_k=self.candidate_parallel_k,
            sleep_interval_steps=self.sleep_interval_steps,
            consolidation_size_chars_threshold=self.consolidation_size_chars_threshold,
            consolidation_max_new_misses=self.consolidation_max_new_misses,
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
            eval_repeat_k=entity.eval_repeat_k,
            eval_disagreement_threshold=entity.eval_disagreement_threshold,
            eval_model_profiles=list(entity.eval_model_profiles),
            judge_model_profiles=list(entity.judge_model_profiles),
            repair_trigger_score=entity.repair_trigger_score,
            repair_max_failed_questions=entity.repair_max_failed_questions,
            repair_anchor_count=entity.repair_anchor_count,
            candidate_parallel_k=entity.candidate_parallel_k,
            sleep_interval_steps=entity.sleep_interval_steps,
            consolidation_size_chars_threshold=entity.consolidation_size_chars_threshold,
            consolidation_max_new_misses=entity.consolidation_max_new_misses,
        )


class InitExperimentParam(BaseModel, frozen=True):
    """创建 `0.1.x` 滚动训练实验的分组结构化配置入参，实现 `ExperimentIndex`。"""

    #: 新实验唯一标识。
    experiment_id: SlugIdentifier
    #: 显式绑定的实验驱动 Skill 三段式版本号（如 `v0.1.0`）。
    skill_version: SkillVersionText
    #: 冷启动热身截止步号（0 表示不设热身步）。
    warmup_end_step: NonNegativeInt = 1
    #: 本次实验规划推进的最大步号（为空时默认推进至冻结数据集总步数）。
    max_step: PositiveInt | None = None
    #: 跨版本核心分片粒度、门禁与抽样规模超参。
    core_policy: CoreGatePolicySpec = Field(default_factory=CoreGatePolicySpec)
    #: `0.1.x` 状态机专属节点策略与调优超参。
    v01_policy: V01StrategyPolicySpec = Field(default_factory=V01StrategyPolicySpec)

    def get_experiment_index(self) -> str:
        """读取新实验标识索引。"""
        return self.experiment_id


class PrepareStepParam(BaseModel, frozen=True):
    """初始化当前训练步工作区并签发双轨初始令牌的入参模型。"""

    #: 乐观锁前置修订版本号。
    expected_revision: PositiveInt


class ReportViolationParam(BaseModel, frozen=True):
    """上报越界子代理审计结论的业务入参。"""

    #: 乐观锁前置修订版本号。
    expected_revision: PositiveInt
    #: 审计脚本检测到的结构化越界违规原因。
    violation_reason: Annotated[str, Field(min_length=1, max_length=2000)]


class EvaluateStepGateParam(BaseModel, frozen=True):
    """触发当前训练步独立持久化门禁裁决的入参模型。"""

    #: 乐观锁前置修订版本号。
    expected_revision: PositiveInt


class ActiveTokenInfo(BaseModel, frozen=True):
    """交付主代理用于派发 `0.1.x` 七角色子代理与越界审计的活跃令牌元数据，实现 `DispatchTokenIndex`。"""

    #: 一次性派工令牌字符串。
    dispatch_token: str
    #: 子代理隔离角色槽位。
    role: WorkerRole
    #: 所属分片标识。
    shard_id: str
    #: 当前分片尝试次数（1 或 2）。
    attempt: int
    #: 关联的目标数字人版本号。
    target_generation_id: str
    #: 实时解析出的唯一合法本地只读目录，裁判角色为空。
    allowed_read_dir: str | None
    #: 实时解析出的唯一合法本地写入目录，非写角色为空。
    allowed_write_dir: str | None
    #: 所属候选沙箱标识（单路为 `"main"`，多路为 `"repair_a"` / `"repair_b"` / `"consolidate"`）。
    candidate_id: str = "main"
    #: 评测遍次（1 基；`2+1` 仲裁为 3）。
    pass_index: int = 1
    #: 建议/绑定的模型档案编码。
    model_profile: str = ""
    #: 多候选演化算子提示。
    repair_operator: str = ""
    #: 生效的评测轨道枚举（用于区分 `REPAIR_VERIFY` / `CONSOLIDATION_VERIFY`）。
    eval_track: EvalTrack | None = None
    #: 本令牌关联的授权资料序号列表（仅作题目坐标提示，物理防泄露以 `max_as_of` 为准）。
    allowed_seqs: list[int] = Field(default_factory=list)
    #: 本令牌允许调用 `valkyrie-dataset` 客观背景/PDF 工具的精确物理时间锁天花板（东八区 ISO 8601）；无背景权限角色为 None。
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
            repair_operator=token.repair_operator,
            eval_track=eff_track,
            allowed_seqs=sorted({k.seq for k in token.keys}),
            max_as_of=max_as_of,
        )


class CurrentStepProgressInfo(BaseModel, frozen=True):
    """`0.1.x` 当前训练步双轨/子阶段状态与待派发活跃令牌摘要。"""

    #: 当前 1 基训练步号。
    step: int
    #: 本步继承的父代正式数字人版本号，首步为空。
    parent_generation_id: str | None
    #: 本步待产出的候选数字人版本号。
    candidate_generation_id: str
    #: 实时计算的本步主草稿沙箱目录路径。
    workspace_dir: str
    #: 轨道 A 当前子状态。
    track_a_status: TrackAStatus
    #: 轨道 B 当前子状态。
    track_b_status: TrackBStatus
    #: 当前处于 `ISSUED` 状态的活跃令牌列表。
    active_tokens: list[ActiveTokenInfo]
    #: `0.1.x` 步内子阶段状态。
    sub_phase: StepSubPhase = StepSubPhase.NORMAL
    #: 本步活跃候选标识列表。
    candidate_ids: list[str] = Field(default_factory=lambda: ["main"])
    #: 最终选定晋升的候选标识。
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

    #: 实验唯一标识。
    experiment_id: str
    #: 所属数字人整数 ID。
    avatar_id: int
    #: 绑定的冻结数据集标识。
    dataset_id: str
    #: 绑定的实验状态机系列版本号（`0.1.x`）。
    state_machine_version: str
    #: 绑定的实验驱动 Skill 三段式版本号。
    skill_version: str
    #: 当前实验生命周期状态。
    status: ExperimentStatus
    #: 冷启动热身截止步号。
    warmup_end_step: int
    #: 实验规划的最大步号。
    max_step: int
    #: 当前正在推进或停滞的 1 基步号。
    current_step: int
    #: 当前正式生效的数字人版本号。
    active_generation_id: str | None
    #: 连续前向盲测失利步数。
    consecutive_forward_failures: int
    #: 历史最佳有效回归均分。
    best_regression_score: float | None
    #: 当前连续跌破动态回归下界的步数。
    regression_breach_streak: int = 0
    #: 当前动态回归下界阈值。
    regression_dynamic_threshold: float | None = None
    #: 触发熔断停批时的原因说明。
    failure_reason: str | None
    #: 冻结的跨版本核心门禁与抽样超参。
    core_policy: CoreGatePolicySpec
    #: 冻结的 `0.1.x` 专属节点策略超参。
    v01_policy: V01StrategyPolicySpec
    #: 当前步已初始化后的状态进度，未初始化时为空。
    step_progress: CurrentStepProgressInfo | None
    #: 乐观锁修订版本号。
    revision: int
    #: 实验最近更新时间。
    updated_at: datetime

    @classmethod
    def from_entity(
        cls,
        entity: ExperimentEntity,
        ledger: ExperimentLedgerEntity,
        step_state: StepStateEntity | None = None,
        *,
        workspace_dir: str | None = None,
        sandbox_resolver: Callable[[ShardTokenEntity], tuple[str | None, str | None]] | None = None,
        max_as_of_resolver: Callable[[ShardTokenEntity], str | None] | None = None,
        regression_verdict: RegressionGateVerdictResult | None = None,
    ) -> Self:
        """从实验主实体、历史账本实体与可选当前步状态构造 `0.1.x` 状态详情 DTO。"""
        progress: CurrentStepProgressInfo | None = None
        if step_state is not None and workspace_dir is not None and sandbox_resolver is not None:
            progress = CurrentStepProgressInfo.from_entity(
                step_state,
                workspace_dir=workspace_dir,
                sandbox_resolver=sandbox_resolver,
                max_as_of_resolver=max_as_of_resolver,
            )
        v01_entity = V01StrategyPolicyEntity.from_config_dict(entity.strategy_config)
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
            consecutive_forward_failures=ledger.consecutive_forward_failures(entity.gate_policy),
            best_regression_score=ledger.best_regression_score(entity.gate_policy),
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
            core_policy=CoreGatePolicySpec.from_entity(entity.gate_policy),
            v01_policy=V01StrategyPolicySpec.from_entity(v01_entity),
            step_progress=progress,
            revision=entity.revision,
            updated_at=entity.updated_at,
        )


class ViolationResolutionDetail(BaseModel, frozen=True):
    """越界违规子代理核销与单分片重签或熔断处置结果 DTO。"""

    #: 强类型处置动作枚举。
    action: ViolationAction
    #: 处置后的实验生命周期状态。
    experiment_status: ExperimentStatus
    #: 处置后的乐观锁版本号。
    revision: int
    #: 单分片重跑时签发的替换令牌，熔断停批时为空。
    replacement_token: ActiveTokenInfo | None
    #: 记录的违规或熔断原因说明。
    reason: str


class StepGateDecisionDetail(BaseModel, frozen=True):
    """`0.1.x` 单步独立持久化门禁裁决结果 DTO。"""

    #: 被裁决的训练步号。
    step: int
    #: 门禁裁决结论枚举。
    decision: GateDecisionKind
    #: 裁决后的实验生命周期状态。
    experiment_status: ExperimentStatus
    #: 裁决后实验当前所处的步号。
    current_step: int
    #: 当前最新生效的正式数字人版本号。
    active_generation_id: str | None
    #: 正式晋升后的数字人只读 skill 目录路径，未晋升时为空。
    promoted_skill_dir: str | None
    #: 轨道 A 前向有效均分。
    forward_score: float | None
    #: 轨道 A 参与计分的有效题数。
    forward_effective_questions: int
    #: 轨道 B 历史回归有效均分。
    regression_score: float | None
    #: 轨道 B 参与计分的有效题数。
    regression_effective_questions: int
    #: 连续前向失利步数。
    consecutive_forward_failures: int
    #: 连续跌破动态回归下界步数。
    regression_breach_streak: int = 0
    #: 当前动态回归下界阈值。
    regression_dynamic_threshold: float | None = None
    #: 触发熔断、回补、整理或等待时的可读说明。
    reason: str | None
    #: 裁决后的实验乐观锁版本号。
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
