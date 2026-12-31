"""实现 `multi_model_full_overlap` 盲测执行策略：多模型全重叠并行作答。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.dto.eval_execution_strategy_dto import (
    EvalExecutionStrategyCode,
    EvalPassPlan,
    PlanArbitrationPassesParam,
    PlanInitialEvalPassesParam,
)


class MultiModelFullOverlapStrategy:
    """多模型全重叠并行评测：所有配置的模型档案对全量考题并发作答。"""

    def get_code(self) -> EvalExecutionStrategyCode:
        """返回策略编码 `multi_model_full_overlap`。"""
        return EvalExecutionStrategyCode.MULTI_MODEL_FULL_OVERLAP

    def plan_initial_passes(
        self, param: PlanInitialEvalPassesParam,
    ) -> list[EvalPassPlan]:
        """为每个模型档案分配完整考题集合。"""
        if not param.coords:
            return []
        profiles = param.eval_model_profiles or ("deepseek_flash_default", "codex_sol_low")
        return [
            EvalPassPlan(pass_index=idx, model_profile=prof, coords=param.coords)
            for idx, prof in enumerate(profiles, 1)
        ]

    def plan_arbitration_passes(
        self, param: PlanArbitrationPassesParam,
    ) -> list[EvalPassPlan]:
        """全重叠模式不额外补签仲裁。"""
        return []
