"""实现 `full_pool_all` 回归抽题策略：全池不抽样，覆盖全部可用老题与当步新题。"""

from __future__ import annotations

from agent.common.index import QuestionCoord
from agent.training.entity.regression_pool_entity import PoolQuestionRefEntity
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.regression_selector.dto.regression_selector_strategy_dto import (
    RegressionSelectionResult,
    RegressionSelectorStrategyCode,
    SelectRegressionQuestionsParam,
)


def _dedup_ordered(items: list[PoolQuestionRefEntity]) -> list[PoolQuestionRefEntity]:
    """按题目坐标去重并保持首次出现顺序。"""
    seen: set[QuestionCoord] = set()
    out: list[PoolQuestionRefEntity] = []
    for item in items:
        if item.coord not in seen:
            seen.add(item.coord)
            out.append(item)
    return out


class FullPoolAllSelectorStrategy:
    """最简基线：全量不抽样，覆盖全部可用历史老题与当步新题。"""

    def get_code(self) -> RegressionSelectorStrategyCode:
        """返回策略编码 `full_pool_all`。"""
        return RegressionSelectorStrategyCode.FULL_POOL_ALL

    def select_questions(
        self, param: SelectRegressionQuestionsParam,
    ) -> RegressionSelectionResult:
        """合并当步新题与全部可用老题并按坐标升序输出。"""
        merged = _dedup_ordered(
            list(param.current_step_questions) + list(param.eligible_history),
        )
        merged.sort(key=lambda r: r.coord)
        return RegressionSelectionResult(
            strategy_code=self.get_code(),
            selected=tuple(merged),
            current_coords=tuple(r.coord for r in param.current_step_questions),
            impacted_coords=(),
        )
