"""定义 `0.1.x` 盲测评测节点群下 B2 回归抽题策略的编码枚举与窄入参/结果 DTO。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from agent.common.index import QuestionCoord
from agent.training.entity.regression_pool_entity import PoolQuestionRefEntity


class RegressionSelectorStrategyCode(StrEnum):
    """`0.1.x` 训后回归抽题策略唯一编码枚举。"""

    #: 最简全量不抽样（全池必考）。
    FULL_POOL_ALL = "full_pool_all"
    #: 旧版基线：仅从历史累积题池随机抽样（不含当步新题）。
    HISTORICAL_RANDOM_ONLY = "historical_random_only"
    #: 当步新题必考 + 历史累积池随机抽样。
    CURRENT_PLUS_RANDOM = "current_plus_random"
    #: 推荐默认：当步新题必考 + 被改动规则关联历史老题 + 全局随机老题。
    CURRENT_PLUS_IMPACTED_PLUS_RANDOM = "current_plus_impacted_plus_random"


@dataclass(frozen=True)
class SelectRegressionQuestionsParam:
    """回归抽题策略的窄业务入参。"""

    #: 实验标识（用于确定性随机种子）。
    experiment_id: str
    #: 当前 1 基训练步号。
    step: int
    #: 历史累积池中扣除当步豁免主题后的可用老题列表。
    eligible_history: tuple[PoolQuestionRefEntity, ...]
    #: 当前步新学资料对应的评测题目列表（用于检验当步吸收度）。
    current_step_questions: tuple[PoolQuestionRefEntity, ...]
    #: 本步发生变动的知识规则节点 ID 集合（用于反查受影响历史老题）。
    changed_rule_ids: frozenset[str]
    #: 抽样题数策略计算出的目标总题数。
    target_sample_size: int


@dataclass(frozen=True)
class RegressionSelectionResult:
    """回归抽题策略的确定性选体输出。"""

    #: 执行本次选体的策略编码。
    strategy_code: RegressionSelectorStrategyCode
    #: 最终有序去重后的回归测试题引用元组。
    selected: tuple[PoolQuestionRefEntity, ...]
    #: 其中来自当步新题的坐标集合。
    current_coords: tuple[QuestionCoord, ...]
    #: 其中因关联改动规则被靶向命中的老题坐标集合。
    impacted_coords: tuple[QuestionCoord, ...]
