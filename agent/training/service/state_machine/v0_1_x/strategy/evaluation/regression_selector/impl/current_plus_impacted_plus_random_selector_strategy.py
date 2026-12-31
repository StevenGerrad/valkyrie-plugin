"""实现 `current_plus_impacted_plus_random` 回归抽题策略：当步新题 + 受影响历史老题 + 全局随机老题三槽选体。"""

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


class CurrentPlusImpactedPlusRandomSelectorStrategy:
    """推荐默认：三槽靶向选体（当步新题必考 + 被改规则关联历史老题 + 全局随机老题）。"""

    def get_code(self) -> RegressionSelectorStrategyCode:
        """返回策略编码 `current_plus_impacted_plus_random`。"""
        return RegressionSelectorStrategyCode.CURRENT_PLUS_IMPACTED_PLUS_RANDOM

    def select_questions(
        self, param: SelectRegressionQuestionsParam,
    ) -> RegressionSelectionResult:
        """依次填充当步新题槽、受改动规则影响的邻居老题槽与全局随机老题槽。"""
        target = max(1, param.target_sample_size)
        rng = _deterministic_rng(param.experiment_id, param.step, "tri_slot")

        cur_pool = list(param.current_step_questions)
        hist_pool = list(param.eligible_history)

        cur_cap = min(len(cur_pool), target if not hist_pool else max(1, target // 3))
        picked_cur = rng.sample(cur_pool, cur_cap) if cur_cap < len(cur_pool) else list(cur_pool)

        impacted_pool = [
            item
            for item in hist_pool
            if param.changed_rule_ids and (set(item.last_cited_refs) & param.changed_rule_ids)
        ]
        rem_after_cur = max(0, target - len(picked_cur))
        imp_cap = min(len(impacted_pool), max(0, (rem_after_cur + 1) // 2))
        picked_imp = (
            rng.sample(impacted_pool, imp_cap)
            if 0 < imp_cap < len(impacted_pool)
            else (list(impacted_pool) if imp_cap >= len(impacted_pool) else [])
        )

        used_coords = {r.coord for r in (*picked_cur, *picked_imp)}
        rest_hist = [r for r in hist_pool if r.coord not in used_coords]
        rem_final = max(0, target - len(used_coords))
        picked_rand = (
            rng.sample(rest_hist, rem_final)
            if 0 < rem_final < len(rest_hist)
            else (list(rest_hist) if rem_final >= len(rest_hist) else [])
        )

        merged = _dedup_ordered(picked_cur + picked_imp + picked_rand)
        merged.sort(key=lambda r: r.coord)
        return RegressionSelectionResult(
            strategy_code=self.get_code(),
            selected=tuple(merged),
            current_coords=tuple(r.coord for r in picked_cur),
            impacted_coords=tuple(r.coord for r in picked_imp),
        )
