"""实现 `single_model_single_pass` 盲测执行策略：单模型单遍评测，无仲裁补签。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.dto.eval_execution_strategy_dto import (
    EvalExecutionStrategyCode,
    EvalPassPlan,
    PlanArbitrationPassesParam,
    PlanInitialEvalPassesParam,
)


class SingleModelSinglePassStrategy:
    """旧版基线：单模型单遍评测，无仲裁补签。"""

    def get_code(self) -> EvalExecutionStrategyCode:
        """返回策略编码 `single_model_single_pass`。"""
        return EvalExecutionStrategyCode.SINGLE_MODEL_SINGLE_PASS

    def plan_initial_passes(
        self, param: PlanInitialEvalPassesParam,
    ) -> list[EvalPassPlan]:
        """仅生成第 1 遍全题作答计划。"""
        if not param.coords:
            return []
        prof = param.eval_model_profiles[0] if param.eval_model_profiles else ""
        return [EvalPassPlan(pass_index=1, model_profile=prof, coords=param.coords)]

    def plan_arbitration_passes(
        self, param: PlanArbitrationPassesParam,
    ) -> list[EvalPassPlan]:
        """单遍模式不触发仲裁补签。"""
        return []
