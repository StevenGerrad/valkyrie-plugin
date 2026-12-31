"""实现 `minibatch_anchored_patch` 回归错题回补策略：小批错题与守门好题联合约束回补。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.dto.repair_feedback_strategy_dto import (
    PlanRepairParam,
    RepairFeedbackStrategyCode,
    RepairPlanResult,
)


class MinibatchAnchoredPatchStrategy:
    """推荐默认：小批错题 + 高分守门好题联合约束回补，防拆东墙补西墙。"""

    def get_code(self) -> RepairFeedbackStrategyCode:
        """返回策略编码 `minibatch_anchored_patch`。"""
        return RepairFeedbackStrategyCode.MINIBATCH_ANCHORED_PATCH

    def plan_repair(self, param: PlanRepairParam) -> RepairPlanResult:
        """抽取至多 `repair_max_failed_questions` 道错题并配对高分守门好题。"""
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
                reason="全部回归题均不低于回补阈值，无需触发 R1",
            )
        max_fail = max(1, param.repair_max_failed_questions)
        selected_failed = tuple(coord for _, coord in failed[:max_fail])
        failed_set = set(selected_failed)

        passed = sorted(
            (
                (score, coord)
                for coord, score in param.question_scores.items()
                if coord not in failed_set
            ),
            key=lambda x: (-x[0], x[1]),
        )
        anchor_cap = max(0, param.repair_anchor_count)
        selected_anchors = tuple(coord for _, coord in passed[:anchor_cap])
        return RepairPlanResult(
            strategy_code=self.get_code(),
            should_repair=True,
            failed_coords=selected_failed,
            anchor_coords=selected_anchors,
            reason=(
                f"命中 {len(failed)} 道低分题（低于 {param.repair_trigger_score:.2f}），"
                f"抽取 {len(selected_failed)} 道错题 + {len(selected_anchors)} 道守门好题进入 R1 锚定回补"
            ),
        )
