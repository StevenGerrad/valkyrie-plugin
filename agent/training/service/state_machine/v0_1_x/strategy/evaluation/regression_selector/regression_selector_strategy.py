"""定义 `0.1.x` B2 回归抽题节点的统一策略接口。"""

from __future__ import annotations

from typing import Protocol

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.regression_selector.dto.regression_selector_strategy_dto import (
    RegressionSelectionResult,
    RegressionSelectorStrategyCode,
    SelectRegressionQuestionsParam,
)


class RegressionSelectorStrategy(Protocol):
    """可插拔的 `0.1.x` 训后回归抽题策略接口。"""

    def get_code(self) -> RegressionSelectorStrategyCode:
        """返回策略全局唯一编码。

        :returns: 回归抽题策略编码枚举。
        """
        ...

    def select_questions(
        self, param: SelectRegressionQuestionsParam,
    ) -> RegressionSelectionResult:
        """依据策略规则确定性选出本步回归测试题集合。

        :param param: 回归抽题窄入参。
        :returns: 去重有序的回归选体结果。
        """
        ...
