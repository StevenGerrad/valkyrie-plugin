"""验证重构后的训练管控与工作者服务：强类型枚举、无派生冗余落盘、账本实时计算、乐观锁并发交卷与短路熔断。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
import unittest

from agent.common.errors import (
    RevisionConflictError,
    SubmissionValidationError,
    TokenPermissionError,
)
from agent.dataset.storage.impl.local_file.frozen_dataset_repository_impl import (
    LocalFrozenDatasetRepository,
)
from agent.test.fixture_builder import build_synthetic_workspace
from agent.training.entity.evaluation_entity import GateDecisionKind, PointVerdict
from agent.training.entity.experiment_entity import (
    ExperimentStatus,
    TrackAStatus,
    TrackBStatus,
    ViolationAction,
    WorkerRole,
)
from agent.training.service.state_machine.v0_0_x.dto.training_control_service_dto import (
    EvaluateStepGateParam,
    GatePolicySpec,
    InitExperimentParam,
    PrepareStepParam,
    ReportViolationParam,
)
from agent.training.service.state_machine.v0_0_x.dto.training_worker_service_dto import (
    CommitCandidateParam,
    GetTrainingInfoParam,
    PointScoreInput,
    QuestionPredictionInput,
    QuestionScoreInput,
    SubmitPredictionsParam,
    SubmitScoresParam,
)
from agent.training.service.state_machine.v0_0_x.impl import (
    STATE_MACHINE_VERSION,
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


@dataclass(frozen=True)
class _AvatarRef:
    """测试用数字人索引。"""

    #: 数字人整数 ID。
    value: int = 1

    def get_avatar_index(self) -> int:
        """读取数字人 ID。

        :returns: 整数 ID。
        """
        return self.value


@dataclass(frozen=True)
class _DatasetRef:
    """测试用冻结数据集索引。"""

    #: 数据集唯一标识。
    value: str = "common_dataset"

    def get_dataset_index(self) -> str:
        """读取数据集 ID。

        :returns: 数据集标识。
        """
        return self.value


@dataclass(frozen=True)
class _ExpRef:
    """测试用实验索引。"""

    #: 实验标识。
    value: str

    def get_experiment_index(self) -> str:
        """读取实验 ID。

        :returns: 实验标识。
        """
        return self.value


@dataclass(frozen=True)
class _TokRef:
    """测试用一次性派工令牌索引。"""

    #: 令牌字符串。
    value: str

    def get_dispatch_token_index(self) -> str:
        """读取令牌字符串。

        :returns: 令牌 ID。
        """
        return self.value


class TrainingWorkflowServiceTest(unittest.IsolatedAsyncioTestCase):
    """覆盖热身、双轨并发乐观锁合入、无派生冗余 JSON 校验、同主体题池演进及短路熔断。"""

    def _wire_services(
        self, ws: Path,
    ) -> tuple[
        TrainingControlServiceImpl,
        TrainingWorkerServiceImpl,
        LocalExperimentStateRepository,
        LocalEvaluationShardRepository,
    ]:
        """在临时工作区上装配管控服务、工作者服务及高内聚仓储。

        :param ws: 临时工作区根目录。
        :returns: `(control_service, worker_service, state_repo, eval_repo)`。
        """
        training_root = ws / "training"
        skill_root = ws / "agent" / "training" / "skill"
        avatar_svc = AvatarReadServiceImpl(LocalAvatarRepository(ws / "data"))
        ds_repo = LocalFrozenDatasetRepository(ws / "dataset")
        state_repo = LocalExperimentStateRepository(training_root)
        eval_repo = LocalEvaluationShardRepository(training_root)
        snap_repo = LocalGenerationSnapshotRepository(training_root, skill_root)
        control = TrainingControlServiceImpl(
            avatar_svc, ds_repo, state_repo, eval_repo, snap_repo,
        )
        worker = TrainingWorkerServiceImpl(
            avatar_svc, ds_repo, state_repo, eval_repo, snap_repo,
        )
        return control, worker, state_repo, eval_repo

    async def _answer_and_judge_all_concurrently(
        self,
        control: TrainingControlServiceImpl,
        worker: TrainingWorkerServiceImpl,
        avatar: _AvatarRef,
        exp_ref: _ExpRef,
        *,
        actor_role: WorkerRole,
        judge_role: WorkerRole,
        verdict: PointVerdict,
    ) -> None:
        """并发提交指定轨道的全部活跃作答分片与派生裁判分片，同时校验盲测脱敏与极简回执。

        :param control: 管控服务。
        :param worker: 工作者服务。
        :param avatar: 数字人索引。
        :param exp_ref: 实验索引。
        :param actor_role: 作答角色槽位。
        :param judge_role: 裁判角色槽位。
        :param verdict: 统一赋予每个采分点的强类型裁决枚举。
        """
        status = await control.get_experiment_status(avatar, exp_ref)
        assert status is not None and status.step_progress is not None
        actor_tokens = [
            t for t in status.step_progress.active_tokens if t.role == actor_role
        ]

        async def _run_actor(token_str: str) -> None:
            exam = await worker.get_exam_questions(avatar, _TokRef(token_str))
            for q in exam.questions:
                self.assertEqual(
                    set(q.model_dump().keys()),
                    {"key", "published_at", "question", "has_background"},
                )
            preds = [
                QuestionPredictionInput(
                    key=q.key,
                    answer="测试数字人结论",
                    reasoning="测试数字人结构化推理",
                    cited_refs=["SKILL.md#核心框架"],
                )
                for q in exam.questions
            ]
            res = await worker.submit_exam_predictions(
                avatar, _TokRef(token_str), SubmitPredictionsParam(answers=preds),
            )
            # 验证子代理提交回执仅包含最小字段，不泄漏 revision 或下游编排分片
            self.assertEqual(set(res.model_dump().keys()), {"shard_id", "track"})
            with self.assertRaises(TokenPermissionError):
                await worker.get_exam_questions(avatar, _TokRef(token_str))

        await asyncio.gather(*(_run_actor(t.dispatch_token) for t in actor_tokens))

        refreshed = await control.get_experiment_status(avatar, exp_ref)
        assert refreshed is not None and refreshed.step_progress is not None
        judge_tokens = [
            t for t in refreshed.step_progress.active_tokens if t.role == judge_role
        ]

        async def _run_judge(token_str: str) -> None:
            packet = await worker.get_scoring_packet(avatar, _TokRef(token_str))
            q_scores = [
                QuestionScoreInput(
                    key=item.key,
                    point_scores=[
                        PointScoreInput(
                            point_index=pt.point_index,
                            verdict=verdict,
                            rationale="逐点核对一致",
                        )
                        for pt in item.scoring_points
                    ],
                    noise_flag=False,
                )
                for item in packet.items
            ]
            res = await worker.submit_exam_scores(
                avatar, _TokRef(token_str), SubmitScoresParam(scores=q_scores),
            )
            self.assertEqual(set(res.model_dump().keys()), {"shard_id", "track"})

        await asyncio.gather(*(_run_judge(t.dispatch_token) for t in judge_tokens))

    async def test_full_three_step_lifecycle_lean_json_and_topic_supersession(self) -> None:
        """验证三步全周期推进、持久化 JSON 零派生/路径冗余、账本实时计算与同公司题池覆盖。"""
        with tempfile.TemporaryDirectory() as tmp:
            ws = build_synthetic_workspace(Path(tmp))
            control, worker, state_repo, eval_repo = self._wire_services(ws)
            avatar = _AvatarRef(1)
            dataset = _DatasetRef("common_dataset")
            exp_ref = _ExpRef("exp-lifecycle-01")

            st = await control.init_experiment(
                avatar,
                dataset,
                InitExperimentParam(
                    experiment_id="exp-lifecycle-01",
                    skill_version="v0.0.2",
                    warmup_end_step=1,
                    max_step=3,
                    gate_policy=GatePolicySpec(
                        actor_shard_size=4,
                        judge_shard_size=2,
                        regression_sample_size=8,
                        min_effective_questions=2,
                        min_regression_questions=2,
                    ),
                ),
            )
            self.assertEqual(st.status, ExperimentStatus.WARMUP)
            self.assertEqual(st.state_machine_version, STATE_MACHINE_VERSION)
            self.assertEqual(st.skill_version, "v0.0.2")

            # 核对磁盘 experiment.json 不含 slug、trained_up_to_step 或任何累计派生计数器
            exp_json = json.loads(
                (ws / "training" / "test_blogger" / "exp-lifecycle-01" / "experiment.json")
                .read_text(encoding="utf-8"),
            )
            for forbidden_key in (
                "slug",
                "trained_up_to_step",
                "consecutive_forward_failures",
                "completed_regression_steps",
                "best_regression_score",
            ):
                self.assertNotIn(forbidden_key, exp_json)

            # ---- Step 1: WARMUP ----
            st = await control.prepare_step(
                avatar, exp_ref, PrepareStepParam(expected_revision=st.revision),
            )
            assert st.step_progress is not None
            self.assertEqual(st.step_progress.track_a_status, TrackAStatus.SKIPPED_WARMUP)
            b1_tok = st.step_progress.active_tokens[0]

            # 核对磁盘 step_state.json 不含 is_warmup、workspace_dir、4 个分片派生列表或宿主机路径
            step1_json = json.loads(
                (
                    ws / "training" / "test_blogger" / "exp-lifecycle-01"
                    / "steps" / "step_0001" / "step_state.json"
                ).read_text(encoding="utf-8"),
            )
            for forbidden_step_key in (
                "is_warmup",
                "workspace_dir",
                "forward_actor_shards",
                "forward_judge_shards",
                "regression_actor_shards",
                "regression_judge_shards",
            ):
                self.assertNotIn(forbidden_step_key, step1_json)
            first_tok_json = next(iter(step1_json["tokens"].values()))
            self.assertNotIn("allowed_read_dir", first_tok_json)
            self.assertNotIn("allowed_write_dir", first_tok_json)

            with self.assertRaises(TokenPermissionError):
                await worker.get_training_info(
                    avatar,
                    _TokRef(b1_tok.dispatch_token),
                    GetTrainingInfoParam(lookback_steps=[2]),
                )

            t_info = await worker.get_training_info(
                avatar, _TokRef(b1_tok.dispatch_token), GetTrainingInfoParam(),
            )
            ws_skill = Path(t_info.workspace_dir) / "SKILL.md"
            ws_skill.write_text(
                ws_skill.read_text(encoding="utf-8") + "\n- Step 1 腾讯与美团\n",
                encoding="utf-8",
            )
            await worker.commit_candidate_generation(
                avatar,
                _TokRef(b1_tok.dispatch_token),
                CommitCandidateParam(change_summary="沉淀腾讯控股、美团与仓位纪律"),
            )
            st_after_b1 = await control.get_experiment_status(avatar, exp_ref)
            assert st_after_b1 is not None
            gate1 = await control.evaluate_step_gate(
                avatar, exp_ref, EvaluateStepGateParam(expected_revision=st_after_b1.revision),
            )
            self.assertEqual(gate1.decision, GateDecisionKind.PROMOTE_WARMUP)
            self.assertEqual(gate1.experiment_status, ExperimentStatus.RUNNING)
            self.assertEqual(gate1.current_step, 2)
            self.assertEqual(gate1.active_generation_id, "v0001")

            resolved_avatar = await AvatarReadServiceImpl(
                LocalAvatarRepository(ws / "data"),
            ).get_avatar(avatar)
            assert resolved_avatar is not None
            pool_after_s1 = eval_repo.get_regression_pool(resolved_avatar, exp_ref)
            self.assertEqual(set(pool_after_s1.company_slots.keys()), {"腾讯控股", "美团"})

            # ---- Step 2: RUNNING ----
            st2 = await control.prepare_step(
                avatar, exp_ref, PrepareStepParam(expected_revision=gate1.revision),
            )
            assert st2.step_progress is not None
            a1_tokens = [
                t for t in st2.step_progress.active_tokens
                if t.role == WorkerRole.A1_FORWARD_ACTOR
            ]
            self.assertEqual(len(a1_tokens), 2)
            b1_s2 = next(
                t for t in st2.step_progress.active_tokens if t.role == WorkerRole.B1_TRAINER
            )

            await self._answer_and_judge_all_concurrently(
                control,
                worker,
                avatar,
                exp_ref,
                actor_role=WorkerRole.A1_FORWARD_ACTOR,
                judge_role=WorkerRole.A2_FORWARD_JUDGE,
                verdict=PointVerdict.HIT,
            )
            st2_mid = await control.get_experiment_status(avatar, exp_ref)
            assert st2_mid is not None and st2_mid.step_progress is not None
            self.assertEqual(st2_mid.step_progress.track_a_status, TrackAStatus.DONE)
            step2_state_disk = state_repo.get_step_state(resolved_avatar, exp_ref, 2)
            assert step2_state_disk is not None
            self.assertEqual(
                len(step2_state_disk.active_shard_ids(WorkerRole.A2_FORWARD_JUDGE)),
                3,
            )

            pre_gate2 = await control.evaluate_step_gate(
                avatar, exp_ref, EvaluateStepGateParam(expected_revision=st2_mid.revision),
            )
            self.assertEqual(pre_gate2.decision, GateDecisionKind.WAIT_OTHER_TRACK)
            self.assertEqual(pre_gate2.forward_score, 1.0)

            t_info2 = await worker.get_training_info(
                avatar, _TokRef(b1_s2.dispatch_token), GetTrainingInfoParam(lookback_steps=[1]),
            )
            self.assertEqual(len(t_info2.units), 2)
            ws2_skill = Path(t_info2.workspace_dir) / "SKILL.md"
            ws2_skill.write_text(
                ws2_skill.read_text(encoding="utf-8") + "\n- Step 2 腾讯加仓与茅台\n",
                encoding="utf-8",
            )
            await worker.commit_candidate_generation(
                avatar,
                _TokRef(b1_s2.dispatch_token),
                CommitCandidateParam(change_summary="修订腾讯控股380加仓线，新增贵州茅台"),
            )

            st2_reg = await control.get_experiment_status(avatar, exp_ref)
            assert st2_reg is not None and st2_reg.step_progress is not None
            b2_tok = next(
                t for t in st2_reg.step_progress.active_tokens
                if t.role == WorkerRole.B2_REGRESSION_ACTOR
            )
            self.assertIn("candidate/v0002/skill", b2_tok.allowed_read_dir or "")
            reg_exam2 = await worker.get_exam_questions(avatar, _TokRef(b2_tok.dispatch_token))
            sampled_indices = [(q.key.seq, q.key.sample_index) for q in reg_exam2.questions]
            self.assertEqual(sampled_indices, [(1, 3), (1, 4), (1, 5)])

            await self._answer_and_judge_all_concurrently(
                control,
                worker,
                avatar,
                exp_ref,
                actor_role=WorkerRole.B2_REGRESSION_ACTOR,
                judge_role=WorkerRole.B3_REGRESSION_JUDGE,
                verdict=PointVerdict.HIT,
            )
            st2_end = await control.get_experiment_status(avatar, exp_ref)
            assert st2_end is not None
            gate2 = await control.evaluate_step_gate(
                avatar, exp_ref, EvaluateStepGateParam(expected_revision=st2_end.revision),
            )
            self.assertEqual(gate2.decision, GateDecisionKind.PROMOTE)
            self.assertEqual(gate2.current_step, 3)

            pool_after_s2 = eval_repo.get_regression_pool(resolved_avatar, exp_ref)
            self.assertEqual(
                [q.coord.seq for q in pool_after_s2.company_slots["腾讯控股"]],
                [2, 2, 2],
            )

            # ---- Step 3: RUNNING -> COMPLETED ----
            st3 = await control.prepare_step(
                avatar, exp_ref, PrepareStepParam(expected_revision=gate2.revision),
            )
            assert st3.step_progress is not None
            self.assertEqual(st3.best_regression_score, 1.0)
            b1_s3 = next(
                t for t in st3.step_progress.active_tokens if t.role == WorkerRole.B1_TRAINER
            )
            ws3_skill = Path(st3.step_progress.workspace_dir) / "SKILL.md"
            ws3_skill.write_text(
                ws3_skill.read_text(encoding="utf-8") + "\n- Step 3 百胜中国\n",
                encoding="utf-8",
            )
            await worker.commit_candidate_generation(
                avatar,
                _TokRef(b1_s3.dispatch_token),
                CommitCandidateParam(change_summary="新增百胜中国净现金与股东回报卡片"),
            )
            await self._answer_and_judge_all_concurrently(
                control,
                worker,
                avatar,
                exp_ref,
                actor_role=WorkerRole.A1_FORWARD_ACTOR,
                judge_role=WorkerRole.A2_FORWARD_JUDGE,
                verdict=PointVerdict.PARTIAL,
            )
            await self._answer_and_judge_all_concurrently(
                control,
                worker,
                avatar,
                exp_ref,
                actor_role=WorkerRole.B2_REGRESSION_ACTOR,
                judge_role=WorkerRole.B3_REGRESSION_JUDGE,
                verdict=PointVerdict.HIT,
            )
            st3_end = await control.get_experiment_status(avatar, exp_ref)
            assert st3_end is not None
            gate3 = await control.evaluate_step_gate(
                avatar, exp_ref, EvaluateStepGateParam(expected_revision=st3_end.revision),
            )
            self.assertEqual(gate3.decision, GateDecisionKind.PROMOTE)
            self.assertEqual(gate3.experiment_status, ExperimentStatus.COMPLETED)
            self.assertEqual(gate3.active_generation_id, "v0003")
            self.assertEqual(gate3.forward_score, 0.5)
            self.assertEqual(gate3.regression_score, 1.0)

    async def test_single_track_short_circuit_on_regression_failure(self) -> None:
        """验证当轨道 B 率先完结且回归得分跌破底线时，无需等待轨道 A 即可立即短路停批。"""
        with tempfile.TemporaryDirectory() as tmp:
            ws = build_synthetic_workspace(Path(tmp))
            control, worker, _, _ = self._wire_services(ws)
            avatar = _AvatarRef(1)
            dataset = _DatasetRef("common_dataset")
            exp_ref = _ExpRef("exp-reg-halt")

            st = await control.init_experiment(
                avatar,
                dataset,
                InitExperimentParam(
                    experiment_id="exp-reg-halt",
                    skill_version="v0.0.1",
                    warmup_end_step=1,
                    max_step=3,
                    gate_policy=GatePolicySpec(
                        regression_min_score=0.60,
                        min_regression_questions=2,
                    ),
                ),
            )
            st = await control.prepare_step(
                avatar, exp_ref, PrepareStepParam(expected_revision=st.revision),
            )
            assert st.step_progress is not None
            b1 = st.step_progress.active_tokens[0]
            await worker.commit_candidate_generation(
                avatar, _TokRef(b1.dispatch_token), CommitCandidateParam(change_summary="热身"),
            )
            st_w = await control.get_experiment_status(avatar, exp_ref)
            assert st_w is not None
            g1 = await control.evaluate_step_gate(
                avatar, exp_ref, EvaluateStepGateParam(expected_revision=st_w.revision),
            )

            st2 = await control.prepare_step(
                avatar, exp_ref, PrepareStepParam(expected_revision=g1.revision),
            )
            assert st2.step_progress is not None
            b1_s2 = next(
                t for t in st2.step_progress.active_tokens if t.role == WorkerRole.B1_TRAINER
            )
            a1_s2 = next(
                t for t in st2.step_progress.active_tokens
                if t.role == WorkerRole.A1_FORWARD_ACTOR
            )
            await worker.commit_candidate_generation(
                avatar, _TokRef(b1_s2.dispatch_token), CommitCandidateParam(change_summary="污染更新"),
            )
            await self._answer_and_judge_all_concurrently(
                control,
                worker,
                avatar,
                exp_ref,
                actor_role=WorkerRole.B2_REGRESSION_ACTOR,
                judge_role=WorkerRole.B3_REGRESSION_JUDGE,
                verdict=PointVerdict.MISS,
            )
            st2_b_done = await control.get_experiment_status(avatar, exp_ref)
            assert st2_b_done is not None and st2_b_done.step_progress is not None
            self.assertEqual(st2_b_done.step_progress.track_a_status, TrackAStatus.FORWARD_TESTING)
            self.assertEqual(st2_b_done.step_progress.track_b_status, TrackBStatus.DONE)

            halt_gate = await control.evaluate_step_gate(
                avatar, exp_ref, EvaluateStepGateParam(expected_revision=st2_b_done.revision),
            )
            self.assertEqual(halt_gate.decision, GateDecisionKind.HALT_REGRESSION)
            self.assertEqual(halt_gate.experiment_status, ExperimentStatus.FAILED_REGRESSION)
            self.assertEqual(halt_gate.regression_score, 0.0)

            with self.assertRaises(Exception):
                await worker.get_exam_questions(avatar, a1_s2)

    async def test_violation_retry_once_then_abort_and_optimistic_lock_guards(self) -> None:
        """验证越界处置的乐观锁校验、单分片重签（RETRY_SHARD）及二次越界熔断（ABORTED_EXPERIMENT）。"""
        with tempfile.TemporaryDirectory() as tmp:
            ws = build_synthetic_workspace(Path(tmp))
            control, worker, _, _ = self._wire_services(ws)
            avatar = _AvatarRef(1)
            dataset = _DatasetRef("common_dataset")
            exp_ref = _ExpRef("exp-violation")

            st = await control.init_experiment(
                avatar,
                dataset,
                InitExperimentParam(
                    experiment_id="exp-violation",
                    skill_version="v0.0.2",
                    warmup_end_step=0,
                    max_step=2,
                    gate_policy=GatePolicySpec(actor_shard_size=3),
                ),
            )
            with self.assertRaises(LookupError):
                await control.get_experiment_status(_AvatarRef(999), exp_ref)
            with self.assertRaises(RevisionConflictError):
                await control.prepare_step(
                    avatar, exp_ref, PrepareStepParam(expected_revision=999),
                )

            st1 = await control.prepare_step(
                avatar, exp_ref, PrepareStepParam(expected_revision=st.revision),
            )
            assert st1.step_progress is not None
            a1_shards = [
                t for t in st1.step_progress.active_tokens
                if t.role == WorkerRole.A1_FORWARD_ACTOR
            ]
            self.assertEqual(len(a1_shards), 2)
            violator = a1_shards[0]
            bystander = a1_shards[1]

            exam = await worker.get_exam_questions(avatar, violator)
            with self.assertRaises(SubmissionValidationError):
                await worker.submit_exam_predictions(
                    avatar,
                    violator,
                    SubmitPredictionsParam(
                        answers=[
                            QuestionPredictionInput(
                                key=exam.questions[0].key,
                                answer="仅答一题",
                                reasoning="故意漏答其余题",
                            ),
                        ],
                    ),
                )

            # 越界上报必须校验乐观锁 expected_revision
            with self.assertRaises(RevisionConflictError):
                await control.report_subagent_violation(
                    avatar,
                    exp_ref,
                    violator,
                    ReportViolationParam(
                        expected_revision=999,
                        violation_reason="版本号错误测试",
                    ),
                )

            res1 = await control.report_subagent_violation(
                avatar,
                exp_ref,
                violator,
                ReportViolationParam(
                    expected_revision=st1.revision,
                    violation_reason="偷读 dataset/common_dataset.json",
                ),
            )
            self.assertEqual(res1.action, ViolationAction.RETRY_SHARD)
            assert res1.replacement_token is not None
            self.assertEqual(res1.replacement_token.attempt, 2)
            self.assertEqual(res1.replacement_token.shard_id, violator.shard_id)

            bystander_exam = await worker.get_exam_questions(avatar, bystander)
            self.assertEqual(len(bystander_exam.questions), 2)

            res2 = await control.report_subagent_violation(
                avatar,
                exp_ref,
                res1.replacement_token,
                ReportViolationParam(
                    expected_revision=res1.revision,
                    violation_reason="重试后再次调用 grep_search 越界",
                ),
            )
            self.assertEqual(res2.action, ViolationAction.ABORTED_EXPERIMENT)
            self.assertEqual(res2.experiment_status, ExperimentStatus.ABORTED_VIOLATION)
            self.assertIsNone(res2.replacement_token)

    async def test_skill_version_skeleton_resolution_and_legacy_compat(self) -> None:
        """验证下划线路径动态骨架解析、状态机版本不兼容拦截与旧版 experiment.json 兼容读取。"""
        with tempfile.TemporaryDirectory() as tmp:
            ws = build_synthetic_workspace(Path(tmp))
            control, _, _, _ = self._wire_services(ws)
            avatar = _AvatarRef(1)
            dataset = _DatasetRef("common_dataset")

            # 1. 不兼容的状态机系列号（v0.1.0 vs 0.0.x）立即拦截
            with self.assertRaises(ValueError):
                await control.init_experiment(
                    avatar,
                    dataset,
                    InitExperimentParam(
                        experiment_id="exp-bad-series",
                        skill_version="v0.1.0",
                    ),
                )

            # 2. 不存在的驱动 Skill 骨架目录立即拦截
            with self.assertRaises(LookupError):
                await control.init_experiment(
                    avatar,
                    dataset,
                    InitExperimentParam(
                        experiment_id="exp-missing-skill",
                        skill_version="v0.0.99",
                    ),
                )

            # 3. v0.0.2 动态加载无 companies/ 的纯抽象骨架
            st_v2 = await control.init_experiment(
                avatar,
                dataset,
                InitExperimentParam(
                    experiment_id="exp-v0_0_2-check",
                    skill_version="v0.0.2",
                    warmup_end_step=1,
                    max_step=2,
                ),
            )
            st_prep = await control.prepare_step(
                avatar,
                _ExpRef("exp-v0_0_2-check"),
                PrepareStepParam(expected_revision=st_v2.revision),
            )
            assert st_prep.step_progress is not None
            ws_dir = Path(st_prep.step_progress.workspace_dir)
            self.assertTrue((ws_dir / "references" / "business-and-valuation.md").exists())
            self.assertFalse((ws_dir / "references" / "companies").exists())

            # 4. 模拟旧版 v0.0.1 落盘的 experiment.json（无 state_machine_version/skill_version）可无缝读回
            exp_file = ws / "training" / "test_blogger" / "exp-v0_0_2-check" / "experiment.json"
            raw = json.loads(exp_file.read_text(encoding="utf-8"))
            raw.pop("state_machine_version", None)
            raw.pop("skill_version", None)
            exp_file.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
            legacy = await control.get_experiment_status(avatar, _ExpRef("exp-v0_0_2-check"))
            assert legacy is not None
            self.assertEqual(legacy.state_machine_version, "0.0.x")
            self.assertEqual(legacy.skill_version, "v0.0.1")


if __name__ == "__main__":
    unittest.main()
