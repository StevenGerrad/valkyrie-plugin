"""定义按同主体最新观点覆盖的持久化历史累积回归题池领域实体。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from agent.common.index import QuestionCoord

GENERIC_TOPIC_KEYS = frozenset({"其他", "其他内容", "账户复盘", ""})


@dataclass(frozen=True)
class PoolQuestionRefEntity:
    """历史累积回归题池中的单道题目索引条目，内嵌统一坐标并实现 `QuestionIndex`。"""

    #: 全局唯一题目坐标。
    coord: QuestionCoord
    #: 该题进入题池时的训练步号。
    step: int
    #: 该题关联的首要命名主体或通用主题标签。
    topic_key: str
    #: 原始资料发布时间。
    published_at: datetime

    def get_question_coord(self) -> QuestionCoord:
        """读取题目全局唯一坐标。

        :returns: 题目坐标值对象。
        """
        return self.coord


@dataclass
class RegressionPoolEntity:
    """持久化的历史累积回归题池实体（对应 `regression_pool.json`）。"""

    #: 命名主体（如公司名）到其最新一步题目元组的映射槽位。
    company_slots: dict[str, tuple[PoolQuestionRefEntity, ...]]
    #: 非特定主体的通用方法/宏观题目有界滑动槽位。
    general_slots: tuple[PoolQuestionRefEntity, ...]
    #: 最近一次合入题目的训练步号（初始为 0）。
    updated_step: int

    def eligible_questions(self, excluded_topics: set[str]) -> list[PoolQuestionRefEntity]:
        """提取可供当前步抽样的历史候选题目，自动豁免当步刚发生观点更新的同名主体。

        :param excluded_topics: 当前步新训练资料涉及的命名主体集合。
        :returns: 按题目坐标升序排列的可抽样历史题目列表。
        """
        candidates: list[PoolQuestionRefEntity] = []
        for topic, items in self.company_slots.items():
            if topic not in excluded_topics:
                candidates.extend(items)
        candidates.extend(self.general_slots)
        candidates.sort(key=lambda q: q.coord)
        return candidates

    def merge_promoted_step(
        self,
        step: int,
        new_refs: list[PoolQuestionRefEntity],
        *,
        general_window_cap: int = 60,
    ) -> None:
        """在某步正式晋升后将当步题目合入累积池：同名主体以本步最新题目覆盖，通用槽滑动保留。

        :param step: 刚晋升的训练步号。
        :param new_refs: 本步包含的全部评测题目引用。
        :param general_window_cap: 通用槽位保留的最大题目容量上限。
        """
        company_updates: dict[str, list[PoolQuestionRefEntity]] = {}
        general_appends: list[PoolQuestionRefEntity] = []
        for ref in new_refs:
            if ref.topic_key in GENERIC_TOPIC_KEYS:
                general_appends.append(ref)
            else:
                company_updates.setdefault(ref.topic_key, []).append(ref)

        for comp, group in company_updates.items():
            self.company_slots[comp] = tuple(group)

        merged_general = list(self.general_slots) + general_appends
        if len(merged_general) > general_window_cap:
            merged_general = merged_general[-general_window_cap:]
        self.general_slots = tuple(merged_general)
        self.updated_step = step


@dataclass(frozen=True)
class RegressionSampleEntity:
    """单步确定性随机抽取的历史回归测试样本清单（对应 `regression_eval/sample.json`）。"""

    #: 所属训练步号。
    step: int
    #: 本步因新资料出现而被豁免抽样的命名主体元组。
    excluded_topics: tuple[str, ...]
    #: 最终抽中的历史题目引用元组。
    sampled: tuple[PoolQuestionRefEntity, ...]
