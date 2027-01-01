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
        """从 `judge_model_profiles` 中挑选首个与作答模型不同家族的裁判档案；兜底致仲裁同家族时双判取均防 2:1 倾斜。"""
        profiles = tuple(p for p in param.judge_model_profiles if p)
        if not profiles:
            return [JudgePassPlan(judge_pass_index=1, model_profile="")]

        actor_family = infer_model_family(param.actor_model_profile)

        # 兜底对称保护：当 Pass >= 3 仲裁作答因熔断回退至与 Pass 1/2 相同家族时，
        # 仅对该少量分歧题分片同时派发 2 名不同家族裁判取均值，彻底根除 2:1 标尺倾斜。
        if (
            param.pass_index >= 3
            and param.symmetric_arb_judge_on_same_family
            and actor_family
            and any(infer_model_family(p) == actor_family for p in param.peer_actor_profiles if p)
        ):
            distinct_family_judges: list[str] = []
            seen_families: set[str] = set()
            for cand in profiles:
                fam = infer_model_family(cand)
                if fam not in seen_families:
                    seen_families.add(fam)
                    distinct_family_judges.append(cand)
                if len(distinct_family_judges) >= 2:
                    break
            if len(distinct_family_judges) >= 2:
                return [
                    JudgePassPlan(judge_pass_index=idx, model_profile=j_prof)
                    for idx, j_prof in enumerate(distinct_family_judges, 1)
                ]

        chosen = profiles[0]
        if actor_family:
            for cand in profiles:
                if infer_model_family(cand) != actor_family:
                    chosen = cand
                    break
        return [JudgePassPlan(judge_pass_index=1, model_profile=chosen)]
