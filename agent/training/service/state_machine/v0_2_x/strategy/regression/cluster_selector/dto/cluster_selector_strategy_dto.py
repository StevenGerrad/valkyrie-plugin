"""定义 `v0.2.x` 同 `seq` 聚簇回归选体策略族 DTO（在 100% 保持精确时间戳隔离前提下压降分片数）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from agent.common.index import QuestionCoord
from agent.training.entity.regression_pool_entity import PoolQuestionRefEntity


class ClusteredRegressionSelectorStrategyCode(StrEnum):
    """回归抽题聚簇策略唯一编码枚举。"""

    #: 默认推荐：三槽（当步已测 + 受改规则影响老题 + 历史随机老题）按相同 `seq` 聚簇打包，压降 65%+ 碎分片。
    CLUSTERED_CURRENT_IMPACTED_RANDOM = "clustered_current_impacted_random"
    #: 兼容 v0.1.x 离散三槽选体基线。
    SCATTERED_V01_COMPAT = "scattered_v01_compat"


@dataclass(frozen=True)
class SelectClusteredRegressionParam:
    """同 `seq` 聚簇回归选体统一入参。"""

    #: 当步（已前向盲测优先）新题引用元组。
    current_step_refs: tuple[PoolQuestionRefEntity, ...]
    #: 经豁免主题过滤后的合格历史老题引用元组。
    eligible_historical_refs: tuple[PoolQuestionRefEntity, ...]
    #: 本步改动的规则节点 ID 集合（用于精准命中受影响老题）。
    changed_rule_ids: frozenset[str] = field(default_factory=frozenset)
    #: 总回归目标抽样题数。
    target_total_size: int = 16
    #: 单分片最大题数（用于每个选中历史 `seq` 簇的打包容量）。
    actor_shard_size: int = 8
    #: 确定性随机种子。
    seed: str = ""


@dataclass(frozen=True)
class SelectClusteredRegressionResult:
    """同 `seq` 聚簇回归选体输出结果。"""

    #: 生效策略编码。
    strategy_code: ClusteredRegressionSelectorStrategyCode
    #: 最终选中的有序回归题引用元组。
    selected_refs: tuple[PoolQuestionRefEntity, ...]
    #: 覆盖的不同 `seq` 时间桶数量。
    distinct_seq_count: int
    #: 命中当步、受影响老题、历史随机老题的三槽计数。
    current_count: int
    impacted_count: int
    random_count: int
