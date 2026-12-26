"""定义主代理训练管控服务的业务入参模型与无派生冗余输出 DTO。"""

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
    ExperimentEntity,
    ExperimentStatus,
    GatePolicyEntity,
    RegressionGateStrategyCode,
    RegressionSampleSizeStrategyCode,
    ShardTokenEntity,
    StepStateEntity,
    TrackAStatus,
    TrackBStatus,
    ViolationAction,
    WorkerRole,
)
from agent.training.service.gate_strategy.dto.regression_gate_strategy_dto import (
    RegressionGateVerdictResult,
)

type SlugIdentifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$")]
type SkillVersionText = Annotated[
    str, Field(pattern=r"^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$"),
]
type PositiveInt = Annotated[int, Field(strict=True, ge=1)]
type NonNegativeInt = Annotated[int, Field(strict=True, ge=0)]
type UnitIntervalFloat = Annotated[float, Field(ge=0.0, le=1.0)]


class GatePolicySpec(BaseModel, frozen=True):
    """在实验初始化入参与状态详情出参之间唯一复用的分片粒度与门禁超参模型。"""

    #: 作答子代理（A1/B2）单分片最大题数。
    actor_shard_size: Annotated[int, Field(strict=True, ge=1, le=30)] = 8
    #: 裁判子代理（A2/B3）单分片最大题数。
    judge_shard_size: Annotated[int, Field(strict=True, ge=1, le=20)] = 5
    #: 每步从历史累积回归题池抽取的最大题数。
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
    #: 训后历史回归相对基线允许的最大回撤幅度（供 ema_frozen_patience 与旧策略使用）。
    regression_max_drop: UnitIntervalFloat = 0.15
    #: 回归题池非特定公司通用题的滑动窗口容量上限。
    general_window_cap: Annotated[int, Field(strict=True, ge=1, le=500)] = 60
    #: 生效的训后历史回归退化门禁策略唯一编码。
    regression_gate_strategy: RegressionGateStrategyCode = (
        RegressionGateStrategyCode.GAUSSIAN_LCB_PATIENCE
    )
    #: 允许连续跌破动态回归控制下界的最大步数（达到即触发 FAILED_REGRESSION）。
    regression_patience: Annotated[int, Field(strict=True, ge=1, le=20)] = 3
    #: EWMA 稳态均值与方差更新的指数平滑系数。
    regression_ema_alpha: Annotated[float, Field(gt=0.0, le=1.0)] = 0.30
    #: 动态正态下控制界（mu - z * sigma）的标准差倍数 z。
    regression_z_multiplier: Annotated[float, Field(gt=0.0, le=5.0)] = 1.80
    #: 动态正态标准差的保底下限 sigma_floor。
    regression_sigma_floor: Annotated[float, Field(ge=0.005, le=0.50)] = 0.05
    #: 动态正态标准差的封顶上限 sigma_ceil。
    regression_sigma_ceil: Annotated[float, Field(ge=0.005, le=1.00)] = 0.10
    #: 生效的训后历史回归抽样题数动态策略唯一编码。
    regression_sample_size_strategy: RegressionSampleSizeStrategyCode = (
        RegressionSampleSizeStrategyCode.LOGARITHMIC_GROWTH
    )
    #: 对数增长抽样策略的起步样本基数（题池不足该值时自动取全池）。
    regression_base_sample_size: Annotated[int, Field(strict=True, ge=1, le=100)] = 12
    #: 对数增长抽样策略的自然对数斜率系数。
    regression_log_growth_factor: Annotated[float, Field(ge=0.0, le=50.0)] = 6.0
    #: Cochran 有限总体修正策略的无限总体目标样本量。
    regression_cochran_target_size: Annotated[int, Field(strict=True, ge=1, le=200)] = 36

    @model_validator(mode="after")
    def _validate_sigma_bounds(self) -> Self:
        """校验动态正态标准差封顶上限不小于保底下限。

        :returns: 校验通过的当前超参对象。
        :raises ValueError: `regression_sigma_ceil < regression_sigma_floor` 时抛出。
        """
        if self.regression_sigma_ceil < self.regression_sigma_floor:
            raise ValueError(
                f"regression_sigma_ceil ({self.regression_sigma_ceil}) "
                f"不能小于 regression_sigma_floor ({self.regression_sigma_floor})",
            )
        return self

    def to_entity(self) -> GatePolicyEntity:
        """转换为领域层不可变门禁策略值对象。

        :returns: 门禁策略领域实体。
        """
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
        """从领域门禁策略实体构造超参规格对象。

        :param entity: 门禁策略领域实体。
        :returns: 门禁超参模型。
        """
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


