"""定义 `v0.2.x` 同 `seq` 聚簇回归选体策略接口（`Protocol`）。"""

from __future__ import annotations

from typing import Protocol

from agent.training.service.state_machine.v0_2_x.strategy.regression.cluster_selector.dto.cluster_selector_strategy_dto import (
    ClusteredRegressionSelectorStrategyCode,
    SelectClusteredRegressionParam,
    SelectClusteredRegressionResult,
)


class ClusteredRegressionSelectorStrategy(Protocol):
    """回归抽题聚簇策略统一接口。"""

    def get_code(self) -> ClusteredRegressionSelectorStrategyCode:
        """返回该策略的唯一编码枚举。"""
        ...

    def select_questions(
        self, param: SelectClusteredRegressionParam,
    ) -> SelectClusteredRegressionResult:
        """在严守单分片精确同秒时间戳不混装的前提下，选出回归题集。"""
        ...
