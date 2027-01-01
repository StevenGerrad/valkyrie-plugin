"""定义按同主体最新观点覆盖的持久化历史累积回归题池领域实体。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from agent.common.constants import GENERIC_TOPIC_KEYS
from agent.common.index import QuestionCoord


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
    #: 该题关联的全部规范命名主体元组（含多标的对比或综合段落题干提及主体）。
    related_topics: tuple[str, ...] = ()
    #: 最近一次回归/前向作答中数字人引用过的知识节点编码元组（用于影响范围精准反查）。
    last_cited_refs: tuple[str, ...] = ()
    #: 最近一次有效评测得分（用于守门好题筛选与整理前后逐题对比）。
    last_score: float | None = None
    #: 最近一次得分的来源轨道（`"regression"` 表示已实测回归分，`"forward"` 表示仅学前前向分）。
    last_score_source: str | None = None

    def get_question_coord(self) -> QuestionCoord:
        """读取题目全局唯一坐标。

        :returns: 题目坐标值对象。
        """
        return self.coord

    def effective_named_topics(self) -> tuple[str, ...]:
        """实时提取本题关联的全部非通用命名主体集合。

        :returns: 去重有序的规范命名主体元组；纯通用方法题返回空元组。
        """
        topics = {
            t for t in (self.topic_key, *self.related_topics)
            if t not in GENERIC_TOPIC_KEYS
        }
        return tuple(sorted(topics))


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
        """提取可供当前步抽样的历史候选题目，自动豁免当步刚发生观点更新的任一关联命名主体。

        :param excluded_topics: 当前步新训练资料涉及的命名主体集合。
        :returns: 按题目坐标升序排列的可抽样历史题目列表。
        """
        candidates: list[PoolQuestionRefEntity] = []
        for topic, items in self.company_slots.items():
            if topic in excluded_topics:
                continue
            for item in items:
                if not (set(item.effective_named_topics()) & excluded_topics):
                    candidates.append(item)
        for item in self.general_slots:
            if not (set(item.effective_named_topics()) & excluded_topics):
                candidates.append(item)
        candidates.sort(key=lambda q: q.coord)
        return candidates

    def merge_promoted_step(
        self,
        step: int,
        new_refs: list[PoolQuestionRefEntity],
        *,
        general_window_cap: int = 60,
    ) -> None:
        """在某步正式晋升后将当步题目合入累积池：关联的任一命名主体出现新观点时自动淘汰旧题。

        :param step: 刚晋升的训练步号。
        :param new_refs: 本步包含的全部评测题目引用。
        :param general_window_cap: 通用槽位保留的最大题目容量上限。
        """
        updated_topics: set[str] = set()
        company_updates: dict[str, list[PoolQuestionRefEntity]] = {}
        general_appends: list[PoolQuestionRefEntity] = []
        for ref in new_refs:
            named = ref.effective_named_topics()
            updated_topics.update(named)
            if not named:
                general_appends.append(ref)
            else:
                primary = (
                    ref.topic_key
                    if ref.topic_key not in GENERIC_TOPIC_KEYS
                    else named[0]
                )
                company_updates.setdefault(primary, []).append(ref)

        # 清理其他命名槽位中跨主体关联了本步已更新主体的陈旧组合对比题
        if updated_topics:
            cleaned_slots: dict[str, tuple[PoolQuestionRefEntity, ...]] = {}
            for comp, existing_items in self.company_slots.items():
                if comp in company_updates:
                    continue
                kept = tuple(
                    item
                    for item in existing_items
                    if not (set(item.effective_named_topics()) & updated_topics)
                )
                if kept:
                    cleaned_slots[comp] = kept
            self.company_slots = cleaned_slots

        for comp, group in company_updates.items():
            self.company_slots[comp] = tuple(group)

        surviving_general = [
            item
            for item in self.general_slots
            if not (set(item.effective_named_topics()) & updated_topics)
        ]
        merged_general = surviving_general + general_appends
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
