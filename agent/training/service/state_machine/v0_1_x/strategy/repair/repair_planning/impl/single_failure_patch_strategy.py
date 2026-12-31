"""实现 `single_failure_patch` 回归错题回补策略：挑取得分最低的单道错题定向修补。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.dto.repair_feedback_strategy_dto import (
    PlanRepairParam,
    RepairFeedbackStrategyCode,
    RepairPlanResult,
)


class SingleFailurePatchStrategy:
    """初阶策略：仅挑取得分最低的 1 道错题进行定向修补（不附带守门好题）。"""

    def get_code(self) -> RepairFeedbackStrategyCode:
        """返回策略编码 `single_failure_patch`。"""
        return RepairFeedbackStrategyCode.SINGLE_FAILURE_PATCH

    def plan_repair(self, param: PlanRepairParam) -> RepairPlanResult:
        """选取低于阈值的最低分单题进入 R1。"""
        failed = sorted(
            (
                (score, coord)
                for coord, score in param.question_scores.items()
                if score < param.repair_trigger_score
            ),
            key=lambda x: (x[0], x[1]),
        )
        if not failed:
            return RepairPlanResult(
                strategy_code=self.get_code(),
                should_repair=False,
                failed_coords=(),
                anchor_coords=(),
                reason="回归全题达标，无需单题回补",
            )
        worst_coord = failed[0][1]
        return RepairPlanResult(
            strategy_code=self.get_code(),
            should_repair=True,
            failed_coords=(worst_coord,),
            anchor_coords=(),
            reason=(
                f"命中低分题 {worst_coord.to_str()}（score={failed[0][0]:.3f} < "
                f"{param.repair_trigger_score:.2f}），启动单题定向回补"
            ),
        )
