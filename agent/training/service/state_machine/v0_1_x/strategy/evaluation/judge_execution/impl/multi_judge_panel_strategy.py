"""实现 `multi_judge_panel` 独立裁判策略：多模型裁判团交叉校准。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.dto.judge_execution_strategy_dto import (
    JudgeExecutionStrategyCode,
    JudgePassPlan,
    PlanJudgePassesParam,
)


class MultiJudgePanelStrategy:
    """多模型裁判团交叉校准。"""

    def get_code(self) -> JudgeExecutionStrategyCode:
        """返回策略编码 `multi_judge_panel`。"""
        return JudgeExecutionStrategyCode.MULTI_JUDGE_PANEL

    def plan_judge_passes(self, param: PlanJudgePassesParam) -> list[JudgePassPlan]:
        """为裁判团中的每个模型档案生成 1 遍独立裁判计划。"""
        profiles = param.judge_model_profiles or ("deepseek_chat_judge_t0", "codex_sol_low")
        return [
            JudgePassPlan(judge_pass_index=idx, model_profile=prof)
            for idx, prof in enumerate(profiles, 1)
        ]
