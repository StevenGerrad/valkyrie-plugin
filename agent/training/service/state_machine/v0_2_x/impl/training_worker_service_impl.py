"""实现 `0.2.x` 系列数字人滚动训练子代理工作者服务（宏观步分片脱敏、Linter 门禁、溯源日期回填、同 seq 聚簇回归与 V1 防时光机探针）。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
import re

from agent.common.avatar_guard import require_registered_avatar
from agent.common.constants import GENERIC_TOPIC_KEYS
from agent.common.errors import (
    InvalidStateTransitionError,
    SubmissionValidationError,
    TokenPermissionError,
)
from agent.common.index import (
    AvatarIndex,
    DispatchTokenIndex,
    QuestionCoord,
    ResolvedAvatarIndex,
)
from agent.common.time_lock import format_cst_iso
from agent.dataset.entity.dataset_entity import FrozenDatasetEntity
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
    ExperimentEntity,
    ShardTokenEntity,
    StepSubPhase,
    TokenExecutionContext,
    TokenStatus,
    TrackAStatus,
    TrackBStatus,
    WorkerRole,
)
from agent.training.entity.generation_entity import (
    GenerationVersionEntity,
    ProvenanceNodeUpsertEntity,
    ProvenancePatchEntity,
    ProvenanceSourceAnchor,
)
from agent.training.entity.regression_pool_entity import (
    PoolQuestionRefEntity,
    RegressionSampleEntity,
)
from agent.training.service.common.provenance.provenance_service import (
    apply_and_validate_workspace_provenance,
    find_changed_rule_ids,
    list_existing_rule_summaries,
    measure_skill_markdown_chars,
    scan_skill_health_hints,
)
from agent.training.service.state_machine.v0_1_x.impl.training_control_service_impl import (
    collect_track_scores_by_coord,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.dto.eval_execution_strategy_dto import (
    PlanArbitrationPassesParam,
    PlanInitialEvalPassesParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.impl.eval_execution_strategy_registry import (
    resolve_eval_execution_strategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.dto.judge_execution_strategy_dto import (
    PlanJudgePassesParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.impl.judge_execution_strategy_registry import (
    resolve_judge_execution_strategy,
)
from agent.training.service.state_machine.v0_2_x.config import (
    ResolvedV02ExperimentConfig,
    resolve_v02_experiment_config,
)
from agent.training.service.state_machine.v0_2_x.dto.training_worker_service_dto import (
    CandidateCommitResult,
    CommitCandidateParam,
    ExamQuestionInfo,
    ExamShardDetail,
    ExtractionNoteInfo,
    ExtractionNoteSubmitResult,
    GetTrainingInfoParam,
    PredictionSubmitResult,
    QuestionCoordModel,
    QuoteRubricInfo,
    RepairAnchorItemInfo,
    RepairFailureItemInfo,
    ScoreSubmitResult,
    ScoringQuestionInfo,
    ScoringShardDetail,
    SubmitExtractionNoteParam,
    SubmitPredictionsParam,
    SubmitScoresParam,
    SubmittedPredictionInfo,
    V02ConsolidationPacketDetail,
    V02RepairPacketDetail,
    V02TrainingInfoDetail,
    V02TrainingSectionInfo,
    V02TrainingUnitInfo,
)
from agent.training.service.state_machine.v0_2_x.impl.sandbox_policy import (
    GenRef as _GenRef,
    chunk_coords as _chunk_coords,
    chunk_coords_by_time_bucket as _chunk_coords_by_time_bucket,
    resolve_v02_model_with_circuit_breaker,
    resolve_v02_sandbox_dirs,
    resolve_v02_token_max_as_of,
    utc_now as _utc_now,
)
from agent.training.service.state_machine.v0_2_x.strategy.audit.leakage_probe.dto.leakage_probe_strategy_dto import (
    BuildLeakageProbeReportParam,
    ProbePairSpec,
)
from agent.training.service.state_machine.v0_2_x.strategy.audit.leakage_probe.impl.leakage_probe_strategy_registry import (
    resolve_leakage_probe_strategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.dto.anti_leak_linter_strategy_dto import (
    RunAntiLeakLintParam,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.impl.anti_leak_linter_strategy_registry import (
    resolve_anti_leak_linter_strategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.dto.material_mask_strategy_dto import (
    ApplyMaterialMaskParam,
    MaskSectionInput,
    MaskUnitInput,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.impl.material_mask_strategy_registry import (
    resolve_material_mask_strategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.regression.cluster_selector.dto.cluster_selector_strategy_dto import (
    SelectClusteredRegressionParam,
)
from agent.training.service.state_machine.v0_2_x.strategy.regression.cluster_selector.impl.cluster_selector_strategy_registry import (
    resolve_clustered_regression_selector_strategy,
)
from agent.training.service.strategy.sampling.sample_size.dto.regression_sample_size_strategy_dto import (
    ComputeRegressionSampleSizeParam,
)
from agent.training.service.strategy.sampling.sample_size.impl.sample_size_strategy_registry import (
    resolve_regression_sample_size_strategy,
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
from core.file import save as _save_json
from ingestion.service.avatar_read.avatar_read_service import AvatarReadService

_ISO_DATE_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class TrainingWorkerServiceImpl:
    """`0.2.x` 系列子代理工作者服务实现。"""

    def __init__(
        self,
        avatar_service: AvatarReadService,
        dataset_repo: FrozenDatasetRepository,
        state_repo: ExperimentStateRepository,
        eval_repo: EvaluationShardRepository,
        snapshot_repo: GenerationSnapshotRepository,
        *,
        background_service: BackgroundReadService | None = None,
        default_config_path: Path | None = None,
        model_profiles_path: Path | None = None,
    ) -> None:
        self._avatar_service = avatar_service
        self._dataset_repo = dataset_repo
        self._state_repo = state_repo
        self._eval_repo = eval_repo
        self._snapshot_repo = snapshot_repo
        self._bg_service = background_service
        self._default_config_path = default_config_path
        self._model_profiles_path = model_profiles_path

    def _resolve_effective_config(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentEntity,
    ) -> ResolvedV02ExperimentConfig:
        exp_cfg_raw = self._state_repo.get_experiment_config(avatar, experiment)
        return resolve_v02_experiment_config(
            experiment_config_raw=exp_cfg_raw,
            default_config_path=self._default_config_path,
            model_profiles_path=self._model_profiles_path,
        )

    def _require_issued_token(
        self,
        avatar: ResolvedAvatarIndex,
        token: DispatchTokenIndex,
        allowed_roles: tuple[WorkerRole, ...],
    ) -> TokenExecutionContext:
        ctx = self._state_repo.find_token_context(avatar, token)
        if ctx is None:
            raise TokenPermissionError("无效的派工令牌：未找到所属实验或当前步记录")
        if ctx.experiment.status.is_terminal():
            raise InvalidStateTransitionError(
                f"实验已处于终态（{ctx.experiment.status.value}），拒绝继续执行",
            )
        if ctx.token.status != TokenStatus.ISSUED:
            raise TokenPermissionError(
                f"派工令牌不可用（当前状态：{ctx.token.status.value}）",
            )
        if ctx.token.role not in allowed_roles:
            raise TokenPermissionError(
                f"角色越权：当前令牌角色为 {ctx.token.role.value}，仅允许 {[r.value for r in allowed_roles]}",
            )
        return ctx

    def _has_bg_for_seq(self, avatar: ResolvedAvatarIndex, bvid: str, cid: str) -> bool:
        if self._bg_service is None:
            return False
        return self._bg_service.has_background(avatar, bvid, cid)

    def _collect_step_named_entities(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentEntity,
        step_no: int,
    ) -> frozenset[str]:
        """收集截止当前步已出现过的具名实体（仅读当前步与已晋升回归池，绝不触碰未来步）。"""
        entities: set[str] = set()
        pool = self._eval_repo.get_regression_pool(avatar, experiment)
        entities.update(pool.company_slots.keys())
        for unit in self._dataset_repo.list_units_by_step(avatar, experiment, step_no):
            for sec in unit.sections:
                tk = sec.topic_key.strip()
                if tk and len(tk) >= 2 and tk not in GENERIC_TOPIC_KEYS:
                    entities.add(tk)
        return frozenset(entities)

    @staticmethod
    def _backfill_provenance_patch_dates(
        patch: ProvenancePatchEntity | None,
        catalog: FrozenDatasetEntity | None,
    ) -> ProvenancePatchEntity | None:
        """在脱敏蒸馏模式下，根据 `catalog` 自动将 `provenance_patch` 中非 ISO 日期回填为真实发布日。"""
        if patch is None or catalog is None:
            return patch
        ref_to_date = {
            f"bilibili:{it.bvid}:{it.cid}".lower(): format_cst_iso(it.published_at)[:10]
            for it in catalog.items
        }
        new_upserts: list[ProvenanceNodeUpsertEntity] = []
        for ups in patch.upserts:
            fixed_sources: list[ProvenanceSourceAnchor] = []
            for src in ups.new_sources:
                cur_date = src.published_date.strip()
                if not _ISO_DATE_PREFIX_RE.match(cur_date):
                    resolved_date = ref_to_date.get(src.ref.strip().lower(), cur_date)
                else:
                    resolved_date = cur_date
                fixed_sources.append(
                    ProvenanceSourceAnchor(
                        ref=src.ref,
                        locator=src.locator,
                        published_date=resolved_date,
                        claim_note=src.claim_note,
                    ),
                )
            new_upserts.append(
                ProvenanceNodeUpsertEntity(
                    node_id=ups.node_id,
                    title=ups.title,
                    layer=ups.layer,
                    derived_from=ups.derived_from,
                    new_sources=tuple(fixed_sources),
                ),
            )
        return ProvenancePatchEntity(
            upserts=tuple(new_upserts),
            splits=patch.splits,
            merges=patch.merges,
            deleted_node_ids=patch.deleted_node_ids,
        )

    def _build_v1_probe_pairs(
        self,
        avatar: ResolvedAvatarIndex,
        ctx: TokenExecutionContext,
        v02_policy: object,
    ) -> tuple[ProbePairSpec, ...]:
        """根据 V1 探针令牌中的编码坐标，确定性还原匿名假日期与反事实反转双变体题集。"""
        probe_strategy = resolve_leakage_probe_strategy(
            getattr(v02_policy, "leakage_probe_strategy"),
        )
        source_coords = sorted(
            {
                QuestionCoord(seq=c.seq, sample_index=c.sample_index // 100)
                for c in ctx.token.keys
                if c.sample_index >= 100
            },
            key=lambda c: (c.seq, c.sample_index),
        )
        seqs = sorted({c.seq for c in source_coords})
        samples_map = self._dataset_repo.get_eval_samples_by_seqs(avatar, ctx.experiment, seqs)
        by_coord = {s.coord: s for rows in samples_map.values() for s in rows}
        preds_fwd = self._eval_repo.load_predictions_map(
            avatar, ctx.experiment, ctx.step_state.step, EvalTrack.FORWARD,
        )
        preds_reg = self._eval_repo.load_predictions_map(
            avatar, ctx.experiment, ctx.step_state.step, EvalTrack.REGRESSION,
            candidate_id=ctx.step_state.selected_candidate_id,
        )
        all_preds = {**preds_reg, **preds_fwd}

        pairs: list[ProbePairSpec] = []
        for idx, sc in enumerate(source_coords, 1):
            sample = by_coord.get(sc)
            if sample is None:
                continue
            named = set(sample.related_topics)
            if sample.topic_key and sample.topic_key not in GENERIC_TOPIC_KEYS:
                named.add(sample.topic_key)
            orig_pred = all_preds.get(sc)
            orig_ans = orig_pred.answer if orig_pred is not None else ""
            pairs.append(
                probe_strategy.build_probe_pair(
                    source_seq=sc.seq,
                    source_sample_index=sc.sample_index,
                    question_text=sample.question,
                    entity_names=tuple(sorted(named)),
                    original_answer_text=orig_ans,
                    pair_ordinal=idx,
                ),
            )
        return tuple(pairs)

    # ---------------- 1. 盲测作答（含 V1 防时光机探针） ----------------

    def _get_exam_questions_sync(
        self, avatar: ResolvedAvatarIndex, token: DispatchTokenIndex,
    ) -> ExamShardDetail:
        ctx = self._require_issued_token(
            avatar, token, (WorkerRole.A1_FORWARD_ACTOR, WorkerRole.B2_REGRESSION_ACTOR),
        )
        catalog = self._dataset_repo.get_dataset(avatar, ctx.experiment)
        if catalog is None:
            raise LookupError(f"冻结数据集不存在：{ctx.experiment.dataset_id}")
        resolved_cfg = self._resolve_effective_config(avatar, ctx.experiment)
        v02_policy = resolved_cfg.v02_policy.to_entity()
        read_dir, _ = resolve_v02_sandbox_dirs(
            self._snapshot_repo, avatar, ctx.experiment, ctx.step_state, ctx.token,
        )

        # V1 防时光机探针专属分支：返回匿名假日期 + 反事实反转合成题，零外部背景权限
        if ctx.token.effective_eval_track() == EvalTrack.LEAKAGE_PROBE:
            pairs = self._build_v1_probe_pairs(avatar, ctx, v02_policy)
            synthetic_dt = datetime(2031, 7, 1, 0, 0, tzinfo=timezone.utc)
            probe_qs: list[ExamQuestionInfo] = []
            for p in pairs:
                probe_qs.append(
                    ExamQuestionInfo(
                        key=QuestionCoordModel.from_entity(p.blindfold_coord),
                        published_at=synthetic_dt,
                        question=p.blindfold_question,
                        has_background=False,
                    ),
                )
                probe_qs.append(
                    ExamQuestionInfo(
                        key=QuestionCoordModel.from_entity(p.counterfactual_coord),
                        published_at=synthetic_dt,
                        question=p.counterfactual_question,
                        has_background=False,
                    ),
                )
            return ExamShardDetail(
                experiment_id=ctx.experiment.experiment_id,
                dataset_id=ctx.experiment.dataset_id,
                step=ctx.step_state.step,
                shard_id=ctx.token.shard_id,
                target_generation_id=ctx.token.target_generation_id,
                allowed_skill_dir=read_dir,
                questions=probe_qs,
                candidate_id=ctx.token.candidate_id,
                pass_index=ctx.token.pass_index,
                as_of_cutoff=None,
            )

        seqs = sorted({c.seq for c in ctx.token.keys})
        samples_map = self._dataset_repo.get_eval_samples_by_seqs(avatar, ctx.experiment, seqs)
        by_coord = {s.coord: s for items in samples_map.values() for s in items}

        questions: list[ExamQuestionInfo] = []
        for coord in ctx.token.keys:
            sample = by_coord.get(coord)
            if sample is None:
                raise LookupError(f"冻结数据集缺少题目 {coord.to_str()}")
            item_meta = catalog.get_item_by_seq(coord.seq)
            has_bg = (
                self._has_bg_for_seq(avatar, item_meta.bvid, item_meta.cid)
                if item_meta is not None
                else False
            )
            questions.append(ExamQuestionInfo.from_entity(sample, has_background=has_bg))

        return ExamShardDetail(
            experiment_id=ctx.experiment.experiment_id,
            dataset_id=ctx.experiment.dataset_id,
            step=ctx.step_state.step,
            shard_id=ctx.token.shard_id,
            target_generation_id=ctx.token.target_generation_id,
            allowed_skill_dir=read_dir,
            questions=questions,
            candidate_id=ctx.token.candidate_id,
            pass_index=ctx.token.pass_index,
            as_of_cutoff=resolve_v02_token_max_as_of(catalog, ctx.step_state, ctx.token, v02_policy),
        )

    async def get_exam_questions(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> ExamShardDetail:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._get_exam_questions_sync, resolved, token)

    def _submit_predictions_sync(
        self,
        avatar: ResolvedAvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitPredictionsParam,
    ) -> PredictionSubmitResult:
        ctx = self._require_issued_token(
            avatar, token, (WorkerRole.A1_FORWARD_ACTOR, WorkerRole.B2_REGRESSION_ACTOR),
        )
        expected_coords = set(ctx.token.keys)
        submitted_coords = [a.key.get_question_coord() for a in param.answers]
        if len(submitted_coords) != len(set(submitted_coords)):
            raise SubmissionValidationError("提交的答卷中包含重复题号")
        if set(submitted_coords) != expected_coords:
            raise SubmissionValidationError("提交的答卷题目集合与令牌授权题集不完全一致")

        now = _utc_now()
        track = ctx.token.effective_eval_track()
        shard_entity = PredictionShardEntity(
            shard_id=ctx.token.shard_id,
            target_generation_id=ctx.token.target_generation_id,
            submitted_at=now,
            answers=tuple(
                QuestionAnswerEntity(
                    key=a.key.get_question_coord(),
                    answer=a.answer.strip(),
                    reasoning=a.reasoning.strip(),
                    cited_refs=tuple(r.strip() for r in a.cited_refs if r.strip()),
                )
                for a in param.answers
            ),
            candidate_id=ctx.token.candidate_id,
            pass_index=ctx.token.pass_index,
            model_profile=ctx.token.model_profile,
            requested_model_profile=ctx.token.requested_model_profile or ctx.token.model_profile,
            fallback_reason=ctx.token.fallback_reason,
        )
        self._eval_repo.save_prediction_shard(
            avatar, ctx.experiment, ctx.step_state.step, track, shard_entity,
        )
        ctx.token.status = TokenStatus.CONSUMED
        ctx.token.consumed_at = now

        resolved_cfg = self._resolve_effective_config(avatar, ctx.experiment)
        policy = resolved_cfg.core_policy.to_entity()
        v02_policy = resolved_cfg.v02_policy.to_entity()

        # V1 防时光机探针专属分支：确定性计算三维指标并写 probe_report.json，无需裁判子代理
        if track == EvalTrack.LEAKAGE_PROBE:
            pairs = self._build_v1_probe_pairs(avatar, ctx, v02_policy)
            probe_answers = {a.key: a.answer for a in shard_entity.answers}
            # 统计本步前向中未见新公司 vs 已见老公司均分
            _, fwd_agg = collect_track_scores_by_coord(
                self._eval_repo, avatar, ctx.experiment, ctx.step_state, EvalTrack.FORWARD,
            )
            pool = self._eval_repo.get_regression_pool(avatar, ctx.experiment)
            seen_before_step: set[str] = {
                k for k, refs in pool.company_slots.items()
                if any(r.step < ctx.step_state.step for r in refs)
            }
            unseen_scores: list[float] = []
            seen_scores: list[float] = []
            if fwd_agg:
                fwd_seqs = sorted({c.seq for c in fwd_agg.keys()})
                fwd_samples = self._dataset_repo.get_eval_samples_by_seqs(
                    avatar, ctx.experiment, fwd_seqs,
                )
                fwd_by_coord = {s.coord: s for rows in fwd_samples.values() for s in rows}
                for coord, sc in fwd_agg.items():
                    sm = fwd_by_coord.get(coord)
                    if sm is None:
                        continue
                    named = set(sm.related_topics)
                    if sm.topic_key and sm.topic_key not in GENERIC_TOPIC_KEYS:
                        named.add(sm.topic_key)
                    if not named:
                        continue
                    if any(t not in seen_before_step for t in named):
                        unseen_scores.append(sc)
                    else:
                        seen_scores.append(sc)
            unseen_mean = round(sum(unseen_scores) / len(unseen_scores), 4) if unseen_scores else None
            seen_mean = round(sum(seen_scores) / len(seen_scores), 4) if seen_scores else None

            probe_strategy = resolve_leakage_probe_strategy(v02_policy.leakage_probe_strategy)
            report = probe_strategy.evaluate_report(
                BuildLeakageProbeReportParam(
                    pairs=pairs,
                    probe_answers=probe_answers,
                    unseen_company_mean=unseen_mean,
                    seen_company_mean=seen_mean,
                ),
            )
            report_dict = report.to_summary_dict()
            ctx.step_state.leakage_probe_report = report_dict
            wdir = Path(
                self._snapshot_repo.step_workspace_dir(
                    avatar, ctx.experiment, ctx.step_state.step, candidate_id="main",
                ),
            )
            _save_json(wdir.parent / "leakage_probe_eval" / "probe_report.json", report_dict)
            self._state_repo.commit_step_state(
                avatar, ctx.experiment, ctx.step_state, expected_revision=ctx.experiment.revision,
            )
            return PredictionSubmitResult(shard_id=ctx.token.shard_id, track=track)

        # 常规轨道：按裁判执行策略派生 A2/B3 独立裁判令牌
        judge_role = (
            WorkerRole.A2_FORWARD_JUDGE
            if track == EvalTrack.FORWARD
            else WorkerRole.B3_REGRESSION_JUDGE
        )
        judge_strategy = resolve_judge_execution_strategy(v02_policy.judge_execution_strategy)
        prior_actor_profiles = tuple(
            t.model_profile
            for t in ctx.step_state.tokens.values()
            if t.role == ctx.token.role
            and t.effective_eval_track() == track
            and t.candidate_id == ctx.token.candidate_id
            and t.pass_index < ctx.token.pass_index
            and t.status != TokenStatus.REVOKED
            and t.model_profile
        )
        judge_passes = judge_strategy.plan_judge_passes(
            PlanJudgePassesParam(
                judge_model_profiles=v02_policy.judge_model_profiles,
                actor_model_profile=ctx.token.model_profile,
                pass_index=ctx.token.pass_index,
                peer_actor_profiles=prior_actor_profiles,
                symmetric_arb_judge_on_same_family=v02_policy.symmetric_arb_judge_on_same_family,
            ),
        )
        chunks = _chunk_coords(ctx.token.keys, policy.judge_shard_size)
        for j_plan in judge_passes:
            actual_j_prof, req_j_prof, j_fb = resolve_v02_model_with_circuit_breaker(
                ctx.experiment,
                v02_policy,
                j_plan.model_profile,
                now=now,
                peer_profiles=(ctx.token.model_profile,) if ctx.token.model_profile else (),
                seed=f"{ctx.experiment.experiment_id}:{ctx.step_state.step}:{ctx.token.shard_id}:j{j_plan.judge_pass_index}",
            )
            for j_idx, ch in enumerate(chunks, 1):
                suffix = f"j{j_idx:02d}" if len(judge_passes) == 1 else f"jp{j_plan.judge_pass_index}_j{j_idx:02d}"
                j_sid = f"{ctx.token.shard_id}_{suffix}"
                j_tok_str = ShardTokenEntity.mint_token(
                    judge_role, ctx.step_state.step, j_sid, 1,
                )
                ctx.step_state.tokens[j_tok_str] = ShardTokenEntity(
                    token=j_tok_str,
                    role=judge_role,
                    shard_id=j_sid,
                    attempt=1,
                    status=TokenStatus.ISSUED,
                    keys=ch,
                    target_generation_id=ctx.token.target_generation_id,
                    issued_at=now,
                    candidate_id=ctx.token.candidate_id,
                    pass_index=ctx.token.pass_index,
                    model_profile=actual_j_prof,
                    requested_model_profile=req_j_prof,
                    fallback_reason=j_fb,
                    eval_track_override=ctx.token.eval_track_override,
                )

        if track == EvalTrack.FORWARD and not ctx.step_state.has_issued_tokens(
            WorkerRole.A1_FORWARD_ACTOR,
        ):
            ctx.step_state.track_a_status = TrackAStatus.FORWARD_SCORING
        elif track == EvalTrack.REGRESSION and not any(
            t.status == TokenStatus.ISSUED
            and t.role == WorkerRole.B2_REGRESSION_ACTOR
            and t.effective_eval_track() == EvalTrack.REGRESSION
            for t in ctx.step_state.tokens.values()
        ):
            ctx.step_state.track_b_status = TrackBStatus.REGRESSION_SCORING

        self._state_repo.commit_step_state(
            avatar, ctx.experiment, ctx.step_state, expected_revision=ctx.experiment.revision,
        )
        return PredictionSubmitResult(shard_id=ctx.token.shard_id, track=track)

    async def submit_exam_predictions(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitPredictionsParam,
    ) -> PredictionSubmitResult:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._submit_predictions_sync, resolved, token, param)

    # ---------------- 2. 独立裁判（A2 / B3 / REPAIR_VERIFY / CONSOLIDATION_VERIFY） ----------------

    def _get_scoring_packet_sync(
        self, avatar: ResolvedAvatarIndex, token: DispatchTokenIndex,
    ) -> ScoringShardDetail:
        ctx = self._require_issued_token(
            avatar, token, (WorkerRole.A2_FORWARD_JUDGE, WorkerRole.B3_REGRESSION_JUDGE),
        )
        track = ctx.token.effective_eval_track()
        preds_map = self._eval_repo.load_predictions_map(
            avatar, ctx.experiment, ctx.step_state.step, track,
            candidate_id=ctx.token.candidate_id,
            pass_index=ctx.token.pass_index,
        )
        seqs = sorted({c.seq for c in ctx.token.keys})
        samples_map = self._dataset_repo.get_eval_samples_by_seqs(avatar, ctx.experiment, seqs)
        by_coord = {s.coord: s for items in samples_map.values() for s in items}

        items: list[ScoringQuestionInfo] = []
        for coord in ctx.token.keys:
            sample = by_coord.get(coord)
            pred = preds_map.get(coord)
            if sample is None or pred is None:
                raise LookupError(f"缺少题目 {coord.to_str()} 的官方样本或已封存考生答卷")
            items.append(ScoringQuestionInfo.from_entity(sample, pred))

        return ScoringShardDetail(
            experiment_id=ctx.experiment.experiment_id,
            step=ctx.step_state.step,
            shard_id=ctx.token.shard_id,
            track=track,
            evaluated_generation_id=ctx.token.target_generation_id,
            items=items,
        )

    async def get_scoring_packet(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> ScoringShardDetail:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._get_scoring_packet_sync, resolved, token)

    def _submit_scores_sync(
        self,
        avatar: ResolvedAvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitScoresParam,
    ) -> ScoreSubmitResult:
        ctx = self._require_issued_token(
            avatar, token, (WorkerRole.A2_FORWARD_JUDGE, WorkerRole.B3_REGRESSION_JUDGE),
        )
        expected_coords = set(ctx.token.keys)
        submitted_coords = [s.key.get_question_coord() for s in param.scores]
        if len(submitted_coords) != len(set(submitted_coords)):
            raise SubmissionValidationError("提交的判分中包含重复题号")
        if set(submitted_coords) != expected_coords:
            raise SubmissionValidationError("提交的判分题目集合与令牌授权题集不完全一致")

        seqs = sorted({c.seq for c in ctx.token.keys})
        samples_map = self._dataset_repo.get_eval_samples_by_seqs(avatar, ctx.experiment, seqs)
        by_coord = {s.coord: s for items in samples_map.values() for s in items}

        q_entities: list[QuestionScoreEntity] = []
        for q_in in param.scores:
            coord = q_in.key.get_question_coord()
            sample = by_coord.get(coord)
            if sample is None:
                raise LookupError(f"冻结数据集缺少题目 {coord.to_str()}")
            expected_pts = {p.point_index: p.point_type for p in sample.scoring_points}
            submitted_pts = [p.point_index for p in q_in.point_scores]
            if len(submitted_pts) != len(set(submitted_pts)) or set(submitted_pts) != set(expected_pts.keys()):
                raise SubmissionValidationError(
                    f"题目 {coord.to_str()} 的采分点编号覆盖不完整（期望 {sorted(expected_pts.keys())}）",
                )
            q_entities.append(
                QuestionScoreEntity(
                    key=coord,
                    noise_flag=q_in.noise_flag,
                    point_scores=tuple(
                        PointScoreEntity(
                            point_index=p.point_index,
                            point_type=expected_pts[p.point_index],
                            verdict=p.verdict,
                            rationale=p.rationale.strip(),
                        )
                        for p in q_in.point_scores
                    ),
                ),
            )

        now = _utc_now()
        track = ctx.token.effective_eval_track()
        shard_entity = ScoreShardEntity(
            shard_id=ctx.token.shard_id,
            evaluated_generation_id=ctx.token.target_generation_id,
            submitted_at=now,
            scores=tuple(q_entities),
            candidate_id=ctx.token.candidate_id,
            pass_index=ctx.token.pass_index,
            model_profile=ctx.token.model_profile,
            requested_model_profile=ctx.token.requested_model_profile or ctx.token.model_profile,
            fallback_reason=ctx.token.fallback_reason,
        )
        self._eval_repo.save_score_shard(
            avatar, ctx.experiment, ctx.step_state.step, track, shard_entity,
        )
        ctx.token.status = TokenStatus.CONSUMED
        ctx.token.consumed_at = now

        actor_role = (
            WorkerRole.A1_FORWARD_ACTOR
            if track == EvalTrack.FORWARD
            else WorkerRole.B2_REGRESSION_ACTOR
        )
        judge_role = (
            WorkerRole.A2_FORWARD_JUDGE
            if track == EvalTrack.FORWARD
            else WorkerRole.B3_REGRESSION_JUDGE
        )
        still_pending = any(
            t.status == TokenStatus.ISSUED
            and t.role in (actor_role, judge_role)
            and t.effective_eval_track() == track
            and t.candidate_id == ctx.token.candidate_id
            for t in ctx.step_state.tokens.values()
        )

        if not still_pending and track in (
            EvalTrack.FORWARD,
            EvalTrack.REGRESSION,
            EvalTrack.CONSOLIDATION_VERIFY,
        ):
            has_pass3 = any(
                t.role == actor_role
                and t.effective_eval_track() == track
                and t.candidate_id == ctx.token.candidate_id
                and t.pass_index >= 3
                and t.status != TokenStatus.REVOKED
                for t in ctx.step_state.tokens.values()
            )
            arb_minted = False
            if not has_pass3:
                raw_by_coord, _ = collect_track_scores_by_coord(
                    self._eval_repo, avatar, ctx.experiment, ctx.step_state, track,
                    candidate_id=ctx.token.candidate_id,
                )
                resolved_cfg = self._resolve_effective_config(avatar, ctx.experiment)
                policy = resolved_cfg.core_policy.to_entity()
                v02_policy = resolved_cfg.v02_policy.to_entity()
                eval_strategy = resolve_eval_execution_strategy(v02_policy.eval_execution_strategy)
                arb_plans = eval_strategy.plan_arbitration_passes(
                    PlanArbitrationPassesParam(
                        scores_by_coord=raw_by_coord,
                        disagreement_threshold=v02_policy.eval_disagreement_threshold,
                        eval_model_profiles=v02_policy.eval_model_profiles,
                    ),
                )
                catalog = self._dataset_repo.get_dataset(avatar, ctx.experiment)
                for plan in arb_plans:
                    actual_a_prof, req_a_prof, a_fb = resolve_v02_model_with_circuit_breaker(
                        ctx.experiment,
                        v02_policy,
                        plan.model_profile,
                        now=now,
                        peer_profiles=v02_policy.eval_model_profiles[:2],
                        seed=f"{ctx.experiment.experiment_id}:{ctx.step_state.step}:{track.value}:p{plan.pass_index}",
                    )
                    chunks = (
                        _chunk_coords_by_time_bucket(plan.coords, catalog, policy.actor_shard_size)
                        if catalog is not None
                        else _chunk_coords(plan.coords, policy.actor_shard_size)
                    )
                    if track == EvalTrack.FORWARD:
                        prefix = "fwd_a"
                    elif track == EvalTrack.CONSOLIDATION_VERIFY:
                        prefix = f"cv_{ctx.token.candidate_id}"
                    else:
                        prefix = f"reg_b_{ctx.token.candidate_id}"
                    for idx, ch in enumerate(chunks, 1):
                        sid = f"{prefix}_p{plan.pass_index}_{idx:02d}"
                        a_tok_str = ShardTokenEntity.mint_token(
                            actor_role, ctx.step_state.step, sid, 1,
                        )
                        ctx.step_state.tokens[a_tok_str] = ShardTokenEntity(
                            token=a_tok_str,
                            role=actor_role,
                            shard_id=sid,
                            attempt=1,
                            status=TokenStatus.ISSUED,
                            keys=ch,
                            target_generation_id=ctx.token.target_generation_id,
                            issued_at=now,
                            candidate_id=ctx.token.candidate_id,
                            pass_index=plan.pass_index,
                            model_profile=actual_a_prof,
                            requested_model_profile=req_a_prof,
                            fallback_reason=a_fb,
                            eval_track_override=(
                                EvalTrack.CONSOLIDATION_VERIFY
                                if track == EvalTrack.CONSOLIDATION_VERIFY
                                else None
                            ),
                        )
                        arb_minted = True

            if arb_minted:
                if track == EvalTrack.FORWARD:
                    ctx.step_state.track_a_status = TrackAStatus.FORWARD_TESTING
                elif track == EvalTrack.REGRESSION:
                    ctx.step_state.track_b_status = TrackBStatus.REGRESSION_TESTING
            else:
                if track == EvalTrack.FORWARD:
                    ctx.step_state.track_a_status = TrackAStatus.DONE
                elif track == EvalTrack.REGRESSION and not any(
                    t.status == TokenStatus.ISSUED
                    and t.role in (
                        WorkerRole.B1_EXTRACTOR,
                        WorkerRole.B1_TRAINER,
                        WorkerRole.B2_REGRESSION_ACTOR,
                        WorkerRole.B3_REGRESSION_JUDGE,
                    )
                    and (
                        t.role in (WorkerRole.B1_EXTRACTOR, WorkerRole.B1_TRAINER)
                        or t.effective_eval_track() == EvalTrack.REGRESSION
                    )
                    for t in ctx.step_state.tokens.values()
                ):
                    ctx.step_state.track_b_status = TrackBStatus.DONE

        self._state_repo.commit_step_state(
            avatar, ctx.experiment, ctx.step_state, expected_revision=ctx.experiment.revision,
        )
        return ScoreSubmitResult(shard_id=ctx.token.shard_id, track=track)

    async def submit_exam_scores(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitScoresParam,
    ) -> ScoreSubmitResult:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._submit_scores_sync, resolved, token, param)

    # ---------------- 3. B1 宏观步脱敏资料 + R1 回补包 + S1 整理包 ----------------

    def _get_training_info_sync(
        self,
        avatar: ResolvedAvatarIndex,
        token: DispatchTokenIndex,
        param: GetTrainingInfoParam,
    ) -> V02TrainingInfoDetail:
        ctx = self._require_issued_token(
            avatar, token, (WorkerRole.B1_TRAINER, WorkerRole.B1_EXTRACTOR),
        )
        catalog = self._dataset_repo.get_dataset(avatar, ctx.experiment)
        if catalog is None:
            raise LookupError(f"冻结数据集不存在：{ctx.experiment.dataset_id}")

        target_steps = [ctx.step_state.step]
        if param.lookback_steps:
            for st in param.lookback_steps:
                if st > ctx.step_state.step:
                    raise TokenPermissionError(
                        f"越界读取被拒绝：不允许回看大于 current_step({ctx.step_state.step}) 的未来步 Step {st}",
                    )
                if st not in target_steps:
                    target_steps.append(st)
        target_steps.sort()

        assigned_seqs = set(ctx.token.unit_seqs)
        raw_units = []
        for st in target_steps:
            for unit in self._dataset_repo.list_units_by_step(avatar, ctx.experiment, st):
                if assigned_seqs and st == ctx.step_state.step and unit.seq not in assigned_seqs:
                    continue
                raw_units.append(unit)

        resolved_cfg = self._resolve_effective_config(avatar, ctx.experiment)
        v02_policy = resolved_cfg.v02_policy.to_entity()
        blueprint_ver = ctx.experiment.avatar_blueprint_version or resolved_cfg.avatar_blueprint_version
        step_entity = catalog.get_step(ctx.step_state.step)
        anchor_dt = step_entity.published_to if step_entity is not None else None

        mask_strategy = resolve_material_mask_strategy(v02_policy.training_material_mask_strategy)
        known_entities = self._collect_step_named_entities(avatar, ctx.experiment, ctx.step_state.step)
        mask_inputs = tuple(
            MaskUnitInput(
                seq=u.seq,
                source_ref=u.source_id,
                title=u.title,
                published_at=u.published_at,
                sections=tuple(
                    MaskSectionInput(
                        topic_key=s.topic_key,
                        locator=s.locator,
                        content=s.content,
                    )
                    for s in u.sections
                ),
            )
            for u in raw_units
        )
        mask_res = mask_strategy.apply_mask(
            ApplyMaterialMaskParam(
                units=mask_inputs,
                known_entities=known_entities,
                anchor_datetime=anchor_dt,
            ),
        )

        units_out: list[V02TrainingUnitInfo] = []
        for mu in mask_res.units:
            item_meta = catalog.get_item_by_seq(mu.seq)
            has_bg = (
                False
                if mask_res.suppress_background_tools
                else (
                    self._has_bg_for_seq(avatar, item_meta.bvid, item_meta.cid)
                    if item_meta is not None
                    else False
                )
            )
            units_out.append(
                V02TrainingUnitInfo(
                    seq=mu.seq,
                    source_ref=mu.source_ref,
                    title=mu.title,
                    published_display=mu.published_display,
                    has_background=has_bg,
                    sections=[
                        V02TrainingSectionInfo(
                            topic_key=s.topic_key,
                            locator=s.locator,
                            content=s.content,
                        )
                        for s in mu.sections
                    ],
                ),
            )

        wdir = self._snapshot_repo.step_workspace_dir(
            avatar, ctx.experiment, ctx.step_state.step, candidate_id=ctx.token.candidate_id,
        )
        wpath = Path(wdir)
        existing_rules = list_existing_rule_summaries(wpath, limit=20)
        health = scan_skill_health_hints(
            wpath,
            fat_rule_chars_warning=v02_policy.fat_rule_chars_warning,
            fat_rule_subclauses_warning=v02_policy.fat_rule_subclauses_warning,
            workflow_max_rules_warning=v02_policy.workflow_max_rules_warning,
            workflow_max_chars_warning=v02_policy.workflow_max_chars_warning,
            timeline_window_chars_warning=v02_policy.timeline_window_chars_warning,
        )
        notes_out: list[ExtractionNoteInfo] = []
        if ctx.token.role == WorkerRole.B1_TRAINER:
            for sid in sorted(ctx.step_state.extraction_notes.keys()):
                raw_n = ctx.step_state.extraction_notes[sid]
                notes_out.append(
                    ExtractionNoteInfo(
                        shard_id=sid,
                        model_profile=str(raw_n.get("model_profile", "")),
                        summary=str(raw_n.get("summary", "")),
                        key_points=[str(x) for x in raw_n.get("key_points", [])],
                        causal_chains=[str(x) for x in raw_n.get("causal_chains", [])],
                        refactoring_hints=[str(x) for x in raw_n.get("refactoring_hints", [])],
                        submitted_at=str(raw_n.get("submitted_at", "")),
                    ),
                )

        return V02TrainingInfoDetail(
            experiment_id=ctx.experiment.experiment_id,
            dataset_id=ctx.experiment.dataset_id,
            current_step=ctx.step_state.step,
            candidate_generation_id=ctx.step_state.candidate_generation_id,
            workspace_dir=wdir,
            professor_catalog_path=self._snapshot_repo.professor_catalog_path(avatar, blueprint_ver),
            avatar_blueprint_dir=self._snapshot_repo.avatar_blueprint_dir(avatar, blueprint_ver),
            material_mask_strategy=mask_res.strategy_code.value,
            assigned_unit_seqs=[u.seq for u in raw_units],
            units=units_out,
            existing_rule_summaries=existing_rules,
            as_of_cutoff=resolve_v02_token_max_as_of(catalog, ctx.step_state, ctx.token, v02_policy),
            extraction_notes=notes_out,
            structural_health=health,
        )

    async def get_training_info(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: GetTrainingInfoParam,
    ) -> V02TrainingInfoDetail:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._get_training_info_sync, resolved, token, param)

    def _submit_extraction_note_sync(
        self,
        avatar: ResolvedAvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitExtractionNoteParam,
    ) -> ExtractionNoteSubmitResult:
        ctx = self._require_issued_token(avatar, token, (WorkerRole.B1_EXTRACTOR,))
        now = _utc_now()
        step_no = ctx.step_state.step
        note_payload = {
            "shard_id": ctx.token.shard_id,
            "unit_seqs": list(ctx.token.unit_seqs),
            "model_profile": ctx.token.model_profile,
            "requested_model_profile": ctx.token.requested_model_profile or ctx.token.model_profile,
            "fallback_reason": ctx.token.fallback_reason,
            "summary": param.summary.strip(),
            "key_points": [x.strip() for x in param.key_points if x.strip()],
            "causal_chains": [x.strip() for x in param.causal_chains if x.strip()],
            "refactoring_hints": [x.strip() for x in param.refactoring_hints if x.strip()],
            "submitted_at": now.isoformat(),
        }
        ctx.step_state.extraction_notes[ctx.token.shard_id] = note_payload
        ctx.token.status = TokenStatus.CONSUMED
        ctx.token.consumed_at = now

        wdir = Path(
            self._snapshot_repo.step_workspace_dir(
                avatar, ctx.experiment, step_no, candidate_id=ctx.token.candidate_id,
            ),
        )
        _save_json(wdir.parent / "extraction_notes" / f"{ctx.token.shard_id}.json", note_payload)

        still_extracting = ctx.step_state.has_issued_tokens(WorkerRole.B1_EXTRACTOR)
        architect_ready = False
        if not still_extracting:
            has_trainer = any(
                t.role == WorkerRole.B1_TRAINER and t.status != TokenStatus.REVOKED
                for t in ctx.step_state.tokens.values()
            )
            if not has_trainer:
                resolved_cfg = self._resolve_effective_config(avatar, ctx.experiment)
                v02_policy = resolved_cfg.v02_policy.to_entity()
                actual_prof, req_prof, fb_reason = resolve_v02_model_with_circuit_breaker(
                    ctx.experiment,
                    v02_policy,
                    v02_policy.trainer_model_profile,
                    now=now,
                    seed=f"{ctx.experiment.experiment_id}:{step_no}:train",
                )
                b1_tok_str = ShardTokenEntity.mint_token(
                    WorkerRole.B1_TRAINER, step_no, "train", 1,
                )
                ctx.step_state.tokens[b1_tok_str] = ShardTokenEntity(
                    token=b1_tok_str,
                    role=WorkerRole.B1_TRAINER,
                    shard_id="train",
                    attempt=1,
                    status=TokenStatus.ISSUED,
                    keys=(),
                    target_generation_id=ctx.step_state.candidate_generation_id,
                    issued_at=now,
                    candidate_id="main",
                    pass_index=1,
                    model_profile=actual_prof,
                    requested_model_profile=req_prof,
                    fallback_reason=fb_reason,
                    repair_operator="architect_synthesize",
                )
            architect_ready = True

        self._state_repo.commit_step_state(
            avatar, ctx.experiment, ctx.step_state, expected_revision=ctx.experiment.revision,
        )
        return ExtractionNoteSubmitResult(
            step=step_no,
            shard_id=ctx.token.shard_id,
            architect_ready=architect_ready,
        )

    async def submit_extraction_note(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitExtractionNoteParam,
    ) -> ExtractionNoteSubmitResult:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._submit_extraction_note_sync, resolved, token, param)

    def _get_repair_packet_sync(
        self, avatar: ResolvedAvatarIndex, token: DispatchTokenIndex,
    ) -> V02RepairPacketDetail:
        ctx = self._require_issued_token(avatar, token, (WorkerRole.R1_REPAIRER,))
        catalog = self._dataset_repo.get_dataset(avatar, ctx.experiment)
        if catalog is None:
            raise LookupError(f"冻结数据集不存在：{ctx.experiment.dataset_id}")
        resolved_cfg = self._resolve_effective_config(avatar, ctx.experiment)
        v02_policy = resolved_cfg.v02_policy.to_entity()
        blueprint_ver = ctx.experiment.avatar_blueprint_version or resolved_cfg.avatar_blueprint_version

        failed_coords = ctx.step_state.repair_failed_coords
        anchor_coords = ctx.step_state.repair_anchor_coords
        all_seqs = sorted({c.seq for c in (*failed_coords, *anchor_coords)})
        samples_map = self._dataset_repo.get_eval_samples_by_seqs(avatar, ctx.experiment, all_seqs)
        by_coord = {s.coord: s for items in samples_map.values() for s in items}

        preds_map = self._eval_repo.load_predictions_map(
            avatar, ctx.experiment, ctx.step_state.step, EvalTrack.REGRESSION,
            candidate_id=ctx.step_state.selected_candidate_id,
        )
        _, reg_agg = collect_track_scores_by_coord(
            self._eval_repo, avatar, ctx.experiment, ctx.step_state, EvalTrack.REGRESSION,
            candidate_id=ctx.step_state.selected_candidate_id,
        )

        failed_items: list[RepairFailureItemInfo] = []
        valid_anchors_by_seq: dict[int, dict[str, str]] = {}
        for coord in failed_coords:
            sample = by_coord.get(coord)
            pred = preds_map.get(coord)
            if sample is None or pred is None:
                continue
            item_meta = catalog.get_item_by_seq(coord.seq)
            has_bg = (
                self._has_bg_for_seq(avatar, item_meta.bvid, item_meta.cid)
                if item_meta is not None
                else False
            )
            if item_meta is not None and coord.seq not in valid_anchors_by_seq:
                valid_anchors_by_seq[coord.seq] = {
                    "seq": str(coord.seq),
                    "ref": f"bilibili:{item_meta.bvid}:{item_meta.cid}",
                    "published_date": format_cst_iso(item_meta.published_at)[:10],
                }
            failed_items.append(
                RepairFailureItemInfo(
                    key=QuestionCoordModel.from_entity(coord),
                    published_at=sample.published_at,
                    question=sample.question,
                    score=float(reg_agg.get(coord, 0.0)),
                    previous_prediction=SubmittedPredictionInfo.from_entity(pred),
                    reference_conclusion=sample.conclusion,
                    reference_text=sample.judgment_text,
                    reference_quotes=[QuoteRubricInfo.from_entity(q) for q in sample.quotes],
                    has_background=has_bg,
                ),
            )

        anchor_items: list[RepairAnchorItemInfo] = []
        for coord in anchor_coords:
            sample = by_coord.get(coord)
            pred = preds_map.get(coord)
            if sample is None or pred is None:
                continue
            anchor_items.append(
                RepairAnchorItemInfo(
                    key=QuestionCoordModel.from_entity(coord),
                    question=sample.question,
                    score=float(reg_agg.get(coord, 1.0)),
                    previous_prediction=SubmittedPredictionInfo.from_entity(pred),
                ),
            )

        wdir = self._snapshot_repo.step_workspace_dir(
            avatar, ctx.experiment, ctx.step_state.step, candidate_id=ctx.token.candidate_id,
        )
        return V02RepairPacketDetail(
            experiment_id=ctx.experiment.experiment_id,
            dataset_id=ctx.experiment.dataset_id,
            current_step=ctx.step_state.step,
            candidate_generation_id=ctx.step_state.candidate_generation_id,
            candidate_id=ctx.token.candidate_id,
            repair_operator=ctx.token.repair_operator or "refine_exception",
            workspace_dir=wdir,
            professor_catalog_path=self._snapshot_repo.professor_catalog_path(avatar, blueprint_ver),
            failed_items=failed_items,
            anchor_items=anchor_items,
            as_of_cutoff=resolve_v02_token_max_as_of(catalog, ctx.step_state, ctx.token, v02_policy),
            valid_source_anchors=[valid_anchors_by_seq[s] for s in sorted(valid_anchors_by_seq.keys())],
        )

    async def get_repair_packet(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> V02RepairPacketDetail:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._get_repair_packet_sync, resolved, token)

    def _get_consolidation_packet_sync(
        self, avatar: ResolvedAvatarIndex, token: DispatchTokenIndex,
    ) -> V02ConsolidationPacketDetail:
        ctx = self._require_issued_token(avatar, token, (WorkerRole.S1_CONSOLIDATOR,))
        wdir = self._snapshot_repo.step_workspace_dir(
            avatar, ctx.experiment, ctx.step_state.step, candidate_id=ctx.token.candidate_id,
        )
        wpath = Path(wdir)
        resolved_cfg = self._resolve_effective_config(avatar, ctx.experiment)
        v02_policy = resolved_cfg.v02_policy.to_entity()
        blueprint_ver = ctx.experiment.avatar_blueprint_version or resolved_cfg.avatar_blueprint_version
        health = scan_skill_health_hints(
            wpath,
            fat_rule_chars_warning=v02_policy.fat_rule_chars_warning,
            fat_rule_subclauses_warning=v02_policy.fat_rule_subclauses_warning,
            workflow_max_rules_warning=v02_policy.workflow_max_rules_warning,
            workflow_max_chars_warning=v02_policy.workflow_max_chars_warning,
            timeline_window_chars_warning=v02_policy.timeline_window_chars_warning,
        )
        return V02ConsolidationPacketDetail(
            experiment_id=ctx.experiment.experiment_id,
            current_step=ctx.step_state.step,
            target_generation_id=ctx.token.target_generation_id,
            candidate_id=ctx.token.candidate_id,
            workspace_dir=wdir,
            professor_catalog_path=self._snapshot_repo.professor_catalog_path(avatar, blueprint_ver),
            current_markdown_chars=measure_skill_markdown_chars(wpath),
            existing_rule_summaries=list_existing_rule_summaries(wpath, limit=30),
            verify_question_count=len(ctx.step_state.consolidation_verify_coords),
            structural_health=health,
        )

    async def get_consolidation_packet(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> V02ConsolidationPacketDetail:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._get_consolidation_packet_sync, resolved, token)

    # ---------------- 4. 统一候选快照封存（含 AntiLeakLinter + 溯源日期自动回填 + 聚簇回归） ----------------

    def _commit_candidate_sync(
        self,
        avatar: ResolvedAvatarIndex,
        token: DispatchTokenIndex,
        param: CommitCandidateParam,
    ) -> CandidateCommitResult:
        ctx = self._require_issued_token(
            avatar,
            token,
            (WorkerRole.B1_TRAINER, WorkerRole.R1_REPAIRER, WorkerRole.S1_CONSOLIDATOR),
        )
        now = _utc_now()
        step_no = ctx.step_state.step
        cand_id = ctx.token.candidate_id
        cand_gen_id = ctx.token.target_generation_id
        wdir = Path(
            self._snapshot_repo.step_workspace_dir(
                avatar, ctx.experiment, step_no, candidate_id=cand_id,
            ),
        )
        resolved_cfg = self._resolve_effective_config(avatar, ctx.experiment)
        policy = resolved_cfg.core_policy.to_entity()
        v02_policy = resolved_cfg.v02_policy.to_entity()
        catalog = self._dataset_repo.get_dataset(avatar, ctx.experiment)

        # 1. 提交门防泄露 Linter 硬体检（拦截 YYYY-MM-DD、年份、证券代码、已知实体名与准标识符指纹）
        linter = resolve_anti_leak_linter_strategy(v02_policy.anti_leak_linter_strategy)
        forbidden_entities = self._collect_step_named_entities(avatar, ctx.experiment, step_no)
        lint_res = linter.lint_workspace(
            RunAntiLeakLintParam(
                workspace_dir=wdir,
                forbidden_entity_names=forbidden_entities,
            ),
        )
        if not lint_res.passed:
            details = "; ".join(v.message for v in lint_res.violations[:5])
            raise SubmissionValidationError(
                f"防泄露 Linter ({lint_res.strategy_code.value}) 拦截候选提交：{details}",
            )

        # 2. 服务端自动回填脱敏模式下 provenance_patch 缺失的真实发布日，再执行冷热血缘合并校验
        raw_patch = param.provenance_patch.to_entity() if param.provenance_patch is not None else None
        patch_entity = self._backfill_provenance_patch_dates(raw_patch, catalog)
        apply_and_validate_workspace_provenance(
            wdir, generation_id=cand_gen_id, step=step_no, patch=patch_entity,
        )

        parent_ids = (
            (ctx.step_state.parent_generation_id,)
            if ctx.step_state.parent_generation_id
            else ()
        )
        version = GenerationVersionEntity(
            generation_id=cand_gen_id,
            parent_ids=parent_ids,
            trained_step=step_no,
            change_summary=param.change_summary.strip(),
            created_at=now,
        )
        sealed_dir = self._snapshot_repo.seal_candidate(
            avatar, ctx.experiment, version, candidate_id=cand_id, remove_workspace=False,
        )

        ctx.token.status = TokenStatus.CONSUMED
        ctx.token.consumed_at = now

        # ---- 分支 1：B1 增量训练提交 ----
        if ctx.token.role == WorkerRole.B1_TRAINER:
            if ctx.experiment.is_warmup_step(step_no):
                ctx.step_state.track_b_status = TrackBStatus.WARMUP_READY
            else:
                step_entity = catalog.get_step(step_no) if catalog is not None else None
                if step_entity is None or catalog is None:
                    raise LookupError(f"数据集中不存在 Step {step_no}")

                step_samples_map = self._dataset_repo.get_eval_samples_by_seqs(
                    avatar, ctx.experiment, list(step_entity.seqs),
                )
                excluded_topics: set[str] = set()
                current_refs: list[PoolQuestionRefEntity] = []
                # 优先纳入当步 A1 抽中过的同源新题作为当步回归候选
                fwd_preds = self._eval_repo.load_predictions_map(
                    avatar, ctx.experiment, step_no, EvalTrack.FORWARD,
                )
                fwd_coords_set = set(fwd_preds.keys())
                for seq_no in step_entity.seqs:
                    for sample in step_samples_map.get(seq_no, []):
                        ref = PoolQuestionRefEntity(
                            coord=sample.coord,
                            step=step_no,
                            topic_key=sample.topic_key,
                            published_at=sample.published_at,
                            related_topics=sample.related_topics,
                        )
                        if not fwd_coords_set or sample.coord in fwd_coords_set:
                            current_refs.append(ref)
                        excluded_topics.update(ref.effective_named_topics())
                for unit in self._dataset_repo.list_units_by_step(avatar, ctx.experiment, step_no):
                    for sec in unit.sections:
                        if sec.topic_key not in GENERIC_TOPIC_KEYS:
                            excluded_topics.add(sec.topic_key)

                pool = self._eval_repo.get_regression_pool(avatar, ctx.experiment)
                eligible_hist = pool.eligible_questions(excluded_topics)
                parent_dir = (
                    Path(
                        self._snapshot_repo.generation_skill_dir(
                            avatar, ctx.experiment, _GenRef(ctx.step_state.parent_generation_id),
                        ),
                    )
                    if ctx.step_state.parent_generation_id
                    else None
                )
                changed_rules = frozenset(find_changed_rule_ids(parent_dir, Path(sealed_dir)))

                size_strategy = resolve_regression_sample_size_strategy(
                    policy.regression_sample_size_strategy,
                )
                target_n = size_strategy.compute_sample_size(
                    ComputeRegressionSampleSizeParam(
                        step=step_no,
                        eligible_pool_size=len(eligible_hist) + len(current_refs),
                        gate_policy=policy,
                    ),
                ).actual_sample_size
                selector = resolve_clustered_regression_selector_strategy(
                    v02_policy.clustered_regression_selector_strategy,
                )
                sel_res = selector.select_questions(
                    SelectClusteredRegressionParam(
                        current_step_refs=tuple(current_refs),
                        eligible_historical_refs=tuple(eligible_hist),
                        changed_rule_ids=changed_rules,
                        target_total_size=target_n,
                        actor_shard_size=policy.actor_shard_size,
                        seed=f"{ctx.experiment.experiment_id}:step{step_no}:{cand_id}:reg",
                    ),
                )
                sample_entity = RegressionSampleEntity(
                    step=step_no,
                    excluded_topics=tuple(sorted(excluded_topics)),
                    sampled=sel_res.selected_refs,
                )
                self._eval_repo.save_regression_sample(avatar, ctx.experiment, step_no, sample_entity)

                selected_coords = tuple(r.coord for r in sel_res.selected_refs)
                if not selected_coords:
                    ctx.step_state.track_b_status = TrackBStatus.DONE
                else:
                    eval_strategy = resolve_eval_execution_strategy(v02_policy.eval_execution_strategy)
                    pass_plans = eval_strategy.plan_initial_passes(
                        PlanInitialEvalPassesParam(
                            coords=selected_coords,
                            eval_model_profiles=v02_policy.eval_model_profiles,
                            eval_repeat_k=v02_policy.eval_repeat_k,
                        ),
                    )
                    pass_peers: list[str] = []
                    for plan in pass_plans:
                        actual_b_prof, req_b_prof, b_fb = resolve_v02_model_with_circuit_breaker(
                            ctx.experiment,
                            v02_policy,
                            plan.model_profile,
                            now=now,
                            peer_profiles=tuple(pass_peers),
                            seed=f"{ctx.experiment.experiment_id}:{step_no}:reg_{cand_id}_p{plan.pass_index}",
                        )
                        pass_peers.append(actual_b_prof)
                        # 严格按精确发布时间戳分桶（因聚簇选体已同 seq 打包，仅产生 3~4 桶零跨日混装）
                        chunks = _chunk_coords_by_time_bucket(
                            plan.coords, catalog, policy.actor_shard_size,
                        )
                        for idx, ch in enumerate(chunks, 1):
                            sid = f"reg_b_{cand_id}_p{plan.pass_index}_{idx:02d}"
                            b_tok_str = ShardTokenEntity.mint_token(
                                WorkerRole.B2_REGRESSION_ACTOR, step_no, sid, 1,
                            )
                            ctx.step_state.tokens[b_tok_str] = ShardTokenEntity(
                                token=b_tok_str,
                                role=WorkerRole.B2_REGRESSION_ACTOR,
                                shard_id=sid,
                                attempt=1,
                                status=TokenStatus.ISSUED,
                                keys=ch,
                                target_generation_id=cand_gen_id,
                                issued_at=now,
                                candidate_id=cand_id,
                                pass_index=plan.pass_index,
                                model_profile=actual_b_prof,
                                requested_model_profile=req_b_prof,
                                fallback_reason=b_fb,
                            )
                    ctx.step_state.track_b_status = TrackBStatus.REGRESSION_TESTING

        # ---- 分支 2：R1 错题回补提交 ----
        elif ctx.token.role == WorkerRole.R1_REPAIRER:
            verify_coords = tuple(
                dict.fromkeys(
                    (*ctx.step_state.repair_failed_coords, *ctx.step_state.repair_anchor_coords),
                ),
            )
            if verify_coords and catalog is not None:
                actual_rv_prof, req_rv_prof, rv_fb = resolve_v02_model_with_circuit_breaker(
                    ctx.experiment,
                    v02_policy,
                    v02_policy.eval_model_profiles[0],
                    now=now,
                    seed=f"{ctx.experiment.experiment_id}:{step_no}:rv_{cand_id}",
                )
                chunks = _chunk_coords_by_time_bucket(verify_coords, catalog, policy.actor_shard_size)
                for idx, ch in enumerate(chunks, 1):
                    sid = f"rv_{cand_id}_{idx:02d}"
                    rv_tok_str = ShardTokenEntity.mint_token(
                        WorkerRole.B2_REGRESSION_ACTOR, step_no, sid, 1,
                    )
                    ctx.step_state.tokens[rv_tok_str] = ShardTokenEntity(
                        token=rv_tok_str,
                        role=WorkerRole.B2_REGRESSION_ACTOR,
                        shard_id=sid,
                        attempt=1,
                        status=TokenStatus.ISSUED,
                        keys=ch,
                        target_generation_id=cand_gen_id,
                        issued_at=now,
                        candidate_id=cand_id,
                        pass_index=1,
                        model_profile=actual_rv_prof,
                        requested_model_profile=req_rv_prof,
                        fallback_reason=rv_fb,
                        eval_track_override=EvalTrack.REPAIR_VERIFY,
                    )
            if not ctx.step_state.has_issued_tokens(WorkerRole.R1_REPAIRER):
                ctx.step_state.sub_phase = StepSubPhase.REPAIR_VERIFYING

        # ---- 分支 3：S1 周期睡眠整理提交 ----
        elif ctx.token.role == WorkerRole.S1_CONSOLIDATOR:
            pool = self._eval_repo.get_regression_pool(avatar, ctx.experiment)
            all_pool_refs: list[PoolQuestionRefEntity] = []
            for rows in pool.company_slots.values():
                all_pool_refs.extend(rows)
            all_pool_refs.extend(pool.general_slots)
            scored_refs = [r for r in all_pool_refs if r.last_score is not None]
            # 同样按 seq 聚簇抽取 S1 验收老题，控制分片数
            by_seq: dict[int, list[PoolQuestionRefEntity]] = {}
            for r in scored_refs:
                by_seq.setdefault(r.coord.seq, []).append(r)
            picked_cv: list[QuestionCoord] = []
            for seq_no in sorted(by_seq.keys(), reverse=True):
                for r in by_seq[seq_no]:
                    if len(picked_cv) >= v02_policy.consolidation_verify_sample_size:
                        break
                    picked_cv.append(r.coord)
                if len(picked_cv) >= v02_policy.consolidation_verify_sample_size:
                    break
            verify_coords = tuple(sorted(picked_cv, key=lambda c: (c.seq, c.sample_index)))
            ctx.step_state.consolidation_verify_coords = verify_coords
            if verify_coords and catalog is not None:
                eval_strategy = resolve_eval_execution_strategy(v02_policy.eval_execution_strategy)
                pass_plans = eval_strategy.plan_initial_passes(
                    PlanInitialEvalPassesParam(
                        coords=verify_coords,
                        eval_model_profiles=v02_policy.eval_model_profiles,
                        eval_repeat_k=v02_policy.eval_repeat_k,
                    ),
                )
                pass_peers = []
                for plan in pass_plans:
                    actual_cv_prof, req_cv_prof, cv_fb = resolve_v02_model_with_circuit_breaker(
                        ctx.experiment,
                        v02_policy,
                        plan.model_profile,
                        now=now,
                        peer_profiles=tuple(pass_peers),
                        seed=f"{ctx.experiment.experiment_id}:{step_no}:cv_p{plan.pass_index}",
                    )
                    pass_peers.append(actual_cv_prof)
                    chunks = _chunk_coords_by_time_bucket(
                        plan.coords, catalog, policy.actor_shard_size,
                    )
                    for idx, ch in enumerate(chunks, 1):
                        sid = f"cv_{cand_id}_p{plan.pass_index}_{idx:02d}"
                        cv_tok_str = ShardTokenEntity.mint_token(
                            WorkerRole.B2_REGRESSION_ACTOR, step_no, sid, 1,
                        )
                        ctx.step_state.tokens[cv_tok_str] = ShardTokenEntity(
                            token=cv_tok_str,
                            role=WorkerRole.B2_REGRESSION_ACTOR,
                            shard_id=sid,
                            attempt=1,
                            status=TokenStatus.ISSUED,
                            keys=ch,
                            target_generation_id=cand_gen_id,
                            issued_at=now,
                            candidate_id=cand_id,
                            pass_index=plan.pass_index,
                            model_profile=actual_cv_prof,
                            requested_model_profile=req_cv_prof,
                            fallback_reason=cv_fb,
                            eval_track_override=EvalTrack.CONSOLIDATION_VERIFY,
                        )
            ctx.step_state.sub_phase = StepSubPhase.CONSOLIDATION_VERIFYING

        try:
            self._state_repo.commit_step_state(
                avatar, ctx.experiment, ctx.step_state, expected_revision=ctx.experiment.revision,
            )
        except Exception:
            self._snapshot_repo.cleanup_sealed_candidate_only(
                avatar, ctx.experiment, step_no, _GenRef(cand_gen_id), candidate_id=cand_id,
            )
            raise
        self._snapshot_repo.cleanup_workspace(
            avatar, ctx.experiment, step_no, candidate_id=cand_id,
        )
        return CandidateCommitResult(
            step=step_no,
            candidate_generation_id=cand_gen_id,
            sealed_skill_dir=sealed_dir,
        )

    async def commit_candidate_generation(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: CommitCandidateParam,
    ) -> CandidateCommitResult:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._commit_candidate_sync, resolved, token, param)
