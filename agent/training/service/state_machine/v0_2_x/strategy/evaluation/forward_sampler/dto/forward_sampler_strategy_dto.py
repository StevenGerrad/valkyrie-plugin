"""定义 `v0.2.x` 宏观步前向盲测分层聚簇抽样策略族 DTO。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from agent.common.index import QuestionCoord


class ForwardEvalSamplerStrategyCode(StrEnum):
    """宏观步前向盲测抽样策略唯一编码枚举。"""

    #: 默认推荐：优先抽取含全新未见标的的 seq 簇并均衡多空极性，同 seq 聚簇打包保精确时间锁。
    STRATIFIED_CLUSTERED_UNSEEN_FIRST = "stratified_clustered_unseen_first"
    #: 确定性种子均匀随机抽样。
    UNIFORM_RANDOM = "uniform_random"
    #: 不抽样，考核当步全部题目（适用于细粒度小步）。
    ALL_IN_STEP = "all_in_step"


@dataclass(frozen=True)
class ForwardCandidateQuestion:
    """宏观步内单道待选前向盲测题的轻量元信息。"""

    #: 题目全局坐标。
    coord: QuestionCoord
    #: 所属首要主题标签（公司名或通用主题）。
    topic_key: str
    #: 全部关联具名主体元组。
    related_topics: tuple[str, ...]
    #: 是否为防御/负向极性结论（用于均衡正负极性分布）。
    is_defensive: bool


@dataclass(frozen=True)
class SampleForwardQuestionsParam:
    """宏观步前向盲测抽样入参。"""

    #: 当步全量候选前向题元组。
    candidates: tuple[ForwardCandidateQuestion, ...]
    #: 目标抽取题数上限。
    target_sample_size: int
    #: 历史已见过的具名主体集合（用于识别全新未见公司）。
    seen_named_topics: frozenset[str] = field(default_factory=frozenset)
    #: 单分片最大题数（用于聚簇打包上限）。
    actor_shard_size: int = 8
    #: 确定性随机种子。
    seed: str = ""


@dataclass(frozen=True)
class SampleForwardQuestionsResult:
    """宏观步前向盲测抽样输出结果。"""

    #: 生效策略编码。
    strategy_code: ForwardEvalSamplerStrategyCode
    #: 选中的有序题目坐标元组。
    selected_coords: tuple[QuestionCoord, ...]
    #: 其中命中全新未见具名主体的题数。
    unseen_company_count: int
    #: 覆盖的不同 `seq` 桶数量。
    distinct_seq_count: int
