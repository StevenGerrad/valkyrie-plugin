"""验证 `0.1.x` 独立状态机完整闭环（热身、2+1 分歧仲裁、R1 双路回补帕累托择优、S1 周期整理等价验收）。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest

from agent.common.enums import ScoringPointType
from agent.common.index import QuestionCoord
from agent.dataset.entity.dataset_entity import (
    DatasetItemMetaEntity,
    DatasetStepEntity,
    DatasetUnitEntity,
    EvalSampleEntity,
    FrozenDatasetEntity,
    OriginalQuoteEntity,
    ScoringPointEntity,
    SourceVideoAnchor,
    TrainingSectionEntity,
)
from agent.training.entity.evaluation_entity import GateDecisionKind, PointVerdict
from agent.training.entity.experiment_entity import (
    ExperimentStatus,
    StepSubPhase,
    WorkerRole,
)
from agent.training.service.state_machine.v0_1_x.dto.training_control_service_dto import (
    CoreGatePolicyOverrideSpec,
    EvaluateStepGateParam,
    InitExperimentParam,
    PrepareStepParam,
    V01StrategyPolicyOverrideSpec,
)
from agent.training.service.state_machine.v0_1_x.dto.training_worker_service_dto import (
    CommitCandidateParam,
    GetTrainingInfoParam,
    PointScoreInput,
    QuestionPredictionInput,
    QuestionScoreInput,
    SubmitPredictionsParam,
    SubmitScoresParam,
)
from agent.training.service.state_machine.v0_1_x.impl import (
    TrainingControlServiceImpl as V01xControl,
    TrainingWorkerServiceImpl as V01xWorker,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.dto.consolidation_trigger_strategy_dto import (
    ConsolidationTriggerStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.dto.eval_execution_strategy_dto import (
    EvalExecutionStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateEvolutionStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.dto.repair_feedback_strategy_dto import (
    RepairFeedbackStrategyCode,
)
from agent.training.storage.impl.local_file.evaluation_shard_repository_impl import (
    LocalEvaluationShardRepository,
)
from agent.training.storage.impl.local_file.experiment_state_repository_impl import (
    LocalExperimentStateRepository,
)
from agent.training.storage.impl.local_file.generation_snapshot_repository_impl import (
    LocalGenerationSnapshotRepository,
)
from ingestion.entity.platform import Platform


class _Id:
    def __init__(self, val: object) -> None:
        self.val = val

    def get_avatar_index(self) -> int:
        return int(self.val)  # type: ignore[arg-type]

    def get_dataset_index(self) -> str:
        return str(self.val)

    def get_experiment_index(self) -> str:
        return str(self.val)

    def get_dispatch_token_index(self) -> str:
        return str(self.val)


class _FakeAvatarDetail:
    def __init__(self, avatar_id: int, slug: str) -> None:
        self.avatar_id = avatar_id
        self.slug = slug

    def get_avatar_index(self) -> int:
        return self.avatar_id

    def get_avatar_slug(self) -> str:
        return self.slug


class _FakeAvatarService:
    async def get_avatar(self, avatar: object) -> _FakeAvatarDetail:
        return _FakeAvatarDetail(avatar.get_avatar_index(), "demo_avatar")  # type: ignore[attr-defined]


class _FakeDatasetRepo:
    def __init__(self) -> None:
        base_dt = datetime(2021, 6, 7, 12, 0, tzinfo=timezone.utc)
        self._items = tuple(
            DatasetItemMetaEntity(
                seq=i,
                ep=i,
                bvid=f"BV1TEST000{i}",
                cid=f"1000{i}",
                material_id=i,
                title=f"第{i}期",
                published_at=base_dt,
                scenario_file=f"s{i}.json",
                scenario_sha256="0" * 64,
                dataset_file=f"d{i}.json",
                dataset_sha256="0" * 64,
            )
            for i in range(1, 4)
        )
        self._steps = tuple(
            DatasetStepEntity(
                step=i,
                start_seq=i,
                end_seq=i,
                seqs=(i,),
                videos=(SourceVideoAnchor(bvid=f"BV1TEST000{i}", cid=f"1000{i}"),),
                published_from=base_dt,
                published_to=base_dt,
            )
            for i in range(1, 4)
        )
        self._catalog = FrozenDatasetEntity(
            dataset_id="ds_v2",
            title="Test",
            avatar_id=1,
            slug="demo_avatar",
            source_channel=Platform.BILIBILI,
            source_series="demo",
            created_at=base_dt,
            items=self._items,
            steps=self._steps,
        )
        self._samples: dict[int, list[EvalSampleEntity]] = {
            i: [
                EvalSampleEntity(
                    coord=QuestionCoord(seq=i, sample_index=1),
                    published_at=base_dt,
                    topic_key=f"公司{i}",
                    related_topics=(f"公司{i}",),
                    question=f"请问对公司{i}怎么看？",
                    conclusion=f"看好公司{i}",
                    judgment_text=f"公司{i}基本面扎实",
                    quotes=(OriginalQuoteEntity(locator="t=0-10", text="原话"),),
                    scoring_points=(
                        ScoringPointEntity(
                            point_index=1,
                            point_type=ScoringPointType.CONCLUSION,
                            text="看好",
                            locators=("t=0-10",),
                        ),
                    ),
                ),
            ]
            for i in range(1, 4)
        }

    def get_dataset(self, avatar: object, dataset: object) -> FrozenDatasetEntity:
        return self._catalog

    def list_units_by_step(
        self, avatar: object, dataset: object, step: int,
    ) -> list[DatasetUnitEntity]:
        it = self._items[step - 1]
        return [
            DatasetUnitEntity(
                step=step,
                seq=it.seq,
                source_id=f"bilibili:{it.bvid}:{it.cid}",
                published_at=it.published_at,
                title=it.title,
                sections=(
                    TrainingSectionEntity(
                        section_index=1,
                        topic_key=f"公司{step}",
                        locator="t=0-10",
                        content=f"公司{step}护城河深厚",
                    ),
                ),
            ),
        ]

    def get_eval_samples_by_seqs(
        self, avatar: object, dataset: object, seqs: list[int],
    ) -> dict[int, list[EvalSampleEntity]]:
        return {sq: list(self._samples.get(sq, [])) for sq in seqs}


class TestV01xStateMachine(unittest.TestCase):
    """直接验证独立重构后的 `v0_1_x` 状态机控制服务与工作者服务全闭环。"""

    def test_v01_end_to_end_2plus1_r1_pareto_and_s1_consolidation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            skeleton = ws / "skeleton"
            skeleton.mkdir(parents=True, exist_ok=True)
            (skeleton / "SKILL.md").write_text("# Demo Skill\n", encoding="utf-8")

            avatar_svc = _FakeAvatarService()
            ds_repo = _FakeDatasetRepo()
            state_repo = LocalExperimentStateRepository(ws / "training")
            eval_repo = LocalEvaluationShardRepository(ws / "training")
            snap_repo = LocalGenerationSnapshotRepository(
                ws / "training", ws / "skills", skeleton_dir_override=skeleton,
            )

            ctrl = V01xControl(avatar_svc, ds_repo, state_repo, eval_repo, snap_repo)  # type: ignore[arg-type]
            work = V01xWorker(avatar_svc, ds_repo, state_repo, eval_repo, snap_repo)  # type: ignore[arg-type]

            async def _run() -> None:
                av, ds, exp = _Id(1), _Id("ds_v2"), _Id("exp_v01_test")
                st = await ctrl.init_experiment(
                    av,
                    ds,
                    InitExperimentParam(
                        experiment_id="exp_v01_test",
                        skill_version="v0.1.0",
                        warmup_end_step=1,
                        max_step=2,
                        core_policy=CoreGatePolicyOverrideSpec(
                            min_effective_questions=1,
                            min_regression_questions=1,
                            forward_pass_score=0.1,
                            regression_min_score=0.1,
                        ),
                        v01_policy=V01StrategyPolicyOverrideSpec(
                            eval_execution_strategy=EvalExecutionStrategyCode.SAME_TIER_ADAPTIVE_2_PLUS_1,
                            eval_model_profiles=[
                                "deepseek_v4_1_1214_flash_thinking",
                                "codex_gpt_6_1_terra_medium",
                                "gemini_4_helium_medium_host",
                            ],
                            repair_feedback_strategy=RepairFeedbackStrategyCode.MINIBATCH_ANCHORED_PATCH,
                            repair_trigger_score=0.80,
                            candidate_evolution_strategy=CandidateEvolutionStrategyCode.CONDITIONAL_LOCAL_PARETO_K2,
                            consolidation_trigger_strategy=ConsolidationTriggerStrategyCode.PERIODIC_SLEEP,
                            sleep_interval_steps=2,
                        ),
                    ),
                )
                self.assertEqual(st.state_machine_version, "0.1.x")
                self.assertEqual(st.core_policy.actor_shard_size, 5)
                self.assertIsNotNone(st.experiment_config_path)
                self.assertTrue(Path(st.experiment_config_path).exists())  # type: ignore[arg-type]
                self.assertIn("deepseek_v4_1_1214_flash_thinking", st.resolved_model_snapshots)

                # Step 1: Warmup
                st = await ctrl.prepare_step(av, exp, PrepareStepParam(expected_revision=st.revision))
                b1_tok = st.step_progress.active_tokens[0]  # type: ignore[union-attr]
                self.assertEqual(b1_tok.model_profile, "gemini_4_helium_medium_host")
                info = await work.get_training_info(av, _Id(b1_tok.dispatch_token), GetTrainingInfoParam())
                self.assertEqual(info.dataset_id, "ds_v2")
                self.assertEqual(len(info.units), 1)
                await work.commit_candidate_generation(
                    av, _Id(b1_tok.dispatch_token), CommitCandidateParam(change_summary="warmup"),
                )
                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                dec1 = await ctrl.evaluate_step_gate(av, exp, EvaluateStepGateParam(expected_revision=st.revision))
                self.assertEqual(dec1.decision, GateDecisionKind.PROMOTE_WARMUP)
                self.assertEqual(dec1.current_step, 2)

                # Step 2: 2+1 仲裁 + R1 双路回补择优 + S1 周期整理验收
                st = await ctrl.prepare_step(av, exp, PrepareStepParam(expected_revision=dec1.revision))
                tokens = st.step_progress.active_tokens  # type: ignore[union-attr]
                a1_toks = [t for t in tokens if t.role == WorkerRole.A1_FORWARD_ACTOR]
                b1_tok = [t for t in tokens if t.role == WorkerRole.B1_TRAINER][0]
                self.assertEqual(len(a1_toks), 2)

                for tok in a1_toks:
                    q_sh = await work.get_exam_questions(av, _Id(tok.dispatch_token))
                    self.assertEqual(q_sh.dataset_id, "ds_v2")
                    await work.submit_exam_predictions(
                        av,
                        _Id(tok.dispatch_token),
                        SubmitPredictionsParam(
                            answers=[
                                QuestionPredictionInput(
                                    key=q.key, answer="看好", reasoning="理由", cited_refs=["R-1"],
                                )
                                for q in q_sh.questions
                            ],
                        ),
                    )
                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                a2_toks = [t for t in st.step_progress.active_tokens if t.role == WorkerRole.A2_FORWARD_JUDGE]  # type: ignore[union-attr]
                for idx, tok in enumerate(a2_toks):
                    pkt = await work.get_scoring_packet(av, _Id(tok.dispatch_token))
                    verdict = PointVerdict.HIT if idx == 0 else PointVerdict.MISS
                    await work.submit_exam_scores(
                        av,
                        _Id(tok.dispatch_token),
                        SubmitScoresParam(
                            scores=[
                                QuestionScoreInput(
                                    key=it.key,
                                    point_scores=[PointScoreInput(point_index=1, verdict=verdict, rationale="ok")],
                                )
                                for it in pkt.items
                            ],
                        ),
                    )
                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                a1_pass3 = [
                    t for t in st.step_progress.active_tokens  # type: ignore[union-attr]
                    if t.role == WorkerRole.A1_FORWARD_ACTOR and t.pass_index == 3
                ]
                self.assertEqual(len(a1_pass3), 1)
                q_sh3 = await work.get_exam_questions(av, _Id(a1_pass3[0].dispatch_token))
                await work.submit_exam_predictions(
                    av,
                    _Id(a1_pass3[0].dispatch_token),
                    SubmitPredictionsParam(
                        answers=[
                            QuestionPredictionInput(key=q.key, answer="看好", reasoning="仲裁")
                            for q in q_sh3.questions
                        ],
                    ),
                )
                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                a2_p3 = [t for t in st.step_progress.active_tokens if t.role == WorkerRole.A2_FORWARD_JUDGE][0]  # type: ignore[union-attr]
                pkt3 = await work.get_scoring_packet(av, _Id(a2_p3.dispatch_token))
                await work.submit_exam_scores(
                    av,
                    _Id(a2_p3.dispatch_token),
                    SubmitScoresParam(
                        scores=[
                            QuestionScoreInput(
                                key=it.key,
                                point_scores=[PointScoreInput(point_index=1, verdict=PointVerdict.HIT, rationale="arb")],
                            )
                            for it in pkt3.items
                        ],
                    ),
                )

                # B1 -> B2/B3 MISS -> R1 双路回补
                await work.commit_candidate_generation(
                    av, _Id(b1_tok.dispatch_token), CommitCandidateParam(change_summary="step2"),
                )
                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                for tok in [t for t in st.step_progress.active_tokens if t.role == WorkerRole.B2_REGRESSION_ACTOR]:  # type: ignore[union-attr]
                    q_sh = await work.get_exam_questions(av, _Id(tok.dispatch_token))
                    await work.submit_exam_predictions(
                        av,
                        _Id(tok.dispatch_token),
                        SubmitPredictionsParam(
                            answers=[
                                QuestionPredictionInput(key=q.key, answer="不确定", reasoning="漏学")
                                for q in q_sh.questions
                            ],
                        ),
                    )
                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                for tok in [t for t in st.step_progress.active_tokens if t.role == WorkerRole.B3_REGRESSION_JUDGE]:  # type: ignore[union-attr]
                    pkt = await work.get_scoring_packet(av, _Id(tok.dispatch_token))
                    await work.submit_exam_scores(
                        av,
                        _Id(tok.dispatch_token),
                        SubmitScoresParam(
                            scores=[
                                QuestionScoreInput(
                                    key=it.key,
                                    point_scores=[PointScoreInput(point_index=1, verdict=PointVerdict.MISS, rationale="miss")],
                                )
                                for it in pkt.items
                            ],
                        ),
                    )

                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                dec_r = await ctrl.evaluate_step_gate(av, exp, EvaluateStepGateParam(expected_revision=st.revision))
                self.assertEqual(dec_r.decision, GateDecisionKind.WAIT_REPAIR)

                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                r1_toks = [t for t in st.step_progress.active_tokens if t.role == WorkerRole.R1_REPAIRER]  # type: ignore[union-attr]
                self.assertEqual(len(r1_toks), 2)
                self.assertEqual(
                    {t.model_profile for t in r1_toks},
                    {"codex_gpt_6_1_terra_medium", "gemini_4_helium_medium_host"},
                )
                for r_tok in r1_toks:
                    rpkt = await work.get_repair_packet(av, _Id(r_tok.dispatch_token))
                    self.assertEqual(rpkt.dataset_id, "ds_v2")
                    self.assertGreaterEqual(len(rpkt.failed_items), 1)
                    await work.commit_candidate_generation(
                        av, _Id(r_tok.dispatch_token), CommitCandidateParam(change_summary=f"repair {r_tok.candidate_id}"),
                    )

                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                self.assertEqual(st.step_progress.sub_phase, StepSubPhase.REPAIR_VERIFYING)  # type: ignore[union-attr]
                for rv_tok in [t for t in st.step_progress.active_tokens if t.role == WorkerRole.B2_REGRESSION_ACTOR]:  # type: ignore[union-attr]
                    q_sh = await work.get_exam_questions(av, _Id(rv_tok.dispatch_token))
                    await work.submit_exam_predictions(
                        av,
                        _Id(rv_tok.dispatch_token),
                        SubmitPredictionsParam(
                            answers=[
                                QuestionPredictionInput(key=q.key, answer="看好", reasoning="回补后命中")
                                for q in q_sh.questions
                            ],
                        ),
                    )
                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                for rj_tok in [t for t in st.step_progress.active_tokens if t.role == WorkerRole.B3_REGRESSION_JUDGE]:  # type: ignore[union-attr]
                    pkt = await work.get_scoring_packet(av, _Id(rj_tok.dispatch_token))
                    await work.submit_exam_scores(
                        av,
                        _Id(rj_tok.dispatch_token),
                        SubmitScoresParam(
                            scores=[
                                QuestionScoreInput(
                                    key=it.key,
                                    point_scores=[PointScoreInput(point_index=1, verdict=PointVerdict.HIT, rationale="fixed")],
                                )
                                for it in pkt.items
                            ],
                        ),
                    )

                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                dec_s = await ctrl.evaluate_step_gate(av, exp, EvaluateStepGateParam(expected_revision=st.revision))
                self.assertEqual(dec_s.decision, GateDecisionKind.WAIT_CONSOLIDATION)

                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                s1_tok = [t for t in st.step_progress.active_tokens if t.role == WorkerRole.S1_CONSOLIDATOR][0]  # type: ignore[union-attr]
                self.assertEqual(s1_tok.model_profile, "codex_gpt_6_1_terra_medium")
                cpkt = await work.get_consolidation_packet(av, _Id(s1_tok.dispatch_token))
                self.assertGreater(cpkt.current_markdown_chars, 0)
                await work.commit_candidate_generation(
                    av, _Id(s1_tok.dispatch_token), CommitCandidateParam(change_summary="consolidated"),
                )

                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                for cv_tok in [t for t in st.step_progress.active_tokens if t.role == WorkerRole.B2_REGRESSION_ACTOR]:  # type: ignore[union-attr]
                    q_sh = await work.get_exam_questions(av, _Id(cv_tok.dispatch_token))
                    await work.submit_exam_predictions(
                        av,
                        _Id(cv_tok.dispatch_token),
                        SubmitPredictionsParam(
                            answers=[
                                QuestionPredictionInput(key=q.key, answer="看好", reasoning="整理等价")
                                for q in q_sh.questions
                            ],
                        ),
                    )
                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                for cj_tok in [t for t in st.step_progress.active_tokens if t.role == WorkerRole.B3_REGRESSION_JUDGE]:  # type: ignore[union-attr]
                    pkt = await work.get_scoring_packet(av, _Id(cj_tok.dispatch_token))
                    await work.submit_exam_scores(
                        av,
                        _Id(cj_tok.dispatch_token),
                        SubmitScoresParam(
                            scores=[
                                QuestionScoreInput(
                                    key=it.key,
                                    point_scores=[PointScoreInput(point_index=1, verdict=PointVerdict.HIT, rationale="eq")],
                                )
                                for it in pkt.items
                            ],
                        ),
                    )

                st = await ctrl.get_experiment_status(av, exp)  # type: ignore[assignment]
                dec_final = await ctrl.evaluate_step_gate(av, exp, EvaluateStepGateParam(expected_revision=st.revision))
                self.assertEqual(dec_final.decision, GateDecisionKind.PROMOTE)
                self.assertEqual(dec_final.experiment_status, ExperimentStatus.COMPLETED)

            asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
