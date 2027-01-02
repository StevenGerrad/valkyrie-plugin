"""实现 `0.2.x` 系列数字人滚动训练状态机主代理管控服务（宏观步分层聚簇、脱敏分片、克制 R1、S1 与 V1 防泄露探针）。"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
import re
from typing import Any

from agent.common.avatar_guard import require_registered_avatar
from agent.common.constants import GENERIC_TOPIC_KEYS
from agent.common.errors import (
    InvalidStateTransitionError,
    SubmissionValidationError,
    TokenPermissionError,
)
from agent.common.index import (
    AvatarIndex,
    DatasetIndex,
    DispatchTokenIndex,
    ExperimentIndex,
    GenerationIndex,
    QuestionCoord,
    ResolvedAvatarIndex,
)
from agent.dataset.storage.frozen_dataset_repository import FrozenDatasetRepository
from agent.training.entity.evaluation_entity import (
    ExperimentLedgerEntity,
    GateDecisionKind,
    StepGateDecisionEntity,
)
from agent.training.entity.experiment_entity import (
    EvalTrack,
    ExperimentEntity,
    ExperimentStatus,
    ShardTokenEntity,
    StepStateEntity,
    StepSubPhase,
    TokenStatus,
    TrackAStatus,
    TrackBStatus,
    ViolationAction,
    WorkerRole,
)
from agent.training.entity.regression_pool_entity import PoolQuestionRefEntity
from agent.training.service.common.provenance.provenance_service import (
    measure_skill_markdown_chars,
)
from agent.training.service.state_machine.v0_1_x.impl.training_control_service_impl import (
    CandidateScorecard,
    collect_track_scores_by_coord,
    is_quota_exhaustion_error,
    select_pareto_winner,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.dto.consolidation_gate_strategy_dto import (
    EvaluateConsolidationGateParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.impl.consolidation_gate_strategy_registry import (
    resolve_consolidation_gate_strategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.dto.consolidation_trigger_strategy_dto import (
    CheckConsolidationTriggerParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.impl.consolidation_trigger_strategy_registry import (
    resolve_consolidation_trigger_strategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.dto.eval_execution_strategy_dto import (
    PlanInitialEvalPassesParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.impl.eval_execution_strategy_registry import (
    resolve_eval_execution_strategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateEvolutionStrategyCode,
    PlanCandidateBranchesParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.impl.candidate_evolution_strategy_registry import (
    resolve_candidate_evolution_strategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.dto.quota_fallback_strategy_dto import (
    ResolveQuotaFallbackParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.impl.quota_fallback_strategy_registry import (
    resolve_quota_fallback_strategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.dto.repair_feedback_strategy_dto import (
    PlanRepairParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.impl.repair_feedback_strategy_registry import (
    resolve_repair_feedback_strategy,
)
from agent.training.service.state_machine.v0_2_x.config import (
    ResolvedV02ExperimentConfig,
    get_default_v02_experiment_config_detail,
    resolve_v02_experiment_config,
)
from agent.training.service.state_machine.v0_2_x.dto.training_control_service_dto import (
    DefaultV02ExperimentConfigDetail,
    EvaluateStepGateParam,
    InitV02ExperimentParam,
    PrepareStepParam,
    RebindQuotaFallbackParam,
    ReportViolationParam,
    V02ActiveTokenInfo,
    V02ExperimentStatusDetail,
    V02QuotaFallbackRebindDetail,
    V02StepGateDecisionDetail,
    V02StrategyPolicyOverrideSpec,
    V02ViolationResolutionDetail,
)
from agent.training.service.state_machine.v0_2_x.impl.sandbox_policy import (
    GenRef as _GenRef,
    chunk_coords as _chunk_coords,
    chunk_coords_by_time_bucket as _chunk_coords_by_time_bucket,
    next_generation_id as _next_generation_id,
    resolve_v02_extra_read_dirs,
    resolve_v02_model_with_circuit_breaker,
    resolve_v02_sandbox_dirs,
    resolve_v02_token_max_as_of,
    split_units_into_extractor_chunks,
    utc_now as _utc_now,
)
from agent.training.service.state_machine.v0_2_x.strategy.audit.leakage_probe.dto.leakage_probe_strategy_dto import (
    ShouldRunLeakageProbeParam,
)
from agent.training.service.state_machine.v0_2_x.strategy.audit.leakage_probe.impl.leakage_probe_strategy_registry import (
    resolve_leakage_probe_strategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.evaluation.forward_sampler.dto.forward_sampler_strategy_dto import (
    ForwardCandidateQuestion,
    SampleForwardQuestionsParam,
)
from agent.training.service.state_machine.v0_2_x.strategy.evaluation.forward_sampler.impl.forward_sampler_strategy_registry import (
    resolve_forward_eval_sampler_strategy,
)
from agent.training.service.strategy.gate.regression_gate.dto.regression_gate_strategy_dto import (
    EvaluateRegressionGateParam,
)
from agent.training.service.strategy.gate.regression_gate.impl.regression_gate_strategy_registry import (
    resolve_regression_gate_strategy,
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

#: 0.2.x 状态机系列版本号常量。
STATE_MACHINE_VERSION = "0.2.x"

_DEFENSIVE_POLARITY_RE = re.compile(
    r"(不建议|不宜|观望|暂避|回避|规避|放弃|不碰|否决|谨慎|风险|高估|止损|减仓|止盈|清仓|卖出|落袋|分批|轻仓|小仓)"
)


class TrainingControlServiceImpl:
    """`0.2.x` 系列主代理训练管控服务实现。"""

    def __init__(
        self,
        avatar_service: AvatarReadService,
        dataset_repo: FrozenDatasetRepository,
        state_repo: ExperimentStateRepository,
        eval_repo: EvaluationShardRepository,
        snapshot_repo: GenerationSnapshotRepository,
        *,
        skill_root: Path | None = None,
        default_config_path: Path | None = None,
        model_profiles_path: Path | None = None,
    ) -> None:
        self._avatar_service = avatar_service
        self._dataset_repo = dataset_repo
        self._state_repo = state_repo
        self._eval_repo = eval_repo
        self._snapshot_repo = snapshot_repo
        self._skill_root = skill_root
        self._default_config_path = default_config_path
        self._model_profiles_path = model_profiles_path

    def get_default_experiment_config(self) -> DefaultV02ExperimentConfigDetail:
        """读取并返回 `v0.2.x` 实时默认业务配置详情。"""
        return get_default_v02_experiment_config_detail(
            default_config_path=self._default_config_path,
            model_profiles_path=self._model_profiles_path,
        )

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

    def _build_status_detail(
        self,
        avatar: ResolvedAvatarIndex,
        exp: ExperimentEntity,
        step_state: StepStateEntity | None,
        *,
        resolved_cfg: ResolvedV02ExperimentConfig | None = None,
    ) -> V02ExperimentStatusDetail:
        cfg = (
            resolved_cfg
            if resolved_cfg is not None
            else self._resolve_effective_config(avatar, exp)
        )
        v02_policy = cfg.v02_policy.to_entity()
        catalog = self._dataset_repo.get_dataset(avatar, exp)
        blueprint_ver = exp.avatar_blueprint_version or cfg.avatar_blueprint_version
        prof_catalog = self._snapshot_repo.professor_catalog_path(avatar, blueprint_ver)

        active_tokens: list[V02ActiveTokenInfo] = []
        if step_state is not None:
            for tok in step_state.list_issued_tokens():
                r_dir, w_dir = resolve_v02_sandbox_dirs(
                    self._snapshot_repo, avatar, exp, step_state, tok,
                )
                extra_reads = resolve_v02_extra_read_dirs(
                    self._snapshot_repo, self._skill_root, avatar, exp, tok,
                )
                active_tokens.append(
                    V02ActiveTokenInfo.from_entity(
                        tok,
                        allowed_read_dir=r_dir,
                        allowed_write_dir=w_dir,
                        extra_read_dirs=extra_reads,
                        max_as_of=resolve_v02_token_max_as_of(
                            catalog, step_state, tok, v02_policy,
                        ),
                    ),
                )

        return V02ExperimentStatusDetail(
            experiment_id=exp.experiment_id,
            avatar_id=exp.avatar_id,
            dataset_id=exp.dataset_id,
            state_machine_version=exp.state_machine_version,
            skill_version=exp.skill_version,
            avatar_blueprint_version=blueprint_ver,
            professor_catalog_path=prof_catalog,
            status=exp.status,
            warmup_end_step=exp.warmup_end_step,
            max_step=exp.max_step,
            current_step=exp.current_step,
            active_generation_id=exp.active_generation_id,
            failure_reason=exp.failure_reason,
            revision=exp.revision,
            core_policy=cfg.core_policy,
            v02_policy=cfg.v02_policy,
            experiment_config_path=self._state_repo.experiment_config_path(avatar, exp),
            resolved_model_snapshots=dict(cfg.resolved_model_snapshots),
            exhausted_profiles=dict(exp.exhausted_profiles),
            track_a_status=step_state.track_a_status if step_state else None,
            track_b_status=step_state.track_b_status if step_state else None,
            sub_phase=step_state.sub_phase if step_state else None,
            active_tokens=active_tokens,
            leakage_probe_report=step_state.leakage_probe_report if step_state else None,
            created_at=exp.created_at,
            updated_at=exp.updated_at,
        )

    def _init_experiment_sync(
        self,
        avatar: ResolvedAvatarIndex,
        dataset: DatasetIndex,
        param: InitV02ExperimentParam,
    ) -> V02ExperimentStatusDetail:
        catalog = self._dataset_repo.get_dataset(avatar, dataset)
        if catalog is None:
            raise LookupError(f"冻结数据集不存在：{dataset.get_dataset_index()}")

        overrides: dict[str, Any] = {}
        if param.skill_version is not None:
            overrides["skill_version"] = param.skill_version
        if param.avatar_blueprint_version is not None:
            overrides["avatar_blueprint_version"] = param.avatar_blueprint_version
        if param.warmup_end_step is not None:
            overrides["warmup_end_step"] = param.warmup_end_step
        if param.max_step is not None:
            overrides["max_step"] = param.max_step
        if param.core_policy is not None:
            overrides["core_policy"] = param.core_policy.model_dump(
                mode="json", exclude_none=True,
            )
        if param.v02_policy is not None:
            overrides["v02_policy"] = (
                param.v02_policy.to_sparse_dict()
                if isinstance(param.v02_policy, V02StrategyPolicyOverrideSpec)
                else param.v02_policy.model_dump(mode="json")
            )

        resolved_cfg = resolve_v02_experiment_config(
            overrides=overrides or None,
            default_config_path=self._default_config_path,
            model_profiles_path=self._model_profiles_path,
        )

        # 校验博主专属教授蓝图骨架与参考目录存在
        skel_dir = Path(
            self._snapshot_repo.skeleton_skill_dir(
                resolved_cfg.skill_version,
                avatar=avatar,
                avatar_blueprint_version=resolved_cfg.avatar_blueprint_version,
            ),
        )
        if not skel_dir.exists():
            raise LookupError(f"博主专属冷启动骨架目录不存在：{skel_dir}")

        total_steps = len(catalog.steps)
        target_max = resolved_cfg.max_step if resolved_cfg.max_step is not None else total_steps
        if target_max > total_steps:
            raise ValueError(f"max_step={target_max} 超出冻结数据集总步数 {total_steps}")
        if resolved_cfg.warmup_end_step > target_max:
            raise ValueError(
                f"warmup_end_step={resolved_cfg.warmup_end_step} 不能大于 max_step={target_max}",
            )

        now = _utc_now()
        init_status = (
            ExperimentStatus.WARMUP if resolved_cfg.warmup_end_step >= 1 else ExperimentStatus.RUNNING
        )
        entity = ExperimentEntity(
            experiment_id=param.experiment_id,
            avatar_id=avatar.get_avatar_index(),
            dataset_id=dataset.get_dataset_index(),
            state_machine_version=STATE_MACHINE_VERSION,
            skill_version=resolved_cfg.skill_version,
            avatar_blueprint_version=resolved_cfg.avatar_blueprint_version,
            status=init_status,
            warmup_end_step=resolved_cfg.warmup_end_step,
            max_step=target_max,
            current_step=1,
            active_generation_id=None,
            failure_reason=None,
            gate_policy=resolved_cfg.core_policy.to_entity(),
            revision=1,
            created_at=now,
            updated_at=now,
            strategy_config=resolved_cfg.v02_policy.to_entity().to_config_dict(),
        )
        created = self._state_repo.create_experiment(avatar, entity)
        self._state_repo.save_experiment_config(
            avatar, created, resolved_cfg.to_persisted_dict(effective_max_step=target_max),
        )
        return self._build_status_detail(avatar, created, None, resolved_cfg=resolved_cfg)

    async def init_experiment(
        self,
        avatar: AvatarIndex,
        dataset: DatasetIndex,
        param: InitV02ExperimentParam,
    ) -> V02ExperimentStatusDetail:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._init_experiment_sync, resolved, dataset, param)

    def _get_status_sync(
        self, avatar: ResolvedAvatarIndex, experiment: ExperimentIndex,
    ) -> V02ExperimentStatusDetail | None:
        exp = self._state_repo.get_experiment(avatar, experiment)
        if exp is None:
            return None
        step_state = self._state_repo.get_step_state(avatar, exp, exp.current_step)
        return self._build_status_detail(avatar, exp, step_state)

    async def get_experiment_status(
        self, avatar: AvatarIndex, experiment: ExperimentIndex,
    ) -> V02ExperimentStatusDetail | None:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._get_status_sync, resolved, experiment)

    def _prepare_step_sync(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        param: PrepareStepParam,
    ) -> V02ExperimentStatusDetail:
        exp = self._state_repo.get_experiment(avatar, experiment)
        if exp is None:
            raise LookupError(f"训练实验不存在：{experiment.get_experiment_index()}")
        if exp.status.is_terminal():
            raise InvalidStateTransitionError(f"实验已处于终态（{exp.status.value}），禁止推进新步")
        existing = self._state_repo.get_step_state(avatar, exp, exp.current_step)
        if existing is not None:
            return self._build_status_detail(avatar, exp, existing)

        catalog = self._dataset_repo.get_dataset(avatar, exp)
        if catalog is None:
            raise LookupError(f"冻结数据集不存在：{exp.dataset_id}")
        step_entity = catalog.get_step(exp.current_step)
        if step_entity is None:
            raise LookupError(f"数据集中不存在 Step {exp.current_step}")

        now = _utc_now()
        resolved_cfg = self._resolve_effective_config(avatar, exp)
        policy = resolved_cfg.core_policy.to_entity()
        v02_policy = resolved_cfg.v02_policy.to_entity()
        parent_gen = exp.active_generation_id
        cand_gen = _next_generation_id(parent_gen)
        is_warmup = exp.is_warmup_step(exp.current_step)
        blueprint_ver = exp.avatar_blueprint_version or resolved_cfg.avatar_blueprint_version

        tokens: dict[str, ShardTokenEntity] = {}
        parent_ref: GenerationIndex | None = _GenRef(parent_gen) if parent_gen else None
        candidate_ids_list: list[str] = []

        # 1. 初始化 B1 沙箱并按宏观步分片 Map-Reduce 签发 B1_EXTRACTOR / B1_TRAINER 令牌
        if (
            v02_policy.candidate_evolution_strategy
            == CandidateEvolutionStrategyCode.MULTI_EXTRACTOR_SINGLE_ARCHITECT
        ):
            self._snapshot_repo.prepare_workspace(
                avatar,
                exp,
                exp.current_step,
                parent_ref,
                skill_version=exp.skill_version,
                avatar_blueprint_version=blueprint_ver,
                candidate_id="main",
            )
            candidate_ids_list.append("main")
            step_units = self._dataset_repo.list_units_by_step(avatar, exp, exp.current_step)
            unit_chunks = split_units_into_extractor_chunks(
                step_units, v02_policy.extractor_chunk_max_chars,
            )
            ext_profiles = v02_policy.extractor_model_profiles
            passes_per_chunk = v02_policy.extractor_passes_per_chunk
            for c_idx, seq_chunk in enumerate(unit_chunks, 1):
                used_peers: list[str] = []
                for p_idx in range(1, passes_per_chunk + 1):
                    prof_idx = (c_idx - 1 + p_idx - 1) % len(ext_profiles)
                    req_profile = ext_profiles[prof_idx]
                    shard_id = (
                        f"extract_c{c_idx:02d}"
                        if passes_per_chunk == 1
                        else f"extract_c{c_idx:02d}_p{p_idx}"
                    )
                    actual_prof, req_prof, fb_reason = resolve_v02_model_with_circuit_breaker(
                        exp,
                        v02_policy,
                        req_profile,
                        now=now,
                        peer_profiles=tuple(used_peers),
                        seed=f"{exp.experiment_id}:{exp.current_step}:{shard_id}",
                    )
                    used_peers.append(actual_prof)
                    tok_str = ShardTokenEntity.mint_token(
                        WorkerRole.B1_EXTRACTOR, exp.current_step, shard_id, 1,
                    )
                    tokens[tok_str] = ShardTokenEntity(
                        token=tok_str,
                        role=WorkerRole.B1_EXTRACTOR,
                        shard_id=shard_id,
                        attempt=1,
                        status=TokenStatus.ISSUED,
                        keys=(),
                        target_generation_id=cand_gen,
                        issued_at=now,
                        candidate_id="main",
                        pass_index=p_idx,
                        model_profile=actual_prof,
                        requested_model_profile=req_prof,
                        fallback_reason=fb_reason,
                        repair_operator="chunk_extract",
                        unit_seqs=seq_chunk,
                    )
        else:
            evo_strategy = resolve_candidate_evolution_strategy(
                v02_policy.candidate_evolution_strategy,
            )
            b1_branches = evo_strategy.plan_branches(
                PlanCandidateBranchesParam(
                    stage="B1",
                    candidate_parallel_k=v02_policy.candidate_parallel_k,
                    trainer_model_profile=v02_policy.trainer_model_profile,
                    extractor_model_profiles=v02_policy.extractor_model_profiles,
                    repairer_model_profiles=v02_policy.repairer_model_profiles,
                    consolidator_model_profile=v02_policy.consolidator_model_profile,
                    eval_model_profiles=v02_policy.eval_model_profiles,
                ),
            )
            for br in b1_branches:
                self._snapshot_repo.prepare_workspace(
                    avatar,
                    exp,
                    exp.current_step,
                    parent_ref,
                    skill_version=exp.skill_version,
                    avatar_blueprint_version=blueprint_ver,
                    candidate_id=br.candidate_id,
                )
                candidate_ids_list.append(br.candidate_id)
                shard_id = "train" if br.candidate_id == "main" else f"train_{br.candidate_id}"
                actual_prof, req_prof, fb_reason = resolve_v02_model_with_circuit_breaker(
                    exp,
                    v02_policy,
                    br.model_profile,
                    now=now,
                    seed=f"{exp.experiment_id}:{exp.current_step}:{shard_id}",
                )
                tok_str = ShardTokenEntity.mint_token(
                    WorkerRole.B1_TRAINER, exp.current_step, shard_id, 1,
                )
                tokens[tok_str] = ShardTokenEntity(
                    token=tok_str,
                    role=WorkerRole.B1_TRAINER,
                    shard_id=shard_id,
                    attempt=1,
                    status=TokenStatus.ISSUED,
                    keys=(),
                    target_generation_id=cand_gen,
                    issued_at=now,
                    candidate_id=br.candidate_id,
                    pass_index=1,
                    model_profile=actual_prof,
                    requested_model_profile=req_prof,
                    fallback_reason=fb_reason,
                    repair_operator=br.operator,
                )

        # 2. 轨道 A：非热身步按宏观步分层聚簇抽样策略抽取前向题，并按精确时间桶切分
        if is_warmup:
            track_a = TrackAStatus.SKIPPED_WARMUP
        else:
            samples_map = self._dataset_repo.get_eval_samples_by_seqs(
                avatar, exp, list(step_entity.seqs),
            )
            fwd_candidates: list[ForwardCandidateQuestion] = []
            for seq_no in step_entity.seqs:
                for sample in samples_map.get(seq_no, []):
                    fwd_candidates.append(
                        ForwardCandidateQuestion(
                            coord=sample.coord,
                            topic_key=sample.topic_key,
                            related_topics=sample.related_topics,
                            is_defensive=bool(_DEFENSIVE_POLARITY_RE.search(sample.conclusion)),
                        ),
                    )
            if not fwd_candidates:
                track_a = TrackAStatus.DONE
            else:
                pool = self._eval_repo.get_regression_pool(avatar, exp)
                seen_named = frozenset(pool.company_slots.keys())
                sampler = resolve_forward_eval_sampler_strategy(
                    v02_policy.forward_eval_sampler_strategy,
                )
                sampled = sampler.sample_questions(
                    SampleForwardQuestionsParam(
                        candidates=tuple(fwd_candidates),
                        target_sample_size=v02_policy.forward_eval_sample_size,
                        seen_named_topics=seen_named,
                        actor_shard_size=policy.actor_shard_size,
                        seed=f"{exp.experiment_id}:step{exp.current_step}:fwd",
                    ),
                )
                eval_strategy = resolve_eval_execution_strategy(
                    v02_policy.eval_execution_strategy,
                )
                pass_plans = eval_strategy.plan_initial_passes(
                    PlanInitialEvalPassesParam(
                        coords=sampled.selected_coords,
                        eval_model_profiles=v02_policy.eval_model_profiles,
                        eval_repeat_k=v02_policy.eval_repeat_k,
                    ),
                )
                fwd_gen = parent_gen or "v0000"
                pass_peers: list[str] = []
                for plan in pass_plans:
                    actual_prof, req_prof, fb_reason = resolve_v02_model_with_circuit_breaker(
                        exp,
                        v02_policy,
                        plan.model_profile,
                        now=now,
                        peer_profiles=tuple(pass_peers),
                        seed=f"{exp.experiment_id}:{exp.current_step}:fwd_p{plan.pass_index}",
                    )
                    pass_peers.append(actual_prof)
                    chunks = _chunk_coords_by_time_bucket(
                        plan.coords, catalog, policy.actor_shard_size,
                    )
                    for idx, ch in enumerate(chunks, 1):
                        sid = f"fwd_a_p{plan.pass_index}_{idx:02d}"
                        t_str = ShardTokenEntity.mint_token(
                            WorkerRole.A1_FORWARD_ACTOR, exp.current_step, sid, 1,
                        )
                        tokens[t_str] = ShardTokenEntity(
                            token=t_str,
                            role=WorkerRole.A1_FORWARD_ACTOR,
                            shard_id=sid,
                            attempt=1,
                            status=TokenStatus.ISSUED,
                            keys=ch,
                            target_generation_id=fwd_gen,
                            issued_at=now,
                            candidate_id="main",
                            pass_index=plan.pass_index,
                            model_profile=actual_prof,
                            requested_model_profile=req_prof,
                            fallback_reason=fb_reason,
                        )
                track_a = TrackAStatus.FORWARD_TESTING

        step_state = StepStateEntity(
            step=exp.current_step,
            parent_generation_id=parent_gen,
            candidate_generation_id=cand_gen,
            track_a_status=track_a,
            track_b_status=TrackBStatus.TRAINING,
            tokens=tokens,
            created_at=now,
            sub_phase=StepSubPhase.NORMAL,
            candidate_ids=tuple(candidate_ids_list),
            selected_candidate_id=candidate_ids_list[0],
        )
        updated_exp = self._state_repo.commit_step_state(
            avatar, exp, step_state, expected_revision=param.expected_revision,
        )
        return self._build_status_detail(avatar, updated_exp, step_state)

    async def prepare_step(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        param: PrepareStepParam,
    ) -> V02ExperimentStatusDetail:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._prepare_step_sync, resolved, experiment, param)

    def _report_violation_sync(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        token: DispatchTokenIndex,
        param: ReportViolationParam,
    ) -> V02ViolationResolutionDetail:
        exp = self._state_repo.get_experiment(avatar, experiment)
        if exp is None:
            raise LookupError(f"训练实验不存在：{experiment.get_experiment_index()}")
        if exp.status.is_terminal():
            raise InvalidStateTransitionError(f"实验已处于终态（{exp.status.value}）")
        step_state = self._state_repo.get_step_state(avatar, exp, exp.current_step)
        if step_state is None:
            raise InvalidStateTransitionError("当前步尚未初始化")

        tok_id = token.get_dispatch_token_index()
        orig = step_state.tokens.get(tok_id)
        if orig is None or orig.status == TokenStatus.REVOKED:
            raise TokenPermissionError(f"违规令牌无效或已被吊销：{tok_id}")

        orig.status = TokenStatus.REVOKED
        orig.violation_reason = param.violation_reason
        resolved_cfg = self._resolve_effective_config(avatar, exp)
        v02_policy = resolved_cfg.v02_policy.to_entity()
        blueprint_ver = exp.avatar_blueprint_version or resolved_cfg.avatar_blueprint_version

        if orig.role in (WorkerRole.A1_FORWARD_ACTOR, WorkerRole.B2_REGRESSION_ACTOR):
            self._eval_repo.delete_prediction_shard(
                avatar, exp, step_state.step, orig.effective_eval_track(), orig.shard_id,
            )
        elif orig.role in (WorkerRole.A2_FORWARD_JUDGE, WorkerRole.B3_REGRESSION_JUDGE):
            self._eval_repo.delete_score_shard(
                avatar, exp, step_state.step, orig.effective_eval_track(), orig.shard_id,
            )
        elif orig.role in (WorkerRole.B1_TRAINER, WorkerRole.R1_REPAIRER, WorkerRole.S1_CONSOLIDATOR):
            parent_ref = (
                _GenRef(step_state.parent_generation_id)
                if step_state.parent_generation_id
                else None
            )
            source_dir = None
            if orig.role == WorkerRole.R1_REPAIRER:
                source_dir = self._snapshot_repo.candidate_skill_dir(
                    avatar,
                    exp,
                    step_state.step,
                    _GenRef(step_state.candidate_generation_id),
                    candidate_id=step_state.selected_candidate_id,
                )
            elif orig.role == WorkerRole.S1_CONSOLIDATOR and exp.active_generation_id:
                source_dir = self._snapshot_repo.generation_skill_dir(
                    avatar, exp, _GenRef(exp.active_generation_id),
                )
            self._snapshot_repo.prepare_workspace(
                avatar,
                exp,
                step_state.step,
                parent_ref,
                skill_version=exp.skill_version,
                avatar_blueprint_version=blueprint_ver,
                candidate_id=orig.candidate_id,
                source_skill_dir=source_dir,
            )

        if orig.attempt >= 2:
            exp.status = ExperimentStatus.ABORTED_VIOLATION
            exp.failure_reason = (
                f"分片 {orig.shard_id}（{orig.role.value}）连续二次越界触发熔断：{param.violation_reason}"
            )
            updated = self._state_repo.commit_step_state(
                avatar, exp, step_state, expected_revision=param.expected_revision,
            )
            return V02ViolationResolutionDetail(
                action=ViolationAction.ABORTED_EXPERIMENT,
                experiment_status=updated.status,
                revision=updated.revision,
                replacement_token=None,
                reason=exp.failure_reason,
            )

        new_tok_str = ShardTokenEntity.mint_token(
            orig.role, step_state.step, orig.shard_id, orig.attempt + 1,
        )
        new_tok = ShardTokenEntity(
            token=new_tok_str,
            role=orig.role,
            shard_id=orig.shard_id,
            attempt=orig.attempt + 1,
            status=TokenStatus.ISSUED,
            keys=orig.keys,
            target_generation_id=orig.target_generation_id,
            issued_at=_utc_now(),
            candidate_id=orig.candidate_id,
            pass_index=orig.pass_index,
            model_profile=orig.model_profile,
            requested_model_profile=orig.requested_model_profile or orig.model_profile,
            fallback_reason=orig.fallback_reason,
            repair_operator=orig.repair_operator,
            eval_track_override=orig.eval_track_override,
            unit_seqs=orig.unit_seqs,
        )
        step_state.tokens[new_tok_str] = new_tok
        updated = self._state_repo.commit_step_state(
            avatar, exp, step_state, expected_revision=param.expected_revision,
        )
        r_dir, w_dir = resolve_v02_sandbox_dirs(
            self._snapshot_repo, avatar, updated, step_state, new_tok,
        )
        extra_reads = resolve_v02_extra_read_dirs(
            self._snapshot_repo, self._skill_root, avatar, updated, new_tok,
        )
        catalog = self._dataset_repo.get_dataset(avatar, updated)
        return V02ViolationResolutionDetail(
            action=ViolationAction.RETRY_SHARD,
            experiment_status=updated.status,
            revision=updated.revision,
            replacement_token=V02ActiveTokenInfo.from_entity(
                new_tok,
                allowed_read_dir=r_dir,
                allowed_write_dir=w_dir,
                extra_read_dirs=extra_reads,
                max_as_of=resolve_v02_token_max_as_of(catalog, step_state, new_tok, v02_policy),
            ),
            reason=f"分片 {orig.shard_id} 首次越界已核销重签 attempt={new_tok.attempt}",
        )

    async def report_subagent_violation(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        token: DispatchTokenIndex,
        param: ReportViolationParam,
    ) -> V02ViolationResolutionDetail:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._report_violation_sync, resolved, experiment, token, param,
        )

    def _rebind_quota_fallback_sync(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        token: DispatchTokenIndex,
        param: RebindQuotaFallbackParam,
    ) -> V02QuotaFallbackRebindDetail:
        if not is_quota_exhaustion_error(param.quota_error):
            raise SubmissionValidationError(
                "上报的错误信息不属于厂商额度耗尽/429限流故障，严禁触发额度兜底重绑："
                f"{param.quota_error[:200]}",
            )
        exp = self._state_repo.get_experiment(avatar, experiment)
        if exp is None:
            raise LookupError(f"训练实验不存在：{experiment.get_experiment_index()}")
        if exp.status.is_terminal():
            raise InvalidStateTransitionError(f"实验已处于终态（{exp.status.value}）")
        step_state = self._state_repo.get_step_state(avatar, exp, exp.current_step)
        if step_state is None:
            raise InvalidStateTransitionError("当前步尚未初始化")

        tok_id = token.get_dispatch_token_index()
        orig = step_state.tokens.get(tok_id)
        if orig is None or orig.status != TokenStatus.ISSUED:
            raise TokenPermissionError(f"待兜底重绑的令牌无效或非 ISSUED 状态：{tok_id}")

        now = _utc_now()
        resolved_cfg = self._resolve_effective_config(avatar, exp)
        v02_policy = resolved_cfg.v02_policy.to_entity()

        failed_profile = orig.model_profile
        if failed_profile:
            if v02_policy.quota_cooldown_minutes <= 0:
                exp.exhausted_profiles[failed_profile] = "permanent"
            else:
                exp.exhausted_profiles[failed_profile] = (
                    now + timedelta(minutes=v02_policy.quota_cooldown_minutes)
                ).isoformat()

        peer_profiles = tuple(
            dict.fromkeys(
                t.model_profile
                for t in step_state.tokens.values()
                if t.token != orig.token
                and t.status != TokenStatus.REVOKED
                and t.role == orig.role
                and t.eval_track_override == orig.eval_track_override
                and t.keys == orig.keys
                and t.model_profile
            ),
        )
        fb_strategy = resolve_quota_fallback_strategy(v02_policy.quota_fallback_strategy)
        fb_res = fb_strategy.resolve_fallback(
            ResolveQuotaFallbackParam(
                requested_model_profile=failed_profile,
                fallback_model_profiles=v02_policy.fallback_model_profiles,
                exhausted_profiles=exp.active_exhausted_profiles(now),
                peer_model_profiles=peer_profiles,
                seed=f"{exp.experiment_id}:{step_state.step}:{orig.shard_id}",
            ),
        )
        if not fb_res.should_fallback or not fb_res.selected_model_profile:
            raise InvalidStateTransitionError(fb_res.reason)

        orig.status = TokenStatus.REVOKED
        orig.violation_reason = f"QUOTA_FALLBACK: {param.quota_error[:240]}"
        new_tok_str = ShardTokenEntity.mint_token(
            orig.role, step_state.step, orig.shard_id, orig.attempt,
        )
        new_tok = ShardTokenEntity(
            token=new_tok_str,
            role=orig.role,
            shard_id=orig.shard_id,
            attempt=orig.attempt,
            status=TokenStatus.ISSUED,
            keys=orig.keys,
            target_generation_id=orig.target_generation_id,
            issued_at=now,
            candidate_id=orig.candidate_id,
            pass_index=orig.pass_index,
            model_profile=fb_res.selected_model_profile,
            requested_model_profile=orig.requested_model_profile or orig.model_profile,
            fallback_reason=fb_res.reason,
            repair_operator=orig.repair_operator,
            eval_track_override=orig.eval_track_override,
            unit_seqs=orig.unit_seqs,
        )
        step_state.tokens[new_tok_str] = new_tok
        updated = self._state_repo.commit_step_state(
            avatar, exp, step_state, expected_revision=param.expected_revision,
        )
        r_dir, w_dir = resolve_v02_sandbox_dirs(
            self._snapshot_repo, avatar, updated, step_state, new_tok,
        )
        extra_reads = resolve_v02_extra_read_dirs(
            self._snapshot_repo, self._skill_root, avatar, updated, new_tok,
        )
        catalog = self._dataset_repo.get_dataset(avatar, updated)
        return V02QuotaFallbackRebindDetail(
            rebound=True,
            requested_model_profile=new_tok.requested_model_profile,
            actual_model_profile=new_tok.model_profile,
            replacement_token=V02ActiveTokenInfo.from_entity(
                new_tok,
                allowed_read_dir=r_dir,
                allowed_write_dir=w_dir,
                extra_read_dirs=extra_reads,
                max_as_of=resolve_v02_token_max_as_of(catalog, step_state, new_tok, v02_policy),
            ),
            exhausted_profiles=dict(updated.exhausted_profiles),
            revision=updated.revision,
            reason=fb_res.reason,
        )

    async def rebind_quota_fallback_token(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        token: DispatchTokenIndex,
        param: RebindQuotaFallbackParam,
    ) -> V02QuotaFallbackRebindDetail:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._rebind_quota_fallback_sync, resolved, experiment, token, param,
        )

    def _merge_step_into_pool(
        self,
        avatar: ResolvedAvatarIndex,
        exp: ExperimentEntity,
        step_state: StepStateEntity,
        reg_agg_scores: dict[QuestionCoord, float],
        fwd_agg_scores: dict[QuestionCoord, float],
    ) -> None:
        catalog = self._dataset_repo.get_dataset(avatar, exp)
        if catalog is None:
            return
        step_entity = catalog.get_step(step_state.step)
        if step_entity is None:
            return
        samples_map = self._dataset_repo.get_eval_samples_by_seqs(
            avatar, exp, list(step_entity.seqs),
        )
        preds_reg = self._eval_repo.load_predictions_map(
            avatar, exp, step_state.step, EvalTrack.REGRESSION,
            candidate_id=step_state.selected_candidate_id,
        )
        preds_fwd = self._eval_repo.load_predictions_map(
            avatar, exp, step_state.step, EvalTrack.FORWARD,
        )
        pool = self._eval_repo.get_regression_pool(avatar, exp)
        if reg_agg_scores or preds_reg:
            def _refresh(ref: PoolQuestionRefEntity) -> PoolQuestionRefEntity:
                has_reg = ref.coord in reg_agg_scores
                new_score = reg_agg_scores[ref.coord] if has_reg else ref.last_score
                new_source = "regression" if has_reg else ref.last_score_source
                pred = preds_reg.get(ref.coord)
                new_refs = pred.cited_refs if (pred and pred.cited_refs) else ref.last_cited_refs
                if (
                    new_score == ref.last_score
                    and new_source == ref.last_score_source
                    and new_refs == ref.last_cited_refs
                ):
                    return ref
                return PoolQuestionRefEntity(
                    coord=ref.coord,
                    step=ref.step,
                    topic_key=ref.topic_key,
                    published_at=ref.published_at,
                    related_topics=ref.related_topics,
                    last_cited_refs=new_refs,
                    last_score=new_score,
                    last_score_source=new_source,
                )

            pool.company_slots = {
                k: tuple(_refresh(r) for r in rows) for k, rows in pool.company_slots.items()
            }
            pool.general_slots = tuple(_refresh(r) for r in pool.general_slots)

        new_refs: list[PoolQuestionRefEntity] = []
        for seq_no in step_entity.seqs:
            for sample in samples_map.get(seq_no, []):
                pred = preds_reg.get(sample.coord) or preds_fwd.get(sample.coord)
                if sample.coord in reg_agg_scores:
                    sc: float | None = reg_agg_scores[sample.coord]
                    sc_source: str | None = "regression"
                elif sample.coord in fwd_agg_scores:
                    sc = fwd_agg_scores[sample.coord]
                    sc_source = "forward"
                else:
                    sc = None
                    sc_source = None
                new_refs.append(
                    PoolQuestionRefEntity(
                        coord=sample.coord,
                        step=step_state.step,
                        topic_key=sample.topic_key,
                        published_at=sample.published_at,
                        related_topics=sample.related_topics,
                        last_cited_refs=pred.cited_refs if pred else (),
                        last_score=sc,
                        last_score_source=sc_source,
                    ),
                )
        pool.merge_promoted_step(
            step_state.step,
            new_refs,
            general_window_cap=exp.gate_policy.general_window_cap,
        )
        self._eval_repo.save_regression_pool(avatar, exp, pool)

    def _maybe_trigger_leakage_probe(
        self,
        avatar: ResolvedAvatarIndex,
        exp: ExperimentEntity,
        step_state: StepStateEntity,
        v02_policy: Any,
        now: Any,
    ) -> bool:
        """若本步命中 V1 防时光机探针里程碑且存在可探具名题，签发 1 个零背景探针令牌并切入 LEAKAGE_PROBING。"""
        probe_strategy = resolve_leakage_probe_strategy(v02_policy.leakage_probe_strategy)
        if not probe_strategy.should_trigger(
            ShouldRunLeakageProbeParam(
                step=step_state.step,
                max_step=exp.max_step,
                is_warmup=exp.is_warmup_step(step_state.step),
                already_attempted=step_state.leakage_probe_attempted,
                interval_steps=v02_policy.leakage_probe_interval_steps,
            ),
        ):
            return False

        # 从当步已答具名公司前向题（其次回归题）挑出最多 leakage_probe_sample_size 道原题
        preds_fwd = self._eval_repo.load_predictions_map(
            avatar, exp, step_state.step, EvalTrack.FORWARD,
        )
        preds_reg = self._eval_repo.load_predictions_map(
            avatar, exp, step_state.step, EvalTrack.REGRESSION,
            candidate_id=step_state.selected_candidate_id,
        )
        all_preds = {**preds_reg, **preds_fwd}
        if not all_preds:
            return False

        seqs = sorted({c.seq for c in all_preds.keys()})
        samples_map = self._dataset_repo.get_eval_samples_by_seqs(avatar, exp, seqs)
        by_coord = {s.coord: s for rows in samples_map.values() for s in rows}

        probe_coords: list[QuestionCoord] = []
        max_pairs = v02_policy.leakage_probe_sample_size
        for coord in sorted(all_preds.keys(), key=lambda c: (c.seq, c.sample_index)):
            sample = by_coord.get(coord)
            if sample is None:
                continue
            named = set(sample.related_topics)
            if sample.topic_key and sample.topic_key not in GENERIC_TOPIC_KEYS:
                named.add(sample.topic_key)
            if not named:
                continue
            # 编码为盲测假日期变体 (+1) 与反事实翻转变体 (+2)
            probe_coords.append(QuestionCoord(seq=coord.seq, sample_index=coord.sample_index * 100 + 1))
            probe_coords.append(QuestionCoord(seq=coord.seq, sample_index=coord.sample_index * 100 + 2))
            if len(probe_coords) >= max_pairs * 2:
                break

        if not probe_coords:
            return False

        actual_p_prof, req_p_prof, p_fb = resolve_v02_model_with_circuit_breaker(
            exp,
            v02_policy,
            v02_policy.leakage_probe_model_profile,
            now=now,
            seed=f"{exp.experiment_id}:{step_state.step}:v1_probe",
        )
        sid = "v1_leakage_probe_01"
        tok_str = ShardTokenEntity.mint_token(
            WorkerRole.B2_REGRESSION_ACTOR, step_state.step, sid, 1,
        )
        step_state.tokens[tok_str] = ShardTokenEntity(
            token=tok_str,
            role=WorkerRole.B2_REGRESSION_ACTOR,
            shard_id=sid,
            attempt=1,
            status=TokenStatus.ISSUED,
            keys=tuple(probe_coords),
            target_generation_id=step_state.candidate_generation_id,
            issued_at=now,
            candidate_id="leakage_probe",
            pass_index=1,
            model_profile=actual_p_prof,
            requested_model_profile=req_p_prof,
            fallback_reason=p_fb,
            eval_track_override=EvalTrack.LEAKAGE_PROBE,
        )
        step_state.leakage_probe_attempted = True
        step_state.sub_phase = StepSubPhase.LEAKAGE_PROBING
        return True

    def _advance_or_complete(self, exp: ExperimentEntity, step_state: StepStateEntity) -> None:
        step_state.sub_phase = StepSubPhase.NORMAL
        if step_state.step >= exp.max_step:
            exp.status = ExperimentStatus.COMPLETED
        else:
            exp.current_step = step_state.step + 1
            exp.status = (
                ExperimentStatus.WARMUP
                if exp.is_warmup_step(exp.current_step)
                else ExperimentStatus.RUNNING
            )

    def _commit_gate_decision(
        self,
        avatar: ResolvedAvatarIndex,
        exp: ExperimentEntity,
        step_state: StepStateEntity,
        gate: StepGateDecisionEntity,
        *,
        expected_revision: int,
    ) -> ExperimentEntity:
        """原子提交当步状态与实验主状态，并持久化记录门禁裁决凭证及账本。"""
        updated_exp = self._state_repo.commit_step_state(
            avatar, exp, step_state, expected_revision=expected_revision,
        )
        self._state_repo.record_gate_decision(avatar, updated_exp, gate)
        return updated_exp

    def _evaluate_step_gate_sync(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        param: EvaluateStepGateParam,
    ) -> V02StepGateDecisionDetail:
        exp = self._state_repo.get_experiment(avatar, experiment)
        if exp is None:
            raise LookupError(f"训练实验不存在：{experiment.get_experiment_index()}")
        ledger = self._state_repo.get_ledger(avatar, exp)
        now = _utc_now()

        if exp.status.is_terminal():
            gate = StepGateDecisionEntity(
                step=exp.current_step,
                decision=GateDecisionKind.ALREADY_TERMINATED,
                generation_id=exp.active_generation_id,
                forward_score=None,
                forward_effective_questions=0,
                regression_score=None,
                regression_effective_questions=0,
                reason=exp.failure_reason,
                decided_at=now,
            )
            return V02StepGateDecisionDetail.from_entity(gate, exp, ledger)

        step_state = self._state_repo.get_step_state(avatar, exp, exp.current_step)
        if step_state is None:
            raise InvalidStateTransitionError("当前步尚未调用 prepare_step 初始化")

        resolved_cfg = self._resolve_effective_config(avatar, exp)
        policy = resolved_cfg.core_policy.to_entity()
        v02_policy = resolved_cfg.v02_policy.to_entity()
        is_warmup = exp.is_warmup_step(step_state.step)
        blueprint_ver = exp.avatar_blueprint_version or resolved_cfg.avatar_blueprint_version

        # ---- 分支 0：正在等待里程碑步 V1 防时光机探针完成 ----
        if step_state.sub_phase == StepSubPhase.LEAKAGE_PROBING:
            pending_probe = any(
                t.status == TokenStatus.ISSUED and t.eval_track_override == EvalTrack.LEAKAGE_PROBE
                for t in step_state.tokens.values()
            )
            if pending_probe:
                gate = StepGateDecisionEntity(
                    step=step_state.step,
                    decision=GateDecisionKind.WAIT_LEAKAGE_PROBE,
                    generation_id=step_state.candidate_generation_id,
                    forward_score=None,
                    forward_effective_questions=0,
                    regression_score=None,
                    regression_effective_questions=0,
                    reason="V1 里程碑防时光机三维体检探针尚在执行中",
                    decided_at=now,
                )
                return V02StepGateDecisionDetail.from_entity(gate, exp, ledger)

            # V1 探针已完成：推进至下一步并返回附带 probe_report 的晋升裁决
            self._advance_or_complete(exp, step_state)
            updated_exp = self._state_repo.commit_step_state(
                avatar, exp, step_state, expected_revision=param.expected_revision,
            )
            last_entry = ledger.entries[-1] if ledger.entries else None
            promoted_dir = self._snapshot_repo.generation_skill_dir(
                avatar, updated_exp, _GenRef(step_state.candidate_generation_id),
            )
            final_gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.PROMOTE,
                generation_id=step_state.candidate_generation_id,
                forward_score=last_entry.forward_score if last_entry else None,
                forward_effective_questions=last_entry.forward_effective_questions if last_entry else 0,
                regression_score=last_entry.regression_score if last_entry else None,
                regression_effective_questions=last_entry.regression_effective_questions if last_entry else 0,
                reason="V1 防时光机三维体检探针已完成并归档 probe_report.json",
                decided_at=now,
            )
            return V02StepGateDecisionDetail.from_entity(
                final_gate,
                updated_exp,
                ledger,
                promoted_skill_dir=promoted_dir,
                leakage_probe_report=step_state.leakage_probe_report,
            )

        # ---- 分支 A：正在等待 S1 整理或整理等价验收 ----
        if step_state.sub_phase == StepSubPhase.CONSOLIDATING:
            gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.WAIT_CONSOLIDATION,
                generation_id=exp.active_generation_id,
                forward_score=None,
                forward_effective_questions=0,
                regression_score=None,
                regression_effective_questions=0,
                reason="S1 周期睡眠整理尚在进行中",
                decided_at=now,
            )
            return V02StepGateDecisionDetail.from_entity(gate, exp, ledger)

        if step_state.sub_phase == StepSubPhase.CONSOLIDATION_VERIFYING:
            pending_verify = any(
                t.status == TokenStatus.ISSUED
                and t.effective_eval_track() == EvalTrack.CONSOLIDATION_VERIFY
                for t in step_state.tokens.values()
                if t.role in (WorkerRole.B2_REGRESSION_ACTOR, WorkerRole.B3_REGRESSION_JUDGE)
            )
            if pending_verify:
                gate = StepGateDecisionEntity(
                    step=step_state.step,
                    decision=GateDecisionKind.WAIT_CONSOLIDATION,
                    generation_id=exp.active_generation_id,
                    forward_score=None,
                    forward_effective_questions=0,
                    regression_score=None,
                    regression_effective_questions=0,
                    reason="S1 周期整理等价验收复测尚在执行中",
                    decided_at=now,
                )
                return V02StepGateDecisionDetail.from_entity(gate, exp, ledger)

            _, after_scores = collect_track_scores_by_coord(
                self._eval_repo,
                avatar,
                exp,
                step_state,
                EvalTrack.CONSOLIDATION_VERIFY,
                candidate_id="consolidate",
            )
            pool = self._eval_repo.get_regression_pool(avatar, exp)
            before_scores: dict[QuestionCoord, float] = {}
            for rows in pool.company_slots.values():
                for ref in rows:
                    if ref.coord in after_scores and ref.last_score is not None:
                        before_scores[ref.coord] = ref.last_score
            for ref in pool.general_slots:
                if ref.coord in after_scores and ref.last_score is not None:
                    before_scores[ref.coord] = ref.last_score

            c_gate = resolve_consolidation_gate_strategy(v02_policy.consolidation_gate_strategy)
            c_verdict = c_gate.evaluate_consolidation(
                EvaluateConsolidationGateParam(
                    before_scores=before_scores,
                    after_scores=after_scores,
                    max_new_misses=v02_policy.consolidation_max_new_misses,
                ),
            )
            target_gen = _GenRef(step_state.candidate_generation_id)
            if c_verdict.accepted:
                promoted_dir = self._snapshot_repo.promote_candidate(
                    avatar, exp, step_state.step, target_gen,
                    candidate_id="consolidate", replace_existing=True,
                )
            else:
                self._snapshot_repo.cleanup_candidate(
                    avatar, exp, step_state.step, target_gen, candidate_id="consolidate",
                )
                promoted_dir = self._snapshot_repo.generation_skill_dir(avatar, exp, target_gen)

            # S1 完成后检查是否需触发里程碑步 V1 探针
            if self._maybe_trigger_leakage_probe(avatar, exp, step_state, v02_policy, now):
                updated_exp = self._state_repo.commit_step_state(
                    avatar, exp, step_state, expected_revision=param.expected_revision,
                )
                wait_v1 = StepGateDecisionEntity(
                    step=step_state.step,
                    decision=GateDecisionKind.WAIT_LEAKAGE_PROBE,
                    generation_id=step_state.candidate_generation_id,
                    forward_score=None,
                    forward_effective_questions=0,
                    regression_score=None,
                    regression_effective_questions=0,
                    reason=f"{c_verdict.reason}；已触发里程碑步 V1 防时光机三维体检探针",
                    decided_at=now,
                )
                return V02StepGateDecisionDetail.from_entity(
                    wait_v1, updated_exp, ledger, promoted_skill_dir=promoted_dir,
                )

            self._advance_or_complete(exp, step_state)
            updated_exp = self._state_repo.commit_step_state(
                avatar, exp, step_state, expected_revision=param.expected_revision,
            )
            last_entry = ledger.entries[-1] if ledger.entries else None
            final_gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.PROMOTE,
                generation_id=step_state.candidate_generation_id,
                forward_score=last_entry.forward_score if last_entry else None,
                forward_effective_questions=last_entry.forward_effective_questions if last_entry else 0,
                regression_score=last_entry.regression_score if last_entry else None,
                regression_effective_questions=last_entry.regression_effective_questions if last_entry else 0,
                reason=c_verdict.reason,
                decided_at=now,
            )
            return V02StepGateDecisionDetail.from_entity(
                final_gate, updated_exp, ledger, promoted_skill_dir=promoted_dir,
            )

        # ---- 分支 B：正在等待 R1 错题回补或回补双候选验证 ----
        if step_state.sub_phase == StepSubPhase.REPAIRING:
            gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.WAIT_REPAIR,
                generation_id=exp.active_generation_id,
                forward_score=None,
                forward_effective_questions=0,
                regression_score=None,
                regression_effective_questions=0,
                reason="R1 克制锚定修复子代理尚在执行中",
                decided_at=now,
            )
            return V02StepGateDecisionDetail.from_entity(gate, exp, ledger)

        if step_state.sub_phase == StepSubPhase.REPAIR_VERIFYING:
            pending_rv = any(
                t.status == TokenStatus.ISSUED
                and t.effective_eval_track() == EvalTrack.REPAIR_VERIFY
                for t in step_state.tokens.values()
                if t.role in (WorkerRole.B2_REGRESSION_ACTOR, WorkerRole.B3_REGRESSION_JUDGE)
            )
            if pending_rv:
                gate = StepGateDecisionEntity(
                    step=step_state.step,
                    decision=GateDecisionKind.WAIT_REPAIR,
                    generation_id=exp.active_generation_id,
                    forward_score=None,
                    forward_effective_questions=0,
                    regression_score=None,
                    regression_effective_questions=0,
                    reason="R1 复测（REPAIR_VERIFY）尚在进行中",
                    decided_at=now,
                )
                return V02StepGateDecisionDetail.from_entity(gate, exp, ledger)

            _, orig_reg_scores = collect_track_scores_by_coord(
                self._eval_repo, avatar, exp, step_state, EvalTrack.REGRESSION,
                candidate_id=step_state.selected_candidate_id,
            )
            target_verify_coords = set(step_state.repair_failed_coords) | set(
                step_state.repair_anchor_coords,
            )
            orig_vals = [orig_reg_scores[c] for c in target_verify_coords if c in orig_reg_scores]
            baseline_verify = (sum(orig_vals) / len(orig_vals)) if orig_vals else None

            repair_cands = [
                c for c in step_state.candidate_ids if c != step_state.selected_candidate_id
            ]
            scorecards: list[CandidateScorecard] = []
            for cid in repair_cands:
                _, rv_scores = collect_track_scores_by_coord(
                    self._eval_repo, avatar, exp, step_state, EvalTrack.REPAIR_VERIFY,
                    candidate_id=cid,
                )
                if not rv_scores:
                    continue
                v_mean = sum(rv_scores.values()) / len(rv_scores)
                a_vals = [rv_scores[c] for c in step_state.repair_anchor_coords if c in rv_scores]
                a_mean = (sum(a_vals) / len(a_vals)) if a_vals else v_mean
                cdir = Path(
                    self._snapshot_repo.candidate_skill_dir(
                        avatar, exp, step_state.step, _GenRef(step_state.candidate_generation_id),
                        candidate_id=cid,
                    ),
                )
                scorecards.append(
                    CandidateScorecard(
                        candidate_id=cid,
                        verify_score=v_mean,
                        anchor_score=a_mean,
                        markdown_chars=measure_skill_markdown_chars(cdir) if cdir.exists() else 0,
                    ),
                )

            winner = select_pareto_winner(scorecards, baseline_score=baseline_verify)
            winning_cid = (
                winner.candidate_id if winner is not None else step_state.selected_candidate_id
            )
            for cid in step_state.candidate_ids:
                if cid != winning_cid:
                    self._snapshot_repo.cleanup_candidate(
                        avatar, exp, step_state.step, _GenRef(step_state.candidate_generation_id),
                        candidate_id=cid,
                    )
            step_state.selected_candidate_id = winning_cid
            step_state.sub_phase = StepSubPhase.NORMAL

        # ---- 分支 C：热身步直接晋升 ----
        if is_warmup:
            if step_state.track_b_status != TrackBStatus.WARMUP_READY:
                gate = StepGateDecisionEntity(
                    step=step_state.step,
                    decision=GateDecisionKind.WAIT_PENDING,
                    generation_id=exp.active_generation_id,
                    forward_score=None,
                    forward_effective_questions=0,
                    regression_score=None,
                    regression_effective_questions=0,
                    reason="热身步 B1 宏观蒸馏尚未封存候选快照",
                    decided_at=now,
                )
                return V02StepGateDecisionDetail.from_entity(gate, exp, ledger)

            promoted_dir = self._snapshot_repo.promote_candidate(
                avatar, exp, step_state.step, _GenRef(step_state.candidate_generation_id),
                candidate_id=step_state.selected_candidate_id,
            )
            exp.active_generation_id = step_state.candidate_generation_id
            self._merge_step_into_pool(avatar, exp, step_state, {}, {})
            self._advance_or_complete(exp, step_state)
            gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.PROMOTE_WARMUP,
                generation_id=step_state.candidate_generation_id,
                forward_score=None,
                forward_effective_questions=0,
                regression_score=None,
                regression_effective_questions=0,
                reason="宏观热身步候选版本已通过防泄露校验并晋升",
                decided_at=now,
            )
            updated_exp = self._commit_gate_decision(
                avatar, exp, step_state, gate, expected_revision=param.expected_revision,
            )
            return V02StepGateDecisionDetail.from_entity(
                gate, updated_exp, ledger, promoted_skill_dir=promoted_dir,
            )

        # ---- 分支 D：常规双轨步（含单轨短路与高门槛克制 R1） ----
        track_a_done = step_state.track_a_status == TrackAStatus.DONE
        track_b_done = step_state.track_b_status == TrackBStatus.DONE

        if not track_a_done and not track_b_done:
            gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.WAIT_PENDING,
                generation_id=exp.active_generation_id,
                forward_score=None,
                forward_effective_questions=0,
                regression_score=None,
                regression_effective_questions=0,
                reason="轨道 A 与轨道 B 均尚有未完成分片",
                decided_at=now,
            )
            return V02StepGateDecisionDetail.from_entity(gate, exp, ledger)

        fwd_score: float | None = None
        fwd_eff = 0
        fwd_agg: dict[QuestionCoord, float] = {}
        if track_a_done:
            _, fwd_agg = collect_track_scores_by_coord(
                self._eval_repo, avatar, exp, step_state, EvalTrack.FORWARD,
            )
            fwd_eff = len(fwd_agg)
            fwd_score = (sum(fwd_agg.values()) / fwd_eff) if fwd_eff > 0 else None

        reg_score: float | None = None
        reg_eff = 0
        reg_agg: dict[QuestionCoord, float] = {}
        if track_b_done:
            _, reg_agg = collect_track_scores_by_coord(
                self._eval_repo, avatar, exp, step_state, EvalTrack.REGRESSION,
                candidate_id=step_state.selected_candidate_id,
            )
            if step_state.repair_attempted and step_state.selected_candidate_id != "main":
                _, rv_agg = collect_track_scores_by_coord(
                    self._eval_repo, avatar, exp, step_state, EvalTrack.REPAIR_VERIFY,
                    candidate_id=step_state.selected_candidate_id,
                )
                reg_agg.update(rv_agg)
            reg_eff = len(reg_agg)
            reg_score = (sum(reg_agg.values()) / reg_eff) if reg_eff > 0 else None

        # 单轨短路预检：前向连败检查
        if track_a_done and fwd_eff >= policy.min_effective_questions and fwd_score is not None:
            if fwd_score < policy.forward_pass_score:
                streak = 1
                for prev in reversed(ledger.entries):
                    if (
                        prev.forward_effective_questions >= policy.min_effective_questions
                        and prev.forward_score is not None
                        and prev.forward_score < policy.forward_pass_score
                    ):
                        streak += 1
                    else:
                        break
                if streak >= policy.max_forward_fail_streak:
                    exp.status = ExperimentStatus.FAILED_FORWARD_STREAK
                    exp.failure_reason = (
                        f"前向盲测连续 {streak} 步低于合格线 {policy.forward_pass_score:.2f}"
                    )
                    gate = StepGateDecisionEntity(
                        step=step_state.step,
                        decision=GateDecisionKind.HALT_FORWARD_STREAK,
                        generation_id=exp.active_generation_id,
                        forward_score=fwd_score,
                        forward_effective_questions=fwd_eff,
                        regression_score=reg_score,
                        regression_effective_questions=reg_eff,
                        reason=exp.failure_reason,
                        decided_at=now,
                    )
                    updated_exp = self._commit_gate_decision(
                        avatar, exp, step_state, gate, expected_revision=param.expected_revision,
                    )
                    return V02StepGateDecisionDetail.from_entity(gate, updated_exp, ledger)

        if not (track_a_done and track_b_done):
            gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.WAIT_OTHER_TRACK,
                generation_id=exp.active_generation_id,
                forward_score=fwd_score,
                forward_effective_questions=fwd_eff,
                regression_score=reg_score,
                regression_effective_questions=reg_eff,
                reason="单轨已就绪且未触发熔断，继续等待另一轨完结",
                decided_at=now,
            )
            return V02StepGateDecisionDetail.from_entity(gate, exp, ledger)

        # ---- v0.2.0 高门槛克制 R1 触发检查 ----
        if not step_state.repair_attempted and reg_agg:
            low_fail_count = sum(1 for sc in reg_agg.values() if sc < v02_policy.repair_trigger_score)
            should_consider_r1 = (
                (reg_score is not None and reg_score < v02_policy.repair_trigger_step_mean_threshold)
                or low_fail_count >= v02_policy.repair_min_failed_questions_to_trigger
            )
            if should_consider_r1:
                pool = self._eval_repo.get_regression_pool(avatar, exp)
                r_strategy = resolve_repair_feedback_strategy(v02_policy.repair_feedback_strategy)
                r_plan = r_strategy.plan_repair(
                    PlanRepairParam(
                        question_scores=reg_agg,
                        repair_trigger_score=v02_policy.repair_trigger_score,
                        repair_max_failed_questions=v02_policy.repair_max_failed_questions,
                        repair_anchor_count=v02_policy.repair_anchor_count,
                    ),
                )
                if r_plan.should_repair and r_plan.failed_coords:
                    evo = resolve_candidate_evolution_strategy(v02_policy.candidate_evolution_strategy)
                    r_branches = evo.plan_branches(
                        PlanCandidateBranchesParam(
                            stage="R1",
                            candidate_parallel_k=v02_policy.candidate_parallel_k,
                            trainer_model_profile=v02_policy.trainer_model_profile,
                            extractor_model_profiles=v02_policy.extractor_model_profiles,
                            repairer_model_profiles=v02_policy.repairer_model_profiles,
                            consolidator_model_profile=v02_policy.consolidator_model_profile,
                            eval_model_profiles=v02_policy.eval_model_profiles,
                        ),
                    )
                    src_cand_dir = self._snapshot_repo.candidate_skill_dir(
                        avatar, exp, step_state.step, _GenRef(step_state.candidate_generation_id),
                        candidate_id=step_state.selected_candidate_id,
                    )
                    new_cids = list(step_state.candidate_ids)
                    used_r_peers: list[str] = []
                    for br in r_branches:
                        self._snapshot_repo.prepare_workspace(
                            avatar, exp, step_state.step, None,
                            skill_version=exp.skill_version,
                            avatar_blueprint_version=blueprint_ver,
                            candidate_id=br.candidate_id,
                            source_skill_dir=src_cand_dir,
                        )
                        if br.candidate_id not in new_cids:
                            new_cids.append(br.candidate_id)
                        actual_r_prof, req_r_prof, r_fb = resolve_v02_model_with_circuit_breaker(
                            exp,
                            v02_policy,
                            br.model_profile,
                            now=now,
                            peer_profiles=tuple(used_r_peers),
                            seed=f"{exp.experiment_id}:{step_state.step}:{br.candidate_id}",
                        )
                        used_r_peers.append(actual_r_prof)
                        r_tok_str = ShardTokenEntity.mint_token(
                            WorkerRole.R1_REPAIRER, step_state.step, br.candidate_id, 1,
                        )
                        step_state.tokens[r_tok_str] = ShardTokenEntity(
                            token=r_tok_str,
                            role=WorkerRole.R1_REPAIRER,
                            shard_id=br.candidate_id,
                            attempt=1,
                            status=TokenStatus.ISSUED,
                            keys=(),
                            target_generation_id=step_state.candidate_generation_id,
                            issued_at=now,
                            candidate_id=br.candidate_id,
                            pass_index=1,
                            model_profile=actual_r_prof,
                            requested_model_profile=req_r_prof,
                            fallback_reason=r_fb,
                            repair_operator=br.operator,
                        )
                    step_state.candidate_ids = tuple(new_cids)
                    step_state.repair_attempted = True
                    step_state.repair_failed_coords = r_plan.failed_coords
                    step_state.repair_anchor_coords = r_plan.anchor_coords
                    step_state.sub_phase = StepSubPhase.REPAIRING
                    updated_exp = self._state_repo.commit_step_state(
                        avatar, exp, step_state, expected_revision=param.expected_revision,
                    )
                    wait_r1 = StepGateDecisionEntity(
                        step=step_state.step,
                        decision=GateDecisionKind.WAIT_REPAIR,
                        generation_id=exp.active_generation_id,
                        forward_score=fwd_score,
                        forward_effective_questions=fwd_eff,
                        regression_score=reg_score,
                        regression_effective_questions=reg_eff,
                        reason=f"回归触发高门槛克制 R1 修复（均值={reg_score}, 低分题={low_fail_count}）",
                        decided_at=now,
                    )
                    return V02StepGateDecisionDetail.from_entity(wait_r1, updated_exp, ledger)

        # ---- 回归门禁最终裁决 ----
        if reg_eff >= policy.min_regression_questions and reg_score is not None:
            gate_strategy = resolve_regression_gate_strategy(policy.regression_gate_strategy)
            verdict = gate_strategy.evaluate(
                EvaluateRegressionGateParam(
                    step=step_state.step,
                    current_regression_score=reg_score,
                    current_effective_questions=reg_eff,
                    gate_policy=policy,
                    ledger=ledger,
                ),
            )
            if verdict.should_halt:
                reason = verdict.halt_reason or "历史回归未达门禁标准，触发回归熔断"
                exp.status = ExperimentStatus.FAILED_REGRESSION
                exp.failure_reason = reason
                gate = StepGateDecisionEntity(
                    step=step_state.step,
                    decision=GateDecisionKind.HALT_REGRESSION,
                    generation_id=exp.active_generation_id,
                    forward_score=fwd_score,
                    forward_effective_questions=fwd_eff,
                    regression_score=reg_score,
                    regression_effective_questions=reg_eff,
                    reason=reason,
                    decided_at=now,
                )
                updated_exp = self._commit_gate_decision(
                    avatar, exp, step_state, gate, expected_revision=param.expected_revision,
                )
                return V02StepGateDecisionDetail.from_entity(gate, updated_exp, ledger)

        # ---- 正式晋升候选版本 ----
        promoted_dir = self._snapshot_repo.promote_candidate(
            avatar, exp, step_state.step, _GenRef(step_state.candidate_generation_id),
            candidate_id=step_state.selected_candidate_id,
        )
        exp.active_generation_id = step_state.candidate_generation_id
        self._merge_step_into_pool(avatar, exp, step_state, reg_agg, fwd_agg)

        # 晋升后优先检查 S1 周期睡眠整理
        c_trig = resolve_consolidation_trigger_strategy(v02_policy.consolidation_trigger_strategy)
        cur_chars = measure_skill_markdown_chars(Path(promoted_dir))
        should_consolidate = (
            not step_state.consolidation_attempted
            and c_trig.should_trigger(
                CheckConsolidationTriggerParam(
                    step=step_state.step,
                    markdown_chars=cur_chars,
                    sleep_interval_steps=v02_policy.sleep_interval_steps,
                    size_chars_threshold=v02_policy.consolidation_size_chars_threshold,
                ),
            ).should_consolidate
        )
        gate_entry = StepGateDecisionEntity(
            step=step_state.step,
            decision=GateDecisionKind.PROMOTE,
            generation_id=step_state.candidate_generation_id,
            forward_score=fwd_score,
            forward_effective_questions=fwd_eff,
            regression_score=reg_score,
            regression_effective_questions=reg_eff,
            reason="双轨达标，候选版本已晋升",
            decided_at=now,
        )
        if should_consolidate:
            self._snapshot_repo.prepare_workspace(
                avatar, exp, step_state.step, None,
                skill_version=exp.skill_version,
                avatar_blueprint_version=blueprint_ver,
                candidate_id="consolidate",
                source_skill_dir=promoted_dir,
            )
            pool = self._eval_repo.get_regression_pool(avatar, exp)
            all_pool_refs = pool.eligible_questions(set())
            regressed_refs = [
                r for r in all_pool_refs
                if r.last_score_source == "regression" and r.last_score is not None
            ]
            verify_candidates = (
                regressed_refs
                or [r for r in all_pool_refs if r.last_score is not None]
                or all_pool_refs
            )
            sample_cap = min(v02_policy.consolidation_verify_sample_size, len(verify_candidates))
            verify_refs = verify_candidates[-sample_cap:] if sample_cap > 0 else []
            step_state.consolidation_verify_coords = tuple(r.coord for r in verify_refs)
            actual_c_prof, req_c_prof, c_fb = resolve_v02_model_with_circuit_breaker(
                exp, v02_policy, v02_policy.consolidator_model_profile,
                now=now, seed=f"{exp.experiment_id}:{step_state.step}:s1",
            )
            s1_tok_str = ShardTokenEntity.mint_token(
                WorkerRole.S1_CONSOLIDATOR, step_state.step, "consolidate", 1,
            )
            step_state.tokens[s1_tok_str] = ShardTokenEntity(
                token=s1_tok_str,
                role=WorkerRole.S1_CONSOLIDATOR,
                shard_id="consolidate",
                attempt=1,
                status=TokenStatus.ISSUED,
                keys=(),
                target_generation_id=step_state.candidate_generation_id,
                issued_at=now,
                candidate_id="consolidate",
                pass_index=1,
                model_profile=actual_c_prof,
                requested_model_profile=req_c_prof,
                fallback_reason=c_fb,
            )
            step_state.consolidation_attempted = True
            step_state.sub_phase = StepSubPhase.CONSOLIDATING
            updated_exp = self._commit_gate_decision(
                avatar, exp, step_state, gate_entry, expected_revision=param.expected_revision,
            )
            wait_s1 = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.WAIT_CONSOLIDATION,
                generation_id=step_state.candidate_generation_id,
                forward_score=fwd_score,
                forward_effective_questions=fwd_eff,
                regression_score=reg_score,
                regression_effective_questions=reg_eff,
                reason="候选已晋升并触发 S1 周期睡眠整理",
                decided_at=now,
            )
            return V02StepGateDecisionDetail.from_entity(
                wait_s1, updated_exp, ledger, promoted_skill_dir=promoted_dir,
            )

        # 未触发 S1 时直接检查是否触发里程碑步 V1 探针
        if self._maybe_trigger_leakage_probe(avatar, exp, step_state, v02_policy, now):
            updated_exp = self._commit_gate_decision(
                avatar, exp, step_state, gate_entry, expected_revision=param.expected_revision,
            )
            wait_v1 = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.WAIT_LEAKAGE_PROBE,
                generation_id=step_state.candidate_generation_id,
                forward_score=fwd_score,
                forward_effective_questions=fwd_eff,
                regression_score=reg_score,
                regression_effective_questions=reg_eff,
                reason="候选已晋升并触发里程碑步 V1 防时光机三维体检探针",
                decided_at=now,
            )
            return V02StepGateDecisionDetail.from_entity(
                wait_v1, updated_exp, ledger, promoted_skill_dir=promoted_dir,
            )

        self._advance_or_complete(exp, step_state)
        updated_exp = self._commit_gate_decision(
            avatar, exp, step_state, gate_entry, expected_revision=param.expected_revision,
        )
        return V02StepGateDecisionDetail.from_entity(
            gate_entry, updated_exp, ledger, promoted_skill_dir=promoted_dir,
        )

    async def evaluate_step_gate(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        param: EvaluateStepGateParam,
    ) -> V02StepGateDecisionDetail:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._evaluate_step_gate_sync, resolved, experiment, param,
        )
