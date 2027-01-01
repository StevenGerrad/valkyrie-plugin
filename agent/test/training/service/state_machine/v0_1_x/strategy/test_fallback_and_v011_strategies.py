"""验证 `v0.1.1` 新增策略（跨厂商额度兜底、跨家族单裁判、多路异构蒸馏）及三层软粒度体检扫描器。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from agent.training.service.common.provenance.provenance_service import (
    scan_skill_health_hints,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.dto.judge_execution_strategy_dto import (
    JudgeExecutionStrategyCode,
    PlanJudgePassesParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.impl.judge_execution_strategy_registry import (
    resolve_judge_execution_strategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateEvolutionStrategyCode,
    PlanCandidateBranchesParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.impl.candidate_evolution_strategy_registry import (
    resolve_candidate_evolution_strategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.dto.quota_fallback_strategy_dto import (
    QuotaFallbackStrategyCode,
    ResolveQuotaFallbackParam,
    is_quota_exhaustion_error,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.impl.quota_fallback_strategy_registry import (
    resolve_quota_fallback_strategy,
)


class TestV011StrategiesAndHealthScanner(unittest.TestCase):
    """覆盖 `quota_fallback`、`cross_family_single_judge`、`multi_extractor_single_architect` 与软体检扫描器。"""

    def test_quota_error_classifier_distinguishes_true_quota_from_sandbox_errors(self) -> None:
        self.assertTrue(is_quota_exhaustion_error("You've hit your usage limit for Codex"))
        self.assertTrue(is_quota_exhaustion_error("HTTP 429 insufficient_quota"))
        self.assertTrue(is_quota_exhaustion_error("模型额度耗尽，请稍后重试"))
        self.assertFalse(is_quota_exhaustion_error("sandbox permission denied"))
        self.assertFalse(is_quota_exhaustion_error("400 Bad Request invalid_request_error"))
        self.assertFalse(is_quota_exhaustion_error("时间锁 max_as_of 越界"))

    def test_quota_fallback_strategies_all_three_implementations(self) -> None:
        pool = (
            "deepseek_v4_pro_thinking",
            "gemini_4_helium_medium_host",
            "deepseek_v4_1_1214_flash_thinking",
        )
        ff = resolve_quota_fallback_strategy(QuotaFallbackStrategyCode.FAIL_FAST)
        res_ff = ff.resolve_fallback(
            ResolveQuotaFallbackParam("codex_gpt_6_1_sol_medium", pool),
        )
        self.assertFalse(res_ff.should_fallback)

        fixed = resolve_quota_fallback_strategy(QuotaFallbackStrategyCode.FIXED_FALLBACK)
        res_fix1 = fixed.resolve_fallback(
            ResolveQuotaFallbackParam(
                requested_model_profile="codex_gpt_6_1_sol_medium",
                fallback_model_profiles=pool,
                exhausted_profiles=frozenset({"codex_gpt_6_1_sol_medium"}),
                peer_model_profiles=("deepseek_v4_1_1214_flash_thinking",),
            ),
        )
        self.assertTrue(res_fix1.should_fallback)
        self.assertEqual(res_fix1.selected_model_profile, "deepseek_v4_pro_thinking")

        # 若首选恰好与同题兄弟遍次重叠，优先顺延保持异构
        res_fix2 = fixed.resolve_fallback(
            ResolveQuotaFallbackParam(
                requested_model_profile="codex_gpt_6_1_sol_low",
                fallback_model_profiles=pool,
                peer_model_profiles=("deepseek_v4_pro_thinking",),
            ),
        )
        self.assertEqual(res_fix2.selected_model_profile, "gemini_4_helium_medium_host")

        rnd = resolve_quota_fallback_strategy(QuotaFallbackStrategyCode.HEALTHY_POOL_RANDOM)
        res_rnd = rnd.resolve_fallback(
            ResolveQuotaFallbackParam(
                requested_model_profile="codex_gpt_6_1_sol_medium",
                fallback_model_profiles=pool,
                seed="exp1:step3",
            ),
        )
        self.assertTrue(res_rnd.should_fallback)
        self.assertIn(res_rnd.selected_model_profile, pool)

    def test_cross_family_single_judge_routes_across_families(self) -> None:
        judge = resolve_judge_execution_strategy(
            JudgeExecutionStrategyCode.CROSS_FAMILY_SINGLE_JUDGE,
        )
        pool = ("deepseek_v4_1_1214_flash_thinking", "gemini_4_helium_low_host")
        j_for_ds = judge.plan_judge_passes(
            PlanJudgePassesParam(
                judge_model_profiles=pool,
                actor_model_profile="deepseek_v4_1_1214_flash_thinking",
            ),
        )
        self.assertEqual(len(j_for_ds), 1)
        self.assertEqual(j_for_ds[0].model_profile, "gemini_4_helium_low_host")

        j_for_gem = judge.plan_judge_passes(
            PlanJudgePassesParam(
                judge_model_profiles=pool,
                actor_model_profile="gemini_4_helium_medium_host",
            ),
        )
        self.assertEqual(j_for_gem[0].model_profile, "deepseek_v4_1_1214_flash_thinking")

        j_for_codex = judge.plan_judge_passes(
            PlanJudgePassesParam(
                judge_model_profiles=pool,
                actor_model_profile="codex_gpt_6_1_sol_low",
            ),
        )
        self.assertEqual(j_for_codex[0].model_profile, "deepseek_v4_1_1214_flash_thinking")

    def test_multi_extractor_single_architect_branch_plans(self) -> None:
        evo = resolve_candidate_evolution_strategy(
            CandidateEvolutionStrategyCode.MULTI_EXTRACTOR_SINGLE_ARCHITECT,
        )
        ext = evo.plan_branches(
            PlanCandidateBranchesParam(
                stage="B1_EXTRACTOR",
                extractor_model_profiles=(
                    "deepseek_v4_1_1214_flash_thinking",
                    "codex_gpt_6_1_sol_medium",
                ),
                trainer_model_profile="gemini_4_helium_high_host",
            ),
        )
        self.assertEqual(len(ext), 2)
        self.assertEqual([b.model_profile for b in ext], [
            "deepseek_v4_1_1214_flash_thinking",
            "codex_gpt_6_1_sol_medium",
        ])

        arch = evo.plan_branches(
            PlanCandidateBranchesParam(
                stage="B1",
                trainer_model_profile="gemini_4_helium_high_host",
            ),
        )
        self.assertEqual(len(arch), 1)
        self.assertEqual(arch[0].model_profile, "gemini_4_helium_high_host")

    def test_scan_skill_health_hints_detects_fat_rules_and_oversized_workflows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            (sdir / "references").mkdir()
            (sdir / "SKILL.md").write_text("# 总纲\n" + ("字" * 5000), encoding="utf-8")
            rules_md = "\n".join(
                f"- **[R-TRD-{i:02d}] 规则{i}**：标准内容说明。" for i in range(1, 14)
            )
            fat_rule = (
                "- **[R-TRD-99] 超级大抽屉**：" + ("机制" * 400) + "\n"
                "  - **【局部例外 EXCEPT WHEN】**：条件1\n"
                "  - **【局部例外 EXCEPT WHEN】**：条件2\n"
                "  - **【局部例外 EXCEPT WHEN】**：条件3\n"
            )
            (sdir / "references" / "形态结构与仓位执行.md").write_text(
                f"# 形态\n## [W-TRD-01] 形态流程\n{rules_md}\n{fat_rule}",
                encoding="utf-8",
            )
            report = scan_skill_health_hints(sdir)
            self.assertTrue(report["skill_md_warning"])
            self.assertEqual(len(report["fat_rules"]), 1)
            self.assertEqual(report["fat_rules"][0]["node_id"], "R-TRD-99")
            self.assertEqual(report["fat_rules"][0]["subclause_count"], 3)
            self.assertEqual(len(report["oversized_workflows"]), 1)
            self.assertEqual(
                report["oversized_workflows"][0]["doc_path"],
                "references/形态结构与仓位执行.md",
            )

    def test_v012_heading_fat_rules_timeline_window_and_symmetric_fallback_judge(self) -> None:
        """验证 v0.1.2 修复：标题型 ### `[R-*]` 胖规则检出、时间窗 >900 字软预警及 Pass 3 同家族兜底对称双判。"""
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            (sdir / "references").mkdir()
            (sdir / "SKILL.md").write_text("# 总纲\n精简说明。", encoding="utf-8")
            (sdir / "references" / "核心估值与行业逻辑.md").write_text(
                "# 估值\n## `[W-VAL-01]` 估值流程\n"
                "### `[R-VAL-01]` 标题式胖规则\n"
                + ("核心判据机制详述。" * 100)
                + "\n### `[R-VAL-02]` 正常规则\n简短清晰。\n",
                encoding="utf-8",
            )
            (sdir / "references" / "市场阶段与周期环境.md").write_text(
                "# 市场阶段\n## `[W-MKT-01]` 环境校准\n"
                "### `[R-MKT-05]` `[2021-06-23 ~ ]` 超长开放日记窗\n"
                + ("阶段观察记录。" * 160)
                + "\n",
                encoding="utf-8",
            )
            report = scan_skill_health_hints(sdir, timeline_window_chars_warning=900)
            self.assertEqual([x["node_id"] for x in report["fat_rules"]], ["R-VAL-01"])
            self.assertEqual([x["node_id"] for x in report["fat_timeline_windows"]], ["R-MKT-05"])

        judge = resolve_judge_execution_strategy(
            JudgeExecutionStrategyCode.CROSS_FAMILY_SINGLE_JUDGE,
        )
        pool = ("deepseek_v4_pro_nothink", "gemini_4_helium_medium_host")
        # 正常 Pass 3（Codex，与 Pass 1/2 不同家族）仍保持单裁判 1:1
        normal_p3 = judge.plan_judge_passes(
            PlanJudgePassesParam(
                judge_model_profiles=pool,
                actor_model_profile="codex_gpt_6_1_sol_low",
                pass_index=3,
                peer_actor_profiles=(
                    "deepseek_v4_1_1214_flash_thinking",
                    "gemini_4_helium_medium_host",
                ),
                symmetric_arb_judge_on_same_family=True,
            ),
        )
        self.assertEqual(len(normal_p3), 1)
        self.assertEqual(normal_p3[0].model_profile, "deepseek_v4_pro_nothink")

        # 额度兜底后 Pass 3 回退为 DeepSeek-V4-Pro（与 Pass 1 同家族）-> 自动双家族对称判分防 2:1 偏斜
        fallback_p3 = judge.plan_judge_passes(
            PlanJudgePassesParam(
                judge_model_profiles=pool,
                actor_model_profile="deepseek_v4_pro_nothink",
                pass_index=3,
                peer_actor_profiles=(
                    "deepseek_v4_1_1214_flash_thinking",
                    "gemini_4_helium_medium_host",
                ),
                symmetric_arb_judge_on_same_family=True,
            ),
        )
        self.assertEqual(
            [p.model_profile for p in fallback_p3],
            ["deepseek_v4_pro_nothink", "gemini_4_helium_medium_host"],
        )


if __name__ == "__main__":
    unittest.main()
