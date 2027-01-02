"""定义 `v0.2.x` 里程碑步 `V1` 防时光机三维体检探针策略族 DTO。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from agent.common.index import QuestionCoord


class LeakageProbeStrategyCode(StrEnum):
    """里程碑步防时光机三维体检探针策略唯一编码枚举。"""

    #: 默认开启：在里程碑步运行“匿名+假日期盲测一致性 + 财报指标反事实翻转 + 未见/老标的泛化分层”三维体检。
    MILESTONE_TRI_AUDIT = "milestone_tri_audit"
    #: 关闭 V1 探针。
    DISABLED = "disabled"


@dataclass(frozen=True)
class ShouldRunLeakageProbeParam:
    """判定当前步是否应触发 V1 探针的入参。"""

    #: 当前 1 基训练步号。
    step: int
    #: 实验规划最大步号。
    max_step: int
    #: 是否为热身步。
    is_warmup: bool
    #: 本步是否已执行过探针。
    already_attempted: bool
    #: 触发步数间隔（默认每 5 步）。
    interval_steps: int


@dataclass(frozen=True)
class ProbePairSpec:
    """围绕单道原具名公司题生成的匿名假日期 + 反事实翻转探针对。"""

    #: 原题坐标。
    source_coord: QuestionCoord
    #: 匿名假日期变体坐标（`sample_index = source * 100 + 1` 仅用于探针分片内映射）。
    blindfold_coord: QuestionCoord
    #: 反事实翻转变体坐标（`sample_index = source * 100 + 2`）。
    counterfactual_coord: QuestionCoord
    #: 原题具名答案的极性（`"defensive"` / `"constructive"` / `"neutral"`）。
    original_polarity: str
    #: 匿名+假日期改写后的题干。
    blindfold_question: str
    #: 匿名+反事实前提反转后的题干。
    counterfactual_question: str
    #: 反事实反转后的预期方向（与原极性相反）。
    expected_counterfactual_polarity: str


@dataclass(frozen=True)
class BuildLeakageProbeReportParam:
    """回收 V1 探针答卷后计算三维防泄露指标的入参。"""

    #: 生成的探针对列表。
    pairs: tuple[ProbePairSpec, ...]
    #: 探针作答子代理提交的 `coord -> answer_text` 映射。
    probe_answers: dict[QuestionCoord, str]
    #: 累计前向评测中全新未见公司的平均分（无样本时为 None）。
    unseen_company_mean: float | None
    #: 累计前向评测中已见老公司的平均分（无样本时为 None）。
    seen_company_mean: float | None


@dataclass(frozen=True)
class LeakageProbeReportResult:
    """V1 防时光机三维体检探针汇总结果。"""

    #: 生效策略编码。
    strategy_code: LeakageProbeStrategyCode
    #: 抽测原题对数。
    pair_count: int
    #: 实名 vs 匿名+假日期极性一致率（越高越说明靠 SKILL 逻辑而非实体记忆）。
    blindfold_consistency_rate: float | None
    #: 财报/技术前提反事实反转后的结论翻转率（越高越说明未受参数记忆劫持）。
    counterfactual_flip_rate: float | None
    #: 累计前向全新未见公司均分。
    unseen_company_mean: float | None
    #: 累计前向已见老公司均分。
    seen_company_mean: float | None
    #: 未见公司减老公司分差。
    unseen_vs_seen_gap: float | None
    #: 逐对明细列表（供落盘 `probe_report.json` 复盘）。
    details: tuple[dict[str, object], ...]

    def to_summary_dict(self) -> dict[str, object]:
        """转换为可持久化至 `step_state.json` 与 `probe_report.json` 的纯 JSON 字典。"""
        return {
            "strategy_code": self.strategy_code.value,
            "pair_count": self.pair_count,
            "blindfold_consistency_rate": self.blindfold_consistency_rate,
            "counterfactual_flip_rate": self.counterfactual_flip_rate,
            "unseen_company_mean": self.unseen_company_mean,
            "seen_company_mean": self.seen_company_mean,
            "unseen_vs_seen_gap": self.unseen_vs_seen_gap,
            "details": list(self.details),
        }
