"""实现五类上下文隔离子代理的工作者服务：盲测发卷封存、独立判分与候选数字人封存回归抽样。"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
import random

from agent.common.avatar_guard import require_registered_avatar
from agent.common.constants import GENERIC_TOPIC_KEYS
from agent.common.errors import (
    InvalidStateTransitionError,
    RevisionConflictError,
    SubmissionValidationError,
    TokenPermissionError,
)
from agent.common.index import (
    AvatarIndex,
    DispatchTokenIndex,
    QuestionCoord,
    ResolvedAvatarIndex,
)
from agent.dataset.entity.dataset_entity import EvalSampleEntity
from agent.dataset.service.background_read.background_read_service import (
    BackgroundReadService,
)
from agent.dataset.storage.frozen_dataset_repository import FrozenDatasetRepository
from agent.training.entity.evaluation_entity import (
    PointScoreEntity,
    PredictionShardEntity,
    QuestionAnswerEntity,
    QuestionScoreEntity,
    ScoreShardEntity,
)
from agent.training.entity.experiment_entity import (
    EvalTrack,
    ShardTokenEntity,
    TokenExecutionContext,
    TokenStatus,
    TrackAStatus,
    TrackBStatus,
    WorkerRole,
)
from agent.training.entity.generation_entity import GenerationVersionEntity
from agent.training.entity.regression_pool_entity import RegressionSampleEntity
from agent.training.service.common.provenance.provenance_service import (
    apply_and_validate_workspace_provenance,
)
from agent.training.service.strategy.sampling.sample_size.dto.regression_sample_size_strategy_dto import (
    ComputeRegressionSampleSizeParam,
)
from agent.training.service.strategy.sampling.sample_size.impl.sample_size_strategy_registry import (
    build_default_regression_sample_size_strategies,
    index_regression_sample_size_strategies,
    resolve_regression_sample_size_strategy,
)
from agent.training.service.strategy.sampling.sample_size.regression_sample_size_strategy import (
    RegressionSampleSizeStrategy,
)
from agent.training.service.state_machine.v0_0_x.sandbox_policy import resolve_token_sandbox
from agent.training.service.state_machine.v0_0_x.dto.training_worker_service_dto import (
    CandidateCommitResult,
    CommitCandidateParam,
    ExamQuestionInfo,
    ExamShardDetail,
    GetTrainingInfoParam,
    PredictionSubmitResult,
    ScoreSubmitResult,
    ScoringQuestionInfo,
    ScoringShardDetail,
    SubmitPredictionsParam,
    SubmitScoresParam,
    TrainingInfoDetail,
    TrainingUnitInfo,
)
from agent.training.storage.evaluation_shard_repository import (
    EvaluationShardRepository,
)
from agent.training.storage.experiment_state_repository import (
    ExperimentStateRepository,
)
from agent.training.storage.generation_snapshot_repository import (
    GenerationSnapshotRepository,
)
from ingestion.service.avatar_read.avatar_read_service import AvatarReadService

_MAX_OPTIMISTIC_RETRIES = 16


class TrainingWorkerServiceImpl:
    """基于乐观锁并发提交与高内聚仓储实现 `0.0.x` 五角色子代理工作者状态机（零文件锁泄漏）。"""

    #: 当前实现归属的实验状态机系列版本。
    STATE_MACHINE_VERSION = "0.0.x"

    def __init__(
        self,
        avatar_service: AvatarReadService,
        dataset_repo: FrozenDatasetRepository,
        state_repo: ExperimentStateRepository,
        eval_repo: EvaluationShardRepository,
        snapshot_repo: GenerationSnapshotRepository,
        *,
        regression_sample_size_strategies: Iterable[
            RegressionSampleSizeStrategy
        ] | None = None,
        background_service: BackgroundReadService | None = None,
    ) -> None:
        """注入跨模块数字人只读服务、四类领域仓储与可插拔回归抽样题数策略表。

        :param avatar_service: 采集模块提供的数字人登记只读服务。
        :param dataset_repo: 冻结数据集只读仓储。
        :param state_repo: 实验主状态与单步令牌仓储。
        :param eval_repo: 盲测答卷、判分分片与回归题池仓储。
        :param snapshot_repo: 数字人代际版本快照仓储。
        :param regression_sample_size_strategies: 可选的自定义回归抽样题数策略集合；为空时加载全部内置策略。
        :param background_service: 可选伴生客观背景只读服务（用于在考题与训练单元上标记 `has_background` 轻提示）。
        """
        #: 采集模块数字人只读查询服务。
        self._avatar_service = avatar_service
        #: 冻结数据集只读仓储。
        self._dataset_repo = dataset_repo
        #: 实验状态与单步令牌仓储。
        self._state_repo = state_repo
        #: 评测分片与回归题池仓储。
        self._eval_repo = eval_repo
        #: 数字人代际版本快照仓储。
        self._snapshot_repo = snapshot_repo
        #: 可选伴生客观背景只读服务。
        self._background_service = background_service
        #: 按策略唯一编码索引的训后历史回归抽样题数策略表。
        self._sample_size_strategies = (
            index_regression_sample_size_strategies(regression_sample_size_strategies)
            if regression_sample_size_strategies is not None
            else build_default_regression_sample_size_strategies()
        )

    async def get_exam_questions(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> ExamShardDetail:
        """异步核验数字人身份后向作答子代理（A1/B2）交付脱敏盲测考题。

        :param avatar: 数字人身份索引。
        :param token: 作答槽位令牌。
        :returns: 盲测分片详情。
        """
        resolved_avatar = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._get_exam_questions_sync, resolved_avatar, token,
        )

    async def submit_exam_predictions(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitPredictionsParam,
    ) -> PredictionSubmitResult:
        """异步核验数字人身份后封存作答分片答卷并派生下游裁判令牌。

        :param avatar: 数字人身份索引。
        :param token: 作答槽位令牌。
        :param param: 分片答卷参数。
        :returns: 极简答卷封存回执。
        """
        resolved_avatar = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._submit_exam_predictions_sync, resolved_avatar, token, param,
        )

    async def get_scoring_packet(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> ScoringShardDetail:
        """异步核验数字人身份后向独立裁判子代理（A2/B3）交付判分数据包。

        :param avatar: 数字人身份索引。
        :param token: 裁判槽位令牌。
        :returns: 分片判分包详情。
        """
        resolved_avatar = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._get_scoring_packet_sync, resolved_avatar, token,
        )

    async def submit_exam_scores(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitScoresParam,
    ) -> ScoreSubmitResult:
        """异步核验数字人身份后落盘裁判分片评分结果并在收齐后推进轨道状态。

        :param avatar: 数字人身份索引。
        :param token: 裁判槽位令牌。
        :param param: 分片判分参数。
        :returns: 极简判分提交回执。
        """
        resolved_avatar = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._submit_exam_scores_sync, resolved_avatar, token, param,
        )

    async def get_training_info(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: GetTrainingInfoParam,
    ) -> TrainingInfoDetail:
        """异步核验数字人身份后向训练子代理（B1）交付当步及可选已解锁历史步训练资料。

        :param avatar: 数字人身份索引。
        :param token: B1 训练令牌。
        :param param: 回看步号参数。
        :returns: 训练资料详情。
        """
        resolved_avatar = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._get_training_info_sync, resolved_avatar, token, param,
        )

    async def commit_candidate_generation(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: CommitCandidateParam,
    ) -> CandidateCommitResult:
        """异步核验数字人身份后封存当步候选数字人快照并触发历史回归抽样。

        :param avatar: 数字人身份索引。
        :param token: B1 训练令牌。
        :param param: 知识变更摘要参数。
        :returns: 极简候选版本封存回执。
        """
        resolved_avatar = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._commit_candidate_sync, resolved_avatar, token, param,
        )

    def _probe_seqs_background(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: object,
        seqs: set[int],
    ) -> dict[int, bool]:
        """批量轻量探测一组 `seq` 对应的视频是否已存在客观背景快照。"""
        if self._background_service is None or not seqs:
            return {}
        catalog = self._dataset_repo.get_dataset(avatar, experiment)  # type: ignore[arg-type]
        if catalog is None:
            return {}
        result: dict[int, bool] = {}
        for seq_no in seqs:
            item = catalog.get_item_by_seq(seq_no)
            if item is not None:
                result[seq_no] = self._background_service.has_background(
                    avatar, item.bvid, item.cid,
                )
        return result

    def _get_exam_questions_sync(
        self, avatar: ResolvedAvatarIndex, token: DispatchTokenIndex,
    ) -> ExamShardDetail:
        """同步校验作答令牌并加载脱敏考题列表。

        :param avatar: 已核验数字人索引。
        :param token: 作答槽位令牌。
        :returns: 盲测分片详情。
        """
        ctx = self._require_active_token(
            avatar,
            token,
            allowed_roles=(WorkerRole.A1_FORWARD_ACTOR, WorkerRole.B2_REGRESSION_ACTOR),
        )
        sample_map = self._load_eval_sample_map(avatar, ctx, ctx.token.keys)
        read_dir, _ = resolve_token_sandbox(
            self._snapshot_repo, avatar, ctx.experiment, ctx.step_state.step, ctx.token,
        )
        seq_has_bg = self._probe_seqs_background(
            avatar, ctx.experiment, {coord.seq for coord in ctx.token.keys},
        )
        questions = [
            ExamQuestionInfo.from_entity(
                sample_map[coord], has_background=seq_has_bg.get(coord.seq, False),
            )
            for coord in ctx.token.keys
        ]
        return ExamShardDetail(
            experiment_id=ctx.experiment.experiment_id,
            step=ctx.step_state.step,
            shard_id=ctx.token.shard_id,
            target_generation_id=ctx.token.target_generation_id,
            allowed_skill_dir=read_dir,
            questions=questions,
        )

    def _submit_exam_predictions_sync(
        self,
        avatar: ResolvedAvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitPredictionsParam,
    ) -> PredictionSubmitResult:
        """校验题集覆盖、封存独立分片答卷并通过乐观锁提交派生裁判令牌。

        :param avatar: 已核验数字人索引。
        :param token: 作答槽位令牌。
        :param param: 答卷提交参数。
        :returns: 极简封存回执。
        """
        ctx = self._require_active_token(
            avatar,
            token,
            allowed_roles=(WorkerRole.A1_FORWARD_ACTOR, WorkerRole.B2_REGRESSION_ACTOR),
        )
        expected_keys = list(ctx.token.keys)
        by_coord: dict[QuestionCoord, QuestionAnswerEntity] = {}
        for item in param.answers:
            coord = item.key.get_question_coord()
            if coord in by_coord:
                raise SubmissionValidationError(
                    f"答卷包含重复的题目坐标: seq={coord.seq}, sample_index={coord.sample_index}",
                )
            answer_text = item.answer.strip()
            reasoning_text = item.reasoning.strip()
            if not answer_text or not reasoning_text:
                raise SubmissionValidationError(
                    f"题目 seq={coord.seq}, sample_index={coord.sample_index} 的结论或推理不能为空白",
                )
            by_coord[coord] = QuestionAnswerEntity(
                key=coord,
                answer=answer_text,
                reasoning=reasoning_text,
                cited_refs=tuple(ref.strip() for ref in item.cited_refs if ref.strip()),
            )

        if set(by_coord.keys()) != set(expected_keys):
            missing = [
                f"({k.seq},{k.sample_index})" for k in expected_keys if k not in by_coord
            ]
            extra = [
                f"({k.seq},{k.sample_index})"
                for k in by_coord
                if k not in set(expected_keys)
            ]
            raise SubmissionValidationError(
                f"提交题集与分片授权不一致：缺失={missing}，多余={extra}",
            )

        ordered_answers = tuple(by_coord[k] for k in expected_keys)
        now = datetime.now(timezone.utc)
        track = ctx.token.role.eval_track()
        shard_id = ctx.token.shard_id
        pred_shard = PredictionShardEntity(
            shard_id=shard_id,
            target_generation_id=ctx.token.target_generation_id,
            submitted_at=now,
            answers=ordered_answers,
        )
        self._eval_repo.save_prediction_shard(
            avatar, ctx.experiment, ctx.step_state.step, track, pred_shard,
        )

        # 基于乐观锁提交单步令牌状态（多并发子代理同时交卷时自动基于最新 revision 重试合入）
        for _ in range(_MAX_OPTIMISTIC_RETRIES):
            live_ctx = self._require_active_token(
                avatar,
                token,
                allowed_roles=(WorkerRole.A1_FORWARD_ACTOR, WorkerRole.B2_REGRESSION_ACTOR),
            )
            exp = live_ctx.experiment
            step_state = live_ctx.step_state
            tok = live_ctx.token

            tok.status = TokenStatus.CONSUMED
            tok.consumed_at = now

            judge_role = (
                WorkerRole.A2_FORWARD_JUDGE
                if track == EvalTrack.FORWARD
                else WorkerRole.B3_REGRESSION_JUDGE
            )
            judge_size = exp.gate_policy.judge_shard_size
            for j_idx, offset in enumerate(range(0, len(expected_keys), judge_size), start=1):
                j_shard_id = f"{tok.shard_id}_j{j_idx:02d}"
                chunk = tuple(expected_keys[offset : offset + judge_size])
                j_tok = ShardTokenEntity(
                    token=ShardTokenEntity.mint_token(
                        judge_role, step_state.step, j_shard_id, 1,
                    ),
                    role=judge_role,
                    shard_id=j_shard_id,
                    attempt=1,
                    status=TokenStatus.ISSUED,
                    keys=chunk,
                    target_generation_id=tok.target_generation_id,
                    issued_at=now,
                )
                step_state.tokens[j_tok.token] = j_tok

            if track == EvalTrack.FORWARD:
                if not step_state.has_issued_tokens(WorkerRole.A1_FORWARD_ACTOR):
                    step_state.track_a_status = TrackAStatus.FORWARD_SCORING
            else:
                if not step_state.has_issued_tokens(WorkerRole.B2_REGRESSION_ACTOR):
                    step_state.track_b_status = TrackBStatus.REGRESSION_SCORING

            try:
                self._state_repo.commit_step_state(
                    avatar, exp, step_state, expected_revision=exp.revision,
                )
                return PredictionSubmitResult(shard_id=shard_id, track=track)
            except RevisionConflictError:
                continue
        raise RevisionConflictError("并发提交答卷竞争超过最大乐观锁重试上限")

    def _get_scoring_packet_sync(
        self, avatar: ResolvedAvatarIndex, token: DispatchTokenIndex,
    ) -> ScoringShardDetail:
        """同步校验裁判令牌，组装封存答卷与官方结构化采分点。

        :param avatar: 已核验数字人索引。
        :param token: 裁判槽位令牌。
        :returns: 分片判分包详情。
        """
        ctx = self._require_active_token(
            avatar,
            token,
            allowed_roles=(WorkerRole.A2_FORWARD_JUDGE, WorkerRole.B3_REGRESSION_JUDGE),
        )
        track = ctx.token.role.eval_track()
        preds_map = self._eval_repo.load_predictions_map(
            avatar, ctx.experiment, ctx.step_state.step, track,
        )
        sample_map = self._load_eval_sample_map(avatar, ctx, ctx.token.keys)

        items: list[ScoringQuestionInfo] = []
        for coord in ctx.token.keys:
            pred = preds_map.get(coord)
            if pred is None:
                raise InvalidStateTransitionError(
                    f"题目 ({coord.seq}, {coord.sample_index}) 的上游封存答卷缺失",
                )
            items.append(ScoringQuestionInfo.from_entity(sample_map[coord], pred))

        return ScoringShardDetail(
            experiment_id=ctx.experiment.experiment_id,
            step=ctx.step_state.step,
            shard_id=ctx.token.shard_id,
            track=track,
            evaluated_generation_id=ctx.token.target_generation_id,
            items=items,
        )

    def _submit_exam_scores_sync(
        self,
        avatar: ResolvedAvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitScoresParam,
    ) -> ScoreSubmitResult:
        """校验逐题采分点覆盖、落盘独立判分分片并通过乐观锁更新轨道完结状态。

        :param avatar: 已核验数字人索引。
        :param token: 裁判槽位令牌。
        :param param: 判分提交参数。
        :returns: 极简判分提交回执。
        """
        ctx = self._require_active_token(
            avatar,
            token,
            allowed_roles=(WorkerRole.A2_FORWARD_JUDGE, WorkerRole.B3_REGRESSION_JUDGE),
        )
        expected_keys = list(ctx.token.keys)
        sample_map = self._load_eval_sample_map(avatar, ctx, ctx.token.keys)

        by_coord: dict[QuestionCoord, QuestionScoreEntity] = {}
        for q_in in param.scores:
            coord = q_in.key.get_question_coord()
            if coord in by_coord:
                raise SubmissionValidationError(
                    f"判分结果包含重复的题目坐标: seq={coord.seq}, sample_index={coord.sample_index}",
                )
            if coord not in sample_map:
                raise SubmissionValidationError(
                    f"题目 ({coord.seq}, {coord.sample_index}) 不属于当前裁判分片授权范围",
                )
            official_sample = sample_map[coord]
            official_pts = {
                pt.point_index: pt for pt in official_sample.scoring_points
            }
            pt_entities: dict[int, PointScoreEntity] = {}
            for pt_in in q_in.point_scores:
                if pt_in.point_index in pt_entities:
                    raise SubmissionValidationError(
                        f"题目 ({coord.seq}, {coord.sample_index}) 采分点 {pt_in.point_index} 重复",
                    )
                official_pt = official_pts.get(pt_in.point_index)
                if official_pt is None:
                    raise SubmissionValidationError(
                        f"题目 ({coord.seq}, {coord.sample_index}) 不存在采分点编号 {pt_in.point_index}",
                    )
                rationale_text = pt_in.rationale.strip()
                if not rationale_text:
                    raise SubmissionValidationError(
                        f"题目 ({coord.seq}, {coord.sample_index}) 采分点 {pt_in.point_index} 裁决理由不能为空白",
                    )
                pt_entities[pt_in.point_index] = PointScoreEntity(
                    point_index=pt_in.point_index,
                    point_type=official_pt.point_type,
                    verdict=pt_in.verdict,
                    rationale=rationale_text,
                )

            if set(pt_entities.keys()) != set(official_pts.keys()):
                missing_pts = sorted(set(official_pts.keys()) - set(pt_entities.keys()))
                raise SubmissionValidationError(
                    f"题目 ({coord.seq}, {coord.sample_index}) 遗漏采分点编号: {missing_pts}",
                )

            ordered_pts = tuple(
                pt_entities[idx] for idx in sorted(pt_entities.keys())
            )
            by_coord[coord] = QuestionScoreEntity(
                key=coord,
                point_scores=ordered_pts,
                noise_flag=q_in.noise_flag,
            )

        if set(by_coord.keys()) != set(expected_keys):
            missing_q = [
                f"({k.seq},{k.sample_index})"
                for k in expected_keys
                if k not in by_coord
            ]
            raise SubmissionValidationError(f"判分遗漏授权题目: {missing_q}")

        now = datetime.now(timezone.utc)
        track = ctx.token.role.eval_track()
        shard_id = ctx.token.shard_id
        score_shard = ScoreShardEntity(
            shard_id=shard_id,
            evaluated_generation_id=ctx.token.target_generation_id,
            submitted_at=now,
            scores=tuple(by_coord[k] for k in expected_keys),
        )
        self._eval_repo.save_score_shard(
            avatar, ctx.experiment, ctx.step_state.step, track, score_shard,
        )

        for _ in range(_MAX_OPTIMISTIC_RETRIES):
            live_ctx = self._require_active_token(
                avatar,
                token,
                allowed_roles=(WorkerRole.A2_FORWARD_JUDGE, WorkerRole.B3_REGRESSION_JUDGE),
            )
            exp = live_ctx.experiment
            step_state = live_ctx.step_state
            tok = live_ctx.token

            tok.status = TokenStatus.CONSUMED
            tok.consumed_at = now

            if track == EvalTrack.FORWARD:
                active_judges = step_state.active_shard_ids(WorkerRole.A2_FORWARD_JUDGE)
                saved_shards = self._eval_repo.list_score_shards(
                    avatar, exp, step_state.step, EvalTrack.FORWARD, active_judges,
                )
                if (
                    not step_state.has_issued_tokens(
                        WorkerRole.A1_FORWARD_ACTOR, WorkerRole.A2_FORWARD_JUDGE,
                    )
                    and len(saved_shards) == len(active_judges)
                ):
                    step_state.track_a_status = TrackAStatus.DONE
            else:
                active_judges = step_state.active_shard_ids(WorkerRole.B3_REGRESSION_JUDGE)
                saved_shards = self._eval_repo.list_score_shards(
                    avatar, exp, step_state.step, EvalTrack.REGRESSION, active_judges,
                )
                if (
                    not step_state.has_issued_tokens(
                        WorkerRole.B2_REGRESSION_ACTOR, WorkerRole.B3_REGRESSION_JUDGE,
                    )
                    and len(saved_shards) == len(active_judges)
                ):
                    step_state.track_b_status = TrackBStatus.DONE

            try:
                self._state_repo.commit_step_state(
                    avatar, exp, step_state, expected_revision=exp.revision,
                )
                return ScoreSubmitResult(shard_id=shard_id, track=track)
            except RevisionConflictError:
                continue
        raise RevisionConflictError("并发提交判分竞争超过最大乐观锁重试上限")

    def _get_training_info_sync(
        self,
        avatar: ResolvedAvatarIndex,
        token: DispatchTokenIndex,
        param: GetTrainingInfoParam,
    ) -> TrainingInfoDetail:
        """同步校验 B1 训练令牌并读取不超过 current_step 的已解锁训练段落。

        :param avatar: 已核验数字人索引。
        :param token: B1 训练令牌。
        :param param: 回看步号参数。
        :returns: 训练资料详情。
        """
        ctx = self._require_active_token(
            avatar, token, allowed_roles=(WorkerRole.B1_TRAINER,),
        )
        current_step = ctx.step_state.step
        target_steps = {current_step}
        if param.lookback_steps:
            for req_step in param.lookback_steps:
                if req_step > current_step:
                    raise TokenPermissionError(
                        f"越界读取被拒绝：请求 Step {req_step} 超出当前已解锁步 Step {current_step}",
                    )
                target_steps.add(req_step)

        units: list[TrainingUnitInfo] = []
        raw_units = []
        for s in sorted(target_steps):
            raw_units.extend(
                self._dataset_repo.list_units_by_step(avatar, ctx.experiment, s),
            )
        seq_has_bg = self._probe_seqs_background(
            avatar, ctx.experiment, {u.seq for u in raw_units},
        )
        for u in raw_units:
            units.append(
                TrainingUnitInfo.from_entity(
                    u, has_background=seq_has_bg.get(u.seq, False),
                ),
            )

        ws_dir = self._snapshot_repo.step_workspace_dir(
            avatar, ctx.experiment, current_step,
        )
        return TrainingInfoDetail(
            experiment_id=ctx.experiment.experiment_id,
            current_step=current_step,
            candidate_generation_id=ctx.step_state.candidate_generation_id,
            workspace_dir=ws_dir,
            units=units,
        )

    def _commit_candidate_sync(
        self,
        avatar: ResolvedAvatarIndex,
        token: DispatchTokenIndex,
        param: CommitCandidateParam,
    ) -> CandidateCommitResult:
        """原子封存 workspace 至只读 candidate，并在常规步抽取历史回归分片后通过乐观锁合入状态。

        :param avatar: 已核验数字人索引。
        :param token: B1 训练令牌。
        :param param: 变更摘要参数。
        :returns: 极简候选版本封存回执。
        """
        ctx = self._require_active_token(
            avatar, token, allowed_roles=(WorkerRole.B1_TRAINER,),
        )
        summary_text = param.change_summary.strip()
        if not summary_text:
            raise SubmissionValidationError("change_summary 不能为空白字符串")

        ws_path = Path(
            self._snapshot_repo.step_workspace_dir(
                avatar, ctx.experiment, ctx.step_state.step,
            ),
        )
        apply_and_validate_workspace_provenance(
            ws_path,
            generation_id=ctx.step_state.candidate_generation_id,
            step=ctx.step_state.step,
            patch=(
                param.provenance_patch.to_entity()
                if param.provenance_patch is not None
                else None
            ),
        )

        now = datetime.now(timezone.utc)
        parent_ids = (
            (ctx.step_state.parent_generation_id,)
            if ctx.step_state.parent_generation_id is not None
            else ()
        )
        version = GenerationVersionEntity(
            generation_id=ctx.step_state.candidate_generation_id,
            parent_ids=parent_ids,
            trained_step=ctx.step_state.step,
            change_summary=summary_text,
            created_at=now,
        )
        self._snapshot_repo.seal_candidate(avatar, ctx.experiment, version)

        is_warmup = ctx.experiment.is_warmup_step(ctx.step_state.step)
        sampled_coords: list[QuestionCoord] = []
        if not is_warmup:
            current_units = self._dataset_repo.list_units_by_step(
                avatar, ctx.experiment, ctx.step_state.step,
            )
            excluded_topics = {
                sec.topic_key
                for unit in current_units
                for sec in unit.sections
                if sec.topic_key not in GENERIC_TOPIC_KEYS
            }
            pool = self._eval_repo.get_regression_pool(avatar, ctx.experiment)
            eligible = pool.eligible_questions(excluded_topics)
            sample_strategy = resolve_regression_sample_size_strategy(
                ctx.experiment.gate_policy.regression_sample_size_strategy,
                self._sample_size_strategies,
            )
            size_res = sample_strategy.compute_sample_size(
                ComputeRegressionSampleSizeParam(
                    step=ctx.step_state.step,
                    eligible_pool_size=len(eligible),
                    gate_policy=ctx.experiment.gate_policy,
                ),
            )
            sample_cap = size_res.actual_sample_size
            if len(eligible) <= sample_cap:
                sampled = list(eligible)
            else:
                rng = random.Random(
                    f"{ctx.experiment.experiment_id}:step:{ctx.step_state.step}:try:{ctx.token.attempt}",
                )
                sampled = sorted(rng.sample(eligible, sample_cap), key=lambda q: q.coord)
            self._eval_repo.save_regression_sample(
                avatar,
                ctx.experiment,
                ctx.step_state.step,
                RegressionSampleEntity(
                    step=ctx.step_state.step,
                    excluded_topics=tuple(sorted(excluded_topics)),
                    sampled=tuple(sampled),
                ),
            )
            sampled_coords = [q.coord for q in sampled]

        for _ in range(_MAX_OPTIMISTIC_RETRIES):
            live_ctx = self._require_active_token(
                avatar, token, allowed_roles=(WorkerRole.B1_TRAINER,),
            )
            exp = live_ctx.experiment
            step_state = live_ctx.step_state
            tok = live_ctx.token

            tok.status = TokenStatus.CONSUMED
            tok.consumed_at = now

            if is_warmup:
                step_state.track_b_status = TrackBStatus.WARMUP_READY
            elif not sampled_coords:
                step_state.track_b_status = TrackBStatus.DONE
            else:
                shard_size = exp.gate_policy.actor_shard_size
                for idx, offset in enumerate(range(0, len(sampled_coords), shard_size), start=1):
                    r_shard_id = f"reg_a_{idx:02d}"
                    chunk = tuple(sampled_coords[offset : offset + shard_size])
                    b2_tok = ShardTokenEntity(
                        token=ShardTokenEntity.mint_token(
                            WorkerRole.B2_REGRESSION_ACTOR, step_state.step, r_shard_id, 1,
                        ),
                        role=WorkerRole.B2_REGRESSION_ACTOR,
                        shard_id=r_shard_id,
                        attempt=1,
                        status=TokenStatus.ISSUED,
                        keys=chunk,
                        target_generation_id=step_state.candidate_generation_id,
                        issued_at=now,
                    )
                    step_state.tokens[b2_tok.token] = b2_tok
                step_state.track_b_status = TrackBStatus.REGRESSION_TESTING

            try:
                self._state_repo.commit_step_state(
                    avatar, exp, step_state, expected_revision=exp.revision,
                )
                return CandidateCommitResult(
                    step=step_state.step,
                    candidate_generation_id=step_state.candidate_generation_id,
                )
            except RevisionConflictError:
                continue
        raise RevisionConflictError("并发提交候选快照竞争超过最大乐观锁重试上限")

    def _require_active_token(
        self,
        avatar: ResolvedAvatarIndex,
        token: DispatchTokenIndex,
        *,
        allowed_roles: tuple[WorkerRole, ...],
    ) -> TokenExecutionContext:
        """定位并校验一次性令牌有效、未消费核销、角色匹配且实验未处于终态。

        :param avatar: 已核验数字人索引。
        :param token: 派工令牌索引。
        :param allowed_roles: 当前接口允许调用的角色集合。
        :returns: 令牌执行上下文。
        :raises TokenPermissionError: 令牌未知、已核销/作废或角色越权。
        :raises InvalidStateTransitionError: 实验已处于终态。
        """
        ctx = self._state_repo.find_token_context(avatar, token)
        if ctx is None:
            raise TokenPermissionError(
                f"未知或无效的一次性派工令牌: {token.get_dispatch_token_index()}",
            )
        if ctx.experiment.status.is_terminal():
            raise InvalidStateTransitionError(
                f"实验 {ctx.experiment.experiment_id} 已处于终态 {ctx.experiment.status}",
            )
        if ctx.token.status != TokenStatus.ISSUED:
            raise TokenPermissionError(
                f"派工令牌已处于 {ctx.token.status} 状态，不可重复消费或继续使用",
            )
        if ctx.token.role not in allowed_roles:
            allowed_names = ", ".join(r.value for r in allowed_roles)
            raise TokenPermissionError(
                f"角色越权：令牌角色为 {ctx.token.role}，当前工具仅允许 [{allowed_names}]",
            )
        return ctx

    def _load_eval_sample_map(
        self,
        avatar: ResolvedAvatarIndex,
        ctx: TokenExecutionContext,
        coords: tuple[QuestionCoord, ...],
    ) -> dict[QuestionCoord, EvalSampleEntity]:
        """按分片题目坐标从冻结数据集批量加载评测样本映射。

        :param avatar: 已核验数字人索引。
        :param ctx: 令牌执行上下文。
        :param coords: 目标题目坐标元组。
        :returns: `QuestionCoord -> EvalSampleEntity` 映射。
        :raises LookupError: 题目坐标在冻结数据集中不存在。
        """
        unique_seqs = sorted({c.seq for c in coords})
        samples_by_seq = self._dataset_repo.get_eval_samples_by_seqs(
            avatar, ctx.experiment, unique_seqs,
        )
        mapping: dict[QuestionCoord, EvalSampleEntity] = {}
        for items in samples_by_seq.values():
            for sample in items:
                mapping[sample.coord] = sample
        for coord in coords:
            if coord not in mapping:
                raise LookupError(
                    f"冻结数据集中不存在题目坐标: seq={coord.seq}, sample_index={coord.sample_index}",
                )
        return mapping
