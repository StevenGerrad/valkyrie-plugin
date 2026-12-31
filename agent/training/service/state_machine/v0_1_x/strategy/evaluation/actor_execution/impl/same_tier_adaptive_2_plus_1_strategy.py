"""实现 `same_tier_adaptive_2_plus_1` 盲测执行策略：先并发跑 2 遍，分歧题自动补签第 3 遍仲裁。"""

from __future__ import annotations

from agent.common.index import QuestionCoord
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.dto.eval_execution_strategy_dto import (
    EvalExecutionStrategyCode,
    EvalPassPlan,
    PlanArbitrationPassesParam,
    PlanInitialEvalPassesParam,
)


class SameTierAdaptive2Plus1Strategy:
    """推荐默认：先并发跑 2 遍，仅对两遍分差超过阈值的分歧题自动补签第 3 遍仲裁（三票取中位数）。"""

    def get_code(self) -> EvalExecutionStrategyCode:
        """返回策略编码 `same_tier_adaptive_2_plus_1`。"""
        return EvalExecutionStrategyCode.SAME_TIER_ADAPTIVE_2_PLUS_1

    def plan_initial_passes(
        self, param: PlanInitialEvalPassesParam,
    ) -> list[EvalPassPlan]:
        """初始并发发射 2 遍全量作答。"""
        if not param.coords:
            return []
        profiles = param.eval_model_profiles
        if len(profiles) >= 2:
            p1, p2 = profiles[0], profiles[1]
        elif len(profiles) == 1:
            p1 = p2 = profiles[0]
        else:
            p1 = p2 = ""
        return [
            EvalPassPlan(pass_index=1, model_profile=p1, coords=param.coords),
            EvalPassPlan(pass_index=2, model_profile=p2, coords=param.coords),
        ]

    def plan_arbitration_passes(
        self, param: PlanArbitrationPassesParam,
    ) -> list[EvalPassPlan]:
        """筛选两遍分差大于等于阈值的分歧题并补签第 3 遍仲裁。"""
        disputed: list[QuestionCoord] = []
        threshold = max(0.0, param.disagreement_threshold)
        for coord, vals in sorted(param.scores_by_coord.items()):
            if len(vals) == 2 and abs(vals[0] - vals[1]) >= threshold:
                disputed.append(coord)
        if not disputed:
            return []
        arb_profile = param.eval_model_profiles[-1] if param.eval_model_profiles else ""
        return [
            EvalPassPlan(
                pass_index=3,
                model_profile=arb_profile,
                coords=tuple(disputed),
            ),
        ]
