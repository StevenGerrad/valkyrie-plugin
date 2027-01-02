"""验证 `v0.2.x` 新增的 5 族多态策略（脱敏、防泄露 Linter、前向分层聚簇、回归聚簇、防泄露探针）与宏观步索引。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from agent.common.errors import ConfigurationError
from agent.common.index import QuestionCoord
from agent.dataset.storage.impl.local_file.frozen_dataset_repository_impl import (
    LocalFrozenDatasetRepository,
)
from agent.training.entity.regression_pool_entity import PoolQuestionRefEntity
from agent.training.service.state_machine.v0_2_x.strategy.audit.leakage_probe.dto.leakage_probe_strategy_dto import (
    BuildLeakageProbeReportParam,
    LeakageProbeStrategyCode,
    ShouldRunLeakageProbeParam,
)
from agent.training.service.state_machine.v0_2_x.strategy.audit.leakage_probe.impl.leakage_probe_strategy_registry import (
    resolve_leakage_probe_strategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.dto.anti_leak_linter_strategy_dto import (
    AntiLeakLinterStrategyCode,
    RunAntiLeakLintParam,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.impl.anti_leak_linter_strategy_registry import (
    resolve_anti_leak_linter_strategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.dto.material_mask_strategy_dto import (
    ApplyMaterialMaskParam,
    MaskSectionInput,
    MaskUnitInput,
    TrainingMaterialMaskStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.impl.material_mask_strategy_registry import (
    resolve_material_mask_strategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.evaluation.forward_sampler.dto.forward_sampler_strategy_dto import (
    ForwardCandidateQuestion,
    ForwardEvalSamplerStrategyCode,
    SampleForwardQuestionsParam,
)
from agent.training.service.state_machine.v0_2_x.strategy.evaluation.forward_sampler.impl.forward_sampler_strategy_registry import (
    resolve_forward_eval_sampler_strategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.regression.cluster_selector.dto.cluster_selector_strategy_dto import (
    ClusteredRegressionSelectorStrategyCode,
    SelectClusteredRegressionParam,
)
from agent.training.service.state_machine.v0_2_x.strategy.regression.cluster_selector.impl.cluster_selector_strategy_registry import (
    resolve_clustered_regression_selector_strategy,
)

_CST = timezone(timedelta(hours=8))


class _DummyAvatar:
    def __init__(self, slug: str) -> None:
        self._slug = slug

    def get_avatar_index(self) -> int:
        return 1

    def get_avatar_slug(self) -> str:
        return self._slug


class _DummyDataset:
    def __init__(self, ds_id: str) -> None:
        self._ds_id = ds_id

    def get_dataset_index(self) -> str:
        return self._ds_id


class V02xStrategiesTest(unittest.TestCase):
    """覆盖 `v0.2.x` 5 族策略实现与注册中心。"""

    def test_material_mask_strategies(self) -> None:
        self.assertEqual(len(TrainingMaterialMaskStrategyCode), 3)
        pub_dt = datetime(2021, 6, 15, 14, 0, 0, tzinfo=_CST)
        unit = MaskUnitInput(
            seq=1,
            source_ref="bilibili:BV100001:1001",
            title="2021年6月 腾讯控股与美团观察",
            published_at=pub_dt,
            sections=(
                MaskSectionInput(
                    topic_key="腾讯控股",
                    locator="00:00-00:30",
                    content="2021年6月15日腾讯控股(00700.HK)游戏现金流稳健，2021Q1财报强劲。",
                ),
            ),
        )

        # 1. entity_and_date_masked
        strat = resolve_material_mask_strategy(
            TrainingMaterialMaskStrategyCode.ENTITY_AND_DATE_MASKED,
        )
        res = strat.apply_mask(
            ApplyMaterialMaskParam(
                units=(unit,),
                known_entities=frozenset({"腾讯控股", "美团"}),
                anchor_datetime=pub_dt,
            ),
        )
        self.assertEqual(len(res.units), 1)
        m_unit = res.units[0]
        self.assertNotIn("2021", m_unit.published_display)
        self.assertNotIn("腾讯控股", m_unit.sections[0].content)
        self.assertNotIn("00700", m_unit.sections[0].content)
        self.assertNotIn("2021", m_unit.sections[0].content)
        self.assertIn("[标的_", m_unit.sections[0].content)
        self.assertTrue(res.suppress_background_tools)

        # 2. date_only_masked
        date_only = resolve_material_mask_strategy(
            TrainingMaterialMaskStrategyCode.DATE_ONLY_MASKED,
        )
        res2 = date_only.apply_mask(
            ApplyMaterialMaskParam(
                units=(unit,),
                known_entities=frozenset({"腾讯控股"}),
                anchor_datetime=pub_dt,
            ),
        )
        self.assertIn("腾讯控股", res2.units[0].sections[0].content)
        self.assertNotIn("2021年6月15日", res2.units[0].sections[0].content)
        self.assertFalse(res2.suppress_background_tools)

        # 3. raw_unmasked
        raw = resolve_material_mask_strategy(TrainingMaterialMaskStrategyCode.RAW_UNMASKED)
        res3 = raw.apply_mask(
            ApplyMaterialMaskParam(
                units=(unit,),
                known_entities=frozenset({"腾讯控股"}),
                anchor_datetime=pub_dt,
            ),
        )
        self.assertIn("腾讯控股", res3.units[0].sections[0].content)
        self.assertIn("2021-06-15", res3.units[0].published_display)
        self.assertFalse(res3.suppress_background_tools)

        with self.assertRaises(ValueError):
            resolve_material_mask_strategy("nonexistent_mask")

    def test_anti_leak_linter_strategies(self) -> None:
        self.assertEqual(len(AntiLeakLinterStrategyCode), 3)
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "skill"
            (skill_dir / "references").mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text("# 框架\n保持客观。\n", encoding="utf-8")
            (skill_dir / "references" / "rules.md").write_text(
                "## R-01\n- 2021-06-30 某公司动态市盈率 175倍，作为快递一哥曾先10转6再10转5，顺丰控股需谨慎。\n",
                encoding="utf-8",
            )

            strict = resolve_anti_leak_linter_strategy(
                AntiLeakLinterStrategyCode.STRICT_DATE_AND_FINGERPRINT,
            )
            res = strict.lint_workspace(
                RunAntiLeakLintParam(
                    workspace_dir=skill_dir,
                    forbidden_entity_names=frozenset({"顺丰控股"}),
                ),
            )
            self.assertFalse(res.passed)
            cats = {v.category for v in res.violations}
            self.assertIn("calendar_date", cats)
            self.assertIn("entity_name", cats)
            self.assertIn("quasi_fingerprint", cats)

            # warn_only 仅告警不阻断
            warn_only = resolve_anti_leak_linter_strategy(
                AntiLeakLinterStrategyCode.WARN_ONLY,
            )
            w_res = warn_only.lint_workspace(
                RunAntiLeakLintParam(
                    workspace_dir=skill_dir,
                    forbidden_entity_names=frozenset({"顺丰控股"}),
                ),
            )
            self.assertTrue(w_res.passed)
            self.assertGreaterEqual(len(w_res.warnings), 3)

            # 清理为纯净抽象规则后 strict 应通过
            (skill_dir / "references" / "rules.md").write_text(
                "## R-01\n- 当低壁垒周期型标的估值处于历史极高位且资本开支激进时，应坚持防御观望。\n",
                encoding="utf-8",
            )
            clean_res = strict.lint_workspace(
                RunAntiLeakLintParam(
                    workspace_dir=skill_dir,
                    forbidden_entity_names=frozenset({"顺丰控股"}),
                ),
            )
            self.assertTrue(clean_res.passed)
            self.assertEqual(clean_res.violations, ())

    def test_forward_sampler_strategies(self) -> None:
        self.assertEqual(len(ForwardEvalSamplerStrategyCode), 3)
        candidates: list[ForwardCandidateQuestion] = []
        for seq in (1, 2, 3, 4):
            for qi in range(1, 7):
                candidates.append(
                    ForwardCandidateQuestion(
                        coord=QuestionCoord(seq=seq, sample_index=qi),
                        topic_key=f"公司{seq}",
                        related_topics=(f"公司{seq}",),
                        is_defensive=(qi % 2 == 0),
                    ),
                )

        strat = resolve_forward_eval_sampler_strategy(
            ForwardEvalSamplerStrategyCode.STRATIFIED_CLUSTERED_UNSEEN_FIRST,
        )
        res = strat.sample_questions(
            SampleForwardQuestionsParam(
                candidates=tuple(candidates),
                target_sample_size=12,
                seen_named_topics=frozenset({"公司1"}),
                actor_shard_size=4,
                seed="exp-test:s2",
            ),
        )
        self.assertEqual(len(res.selected_coords), 12)
        selected_seqs = {c.seq for c in res.selected_coords}
        self.assertLessEqual(len(selected_seqs), 4)
        self.assertGreater(res.unseen_company_count, 0)

        # all_in_step 返回全部
        all_strat = resolve_forward_eval_sampler_strategy(
            ForwardEvalSamplerStrategyCode.ALL_IN_STEP,
        )
        all_res = all_strat.sample_questions(
            SampleForwardQuestionsParam(
                candidates=tuple(candidates),
                target_sample_size=10,
                actor_shard_size=4,
                seed="s",
            ),
        )
        self.assertEqual(len(all_res.selected_coords), len(candidates))

    def test_cluster_selector_strategies(self) -> None:
        self.assertEqual(len(ClusteredRegressionSelectorStrategyCode), 2)
        cur_refs: list[PoolQuestionRefEntity] = []
        hist_refs: list[PoolQuestionRefEntity] = []
        for seq in (1, 2, 3, 4):
            pub = datetime(2021, 6, seq, 12, 0, 0, tzinfo=_CST)
            for qi in range(1, 6):
                ref = PoolQuestionRefEntity(
                    coord=QuestionCoord(seq=seq, sample_index=qi),
                    step=1 if seq <= 2 else (2 if seq == 3 else 3),
                    topic_key=f"公司{seq}",
                    published_at=pub,
                    related_topics=(f"公司{seq}",),
                    last_cited_refs=("R-01",) if seq == 2 else (),
                    last_score=0.4 if (seq == 1 and qi <= 2) else 0.9,
                )
                if seq == 4:
                    cur_refs.append(ref)
                else:
                    hist_refs.append(ref)

        strat = resolve_clustered_regression_selector_strategy(
            ClusteredRegressionSelectorStrategyCode.CLUSTERED_CURRENT_IMPACTED_RANDOM,
        )
        res = strat.select_questions(
            SelectClusteredRegressionParam(
                current_step_refs=tuple(cur_refs),
                eligible_historical_refs=tuple(hist_refs),
                changed_rule_ids=frozenset({"R-01"}),
                target_total_size=12,
                actor_shard_size=4,
                seed="exp-test:s3",
            ),
        )
        self.assertEqual(len(res.selected_refs), 12)
        seqs = {r.coord.seq for r in res.selected_refs}
        self.assertIn(4, seqs)
        self.assertIn(2, seqs)

    def test_leakage_probe_strategy(self) -> None:
        self.assertEqual(len(LeakageProbeStrategyCode), 2)
        strat = resolve_leakage_probe_strategy(LeakageProbeStrategyCode.MILESTONE_TRI_AUDIT)

        self.assertFalse(
            strat.should_trigger(
                ShouldRunLeakageProbeParam(
                    step=2,
                    max_step=10,
                    is_warmup=False,
                    already_attempted=False,
                    interval_steps=5,
                ),
            ),
        )
        self.assertTrue(
            strat.should_trigger(
                ShouldRunLeakageProbeParam(
                    step=5,
                    max_step=10,
                    is_warmup=False,
                    already_attempted=False,
                    interval_steps=5,
                ),
            ),
        )

        pair = strat.build_probe_pair(
            source_seq=1,
            source_sample_index=1,
            question_text="2021年6月顺丰控股估值处于高位，是否建议此时追高建仓？",
            entity_names=("顺丰控股",),
            original_answer_text="不建议追高，应保持谨慎观望。",
            pair_ordinal=1,
        )
        self.assertNotIn("顺丰控股", pair.blindfold_question)
        self.assertNotIn("2021", pair.blindfold_question)

        report = strat.evaluate_report(
            BuildLeakageProbeReportParam(
                pairs=(pair,),
                probe_answers={
                    pair.blindfold_coord: "不建议追高，估值偏高应维持观望。",
                    pair.counterfactual_coord: "基本面和估值大幅改善后值得配置，建议逢低吸纳分批建仓。",
                },
                unseen_company_mean=0.72,
                seen_company_mean=0.75,
            ),
        )
        self.assertEqual(report.pair_count, 1)
        self.assertEqual(report.blindfold_consistency_rate, 1.0)
        self.assertEqual(report.counterfactual_flip_rate, 1.0)

    def test_real_dataset_v2_macro_loads_if_present(self) -> None:
        ws_dataset = Path("f:/research/project/valkyrie-plugin/dataset")
        macro_path = ws_dataset / "shi_shi_jiu_cai" / "dataset_v2_macro.json"
        if not macro_path.exists():
            self.skipTest("本地未生成 dataset_v2_macro.json")
        repo = LocalFrozenDatasetRepository(ws_dataset)
        av = _DummyAvatar("shi_shi_jiu_cai")
        ds = _DummyDataset("dataset_v2_macro")
        catalog = repo.get_dataset(av, ds)
        self.assertEqual(catalog.step_count(), 90)
        self.assertEqual(catalog.unit_count(), 848)
        s1_units = repo.list_units_by_step(av, ds, 1)
        self.assertGreaterEqual(len(s1_units), 5)
        step1 = catalog.get_step(1)
        self.assertIsNotNone(step1)
        assert step1 is not None
        s1_samples = repo.get_eval_samples_by_seqs(av, ds, step1.seqs)
        self.assertGreaterEqual(len(s1_samples), 5)
        self.assertGreaterEqual(sum(len(v) for v in s1_samples.values()), 50)


if __name__ == "__main__":
    unittest.main()
