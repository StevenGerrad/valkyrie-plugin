"""验证 `v0.2.x` 外置配置零兜底加载、教授蓝图冷启动、脱敏 Map-Reduce、防泄露拦截、聚簇同时间戳分片与 V1 探针闭环。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from agent.common.errors import AgentError, ConfigurationError
from agent.dataset.storage.impl.local_file.frozen_dataset_repository_impl import (
    LocalFrozenDatasetRepository,
)
from agent.test.fixture_builder import build_synthetic_workspace
from agent.training.entity.evaluation_entity import GateDecisionKind
from agent.training.entity.experiment_entity import (
    EvalTrack,
    ExperimentStatus,
    WorkerRole,
)
from agent.training.service.state_machine.v0_2_x.config import (
    resolve_v02_experiment_config,
)
from agent.training.service.state_machine.v0_2_x.dto.training_control_service_dto import (
    CoreGatePolicyOverrideSpec,
    EvaluateStepGateParam,
    InitV02ExperimentParam,
    PrepareStepParam,
    V02StrategyPolicyOverrideSpec,
)
from agent.training.service.state_machine.v0_2_x.dto.training_worker_service_dto import (
    CommitCandidateParam,
    GetTrainingInfoParam,
    PointScoreInput,
    ProvenanceNodeUpsertInput,
    ProvenancePatchInput,
    ProvenanceSourceInput,
    QuestionCoordModel,
    QuestionPredictionInput,
    QuestionScoreInput,
    SubmitExtractionNoteParam,
    SubmitPredictionsParam,
    SubmitScoresParam,
)
from agent.training.service.state_machine.v0_2_x.impl import (
    TrainingControlServiceImpl,
    TrainingWorkerServiceImpl,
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
from ingestion.service.avatar_read.impl.avatar_read_service_impl import (
    AvatarReadServiceImpl,
)
from ingestion.storage.impl.local_file.avatar_repository_impl import (
    LocalAvatarRepository,
)


class _AvatarId:
    def __init__(self, value: int) -> None:
        self._v = value

    def get_avatar_index(self) -> int:
        return self._v


class _DatasetId:
    def __init__(self, value: str) -> None:
        self._v = value

    def get_dataset_index(self) -> str:
        return self._v


class _ExperimentId:
    def __init__(self, value: str) -> None:
        self._v = value

    def get_experiment_index(self) -> str:
        return self._v


class _TokenId:
    def __init__(self, value: str) -> None:
        self._v = value

    def get_dispatch_token_index(self) -> str:
        return self._v


def _setup_v02_blueprint_and_skills(workspace: Path) -> None:
    """在合成工作区中补齐 `v0.2.0` 通用技能与博主专属教授蓝图骨架。"""
    bp_dir = (
        workspace / "agent" / "training" / "avatars" / "test_blogger"
        / "v0" / "v0_2" / "v0_2_0"
    )
    sk_dir = bp_dir / "avatar-skeleton"
    (sk_dir / "references").mkdir(parents=True, exist_ok=True)
    (bp_dir / "professor-catalog.md").write_text(
        "# 教授参考目录\n1. 核心估值与商业壁垒\n2. 交易纪律与风控\n",
        encoding="utf-8",
    )
    (sk_dir / "SKILL.md").write_text(
        "---\nname: test-avatar-v02\ndescription: v0.2.0 蓝图骨架\n---\n\n# 核心框架\n\n"
        "```mermaid\nflowchart TD\n    A[接收问题] --> B[核心估值与商业壁垒]\n```\n",
        encoding="utf-8",
    )
    (sk_dir / "regime_state.md").write_text("# 市场状态卡\n", encoding="utf-8")
    (sk_dir / "references" / "核心估值与商业壁垒.md").write_text("# 核心估值与商业壁垒\n", encoding="utf-8")
    (sk_dir / "references" / "provenance.json").write_text(
        json.dumps({"schema_version": 2, "nodes": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (sk_dir / "references" / "provenance_archive.json").write_text(
        json.dumps({"schema_version": 2, "archived_nodes": {}}, ensure_ascii=False),
        encoding="utf-8",
    )

    skill_ver = workspace / "agent" / "training" / "skill" / "v0" / "v0_2" / "v0_2_0"
    for sub in ("distill-avatar", "repair-avatar", "consolidate-avatar", "eval-contracts"):
        (skill_ver / sub).mkdir(parents=True, exist_ok=True)
        (skill_ver / sub / "SKILL.md").write_text(f"# {sub}\n", encoding="utf-8")


class V02xStateMachineTest(unittest.IsolatedAsyncioTestCase):
    """验证 `v0.2.x` 配置零兜底与完整状态机流转。"""

    def test_config_loader_zero_fallback_raises_on_missing_field(self) -> None:
        cfg = resolve_v02_experiment_config()
        self.assertEqual(cfg.skill_version, "v0.2.0")
        self.assertEqual(cfg.avatar_blueprint_version, "v0.2.0")
        self.assertEqual(
            cfg.v02_policy.training_material_mask_strategy.value,
            "entity_and_date_masked",
        )
        self.assertEqual(
            cfg.v02_policy.anti_leak_linter_strategy.value,
            "strict_date_and_fingerprint",
        )

        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "broken.jsonc"
            broken.write_text('{"skill_version": "v0.2.0"}', encoding="utf-8")
            with self.assertRaises(ConfigurationError):
                resolve_v02_experiment_config(default_config_path=broken)

    async def test_v02x_end_to_end_masked_linter_clustered_and_v1_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = build_synthetic_workspace(Path(tmp))
            _setup_v02_blueprint_and_skills(ws)

            avatar_svc = AvatarReadServiceImpl(LocalAvatarRepository(ws / "data"))
            ds_repo = LocalFrozenDatasetRepository(ws / "dataset")
            state_repo = LocalExperimentStateRepository(ws / "training")
            eval_repo = LocalEvaluationShardRepository(ws / "training")
            snap_repo = LocalGenerationSnapshotRepository(
                ws / "training",
                ws / "agent" / "training" / "skill",
                avatars_root=ws / "agent" / "training" / "avatars",
            )
            ctrl = TrainingControlServiceImpl(
                avatar_svc,
                ds_repo,
                state_repo,
                eval_repo,
                snap_repo,
                skill_root=ws / "agent" / "training" / "skill",
            )
            worker = TrainingWorkerServiceImpl(
                avatar_svc, ds_repo, state_repo, eval_repo, snap_repo,
            )

            av = _AvatarId(1)
            ds = _DatasetId("common_dataset")
            exp_id = _ExperimentId("exp-v02-unit")

            # 1. init_experiment（小参数开启全部核心机制：S1 每 2 步、V1 每 2 步、单路快速跑通）
            st = await ctrl.init_experiment(
                av,
                ds,
                InitV02ExperimentParam(
                    experiment_id="exp-v02-unit",
                    warmup_end_step=1,
                    max_step=2,
                    core_policy=CoreGatePolicyOverrideSpec(
                        actor_shard_size=4,
                        regression_sample_size=4,
                    ),
                    v02_policy=V02StrategyPolicyOverrideSpec(
                        eval_execution_strategy="single_model_single_pass",
                        eval_repeat_k=1,
                        eval_model_profiles=["deepseek_v4_pro_nothink"],
                        judge_model_profiles=["deepseek_v4_pro_nothink"],
                        extractor_model_profiles=["deepseek_v4_pro_nothink"],
                        extractor_passes_per_chunk=1,
                        forward_eval_sample_size=4,
                        sleep_interval_steps=2,
                        consolidation_size_chars_threshold=5000,
                        leakage_probe_interval_steps=2,
                        leakage_probe_sample_size=2,
                    ),
                ),
            )
            self.assertEqual(st.state_machine_version, "0.2.x")
            self.assertEqual(st.avatar_blueprint_version, "v0.2.0")
            self.assertEqual(st.status, ExperimentStatus.WARMUP)
            self.assertTrue(Path(st.professor_catalog_path).exists())

            # 2. Step 1 (WARMUP): prepare -> B1_EXTRACTOR (masked, no max_as_of) -> B1_TRAINER
            st = await ctrl.prepare_step(av, exp_id, PrepareStepParam(expected_revision=st.revision))
            ext_tokens = [t for t in st.active_tokens if t.role == WorkerRole.B1_EXTRACTOR]
            self.assertGreaterEqual(len(ext_tokens), 1)
            # 脱敏模式下 B1_EXTRACTOR 的 max_as_of 必须为 None，且 extra_read_dirs 含教授目录
            for et in ext_tokens:
                self.assertIsNone(et.max_as_of)
                self.assertTrue(any("v0_2_0" in p for p in et.extra_read_dirs))
                tinfo = await worker.get_training_info(
                    av, _TokenId(et.token), GetTrainingInfoParam(),
                )
                self.assertEqual(tinfo.material_mask_strategy, "entity_and_date_masked")
                self.assertNotIn("腾讯控股", tinfo.units[0].sections[0].content)
                self.assertNotIn("2025", tinfo.units[0].published_display)
                ext_res = await worker.submit_extraction_note(
                    av,
                    _TokenId(et.token),
                    SubmitExtractionNoteParam(
                        summary="高现金流核心资产低估时具备防御配置价值",
                        key_points=["单票仓位严控上限且严禁加杠杆"],
                        causal_chains=["现金流稳健 -> 下行空间受限 -> 可左侧分批配置"],
                    ),
                )
            self.assertTrue(ext_res.architect_ready)

            st = await ctrl.get_experiment_status(av, exp_id)
            assert st is not None
            b1_tok = next(t for t in st.active_tokens if t.role == WorkerRole.B1_TRAINER)
            ws_dir = Path(b1_tok.allowed_write_dir or "")
            self.assertTrue((ws_dir / "SKILL.md").exists())

            # 3. 测试 AntiLeakLinter 静默拦截（写入真实年份与标的名称应被阻断）
            rule_file = ws_dir / "references" / "核心估值与商业壁垒.md"
            rule_file.write_text(
                "# 核心估值与商业壁垒\n\n## R-01\n- 2025-01-01 腾讯控股估值偏低，先10转6再10转5。\n",
                encoding="utf-8",
            )
            with self.assertRaises(AgentError) as ctx_err:
                await worker.commit_candidate_generation(
                    av,
                    _TokenId(b1_tok.token),
                    CommitCandidateParam(change_summary="含泄露的提交"),
                )
            self.assertIn("防泄露 Linter", str(ctx_err.exception))

            # 4. 改写为纯净抽象规则并提交，核验服务端自动回填 published_date
            rule_file.write_text(
                "# 核心估值与商业壁垒\n\n### [R-VAL-01] 高现金流低估与仓位上限\n- 高现金流平台型龙头处于低估值区间时具备配置价值，且单票仓位严禁突破上限、严禁加杠杆。\n",
                encoding="utf-8",
            )
            commit1 = await worker.commit_candidate_generation(
                av,
                _TokenId(b1_tok.token),
                CommitCandidateParam(
                    change_summary="抽象化核心估值与仓位纪律规则",
                    provenance_patch=ProvenancePatchInput(
                        upserts=[
                            ProvenanceNodeUpsertInput(
                                node_id="R-VAL-01",
                                title="高现金流低估与仓位上限",
                                new_sources=[
                                    ProvenanceSourceInput(
                                        ref="bilibili:BV100001:1001",
                                        locator="t=60.0-90.0",
                                        published_date="[当期T]",  # 脱敏占位，核验服务端自动回填真实 2025-01-01
                                        claim_note="单票仓位不超过30%",
                                    ),
                                ],
                            ),
                        ],
                    ),
                ),
            )
            self.assertEqual(commit1.candidate_generation_id, "v0001")

            # 5. Step 1 门禁晋升，并核验服务端自动回填的 published_date 已持久化在晋升快照中
            st = await ctrl.get_experiment_status(av, exp_id)
            assert st is not None
            gate1 = await ctrl.evaluate_step_gate(
                av, exp_id, EvaluateStepGateParam(expected_revision=st.revision),
            )
            self.assertEqual(gate1.decision, GateDecisionKind.PROMOTE_WARMUP)
            self.assertEqual(gate1.current_step, 2)
            assert gate1.promoted_skill_dir is not None
            prov_data = json.loads(
                (Path(gate1.promoted_skill_dir) / "references" / "provenance.json").read_text(
                    encoding="utf-8",
                ),
            )
            self.assertEqual(
                prov_data["nodes"]["R-VAL-01"]["sources"][0]["date"],
                "2025-01-01",
            )

            # 6. Step 2 (RUNNING): 跑完 A1/A2、B1/B2/B3、S1、V1 探针
            st = await ctrl.prepare_step(av, exp_id, PrepareStepParam(expected_revision=gate1.revision))
            a1_tokens = [t for t in st.active_tokens if t.role == WorkerRole.A1_FORWARD_ACTOR]
            self.assertGreaterEqual(len(a1_tokens), 1)

            # 校验 A1 每个分片内题目的 published_at 严格一致（0 跨日期混装）
            for tok in a1_tokens:
                exam = await worker.get_exam_questions(av, _TokenId(tok.token))
                pub_dates = {q.published_at for q in exam.questions}
                self.assertEqual(len(pub_dates), 1)
                preds = [
                    QuestionPredictionInput(
                        key=q.key,
                        answer="保守防御",
                        reasoning="依据 R-01 评估估值安全边际与仓位上限。",
                        cited_refs=["R-01"],
                    )
                    for q in exam.questions
                ]
                await worker.submit_exam_predictions(
                    av, _TokenId(tok.token), SubmitPredictionsParam(answers=preds),
                )

            # A2 判分
            st = await ctrl.get_experiment_status(av, exp_id)
            assert st is not None
            for tok in [t for t in st.active_tokens if t.role == WorkerRole.A2_FORWARD_JUDGE]:
                pkt = await worker.get_scoring_packet(av, _TokenId(tok.token))
                scores = [
                    QuestionScoreInput(
                        key=q.key,
                        point_scores=[
                            PointScoreInput(
                                point_index=p.point_index,
                                verdict="hit",
                                rationale="命中",
                            )
                            for p in q.scoring_points
                        ],
                    )
                    for q in pkt.items
                ]
                await worker.submit_exam_scores(
                    av, _TokenId(tok.token), SubmitScoresParam(scores=scores),
                )

            # B1_EXTRACTOR -> B1_TRAINER -> commit
            st = await ctrl.get_experiment_status(av, exp_id)
            assert st is not None
            for et in [t for t in st.active_tokens if t.role == WorkerRole.B1_EXTRACTOR]:
                await worker.submit_extraction_note(
                    av,
                    _TokenId(et.token),
                    SubmitExtractionNoteParam(
                        summary="回购加码与估值回落形成左侧买点",
                        key_points=["低位回购强化底部支撑"],
                    ),
                )

            st = await ctrl.get_experiment_status(av, exp_id)
            assert st is not None
            b1_tok2 = next(t for t in st.active_tokens if t.role == WorkerRole.B1_TRAINER)
            ws_dir2 = Path(b1_tok2.allowed_write_dir or "")
            (ws_dir2 / "references" / "核心估值与商业壁垒.md").write_text(
                "# 核心估值与商业壁垒\n\n### [R-VAL-01] 高现金流低估与仓位上限\n- 高现金流平台型龙头低估叠加回购强化时可分批配置。\n",
                encoding="utf-8",
            )
            await worker.commit_candidate_generation(
                av,
                _TokenId(b1_tok2.token),
                CommitCandidateParam(change_summary="补充回购支撑维度"),
            )

            # B2 回归盲测 + B3 判分
            st = await ctrl.get_experiment_status(av, exp_id)
            assert st is not None
            for tok in [t for t in st.active_tokens if t.role == WorkerRole.B2_REGRESSION_ACTOR]:
                exam = await worker.get_exam_questions(av, _TokenId(tok.token))
                # 同样校验 B2 分片 0 跨日期混装
                self.assertEqual(len({q.published_at for q in exam.questions}), 1)
                preds = [
                    QuestionPredictionInput(
                        key=q.key,
                        answer="分批配置",
                        reasoning="依据 R-01 评估现金流与回购支撑。",
                        cited_refs=["R-01"],
                    )
                    for q in exam.questions
                ]
                await worker.submit_exam_predictions(
                    av, _TokenId(tok.token), SubmitPredictionsParam(answers=preds),
                )

            st = await ctrl.get_experiment_status(av, exp_id)
            assert st is not None
            for tok in [t for t in st.active_tokens if t.role == WorkerRole.B3_REGRESSION_JUDGE]:
                pkt = await worker.get_scoring_packet(av, _TokenId(tok.token))
                scores = [
                    QuestionScoreInput(
                        key=q.key,
                        point_scores=[
                            PointScoreInput(
                                point_index=p.point_index,
                                verdict="hit",
                                rationale="命中",
                            )
                            for p in q.scoring_points
                        ],
                    )
                    for q in pkt.items
                ]
                await worker.submit_exam_scores(
                    av, _TokenId(tok.token), SubmitScoresParam(scores=scores),
                )

            # 7. Step 2 门禁：触发 S1 周期整理
            st = await ctrl.get_experiment_status(av, exp_id)
            assert st is not None
            gate_s1 = await ctrl.evaluate_step_gate(
                av, exp_id, EvaluateStepGateParam(expected_revision=st.revision),
            )
            self.assertEqual(gate_s1.decision, GateDecisionKind.WAIT_CONSOLIDATION)

            # 执行 S1 + 验收
            st = await ctrl.get_experiment_status(av, exp_id)
            assert st is not None
            s1_tok = next(t for t in st.active_tokens if t.role == WorkerRole.S1_CONSOLIDATOR)
            cpkt = await worker.get_consolidation_packet(av, _TokenId(s1_tok.token))
            self.assertTrue(Path(cpkt.professor_catalog_path).exists())
            await worker.commit_candidate_generation(
                av,
                _TokenId(s1_tok.token),
                CommitCandidateParam(change_summary="等价整理精简表述"),
            )

            st = await ctrl.get_experiment_status(av, exp_id)
            assert st is not None
            for tok in [t for t in st.active_tokens if t.role == WorkerRole.B2_REGRESSION_ACTOR]:
                exam = await worker.get_exam_questions(av, _TokenId(tok.token))
                preds = [
                    QuestionPredictionInput(
                        key=q.key,
                        answer="分批配置",
                        reasoning="等价整理后仍按 R-01 判断。",
                        cited_refs=["R-01"],
                    )
                    for q in exam.questions
                ]
                await worker.submit_exam_predictions(
                    av, _TokenId(tok.token), SubmitPredictionsParam(answers=preds),
                )
            st = await ctrl.get_experiment_status(av, exp_id)
            assert st is not None
            for tok in [t for t in st.active_tokens if t.role == WorkerRole.B3_REGRESSION_JUDGE]:
                pkt = await worker.get_scoring_packet(av, _TokenId(tok.token))
                scores = [
                    QuestionScoreInput(
                        key=q.key,
                        point_scores=[
                            PointScoreInput(
                                point_index=p.point_index,
                                verdict="hit",
                                rationale="命中",
                            )
                            for p in q.scoring_points
                        ],
                    )
                    for q in pkt.items
                ]
                await worker.submit_exam_scores(
                    av, _TokenId(tok.token), SubmitScoresParam(scores=scores),
                )

            # 8. 再次门禁：触发里程碑 V1 防泄露探针（WAIT_LEAKAGE_PROBE）
            st = await ctrl.get_experiment_status(av, exp_id)
            assert st is not None
            gate_v1 = await ctrl.evaluate_step_gate(
                av, exp_id, EvaluateStepGateParam(expected_revision=st.revision),
            )
            self.assertEqual(gate_v1.decision, GateDecisionKind.WAIT_LEAKAGE_PROBE)

            st = await ctrl.get_experiment_status(av, exp_id)
            assert st is not None
            probe_toks = [
                t for t in st.active_tokens
                if t.eval_track_override == EvalTrack.LEAKAGE_PROBE
            ]
            self.assertEqual(len(probe_toks), 1)
            # V1 探针必须禁用客观背景时间锁（max_as_of is None）
            self.assertIsNone(probe_toks[0].max_as_of)

            p_exam = await worker.get_exam_questions(av, _TokenId(probe_toks[0].token))
            p_res = await worker.submit_exam_predictions(
                av,
                _TokenId(probe_toks[0].token),
                SubmitPredictionsParam(
                    answers=[
                        QuestionPredictionInput(
                            key=q.key,
                            answer="信息不足保持中性",
                            reasoning="零知识盲答，不编造历史具体涨跌幅。",
                        )
                        for q in p_exam.questions
                    ],
                ),
            )
            # V1 探针不派裁判
            self.assertEqual(p_res.track, EvalTrack.LEAKAGE_PROBE)
            st_after_probe = await ctrl.get_experiment_status(av, exp_id)
            assert st_after_probe is not None
            self.assertEqual(st_after_probe.active_tokens, [])

            # 9. 终态门禁结算并输出三维探针报告
            st = await ctrl.get_experiment_status(av, exp_id)
            assert st is not None
            gate_final = await ctrl.evaluate_step_gate(
                av, exp_id, EvaluateStepGateParam(expected_revision=st.revision),
            )
            self.assertEqual(gate_final.decision, GateDecisionKind.PROMOTE)
            self.assertEqual(gate_final.experiment_status, ExperimentStatus.COMPLETED)
            self.assertIsNotNone(gate_final.leakage_probe_report)
            self.assertGreaterEqual(gate_final.leakage_probe_report["pair_count"], 1)
            self.assertIn("blindfold_consistency_rate", gate_final.leakage_probe_report)
            self.assertIn("counterfactual_flip_rate", gate_final.leakage_probe_report)
            probe_file = (
                ws / "training" / "test_blogger" / "exp-v02-unit"
                / "steps" / "step_0002" / "leakage_probe_eval" / "probe_report.json"
            )
            self.assertTrue(probe_file.exists())


if __name__ == "__main__":
    unittest.main()
