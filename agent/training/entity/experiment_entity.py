"""定义滚动训练实验状态、评测轨道、门禁超参、单步无冗余状态与一次性派工令牌领域实体。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
import re
import secrets
from typing import Any

from agent.common.index import QuestionCoord

_SKILL_VERSION_RE = re.compile(r"^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def parse_skill_version(skill_version: str) -> tuple[int, int, int]:
    """解析并校验三段式实验驱动 Skill 版本号（如 `v0.0.2`）。

    :param skill_version: 三段式版本字符串。
    :returns: `(major, minor, patch)` 整数三元组。
    :raises ValueError: 版本字符串不符合 `vX.Y.Z` 规范。
    """
    match = _SKILL_VERSION_RE.fullmatch(skill_version)
    if match is None:
        raise ValueError(f"非法的三段式 skill_version：{skill_version}（应为 vX.Y.Z）")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def skill_version_dir_parts(skill_version: str) -> tuple[str, str, str]:
    """将三段式版本号映射为不含点号的下划线三级目录段（如 `v0.0.2 -> ('v0', 'v0_0', 'v0_0_2')`）。

    :param skill_version: 三段式版本字符串。
    :returns: `(vX, vX_Y, vX_Y_Z)` 目录名三元组。
    """
    maj, minor, patch = parse_skill_version(skill_version)
    return f"v{maj}", f"v{maj}_{minor}", f"v{maj}_{minor}_{patch}"


class ExperimentStatus(StrEnum):
    """训练实验生命周期状态枚举。"""

    #: 冷启动热身训练阶段。
    WARMUP = "WARMUP"
    #: 常规双轨并发滚动阶段。
    RUNNING = "RUNNING"
    #: 已完成全部目标步数的正常终态。
    COMPLETED = "COMPLETED"
    #: 训后历史回归未达标触发的熔断终态。
    FAILED_REGRESSION = "FAILED_REGRESSION"
    #: 前向未见新题连续多步未达标触发的熔断终态。
    FAILED_FORWARD_STREAK = "FAILED_FORWARD_STREAK"
    #: 同一子代理分片连续二次越界触发的熔断终态。
    ABORTED_VIOLATION = "ABORTED_VIOLATION"

    def is_terminal(self) -> bool:
        """判断当前实验是否已进入不可逆终态。

        :returns: 处于完结或任一熔断终态时返回 True。
        """
        return self in (
            ExperimentStatus.COMPLETED,
            ExperimentStatus.FAILED_REGRESSION,
            ExperimentStatus.FAILED_FORWARD_STREAK,
            ExperimentStatus.ABORTED_VIOLATION,
        )


class EvalTrack(StrEnum):
    """单步双轨及回补/整理验收评测轨道枚举。"""

    #: 轨道 A：旧版数字人对当步未见新题的前向盲测。
    FORWARD = "forward"
    #: 轨道 B：当步全新候选数字人对历史累积题池的回归盲测。
    REGRESSION = "regression"
    #: 回补验证轨：R1 回补候选在历史错题与守门好题上的复测。
    REPAIR_VERIFY = "repair_verify"
    #: 整理验收轨：S1 周期整理候选在关联老题上的等价性验收。
    CONSOLIDATION_VERIFY = "consolidation_verify"
    #: v0.2.x 防时光机三维体检探针轨（盲测假日期对照 + 财报指标反事实翻转）。
    LEAKAGE_PROBE = "leakage_probe"


class StepSubPhase(StrEnum):
    """v0.1.x / v0.2.x 单步内部子阶段流转枚举。"""

    #: 常规双轨执行阶段（A1/A2 ∥ B1/B2/B3）。
    NORMAL = "NORMAL"
    #: 正在执行 R1 错题回补（单路或双路并发）。
    REPAIRING = "REPAIRING"
    #: 正在执行 R1 回补候选的复测与判分（REPAIR_VERIFY）。
    REPAIR_VERIFYING = "REPAIR_VERIFYING"
    #: 正在执行 S1 周期睡眠整理。
    CONSOLIDATING = "CONSOLIDATING"
    #: 正在执行 S1 整理候选的等价性验收（CONSOLIDATION_VERIFY）。
    CONSOLIDATION_VERIFYING = "CONSOLIDATION_VERIFYING"
    #: 正在执行 v0.2.x 里程碑步 V1 防时光机三维体检探针（LEAKAGE_PROBE）。
    LEAKAGE_PROBING = "LEAKAGE_PROBING"


class TrackAStatus(StrEnum):
    """单步内轨道 A（前向未见盲测线）的子状态。"""

    #: 热身步无需执行前向盲测。
    SKIPPED_WARMUP = "SKIPPED_WARMUP"
    #: 正在由 A1 分片盲答新步题目。
    FORWARD_TESTING = "FORWARD_TESTING"
    #: 正在由 A2 分片对已封存答卷独立判分。
    FORWARD_SCORING = "FORWARD_SCORING"
    #: 本步轨道 A 判分已全部落盘。
    DONE = "DONE"


class TrackBStatus(StrEnum):
    """单步内轨道 B（增量训练与训后历史回归线）的子状态。"""

    #: 正在由 B1 在 workspace 沙箱内增量构建候选数字人。
    TRAINING = "TRAINING"
    #: 热身步 B1 已封存候选快照，等待门禁晋升。
    WARMUP_READY = "WARMUP_READY"
    #: 正在由 B2 分片只读全新候选版本盲答历史回归题。
    REGRESSION_TESTING = "REGRESSION_TESTING"
    #: 正在由 B3 分片对回归答卷独立判分。
    REGRESSION_SCORING = "REGRESSION_SCORING"
    #: 本步轨道 B 回归判分已全部落盘。
    DONE = "DONE"


class WorkerRole(StrEnum):
    """上下文隔离的子代理执行槽位枚举（含 v0.1.x 新增 R1 回补与 S1 整理角色）。"""

    #: 轨道 A 前向新题盲测作答者。
    A1_FORWARD_ACTOR = "A1_FORWARD_ACTOR"
    #: 轨道 A 前向新题独立判分者。
    A2_FORWARD_JUDGE = "A2_FORWARD_JUDGE"
    #: 轨道 B 异构只读知识提炼者（v0.1.1+ 多路提炼，零写树权限）。
    B1_EXTRACTOR = "B1_EXTRACTOR"
    #: 轨道 B 数字人增量训练者（单架构师统稿与写树）。
    B1_TRAINER = "B1_TRAINER"
    #: 轨道 B 训后历史回归盲测作答者。
    B2_REGRESSION_ACTOR = "B2_REGRESSION_ACTOR"
    #: 轨道 B 训后历史回归独立判分者。
    B3_REGRESSION_JUDGE = "B3_REGRESSION_JUDGE"
    #: 错题回补迭代者（仅基于已学历史错题与守门好题修补候选知识）。
    R1_REPAIRER = "R1_REPAIRER"
    #: 周期睡眠整理者（脱离新视频对已晋升知识树执行合并瘦身与重整）。
    S1_CONSOLIDATOR = "S1_CONSOLIDATOR"

    def eval_track(self) -> EvalTrack:
        """返回作答或裁判角色所属的默认评测轨道。

        :returns: 对应的评测轨道枚举。
        :raises ValueError: 对训练/回补/整理写角色调用时抛出。
        """
        if self in (WorkerRole.A1_FORWARD_ACTOR, WorkerRole.A2_FORWARD_JUDGE):
            return EvalTrack.FORWARD
        if self in (WorkerRole.B2_REGRESSION_ACTOR, WorkerRole.B3_REGRESSION_JUDGE):
            return EvalTrack.REGRESSION
        raise ValueError(f"角色 {self} 不属于盲测/判分轨道")


class TokenStatus(StrEnum):
    """一次性派工令牌状态枚举。"""

    #: 已签发待子代理消费。
    ISSUED = "ISSUED"
    #: 子代理已成功提交产物并核销。
    CONSUMED = "CONSUMED"
    #: 因越界违规或上游重跑被吊销作废。
    REVOKED = "REVOKED"


class ViolationAction(StrEnum):
    """子代理越界违规后的确定性处置结果枚举。"""

    #: 单分片首次越界：清理污染并签发 attempt=2 替换令牌重跑该分片。
    RETRY_SHARD = "RETRY_SHARD"
    #: 同一分片二次越界：立即熔断终止整场实验。
    ABORTED_EXPERIMENT = "ABORTED_EXPERIMENT"


class RegressionGateStrategyCode(StrEnum):
    """训后历史回归退化门禁策略唯一编码枚举。"""

    #: 【已弃用】单向历史最高分峰值棘轮单步熔断策略（仅保留用于 v0.0.1/v0.0.2 历史复现）。
    LEGACY_MAX_DROP = "legacy_max_drop"
    #: 指数滑动均值 + 告警期基线冻结 + 连续耐心轮数熔断策略。
    EMA_FROZEN_PATIENCE = "ema_frozen_patience"
    #: 动态正态分布下控制界（EWMA 均值与标准差）+ 告警期基线冻结 + 连续耐心轮数熔断策略。
    GAUSSIAN_LCB_PATIENCE = "gaussian_lcb_patience"


class RegressionSampleSizeStrategyCode(StrEnum):
    """训后历史回归抽样题数动态计算策略唯一编码枚举。"""

    #: 最简全量基线策略：不抽样，直接取全部可用题池。
    ALL_POOL = "all_pool"
    #: 【已弃用】固定常数抽样上限策略（仅保留用于 v0.0.1~v0.0.3 历史实验复现）。
    FIXED_CAP = "fixed_cap"
    #: 无人工上限的对数增长抽样策略（随可用题池扩大按自然对数平缓爬升）。
    LOGARITHMIC_GROWTH = "logarithmic_growth"
    #: Cochran 有限总体统计抽样误差修正策略。
    COCHRAN_FPC = "cochran_fpc"


@dataclass(frozen=True)
class GatePolicyEntity:
    """实验创建时冻结的跨版本核心分片粒度、门禁与回归抽样超参。"""

    #: 作答子代理（A1/B2）单分片最大题数。
    actor_shard_size: int
    #: 裁判子代理（A2/B3）单分片最大题数（控制单次返回体不超平台内联上限）。
    judge_shard_size: int
    #: 每步从历史累积回归题池抽取的最大题数。
    regression_sample_size: int
    #: 计入前向失利连击所需的单步最少有效可评题数。
    min_effective_questions: int
    #: 启动历史回归底线判定所需的最少有效回归题数。
    min_regression_questions: int
    #: 启用历史回归相对退化控制界判定前需累积的已通过回归步数。
    regression_drop_warmup_steps: int
    #: 单步前向新题盲测合格分数线（0~1）。
    forward_pass_score: float = 0.10
    #: 允许连续低于前向合格线的最大步数（达到即触发 FAILED_FORWARD_STREAK）。
    max_forward_fail_streak: int = 3
    #: 训后历史回归测试的绝对最低合格分数线（单步跌穿即触发 FAILED_REGRESSION）。
    regression_min_score: float = 0.20
    #: 训后历史回归相对基线允许的最大回撤幅度（供 ema_frozen_patience 与旧策略使用）。
    regression_max_drop: float = 0.15
    #: 回归题池非特定公司通用题的滑动窗口容量上限。
    general_window_cap: int = 60
    #: 生效的训后历史回归退化门禁策略唯一编码。
    regression_gate_strategy: RegressionGateStrategyCode = (
        RegressionGateStrategyCode.GAUSSIAN_LCB_PATIENCE
    )
    #: 允许连续跌破动态回归控制下界的最大步数（达到即触发 FAILED_REGRESSION）。
    regression_patience: int = 3
    #: EWMA 稳态均值与方差更新的指数平滑系数（0 < alpha <= 1）。
    regression_ema_alpha: float = 0.30
    #: 动态正态下控制界（mu - z * sigma）的标准差倍数 z。
    regression_z_multiplier: float = 1.80
    #: 动态正态标准差的保底下限 sigma_floor，防止初期连续同分锁死容差带。
    regression_sigma_floor: float = 0.05
    #: 动态正态标准差的封顶上限 sigma_ceil，防止受控态单步大幅波动将下控制界撑得过松。
    regression_sigma_ceil: float = 0.10
    #: 生效的训后历史回归抽样题数策略唯一编码。
    regression_sample_size_strategy: RegressionSampleSizeStrategyCode = (
        RegressionSampleSizeStrategyCode.LOGARITHMIC_GROWTH
    )
    #: 对数增长抽样策略的起步样本基数（可用题池不足该值时自动取全池）。
    regression_base_sample_size: int = 12
    #: 对数增长抽样策略的自然对数斜率系数。
    regression_log_growth_factor: float = 6.0
    #: Cochran 有限总体修正策略的无限总体目标样本量。
    regression_cochran_target_size: int = 36


@dataclass
class ExperimentEntity:
    """单次滚动训练实验的无冗余主状态聚合根，实现 `AvatarIndex`、`DatasetIndex` 与 `ExperimentIndex`。"""

    #: 实验唯一标识。
    experiment_id: str
    #: 所属数字人整数 ID（目录名通过 `AvatarReadService` 统一解析，不在此冗余存储）。
    avatar_id: int
    #: 绑定的冻结数据集标识。
    dataset_id: str
    #: 绑定的实验状态机系列版本号（如 `0.0.x`）。
    state_machine_version: str
    #: 绑定的实验驱动 Skill 三段式版本号（如 `v0.0.2`）。
    skill_version: str
    #: 当前实验生命周期状态。
    status: ExperimentStatus
    #: 冷启动热身截止步号（0 表示不设热身步）。
    warmup_end_step: int
    #: 本次实验规划推进的最大步号。
    max_step: int
    #: 当前正在执行或停滞的 1 基步号。
    current_step: int
    #: 当前已正式晋升的数字人快照版本号，首版晋升前为空。
    active_generation_id: str | None
    #: 触发熔断终止时的结构化原因说明，正常运行时为空。
    failure_reason: str | None
    #: 冻结的分片与门禁超参。
    gate_policy: GatePolicyEntity
    #: 单调递增的状态修订版本号（乐观锁）。
    revision: int
    #: 实验创建时间。
    created_at: datetime
    #: 最近一次状态更新时间。
    updated_at: datetime
    #: 版本专属策略扩展配置字典（0.0.x 为空，0.1.x 及未来版本按自身类型解析）。
    strategy_config: dict[str, Any] = field(default_factory=dict)
    #: 跨厂商额度熔断冷却表（`profile_code -> 冷却截止 ISO 时间或 "permanent"`）。
    exhausted_profiles: dict[str, str] = field(default_factory=dict)
    #: v0.2.x 博主专属版本化教授蓝图三段式版本号（如 `v0.2.0`；旧版 `0.0.x`/`0.1.x` 为空）。
    avatar_blueprint_version: str | None = None

    def active_exhausted_profiles(self, now: datetime) -> frozenset[str]:
        """实时过滤出当前仍处于额度熔断冷却期内的模型档案集合。

        :param now: 当前 UTC 时间戳。
        :returns: 仍处于冷却期的模型档案编码集合。
        """
        active: set[str] = set()
        for prof, until_raw in self.exhausted_profiles.items():
            if not prof:
                continue
            if until_raw == "permanent":
                active.add(prof)
                continue
            try:
                until_dt = datetime.fromisoformat(until_raw)
                if until_dt > now:
                    active.add(prof)
            except ValueError:
                active.add(prof)
        return frozenset(active)

    def get_avatar_index(self) -> int:
        """读取所属数字人的整数标识。

        :returns: 数字人 ID。
        """
        return self.avatar_id

    def get_experiment_index(self) -> str:
        """读取实验唯一标识。

        :returns: 实验 ID。
        """
        return self.experiment_id

    def get_dataset_index(self) -> str:
        """读取绑定的冻结数据集标识。

        :returns: 数据集 ID。
        """
        return self.dataset_id

    def is_warmup_step(self, step: int) -> bool:
        """实时判断指定步号是否处于冷启动热身区间。

        :param step: 1 基训练步号。
        :returns: `step <= warmup_end_step` 时返回 True。
        """
        return step <= self.warmup_end_step


@dataclass
class ShardTokenEntity:
    """绑定到具体步、角色槽位、分片题集与目标数字人版本的一次性派工令牌实体（零宿主机路径耦合）。"""

    #: 随机生成的一次性令牌字符串。
    token: str
    #: 授权执行的子代理角色槽位。
    role: WorkerRole
    #: 所属分片标识（如 `fwd_a_01`、`fwd_a_01_j01`、`train`）。
    shard_id: str
    #: 当前分片的尝试次数（首次为 1，越界重签为 2）。
    attempt: int
    #: 令牌当前状态。
    status: TokenStatus
    #: 该分片负责处理的有序题目坐标元组（B1 训练角色为空元组）。
    keys: tuple[QuestionCoord, ...]
    #: 本分片针对的数字人版本号（被测旧版本、无基线 `v0000` 或待产出的候选版本）。
    target_generation_id: str
    #: 令牌签发时间。
    issued_at: datetime
    #: 令牌消费核销时间，未核销时为空。
    consumed_at: datetime | None = None
    #: 令牌因越界或熔断被吊销时的原因记录。
    violation_reason: str | None = None
    #: 所属候选沙箱标识（单路时为 `"main"`，多候选并发时为 `"cand_a"` / `"cand_b"` / `"consolidate"` 等）。
    candidate_id: str = "main"
    #: 同一分片的重复评测遍次（1 基；`2+1` 仲裁补签时为 3）。
    pass_index: int = 1
    #: 建议/绑定的实际执行模型档案编码（如 `deepseek_v4_1_1214_flash_thinking`）。
    model_profile: str = ""
    #: 原本请求执行的模型档案编码（未发生额度兜底时与 `model_profile` 一致）。
    requested_model_profile: str = ""
    #: 若触发了额度耗尽自动兜底，记录结构化切换原因。
    fallback_reason: str | None = None
    #: 多候选回补时的算子提示（如 `"refine_exception"` / `"generalize_merge"`）。
    repair_operator: str = ""
    #: 可选覆盖的评测轨道（供 `REPAIR_VERIFY` / `CONSOLIDATION_VERIFY` / `LEAKAGE_PROBE` 复用作答令牌机制）。
    eval_track_override: EvalTrack | None = None
    #: v0.2.x 宏观步分片 `B1_EXTRACTOR` 绑定的资料单元 `seq` 子集元组（为空时读取当步全量单元）。
    unit_seqs: tuple[int, ...] = ()

    def effective_eval_track(self) -> EvalTrack:
        """返回本令牌生效的评测轨道（优先使用覆盖轨道，否则按角色默认推导）。"""
        if self.eval_track_override is not None:
            return self.eval_track_override
        return self.role.eval_track()

    def get_dispatch_token_index(self) -> str:
        """读取派工令牌标识。

        :returns: 令牌字符串。
        """
        return self.token

    def get_generation_index(self) -> str:
        """读取本令牌关联的目标数字人版本标识。

        :returns: 目标版本号。
        """
        return self.target_generation_id

    @staticmethod
    def mint_token(role: WorkerRole, step: int, shard_id: str, attempt: int) -> str:
        """生成可读槽位前缀加密码学随机后缀的一次性派工令牌字符串。

        :param role: 子代理角色槽位。
        :param step: 1 基训练步号。
        :param shard_id: 分片标识。
        :param attempt: 当前分片尝试次数。
        :returns: 唯一令牌字符串。
        """
        prefix_map: dict[WorkerRole, str] = {
            WorkerRole.A1_FORWARD_ACTOR: "a1",
            WorkerRole.A2_FORWARD_JUDGE: "a2",
            WorkerRole.B1_EXTRACTOR: "b1e",
            WorkerRole.B1_TRAINER: "b1",
            WorkerRole.B2_REGRESSION_ACTOR: "b2",
            WorkerRole.B3_REGRESSION_JUDGE: "b3",
            WorkerRole.R1_REPAIRER: "r1",
            WorkerRole.S1_CONSOLIDATOR: "s1",
        }
        return f"tk_{prefix_map[role]}_s{step:04d}_{shard_id}_try{attempt}_{secrets.token_hex(6)}"


@dataclass
class StepStateEntity:
    """单步双轨分片执行过程的无派生冗余持久化实体（分片清单统一由 `tokens` 实时投影）。"""

    #: 1 基训练步号。
    step: int
    #: 本步继承的父代正式数字人版本号，首步为空。
    parent_generation_id: str | None
    #: 本步待产出的候选数字人版本号（如 `v0002`）。
    candidate_generation_id: str
    #: 轨道 A 当前子状态。
    track_a_status: TrackAStatus
    #: 轨道 B 当前子状态。
    track_b_status: TrackBStatus
    #: 本步签发过的全部令牌映射（`token -> ShardTokenEntity`）。
    tokens: dict[str, ShardTokenEntity]
    #: 本步状态初始化时间。
    created_at: datetime
    #: v0.1.x 步内子阶段状态（常规 / 回补 / 回补验证 / 整理 / 整理验收）。
    sub_phase: StepSubPhase = StepSubPhase.NORMAL
    #: 本步活跃候选沙箱标识元组（单路为 `("main",)`，双路回补为 `("cand_a", "cand_b")` 等）。
    candidate_ids: tuple[str, ...] = ("main",)
    #: 经单路或帕累托择优后最终选定用于晋升的候选标识。
    selected_candidate_id: str = "main"
    #: 本步是否已执行过一次 R1 错题回补（防止无限循环回补）。
    repair_attempted: bool = False
    #: 本步是否已执行过一次 S1 周期整理（防止重复整理）。
    consolidation_attempted: bool = False
    #: R1 回补包锁定的历史错题坐标元组。
    repair_failed_coords: tuple[QuestionCoord, ...] = ()
    #: R1 回补包锁定的同轨守门好题坐标元组。
    repair_anchor_coords: tuple[QuestionCoord, ...] = ()
    #: S1 周期整理等价性验收锁定的抽样老题坐标元组。
    consolidation_verify_coords: tuple[QuestionCoord, ...] = ()
    #: B1_EXTRACTOR 多路只读提炼笔记映射（`shard_id -> 结构化提炼字典`）。
    extraction_notes: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: v0.2.x 本步是否已执行过 V1 防时光机三维体检探针。
    leakage_probe_attempted: bool = False
    #: v0.2.x 本步 V1 防时光机三维体检探针汇总报告字典（未触发时为空）。
    leakage_probe_report: dict[str, Any] | None = None

    def list_issued_tokens(self) -> list[ShardTokenEntity]:
        """筛选当前仍处于待执行（`ISSUED`）状态的全部活跃令牌。

        :returns: 按签发顺序排列的待消费令牌列表。
        """
        return [t for t in self.tokens.values() if t.status == TokenStatus.ISSUED]

    def has_issued_tokens(self, *roles: WorkerRole) -> bool:
        """判断指定角色集合中是否仍存在尚未消费的 `ISSUED` 令牌。

        :param roles: 待检查的一个或多个子代理角色。
        :returns: 存在至少一个匹配令牌时返回 True。
        """
        role_set = set(roles)
        return any(
            t.status == TokenStatus.ISSUED and t.role in role_set
            for t in self.tokens.values()
        )

    def active_shard_ids(self, role: WorkerRole) -> list[str]:
        """按签发顺序实时提取指定角色下未被吊销（`ISSUED` 或 `CONSUMED`）的有效分片 ID 列表。

        :param role: 目标子代理角色。
        :returns: 去重保序的有效分片 ID 列表。
        """
        seen: dict[str, None] = {}
        for tok in self.tokens.values():
            if tok.role == role and tok.status != TokenStatus.REVOKED:
                seen[tok.shard_id] = None
        return list(seen.keys())


@dataclass(frozen=True)
class TokenExecutionContext:
    """通过一次性令牌反查出的所属实验、单步状态与令牌本身的三元组上下文。"""

    #: 令牌所属实验主实体。
    experiment: ExperimentEntity
    #: 令牌所属当前步状态实体。
    step_state: StepStateEntity
    #: 匹配到的令牌实体。
    token: ShardTokenEntity
