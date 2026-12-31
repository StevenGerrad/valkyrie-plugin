"""实现 `single_model_fixed_k` 盲测执行策略：单模型固定重复 K 遍评测。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.dto.eval_execution_strategy_dto import (
    EvalExecutionStrategyCode,
    EvalPassPlan,
    PlanArbitrationPassesParam,
    PlanInitialEvalPassesParam,
)


class SingleModelFixedKStrategy:
    """单模型固定重复 K 遍评测（默认 K=2）。"""

    def get_code(self) -> EvalExecutionStrategyCode:
        """返回策略编码 `single_model_fixed_k`。"""
        return EvalExecutionStrategyCode.SINGLE_MODEL_FIXED_K

    def plan_initial_passes(
        self, param: PlanInitialEvalPassesParam,
    ) -> list[EvalPassPlan]:
        """按 `eval_repeat_k` 生成 K 遍重复作答计划。"""
        if not param.coords:
            return []
        k = max(1, param.eval_repeat_k)
        prof = param.eval_model_profiles[0] if param.eval_model_profiles else ""
        return [
            EvalPassPlan(pass_index=i, model_profile=prof, coords=param.coords)
            for i in range(1, k + 1)
        ]

    def plan_arbitration_passes(
        self, param: PlanArbitrationPassesParam,
    ) -> list[EvalPassPlan]:
        """固定 K 遍模式不额外补签仲裁。"""
        return []