class InitExperimentParam(BaseModel, frozen=True):
    """创建滚动训练实验的业务配置入参（目标数字人与目标数据集由服务签名的 `Index` 显式关联），实现 `ExperimentIndex`。"""

    #: 新实验唯一标识。
    experiment_id: SlugIdentifier
    #: 显式绑定的实验驱动 Skill 三段式版本号（如 `v0.0.2`）。
    skill_version: SkillVersionText
    #: 冷启动热身截止步号（0 表示不设热身步）。
    warmup_end_step: NonNegativeInt = 1
    #: 本次实验规划推进的最大步号（为空时默认推进至冻结数据集总步数）。
    max_step: PositiveInt | None = None
    #: 实验冻结的分片粒度与门禁超参组合。
    gate_policy: GatePolicySpec = Field(default_factory=GatePolicySpec)

    def get_experiment_index(self) -> str:
        """读取新实验标识索引。

        :returns: 实验唯一 ID。
        """
        return self.experiment_id


class PrepareStepParam(BaseModel, frozen=True):
    """初始化当前训练步工作区并签发双轨初始令牌的入参模型。"""

    #: 乐观锁前置修订版本号。
    expected_revision: PositiveInt


class ReportViolationParam(BaseModel, frozen=True):
    """上报越界子代理审计结论的业务入参（目标违规令牌由服务签名的 `DispatchTokenIndex` 定位）。"""

    #: 乐观锁前置修订版本号。
    expected_revision: PositiveInt
    #: 审计脚本检测到的结构化越界违规原因。
    violation_reason: Annotated[str, Field(min_length=1, max_length=2000)]


class EvaluateStepGateParam(BaseModel, frozen=True):
    """触发当前训练步独立持久化门禁裁决的入参模型。"""

    #: 乐观锁前置修订版本号。
    expected_revision: PositiveInt


class ActiveTokenInfo(BaseModel, frozen=True):
    """交付主代理用于派发子代理与运行越界审计脚本的活跃令牌元数据，实现 `DispatchTokenIndex`。"""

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
    #: 实时解析出的该子代理唯一合法本地只读目录，裁判角色为空。
    allowed_read_dir: str | None
    #: 实时解析出的该子代理唯一合法本地写入目录，非 B1 训练角色为空。
    allowed_write_dir: str | None

    def get_dispatch_token_index(self) -> str:
        """读取派工令牌标识。

        :returns: 令牌字符串。
        """
        return self.dispatch_token

    @classmethod
    def from_entity(
        cls,
        token: ShardTokenEntity,
        *,
        allowed_read_dir: str | None,
        allowed_write_dir: str | None,
    ) -> Self:
        """结合实时解析出的沙箱目录，将领域令牌实体投影为主代理派工 DTO。

        :param token: 分片令牌领域实体。
        :param allowed_read_dir: 实时计算的只读目录路径。
        :param allowed_write_dir: 实时计算的写入目录路径。
        :returns: 活跃令牌输出 DTO。
        """
        return cls(
            dispatch_token=token.token,
            role=token.role,
            shard_id=token.shard_id,
            attempt=token.attempt,
            target_generation_id=token.target_generation_id,
            allowed_read_dir=allowed_read_dir,
            allowed_write_dir=allowed_write_dir,
        )


