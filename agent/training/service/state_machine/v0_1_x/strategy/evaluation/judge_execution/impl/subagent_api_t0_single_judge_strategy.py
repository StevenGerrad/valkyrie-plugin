"""实现 `subagent_api_t0_single` 独立裁判策略：外部 T=0 并发池单遍秒判。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.dto.judge_execution_strategy_dto import (
    JudgeExecutionStrategyCode,
    JudgePassPlan,
    PlanJudgePassesParam,
)


class SubagentApiT0SingleJudgeStrategy:
    """推荐默认：经 `valkyrie-subagent` 并发池执行 `T=0` 单遍秒判。"""

    def get_code(self) -> JudgeExecutionStrategyCode:
        """返回策略编码 `subagent_api_t0_single`。"""
        return JudgeExecutionStrategyCode.SUBAGENT_API_T0_SINGLE

    def plan_judge_passes(self, param: PlanJudgePassesParam) -> list[JudgePassPlan]:
        """选用首位外部裁判档案生成单遍 `T=0` 判分计划。"""
        prof = (
            param.judge_model_profiles[0]
            if param.judge_model_profiles
            else "deepseek_chat_judge_t0"
        )
        return [JudgePassPlan(judge_pass_index=1, model_profile=prof)]
