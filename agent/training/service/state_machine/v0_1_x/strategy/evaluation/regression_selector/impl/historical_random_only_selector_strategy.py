"""实现 `historical_random_only` 回归抽题策略：仅从历史累积题池确定性随机抽样。"""

from __future__ import annotations

import hashlib
import random

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.regression_selector.dto.regression_selector_strategy_dto import (
    RegressionSelectionResult,
    RegressionSelectorStrategyCode,
    SelectRegressionQuestionsParam,
)


def _deterministic_rng(experiment_id: str, step: int, salt: str) -> random.Random:
    """构造跨平台可复现的确定性随机数生成器。"""
    digest = hashlib.sha256(f"{experiment_id}:step:{step}:{salt}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


class HistoricalRandomOnlySelectorStrategy:
    """旧版基线：仅从历史累积池随机抽样（不含当步新题）。"""

    def get_code(self) -> RegressionSelectorStrategyCode:
        """返回策略编码 `historical_random_only`。"""
        return RegressionSelectorStrategyCode.HISTORICAL_RANDOM_ONLY

    def select_questions(
        self, param: SelectRegressionQuestionsParam,
    ) -> RegressionSelectionResult:
        """仅从可用历史老题中抽取不超过 `target_sample_size` 道考题。"""
        pool = list(param.eligible_history)
        k = min(len(pool), max(0, param.target_sample_size))
        if k <= 0:
            picked = []
        elif k >= len(pool):
            picked = list(pool)
        else:
            rng = _deterministic_rng(param.experiment_id, param.step, "hist_only")
            picked = rng.sample(pool, k)
        picked.sort(key=lambda r: r.coord)
        return RegressionSelectionResult(
            strategy_code=self.get_code(),
            selected=tuple(picked),
            current_coords=(),
            impacted_coords=(),
        )
