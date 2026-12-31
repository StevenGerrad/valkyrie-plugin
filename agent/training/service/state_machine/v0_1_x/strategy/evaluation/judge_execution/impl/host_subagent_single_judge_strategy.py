"""实现 `host_subagent_single` 独立裁判策略：宿主单遍独立裁判。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.dto.judge_execution_strategy_dto import (
    JudgeExecutionStrategyCode,
    JudgePassPlan,
    PlanJudgePassesParam,
)


class HostSubagentSingleJudgeStrategy:
    """旧版基线：宿主单遍独立裁判。"""

    def get_code(self) -> JudgeExecutionStrategyCode:
        """返回策略编码 `host_subagent_single`。"""
        return JudgeExecutionStrategyCode.HOST_SUBAGENT_SINGLE

    def plan_judge_passes(self, param: PlanJudgePassesParam) -> list[JudgePassPlan]:
        """生成 1 遍宿主默认裁判计划。"""
        return [JudgePassPlan(judge_pass_index=1, model_profile="")]
