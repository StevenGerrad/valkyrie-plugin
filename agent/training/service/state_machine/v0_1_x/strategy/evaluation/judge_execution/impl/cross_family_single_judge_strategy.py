"""实现 `cross_family_single_judge` 独立裁判策略：按答卷所属模型家族 1:1 跨家族错位单判。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.dto.judge_execution_strategy_dto import (
    JudgeExecutionStrategyCode,
    JudgePassPlan,
    PlanJudgePassesParam,
)


def infer_model_family(profile_code: str) -> str:
    """根据规范模型档案编码推断所属模型家族标识（用于跨家族防自评偏好路由）。

    :param profile_code: 模型档案编码（如 `deepseek_v4_1_1214_flash_thinking`）。
    :returns: 家族标识（`deepseek` / `gemini` / `codex` / `hunyuan` / 空串）。
    """
    low = profile_code.strip().lower()
    if not low:
        return ""
    if "deepseek" in low:
        return "deepseek"
    if "gemini" in low or "antigravity" in low:
        return "gemini"
    if "codex" in low or "gpt" in low or "openai" in low:
        return "codex"
    if "hunyuan" in low:
        return "hunyuan"
    return low.split("_", 1)[0]


class CrossFamilySingleJudgeStrategy:
    """推荐默认（v0.1.1+）：每份答卷只派 1 名异家族裁判（零笛卡尔积、0 Codex 判分消耗、消除自评偏好）。"""

    def get_code(self) -> JudgeExecutionStrategyCode:
        """返回策略编码 `cross_family_single_judge`。"""
        return JudgeExecutionStrategyCode.CROSS_FAMILY_SINGLE_JUDGE

    def plan_judge_passes(self, param: PlanJudgePassesParam) -> list[JudgePassPlan]:
        """从 `judge_model_profiles` 中挑选首个与作答模型不同家族的裁判档案。"""
        profiles = tuple(p for p in param.judge_model_profiles if p)
        if not profiles:
            return [JudgePassPlan(judge_pass_index=1, model_profile="")]

        actor_family = infer_model_family(param.actor_model_profile)
        chosen = profiles[0]
        if actor_family:
            for cand in profiles:
                if infer_model_family(cand) != actor_family:
                    chosen = cand
                    break
        return [JudgePassPlan(judge_pass_index=1, model_profile=chosen)]
