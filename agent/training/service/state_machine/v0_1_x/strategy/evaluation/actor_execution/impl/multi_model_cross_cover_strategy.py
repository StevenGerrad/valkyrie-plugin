"""实现 `multi_model_cross_cover` 盲测执行策略：多模型轮转交叉覆盖。"""

from __future__ import annotations

from agent.common.index import QuestionCoord
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.dto.eval_execution_strategy_dto import (
    EvalExecutionStrategyCode,
    EvalPassPlan,
    PlanArbitrationPassesParam,
    PlanInitialEvalPassesParam,
)


class MultiModelCrossCoverStrategy:
    """多模型轮转交叉覆盖：每道题由相邻两个模型各测一遍，降低全重叠成本。"""

    def get_code(self) -> EvalExecutionStrategyCode:
        """返回策略编码 `multi_model_cross_cover`。"""
        return EvalExecutionStrategyCode.MULTI_MODEL_CROSS_COVER

    def plan_initial_passes(
        self, param: PlanInitialEvalPassesParam,
    ) -> list[EvalPassPlan]:
        """按轮转桶将每道题分配给相邻两个模型档案。"""
        if not param.coords:
            return []
        profiles = param.eval_model_profiles or ("deepseek_flash_default", "codex_sol_low")
        n = len(profiles)
        if n == 1:
            return [EvalPassPlan(pass_index=1, model_profile=profiles[0], coords=param.coords)]
        buckets: list[list[QuestionCoord]] = [[] for _ in range(n)]
        for idx, coord in enumerate(param.coords):
            buckets[idx % n].append(coord)
            buckets[(idx + 1) % n].append(coord)
        plans: list[EvalPassPlan] = []
        for idx, (prof, bucket) in enumerate(zip(profiles, buckets), 1):
            if bucket:
                plans.append(
                    EvalPassPlan(pass_index=idx, model_profile=prof, coords=tuple(bucket)),
                )
        return plans

    def plan_arbitration_passes(
        self, param: PlanArbitrationPassesParam,
    ) -> list[EvalPassPlan]:
        """交叉覆盖模式不额外补签仲裁。"""
        return []