class CurrentStepProgressInfo(BaseModel, frozen=True):
    """当前已初始化训练步的无冗余双轨状态与待派发活跃令牌摘要。"""

    #: 当前 1 基训练步号。
    step: int
    #: 本步继承的父代正式数字人版本号，首步为空。
    parent_generation_id: str | None
    #: 本步待产出的候选数字人版本号。
    candidate_generation_id: str
    #: 实时计算的本步 B1 草稿沙箱目录路径。
    workspace_dir: str
    #: 轨道 A 当前子状态。
    track_a_status: TrackAStatus
    #: 轨道 B 当前子状态。
    track_b_status: TrackBStatus
    #: 当前处于 `ISSUED` 状态、等待子代理消费的活跃令牌列表。
    active_tokens: list[ActiveTokenInfo]

    @classmethod
    def from_entity(
        cls,
        step_state: StepStateEntity,
        *,
        workspace_dir: str,
        sandbox_resolver: Callable[[ShardTokenEntity], tuple[str | None, str | None]],
    ) -> Self:
        """从单步状态实体与沙箱路径解析器构造当前步进度 DTO。

        :param step_state: 单步状态实体。
        :param workspace_dir: 实时计算的本步草稿沙箱目录路径。
        :param sandbox_resolver: 按令牌角色与代际实时解析 `(allowed_read_dir, allowed_write_dir)` 的函数。
        :returns: 当前步进度输出 DTO。
        """
        active_items: list[ActiveTokenInfo] = []
        for tok in step_state.list_issued_tokens():
            r_dir, w_dir = sandbox_resolver(tok)
            active_items.append(
                ActiveTokenInfo.from_entity(
                    tok, allowed_read_dir=r_dir, allowed_write_dir=w_dir,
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
        )


class ExperimentStatusDetail(BaseModel, frozen=True):
    """交付主代理的实验全局状态、账本实时聚合指标与当前步双轨进度详情。"""

    #: 实验唯一标识。
    experiment_id: str
    #: 所属数字人整数 ID。
    avatar_id: int
    #: 绑定的冻结数据集标识。
    dataset_id: str
    #: 绑定的实验状态机系列版本号（如 `0.0.x`）。
    state_machine_version: str
    #: 绑定的实验驱动 Skill 三段式版本号（如 `v0.0.2`）。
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
    #: 由实验账本实时计算出的当前连续前向盲测失利步数。
    consecutive_forward_failures: int
    #: 由实验账本实时计算出的历史最佳有效回归均分。
    best_regression_score: float | None
    #: 由当前回归门禁策略实时重放账本计算的连续破界步数。
    regression_breach_streak: int = 0
    #: 由当前回归门禁策略实时重放账本计算的当前动态回归下界阈值。
    regression_dynamic_threshold: float | None = None
    #: 触发熔断停批时的原因说明。
    failure_reason: str | None
    #: 冻结的门禁与分片超参。
    gate_policy: GatePolicySpec
    #: 当前步已调用 `prepare_step` 初始化后的双轨状态，未初始化时为空。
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
        regression_verdict: RegressionGateVerdictResult | None = None,
    ) -> Self:
        """从实验主实体、历史账本实体及可选的当前步状态实体构造状态详情 DTO。

        :param entity: 实验主实体。
        :param ledger: 实验门禁历史账本实体。
        :param step_state: 当前步状态实体；未初始化时为空。
        :param workspace_dir: 当前步草稿沙箱路径；`step_state` 非空时提供。
        :param sandbox_resolver: 令牌沙箱路径解析函数；`step_state` 非空时提供。
        :param regression_verdict: 由回归门禁策略实时计算的统计快照结果。
        :returns: 实验状态详情 DTO。
        """
        progress: CurrentStepProgressInfo | None = None
        if step_state is not None and workspace_dir is not None and sandbox_resolver is not None:
            progress = CurrentStepProgressInfo.from_entity(
                step_state,
                workspace_dir=workspace_dir,
                sandbox_resolver=sandbox_resolver,
            )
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
            gate_policy=GatePolicySpec.from_entity(entity.gate_policy),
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
    """单步独立持久化门禁裁决结果 DTO。"""

    #: 被裁决的训练步号。
    step: int
    #: 门禁裁决结论枚举。
    decision: GateDecisionKind
    #: 裁决后的实验生命周期状态。
    experiment_status: ExperimentStatus
    #: 裁决后实验当前所处的步号（正式晋升且未完结时已推进至下一步）。
    current_step: int
    #: 当前最新生效的正式数字人版本号。
    active_generation_id: str | None
    #: 正式晋升后的数字人只读 skill 目录路径，未发生晋升时为空。
    promoted_skill_dir: str | None
    #: 轨道 A 前向有效均分。
    forward_score: float | None
    #: 轨道 A 参与计分的有效题数。
    forward_effective_questions: int
    #: 轨道 B 历史回归有效均分。
    regression_score: float | None
    #: 轨道 B 参与计分的有效题数。
    regression_effective_questions: int
    #: 裁决后由账本实时计算的连续前向失利步数。
    consecutive_forward_failures: int
    #: 裁决后由回归门禁策略实时计算的连续跌破动态回归下界步数。
    regression_breach_streak: int = 0
    #: 本次裁决时回归门禁策略实时计算出的动态回归下界阈值。
    regression_dynamic_threshold: float | None = None
    #: 触发熔断或等待时的说明。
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
        """从单步门禁裁决实体、更新后的实验主实体与历史账本构造裁决详情 DTO。

        :param gate: 单步门禁裁决实体。
        :param experiment: 门禁执行后的实验主实体。
        :param ledger: 最新门禁历史账本实体。
        :param promoted_skill_dir: 本次晋升的正式 skill 目录路径，未晋升时为空。
        :param regression_verdict: 回归门禁策略实时计算出的裁决与统计快照。
        :returns: 门禁裁决详情 DTO。
        """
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
