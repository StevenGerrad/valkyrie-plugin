"""定义盲测答卷分片、独立判分分片、单步门禁裁决凭证与实验门禁历史账本实体。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from agent.common.enums import ScoringPointType
from agent.common.index import QuestionCoord
from agent.training.entity.experiment_entity import GatePolicyEntity


class PointVerdict(StrEnum):
    """独立裁判对单个结构化采分点的四档定性裁决枚举。"""

    #: 完整命中核心语义与限定条件。
    HIT = "hit"
    #: 大方向正确但遗漏重要前提或仅覆盖部分因果。
    PARTIAL = "partial"
    #: 遗漏要点或结论/归因相反。
    MISS = "miss"
    #: 原采分点依赖题面未给出的隐含背景而无法公正评判（从分母剔除）。
    UNSCORABLE = "unscorable"

    def score_weight(self) -> float | None:
        """返回该定性裁决对应的定量计分权重。

        :returns: `1.0`、`0.5`、`0.0`，不可评（`UNSCORABLE`）时返回 None。
        """
        if self == PointVerdict.HIT:
            return 1.0
        if self == PointVerdict.PARTIAL:
            return 0.5
        if self == PointVerdict.MISS:
            return 0.0
        return None


class GateDecisionKind(StrEnum):
    """单步独立持久化门禁的裁决结论类别枚举。"""

    #: 冷启动热身步候选版本直接晋升。
    PROMOTE_WARMUP = "PROMOTE_WARMUP"
    #: 常规双轨步均完结且达标，候选版本正式晋升。
    PROMOTE = "PROMOTE"
    #: 双轨均尚未完结，继续等待在途分片。
    WAIT_PENDING = "WAIT_PENDING"
    #: 已完结单轨预检未触发熔断，继续等待另一轨完结。
    WAIT_OTHER_TRACK = "WAIT_OTHER_TRACK"
    #: v0.1.x 已触发 R1 错题回补，等待回补及复测完成。
    WAIT_REPAIR = "WAIT_REPAIR"
    #: v0.1.x 已触发 S1 周期睡眠整理，等待整理及等价验收完成。
    WAIT_CONSOLIDATION = "WAIT_CONSOLIDATION"
    #: v0.2.x 已触发里程碑步 V1 防时光机三维体检探针，等待探针作答回收。
    WAIT_LEAKAGE_PROBE = "WAIT_LEAKAGE_PROBE"
    #: 训后历史回归跌破底线或超额回撤，短路熔断停批。
    HALT_REGRESSION = "HALT_REGRESSION"
    #: 前向盲测连续未达标步数触及上限，短路熔断停批。
    HALT_FORWARD_STREAK = "HALT_FORWARD_STREAK"
    #: 实验此前已处于不可逆终态。
    ALREADY_TERMINATED = "ALREADY_TERMINATED"

    def is_ledger_event(self) -> bool:
        """判断该门禁结论是否代表单步完结晋升或熔断停批的正式账本事件。

        :returns: 需要追加写入持久化 `ledger.jsonl` 时返回 True。
        """
        return self in (
            GateDecisionKind.PROMOTE_WARMUP,
            GateDecisionKind.PROMOTE,
            GateDecisionKind.HALT_REGRESSION,
            GateDecisionKind.HALT_FORWARD_STREAK,
        )


@dataclass(frozen=True)
class QuestionAnswerEntity:
    """作答子代理对单道盲测题提交的封存回答，实现 `QuestionIndex`。"""

    #: 全局唯一题目坐标。
    key: QuestionCoord
    #: 数字人给出的核心判断结论。
    answer: str
    #: 支撑结论的推理过程与条件依据。
    reasoning: str
    #: 数字人自报引用的规则小节或知识出处标签元组。
    cited_refs: tuple[str, ...]

    def get_question_coord(self) -> QuestionCoord:
        """读取题目全局唯一坐标。

        :returns: 题目坐标值对象。
        """
        return self.key


@dataclass(frozen=True)
class PredictionShardEntity:
    """单个作答分片提交并封存的答卷集合实体。"""

    #: 作答分片标识。
    shard_id: str
    #: 被测数字人版本号。
    target_generation_id: str
    #: 答卷封存时间。
    submitted_at: datetime
    #: 按题号顺序排列的单题答卷元组。
    answers: tuple[QuestionAnswerEntity, ...]
    #: 所属候选沙箱标识（单路时为 `"main"`）。
    candidate_id: str = "main"
    #: 评测遍次（1 基）。
    pass_index: int = 1
    #: 实际执行该作答分片的模型档案编码。
    model_profile: str = ""
    #: 原本请求执行的模型档案编码（发生额度兜底时保留原值）。
    requested_model_profile: str = ""
    #: 触发额度兜底时的结构化原因说明。
    fallback_reason: str | None = None


@dataclass(frozen=True)
class PointScoreEntity:
    """裁判子代理对单个结构化采分点的裁决记录。"""

    #: 题目内的 1 基采分点编号。
    point_index: int
    #: 采分点语义类别枚举。
    point_type: ScoringPointType
    #: 四档定性裁决枚举。
    verdict: PointVerdict
    #: 简短客观的裁决依据。
    rationale: str


@dataclass(frozen=True)
class QuestionScoreEntity:
    """裁判子代理对单道题目的完整判分记录，实现 `QuestionIndex`。"""

    #: 全局唯一题目坐标。
    key: QuestionCoord
    #: 覆盖本题全部采分点的逐点裁决元组。
    point_scores: tuple[PointScoreEntity, ...]
    #: 原题是否存在严重出题瑕疵（为真时从门禁统计分母剔除）。
    noise_flag: bool

    def get_question_coord(self) -> QuestionCoord:
        """读取题目全局唯一坐标。

        :returns: 题目坐标值对象。
        """
        return self.key

    def compute_score(self) -> float | None:
        """按 0.5 结论 + 0.5 有效理由均分规则实时计算本题定量得分。

        :returns: `[0.0, 1.0]` 之间的单题得分；噪声题或全部采分点均不可评时返回 None。
        """
        if self.noise_flag:
            return None
        concl_vals: list[float] = []
        reason_vals: list[float] = []
        for pt in self.point_scores:
            weight = pt.verdict.score_weight()
            if weight is None:
                continue
            if pt.point_type == ScoringPointType.CONCLUSION:
                concl_vals.append(weight)
            else:
                reason_vals.append(weight)
        if not concl_vals and not reason_vals:
            return None
        concl_mean = (
            sum(concl_vals) / len(concl_vals)
            if concl_vals
            else sum(reason_vals) / len(reason_vals)
        )
        if reason_vals:
            reason_mean = sum(reason_vals) / len(reason_vals)
            return 0.5 * concl_mean + 0.5 * reason_mean
        return concl_mean


@dataclass(frozen=True)
class ScoreShardEntity:
    """单个裁判分片提交的判分集合实体。"""

    #: 裁判分片标识。
    shard_id: str
    #: 被评判的数字人版本号。
    evaluated_generation_id: str
    #: 判分提交时间。
    submitted_at: datetime
    #: 本分片逐题判分结果元组。
    scores: tuple[QuestionScoreEntity, ...]
    #: 所属候选沙箱标识（单路时为 `"main"`）。
    candidate_id: str = "main"
    #: 对应被评答卷的评测遍次（1 基）。
    pass_index: int = 1
    #: 实际执行该裁判分片的模型档案编码。
    model_profile: str = ""
    #: 原本请求执行的裁判模型档案编码（发生额度兜底时保留原值）。
    requested_model_profile: str = ""
    #: 触发额度兜底时的结构化原因说明。
    fallback_reason: str | None = None


@dataclass(frozen=True)
class StepGateDecisionEntity:
    """单步独立门禁裁决的无冗余事实凭证实体（对应 `gate_decision.json` 与账本单行记录）。"""

    #: 被裁决的 1 基训练步号。
    step: int
    #: 门禁裁决结论枚举。
    decision: GateDecisionKind
    #: 关联的候选或晋升数字人版本号。
    generation_id: str | None
    #: 轨道 A 前向有效算术均分，热身或尚未完结时为空。
    forward_score: float | None
    #: 轨道 A 参与计分的有效题数。
    forward_effective_questions: int
    #: 轨道 B 历史回归有效算术均分，热身、无历史题或尚未完结时为空。
    regression_score: float | None
    #: 轨道 B 参与计分的有效题数。
    regression_effective_questions: int
    #: 触发熔断停批或等待时的原因说明，正式晋升时为空。
    reason: str | None
    #: 裁决生成时间。
    decided_at: datetime


@dataclass(frozen=True)
class ExperimentLedgerEntity:
    """由实验已完结步门禁记录组成的历史账本实体，按需实时计算连续失利与历史最佳回归基准。"""

    #: 按裁决先后顺序排列的正式账本条目元组。
    entries: tuple[StepGateDecisionEntity, ...] = ()

    def with_appended(self, entry: StepGateDecisionEntity) -> ExperimentLedgerEntity:
        """返回在账本末尾追加一条新门禁记录后的不可变新账本实例。

        :param entry: 待追加的单步门禁裁决记录。
        :returns: 追加后的账本实体。
        """
        return ExperimentLedgerEntity(entries=(*self.entries, entry))

    def consecutive_forward_failures(self, policy: GatePolicyEntity) -> int:
        """按门禁策略从历史账本实时重算当前连续低于前向合格线的有效步数。

        有效题数不足 `policy.min_effective_questions` 的微步保持连击计数不变。

        :param policy: 实验冻结的门禁超参。
        :returns: 当前连续前向失利步数。
        """
        streak = 0
        for item in self.entries:
            if (
                item.forward_score is None
                or item.forward_effective_questions < policy.min_effective_questions
            ):
                continue
            if item.forward_score >= policy.forward_pass_score:
                streak = 0
            else:
                streak += 1
        return streak

    def projected_forward_failures(
        self,
        policy: GatePolicyEntity,
        step_forward_score: float | None,
        step_effective_questions: int,
    ) -> int:
        """基于历史账本实时推演若合入当步前向成绩后的连续失利步数。

        :param policy: 实验冻结的门禁超参。
        :param step_forward_score: 当步前向有效均分。
        :param step_effective_questions: 当步前向有效计分题数。
        :returns: 推演后的连续前向失利步数。
        """
        base = self.consecutive_forward_failures(policy)
        if (
            step_forward_score is None
            or step_effective_questions < policy.min_effective_questions
        ):
            return base
        return 0 if step_forward_score >= policy.forward_pass_score else base + 1

    def completed_regression_steps(self, policy: GatePolicyEntity) -> int:
        """实时统计已正式晋升步中达到回归最小有效题数门槛的累计步数。

        :param policy: 实验冻结的门禁超参。
        :returns: 已完成有效历史回归判分的晋升步数量。
        """
        return sum(
            1
            for item in self.entries
            if item.decision == GateDecisionKind.PROMOTE
            and item.regression_score is not None
            and item.regression_effective_questions >= policy.min_regression_questions
        )

    def best_regression_score(self, policy: GatePolicyEntity) -> float | None:
        """从已正式晋升的有效回归步中实时计算历史最佳回归均分。

        :param policy: 实验冻结的门禁超参。
        :returns: 历史最高有效回归均分；尚无有效回归晋升步时返回 None。
        """
        scores = [
            item.regression_score
            for item in self.entries
            if item.decision == GateDecisionKind.PROMOTE
            and item.regression_score is not None
            and item.regression_effective_questions >= policy.min_regression_questions
        ]
        return max(scores) if scores else None
