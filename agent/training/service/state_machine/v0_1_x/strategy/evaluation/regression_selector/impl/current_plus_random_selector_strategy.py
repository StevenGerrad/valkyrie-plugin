"""实现 `current_plus_random` 回归抽题策略：当步新题必考 + 历史累积池随机抽样。"""

from __future__ import annotations

import hashlib
import random

from agent.common.index import QuestionCoord
from agent.training.entity.regression_pool_entity import PoolQuestionRefEntity
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.regression_selector.dto.regression_selector_strategy_dto import (
    RegressionSelectionResult,
    RegressionSelectorStrategyCode,
    SelectRegressionQuestionsParam,
)


def _deterministic_rng(experiment_id: str, step: int, salt: str) -> random.Random:
    """构造跨平台可复现的确定性随机数生成器。"""
    digest = hashlib.sha256(f"{experiment_id}:step:{step}:{salt}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _dedup_ordered(items: list[PoolQuestionRefEntity]) -> list[PoolQuestionRefEntity]:
    """按题目坐标去重并保持首次出现顺序。"""
    seen: set[QuestionCoord] = set()
    out: list[PoolQuestionRefEntity] = []
    for item in items:
        if item.coord not in seen:
            seen.add(item.coord)
            out.append(item)
    return out


class CurrentPlusRandomSelectorStrategy:
    """中阶策略：当步新题必考（配额内）+ 历史累积池随机抽样。"""

    def get_code(self) -> RegressionSelectorStrategyCode:
        """返回策略编码 `current_plus_random`。"""
        return RegressionSelectorStrategyCode.CURRENT_PLUS_RANDOM

    def select_questions(
        self, param: SelectRegressionQuestionsParam,
    ) -> RegressionSelectionResult:
        """按约 1/3 配额抽取当步新题，其余配额从可用历史池中随机补齐。"""
        target = max(1, param.target_sample_size)
        rng = _deterministic_rng(param.experiment_id, param.step, "cur_plus_rand")

        cur_pool = list(param.current_step_questions)
        hist_pool = list(param.eligible_history)
        cur_cap = min(len(cur_pool), target if not hist_pool else max(1, target // 3))
        picked_cur = rng.sample(cur_pool, cur_cap) if cur_cap < len(cur_pool) else list(cur_pool)

        rem = max(0, target - len(picked_cur))
        picked_hist = (
            rng.sample(hist_pool, rem)
            if 0 < rem < len(hist_pool)
            else (list(hist_pool) if rem >= len(hist_pool) else [])
        )
        merged = _dedup_ordered(picked_cur + picked_hist)
        merged.sort(key=lambda r: r.coord)
        return RegressionSelectionResult(
            strategy_code=self.get_code(),
            selected=tuple(merged),
            current_coords=tuple(r.coord for r in picked_cur),
            impacted_coords=(),
        )
