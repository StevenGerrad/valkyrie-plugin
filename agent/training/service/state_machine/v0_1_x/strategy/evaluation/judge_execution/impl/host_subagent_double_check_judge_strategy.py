"""实现 `host_subagent_double_check` 独立裁判策略：宿主双遍独立裁判校核。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.dto.judge_execution_strategy_dto import (
    JudgeExecutionStrategyCode,
    JudgePassPlan,
    PlanJudgePassesParam,
)


class HostSubagentDoubleCheckJudgeStrategy:
    """宿主双遍独立裁判（用于高方差题型校核）。"""

    def get_code(self) -> JudgeExecutionStrategyCode:
        """返回策略编码 `host_subagent_double_check`。"""
        return JudgeExecutionStrategyCode.HOST_SUBAGENT_DOUBLE_CHECK

    def plan_judge_passes(self, param: PlanJudgePassesParam) -> list[JudgePassPlan]:
        """生成 2 遍宿主独立裁判计划。"""
        return [
            JudgePassPlan(judge_pass_index=1, model_profile=""),
            JudgePassPlan(judge_pass_index=2, model_profile=""),
        ]
