"""实现 `0.1.x` 系列数字人滚动训练状态机的主代理管控服务（支持多态策略、2+1 聚合、R1 双路回补择优与 S1 周期整理验收）。"""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from pathlib import Path

from agent.common.avatar_guard import require_registered_avatar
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
from agent.training.service.state_machine.v0_1_x.config import (
    ResolvedV01ExperimentConfig,
    get_default_experiment_config_detail,
    resolve_v01_experiment_config,
)
from agent.training.service.state_machine.v0_1_x.dto.training_control_service_dto import (
    ActiveTokenInfo,
    CoreGatePolicyOverrideSpec,
    DefaultExperimentConfigDetail,
    EvaluateStepGateParam,
    ExperimentStatusDetail,
    InitExperimentParam,
    PrepareStepParam,
    QuotaFallbackRebindDetail,
    RebindQuotaFallbackParam,
    ReportViolationParam,
    StepGateDecisionDetail,
    V01StrategyPolicyOverrideSpec,
    ViolationResolutionDetail,
)
from agent.training.service.state_machine.v0_1_x.impl.sandbox_policy import (
    GenRef as _GenRef,
    chunk_coords_by_time_bucket as _chunk_coords_by_time_bucket,
    next_generation_id as _next_generation_id,
    resolve_model_with_circuit_breaker,
    resolve_token_max_as_of,
    resolve_v01_sandbox_dirs,
    utc_now as _utc_now,
)
from agent.training.service.state_machine.v0_1_x.dto.v01_policy_model import (
    V01StrategyPolicyEntity,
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
    aggregate_multi_pass_scores,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.impl.eval_execution_strategy_registry import (
    resolve_eval_execution_strategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateEvolutionStrategyCode,
    CandidateScorecard,
    PlanCandidateBranchesParam,
    select_pareto_winner,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.impl.candidate_evolution_strategy_registry import (
    resolve_candidate_evolution_strategy,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.dto.quota_fallback_strategy_dto import (
    ResolveQuotaFallbackParam,
    is_quota_exhaustion_error,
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

logger = logging.getLogger(__name__)

#: 本套状态机实现对应的系列版本号。
STATE_MACHINE_VERSION = "0.1.x"


def collect_track_scores_by_coord(
    eval_repo: EvaluationShardRepository,
    avatar: ResolvedAvatarIndex,
    experiment: ExperimentEntity,
    step_state: StepStateEntity,
    track: EvalTrack,
    *,
    candidate_id: str | None = None,
) -> tuple[dict[QuestionCoord, list[float]], dict[QuestionCoord, float]]:
    """汇总指定轨道（及可选候选分支）下全部有效裁判分片的逐题多遍得分与稳健聚合分。"""
    judge_role = (
        WorkerRole.A2_FORWARD_JUDGE
        if track == EvalTrack.FORWARD
        else WorkerRole.B3_REGRESSION_JUDGE
    )
    shard_ids: list[str] = []
    seen: set[str] = set()
    for tok in step_state.tokens.values():
        if tok.role != judge_role or tok.status == TokenStatus.REVOKED:
            continue
        if tok.effective_eval_track() != track:
            continue
        if candidate_id is not None and tok.candidate_id != candidate_id:
            continue
        if tok.shard_id not in seen:
            seen.add(tok.shard_id)
            shard_ids.append(tok.shard_id)

    shards = eval_repo.list_score_shards(
        avatar, experiment, step_state.step, track, shard_ids,
    )
    # 若同一作答遍次（pass_index）由多名裁判对称评判（如兜底 Pass 3 双判），先按 (coord, pass_index) 求均值，
    # 再按 pass_index 顺序汇总为逐遍得分序列供 2+1 中位数聚合（单裁判场景下与原逻辑 100% 等价）。
    per_pass: dict[QuestionCoord, dict[int, list[float]]] = {}
    for sh in shards:
        for q_sc in sh.scores:
            val = q_sc.compute_score()
            if val is not None:
                per_pass.setdefault(q_sc.key, {}).setdefault(sh.pass_index, []).append(val)
    raw_by_coord: dict[QuestionCoord, list[float]] = {
        coord: [
            sum(vals) / len(vals)
            for _, vals in sorted(pass_map.items(), key=lambda kv: kv[0])
        ]
        for coord, pass_map in per_pass.items()
    }
    agg = aggregate_multi_pass_scores(raw_by_coord)
    return raw_by_coord, agg


class TrainingControlServiceImpl:
    """`0.1.x` 系列主代理训练管控服务实现。"""

    def __init__(
        self,
        avatar_service: AvatarReadService,
        dataset_repo: FrozenDatasetRepository,
        state_repo: ExperimentStateRepository,
        eval_repo: EvaluationShardRepository,
        snapshot_repo: GenerationSnapshotRepository,
        *,
        default_config_path: Path | None = None,
        model_profiles_path: Path | None = None,
    ) -> None:
        self._avatar_service = avatar_service
        self._dataset_repo = dataset_repo
        self._state_repo = state_repo
        self._eval_repo = eval_repo
        self._snapshot_repo = snapshot_repo
        self._default_config_path = default_config_path
        self._model_profiles_path = model_profiles_path

    def _resolve_effective_config(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentEntity,
    ) -> ResolvedV01ExperimentConfig:
        """严格按「实验目录 experiment_config.json 优先 → 默认 JSONC 兜底 → 缺项即报错」解析生效配置。"""
        exp_cfg_raw = self._state_repo.get_experiment_config(avatar, experiment)
        return resolve_v01_experiment_config(
            experiment_config_raw=exp_cfg_raw,
            default_config_path=self._default_config_path,
            model_profiles_path=self._model_profiles_path,
        )

    async def get_default_experiment_config(self) -> DefaultExperimentConfigDetail:
        """实时读取外置 `default_experiment_config.jsonc` 默认业务配置与全称模型快照。"""
        return await asyncio.to_thread(
            get_default_experiment_config_detail,
            default_config_path=self._default_config_path,
            model_profiles_path=self._model_profiles_path,
        )

    def _build_status_detail(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentEntity,
        step_state: StepStateEntity | None,
        *,
        resolved_cfg: ResolvedV01ExperimentConfig | None = None,
    ) -> ExperimentStatusDetail:
        cfg = resolved_cfg or self._resolve_effective_config(avatar, experiment)
        effective_gate_policy = cfg.core_policy.to_entity()
        ledger = self._state_repo.get_ledger(avatar, experiment)
        gate_strategy = resolve_regression_gate_strategy(
            effective_gate_policy.regression_gate_strategy,
        )
        verdict = gate_strategy.evaluate(
            EvaluateRegressionGateParam(
                step=experiment.current_step,
                current_regression_score=None,
                current_effective_questions=0,
                gate_policy=effective_gate_policy,
                ledger=ledger,
            ),
        )
        cfg_path = self._state_repo.experiment_config_path(avatar, experiment)
        if step_state is None:
            return ExperimentStatusDetail.from_entity(
                experiment,
                ledger,
                None,
                core_policy=cfg.core_policy,
                v01_policy=cfg.v01_policy,
                resolved_model_snapshots=cfg.resolved_model_snapshots,
                experiment_config_path=cfg_path,
                regression_verdict=verdict,
            )
        wdir = self._snapshot_repo.step_workspace_dir(
            avatar, experiment, step_state.step, candidate_id=step_state.selected_candidate_id,
        )
        catalog = self._dataset_repo.get_dataset(avatar, experiment)
        return ExperimentStatusDetail.from_entity(
            experiment,
            ledger,
            step_state,
            core_policy=cfg.core_policy,
            v01_policy=cfg.v01_policy,
            resolved_model_snapshots=cfg.resolved_model_snapshots,
            experiment_config_path=cfg_path,
            workspace_dir=wdir,
            sandbox_resolver=lambda tok: resolve_v01_sandbox_dirs(
                self._snapshot_repo, avatar, experiment, step_state, tok,
            ),
            max_as_of_resolver=lambda tok: resolve_token_max_as_of(
                catalog, step_state, tok,
            ),
            regression_verdict=verdict,
        )

    def _init_experiment_sync(
        self,
        avatar: ResolvedAvatarIndex,
        dataset: DatasetIndex,
        param: InitExperimentParam,
    ) -> ExperimentStatusDetail:
        catalog = self._dataset_repo.get_dataset(avatar, dataset)
        if catalog is None:
            raise LookupError(f"冻结数据集不存在：{dataset.get_dataset_index()}")

        overrides: dict[str, object] = {}
        if param.skill_version is not None:
            overrides["skill_version"] = param.skill_version
        if param.warmup_end_step is not None:
            overrides["warmup_end_step"] = param.warmup_end_step
        if param.max_step is not None:
            overrides["max_step"] = param.max_step
        if param.core_policy is not None:
            overrides["core_policy"] = (
                param.core_policy.to_override_dict()
                if isinstance(param.core_policy, CoreGatePolicyOverrideSpec)
                else param.core_policy.model_dump(mode="json")
            )
        if param.v01_policy is not None:
            overrides["v01_policy"] = (
                param.v01_policy.to_override_dict()
                if isinstance(param.v01_policy, V01StrategyPolicyOverrideSpec)
                else param.v01_policy.model_dump(mode="json")
            )

        resolved_cfg = resolve_v01_experiment_config(
            overrides=overrides or None,
            default_config_path=self._default_config_path,
            model_profiles_path=self._model_profiles_path,
        )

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
            strategy_config=resolved_cfg.v01_policy.to_entity().to_config_dict(),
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
        param: InitExperimentParam,
    ) -> ExperimentStatusDetail:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._init_experiment_sync, resolved, dataset, param)

    def _get_status_sync(
        self, avatar: ResolvedAvatarIndex, experiment: ExperimentIndex,
    ) -> ExperimentStatusDetail | None:
        exp = self._state_repo.get_experiment(avatar, experiment)
        if exp is None:
            return None
        sstate = self._state_repo.get_step_state(avatar, exp, exp.current_step)
        return self._build_status_detail(avatar, exp, sstate)

    async def get_experiment_status(
        self, avatar: AvatarIndex, experiment: ExperimentIndex,
    ) -> ExperimentStatusDetail | None:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._get_status_sync, resolved, experiment)

    def _prepare_step_sync(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        param: PrepareStepParam,
    ) -> ExperimentStatusDetail:
        exp = self._state_repo.get_experiment(avatar, experiment)
        if exp is None:
            raise LookupError(f"训练实验不存在：{experiment.get_experiment_index()}")
        if exp.status.is_terminal():
            raise InvalidStateTransitionError(f"实验已处于终态（{exp.status.value}），无法开步")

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
        parent_gen = exp.active_generation_id
        cand_gen = _next_generation_id(parent_gen)
        resolved_cfg = self._resolve_effective_config(avatar, exp)
        policy = resolved_cfg.core_policy.to_entity()
        v01_policy = resolved_cfg.v01_policy.to_entity()
        is_warmup = exp.is_warmup_step(exp.current_step)

        # 1. 按候选演化策略初始化 B1 草稿沙箱并签发 B1 令牌（支持 v0.1.1 多路只读提炼 + 单架构师）
        evo_strategy = resolve_candidate_evolution_strategy(
            v01_policy.candidate_evolution_strategy,
        )
        tokens: dict[str, ShardTokenEntity] = {}
        parent_ref: GenerationIndex | None = _GenRef(parent_gen) if parent_gen else None
        candidate_ids_list: list[str] = []

        if (
            v01_policy.candidate_evolution_strategy
            == CandidateEvolutionStrategyCode.MULTI_EXTRACTOR_SINGLE_ARCHITECT
        ):
            self._snapshot_repo.prepare_workspace(
                avatar,
                exp,
                exp.current_step,
                parent_ref,
                skill_version=exp.skill_version,
                candidate_id="main",
            )
            candidate_ids_list.append("main")
            ext_branches = evo_strategy.plan_branches(
                PlanCandidateBranchesParam(
                    stage="B1_EXTRACTOR",
                    candidate_parallel_k=v01_policy.candidate_parallel_k,
                    trainer_model_profile=v01_policy.trainer_model_profile,
                    extractor_model_profiles=v01_policy.extractor_model_profiles,
                    repairer_model_profiles=v01_policy.repairer_model_profiles,
                    consolidator_model_profile=v01_policy.consolidator_model_profile,
                    eval_model_profiles=v01_policy.eval_model_profiles,
                ),
            )
            used_ext_peers: list[str] = []
            for br in ext_branches:
                shard_id = br.operator
                actual_prof, req_prof, fb_reason = resolve_model_with_circuit_breaker(
                    exp,
                    v01_policy,
                    br.model_profile,
                    now=now,
                    peer_profiles=tuple(used_ext_peers),
                    seed=f"{exp.experiment_id}:{exp.current_step}:{shard_id}",
                )
                used_ext_peers.append(actual_prof)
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
                    pass_index=1,
                    model_profile=actual_prof,
                    requested_model_profile=req_prof,
                    fallback_reason=fb_reason,
                    repair_operator=br.operator,
                )
        else:
            b1_branches = evo_strategy.plan_branches(
                PlanCandidateBranchesParam(
                    stage="B1",
                    candidate_parallel_k=v01_policy.candidate_parallel_k,
                    trainer_model_profile=v01_policy.trainer_model_profile,
                    extractor_model_profiles=v01_policy.extractor_model_profiles,
                    repairer_model_profiles=v01_policy.repairer_model_profiles,
                    consolidator_model_profile=v01_policy.consolidator_model_profile,
                    eval_model_profiles=v01_policy.eval_model_profiles,
                ),
            )
            for br in b1_branches:
                self._snapshot_repo.prepare_workspace(
                    avatar,
                    exp,
                    exp.current_step,
                    parent_ref,
                    skill_version=exp.skill_version,
                    candidate_id=br.candidate_id,
                )
                candidate_ids_list.append(br.candidate_id)
                shard_id = "train" if br.candidate_id == "main" else f"train_{br.candidate_id}"
                actual_prof, req_prof, fb_reason = resolve_model_with_circuit_breaker(
                    exp,
                    v01_policy,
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

        # 2. 轨道 A：非热身步按评测执行策略签发 A1 前向盲测令牌（支持多遍/多模型与熔断自动兜底）
        if is_warmup:
            track_a = TrackAStatus.SKIPPED_WARMUP
        else:
            samples_map = self._dataset_repo.get_eval_samples_by_seqs(
                avatar, exp, list(step_entity.seqs),
            )
            step_coords = tuple(
                s.coord
                for seq_no in step_entity.seqs
                for s in samples_map.get(seq_no, [])
            )
            if not step_coords:
                track_a = TrackAStatus.DONE
            else:
                eval_strategy = resolve_eval_execution_strategy(
                    v01_policy.eval_execution_strategy,
                )
                pass_plans = eval_strategy.plan_initial_passes(
                    PlanInitialEvalPassesParam(
                        coords=step_coords,
                        eval_model_profiles=v01_policy.eval_model_profiles,
                        eval_repeat_k=v01_policy.eval_repeat_k,
                    ),
                )
                fwd_gen = parent_gen or "v0000"
                pass_peers: list[str] = []
                for plan in pass_plans:
                    actual_prof, req_prof, fb_reason = resolve_model_with_circuit_breaker(
                        exp,
                        v01_policy,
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
    ) -> ExperimentStatusDetail:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._prepare_step_sync, resolved, experiment, param)

    def _report_violation_sync(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        token: DispatchTokenIndex,
        param: ReportViolationParam,
    ) -> ViolationResolutionDetail:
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

        # 清理可能被污染的产物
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
            return ViolationResolutionDetail(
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
        )
        step_state.tokens[new_tok_str] = new_tok
        updated = self._state_repo.commit_step_state(
            avatar, exp, step_state, expected_revision=param.expected_revision,
        )
        r_dir, w_dir = resolve_v01_sandbox_dirs(
            self._snapshot_repo, avatar, updated, step_state, new_tok,
        )
        catalog = self._dataset_repo.get_dataset(avatar, updated)
        return ViolationResolutionDetail(
            action=ViolationAction.RETRY_SHARD,
            experiment_status=updated.status,
            revision=updated.revision,
            replacement_token=ActiveTokenInfo.from_entity(
                new_tok,
                allowed_read_dir=r_dir,
                allowed_write_dir=w_dir,
                max_as_of=resolve_token_max_as_of(catalog, step_state, new_tok),
            ),
            reason=f"分片 {orig.shard_id} 首次越界已核销重签 attempt={new_tok.attempt}",
        )

    async def report_subagent_violation(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        token: DispatchTokenIndex,
        param: ReportViolationParam,
    ) -> ViolationResolutionDetail:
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
    ) -> QuotaFallbackRebindDetail:
        """在确认真额度/限流报错后熔断原模型档案并按兜底策略无缝重签替补令牌（不计入越界重试次数）。"""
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
        v01_policy = resolved_cfg.v01_policy.to_entity()

        failed_profile = orig.model_profile
        if failed_profile:
            if v01_policy.quota_cooldown_minutes <= 0:
                exp.exhausted_profiles[failed_profile] = "permanent"
            else:
                exp.exhausted_profiles[failed_profile] = (
                    now + timedelta(minutes=v01_policy.quota_cooldown_minutes)
                ).isoformat()

        # 识别同分片/同题兄弟遍次正在使用的模型档案，以尽量保持异构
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
        fb_strategy = resolve_quota_fallback_strategy(v01_policy.quota_fallback_strategy)
        fb_res = fb_strategy.resolve_fallback(
            ResolveQuotaFallbackParam(
                requested_model_profile=failed_profile,
                fallback_model_profiles=v01_policy.fallback_model_profiles,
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
        )
        step_state.tokens[new_tok_str] = new_tok
        updated = self._state_repo.commit_step_state(
            avatar, exp, step_state, expected_revision=param.expected_revision,
        )
        r_dir, w_dir = resolve_v01_sandbox_dirs(
            self._snapshot_repo, avatar, updated, step_state, new_tok,
        )
        catalog = self._dataset_repo.get_dataset(avatar, updated)
        return QuotaFallbackRebindDetail(
            rebound=True,
            requested_model_profile=new_tok.requested_model_profile,
            actual_model_profile=new_tok.model_profile,
            replacement_token=ActiveTokenInfo.from_entity(
                new_tok,
                allowed_read_dir=r_dir,
                allowed_write_dir=w_dir,
                max_as_of=resolve_token_max_as_of(catalog, step_state, new_tok),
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
    ) -> QuotaFallbackRebindDetail:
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
        """在某步晋升后将当步题目合入累积回归池，并回写引用节点与最新得分供后续反查。"""
        catalog = self._dataset_repo.get_dataset(avatar, exp)
        if catalog is None:
            return
        step_entity = catalog.get_step(step_state.step)
        if step_entity is None:
            return
        samples_map = self._dataset_repo.get_eval_samples_by_seqs(
            avatar, exp, list(step_entity.seqs),
        )
        # 汇总当步已封存答卷中的 cited_refs（优先回归答卷，其次前向答卷）
        preds_reg = self._eval_repo.load_predictions_map(
            avatar, exp, step_state.step, EvalTrack.REGRESSION,
            candidate_id=step_state.selected_candidate_id,
        )
        preds_fwd = self._eval_repo.load_predictions_map(
            avatar, exp, step_state.step, EvalTrack.FORWARD,
        )

        pool = self._eval_repo.get_regression_pool(avatar, exp)
        # 同步更新老题在本次回归中的最新得分、得分来源轨道与引用节点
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

    def _evaluate_step_gate_sync(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        param: EvaluateStepGateParam,
    ) -> StepGateDecisionDetail:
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
            return StepGateDecisionDetail.from_entity(gate, exp, ledger)

        step_state = self._state_repo.get_step_state(avatar, exp, exp.current_step)
        if step_state is None:
            raise InvalidStateTransitionError("当前步尚未调用 prepare_step 初始化")

        resolved_cfg = self._resolve_effective_config(avatar, exp)
        policy = resolved_cfg.core_policy.to_entity()
        v01_policy = resolved_cfg.v01_policy.to_entity()
        is_warmup = exp.is_warmup_step(step_state.step)

        # ---- 阶段分支 A：正在等待 S1 整理或整理等价验收 ----
        if step_state.sub_phase == StepSubPhase.CONSOLIDATING:
            gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.WAIT_CONSOLIDATION,
                generation_id=exp.active_generation_id,
                forward_score=None,
                forward_effective_questions=0,
                regression_score=None,
                regression_effective_questions=0,
                reason="S1 周期睡眠整理尚在进行中，请先完成整理提交",
                decided_at=now,
            )
            return StepGateDecisionDetail.from_entity(gate, exp, ledger)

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
                return StepGateDecisionDetail.from_entity(gate, exp, ledger)

            # 整理验收分片全部判完：对比整理前（题池 last_score）与整理后得分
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

            c_gate = resolve_consolidation_gate_strategy(
                v01_policy.consolidation_gate_strategy,
            )
            c_verdict = c_gate.evaluate_consolidation(
                EvaluateConsolidationGateParam(
                    before_scores=before_scores,
                    after_scores=after_scores,
                    max_new_misses=v01_policy.consolidation_max_new_misses,
                ),
            )
            target_gen = _GenRef(step_state.candidate_generation_id)
            if c_verdict.accepted:
                promoted_dir = self._snapshot_repo.promote_candidate(
                    avatar,
                    exp,
                    step_state.step,
                    target_gen,
                    candidate_id="consolidate",
                    replace_existing=True,
                )
            else:
                self._snapshot_repo.cleanup_candidate(
                    avatar, exp, step_state.step, target_gen, candidate_id="consolidate",
                )
                promoted_dir = self._snapshot_repo.generation_skill_dir(avatar, exp, target_gen)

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
            updated_exp = self._state_repo.commit_step_state(
                avatar, exp, step_state, expected_revision=param.expected_revision,
            )
            # 读取本步已写入的晋升账本作为最终返回口径，并附上整理验收说明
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
            return StepGateDecisionDetail.from_entity(
                final_gate, updated_exp, ledger, promoted_skill_dir=promoted_dir,
            )

        # ---- 阶段分支 B：正在等待 R1 错题回补或回补双候选验证 ----
        if step_state.sub_phase == StepSubPhase.REPAIRING:
            gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.WAIT_REPAIR,
                generation_id=exp.active_generation_id,
                forward_score=None,
                forward_effective_questions=0,
                regression_score=None,
                regression_effective_questions=0,
                reason="R1 错题回补子代理尚在执行中",
                decided_at=now,
            )
            return StepGateDecisionDetail.from_entity(gate, exp, ledger)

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
                    reason="R1 双候选复测（REPAIR_VERIFY）尚在进行中",
                    decided_at=now,
                )
                return StepGateDecisionDetail.from_entity(gate, exp, ledger)

            # 双路/单路回补复测全部收齐：执行帕累托择优并清理落选沙箱
            _, orig_reg_agg = collect_track_scores_by_coord(
                self._eval_repo, avatar, exp, step_state, EvalTrack.REGRESSION,
                candidate_id=step_state.selected_candidate_id,
            )
            target_verify_coords = set(step_state.repair_failed_coords) | set(
                step_state.repair_anchor_coords,
            )
            orig_vals = [orig_reg_agg[c] for c in target_verify_coords if c in orig_reg_agg]
            baseline_verify = (sum(orig_vals) / len(orig_vals)) if orig_vals else None

            repair_cands = [
                cid for cid in step_state.candidate_ids if cid != step_state.selected_candidate_id
            ]
            scorecards: list[CandidateScorecard] = []
            for r_cid in repair_cands:
                _, r_agg = collect_track_scores_by_coord(
                    self._eval_repo, avatar, exp, step_state, EvalTrack.REPAIR_VERIFY,
                    candidate_id=r_cid,
                )
                if not r_agg:
                    continue
                v_mean = sum(r_agg.values()) / len(r_agg)
                a_vals = [r_agg[c] for c in step_state.repair_anchor_coords if c in r_agg]
                a_mean = (sum(a_vals) / len(a_vals)) if a_vals else v_mean
                c_dir = Path(
                    self._snapshot_repo.candidate_skill_dir(
                        avatar, exp, step_state.step, _GenRef(step_state.candidate_generation_id),
                        candidate_id=r_cid,
                    ),
                )
                scorecards.append(
                    CandidateScorecard(
                        candidate_id=r_cid,
                        verify_score=v_mean,
                        anchor_score=a_mean,
                        markdown_chars=measure_skill_markdown_chars(c_dir),
                    ),
                )
            winner = select_pareto_winner(scorecards, baseline_score=baseline_verify)
            winning_cid = winner.candidate_id if winner is not None else step_state.selected_candidate_id
            for cid in step_state.candidate_ids:
                if cid != winning_cid:
                    self._snapshot_repo.cleanup_candidate(
                        avatar, exp, step_state.step, _GenRef(step_state.candidate_generation_id),
                        candidate_id=cid,
                    )
            step_state.selected_candidate_id = winning_cid
            step_state.sub_phase = StepSubPhase.NORMAL

        # ---- 阶段分支 C：热身步直接晋升 ----
        if is_warmup:
            if step_state.track_b_status != TrackBStatus.WARMUP_READY:
                gate = StepGateDecisionEntity(
                    step=step_state.step,
                    decision=GateDecisionKind.WAIT_PENDING,
                    generation_id=None,
                    forward_score=None,
                    forward_effective_questions=0,
                    regression_score=None,
                    regression_effective_questions=0,
                    reason="热身步 B1 尚未提交候选快照",
                    decided_at=now,
                )
                return StepGateDecisionDetail.from_entity(gate, exp, ledger)

            promoted_dir = self._snapshot_repo.promote_candidate(
                avatar, exp, step_state.step, _GenRef(step_state.candidate_generation_id),
                candidate_id=step_state.selected_candidate_id,
            )
            self._merge_step_into_pool(avatar, exp, step_state, {}, {})
            exp.active_generation_id = step_state.candidate_generation_id
            if step_state.step >= exp.max_step:
                exp.status = ExperimentStatus.COMPLETED
            else:
                exp.current_step = step_state.step + 1
                exp.status = (
                    ExperimentStatus.WARMUP
                    if exp.is_warmup_step(exp.current_step)
                    else ExperimentStatus.RUNNING
                )
            updated_exp = self._state_repo.commit_step_state(
                avatar, exp, step_state, expected_revision=param.expected_revision,
            )
            gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.PROMOTE_WARMUP,
                generation_id=step_state.candidate_generation_id,
                forward_score=None,
                forward_effective_questions=0,
                regression_score=None,
                regression_effective_questions=0,
                reason=None,
                decided_at=now,
            )
            self._state_repo.record_gate_decision(avatar, updated_exp, gate)
            return StepGateDecisionDetail.from_entity(
                gate, updated_exp, ledger.with_appended(gate), promoted_skill_dir=promoted_dir,
            )

        # ---- 阶段分支 D：常规双轨步（含单轨短路、R1 触发、门禁裁决与 S1 周期触发）----
        a_done = step_state.track_a_status == TrackAStatus.DONE
        b_done = step_state.track_b_status == TrackBStatus.DONE

        if not a_done and not b_done:
            gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.WAIT_PENDING,
                generation_id=None,
                forward_score=None,
                forward_effective_questions=0,
                regression_score=None,
                regression_effective_questions=0,
                reason="轨道 A 与轨道 B 均尚未完结",
                decided_at=now,
            )
            return StepGateDecisionDetail.from_entity(gate, exp, ledger)

        fwd_agg: dict[QuestionCoord, float] = {}
        if a_done:
            _, fwd_agg = collect_track_scores_by_coord(
                self._eval_repo, avatar, exp, step_state, EvalTrack.FORWARD,
            )
        fwd_mean = (sum(fwd_agg.values()) / len(fwd_agg)) if fwd_agg else None
        fwd_eff = len(fwd_agg)

        # 若 B 轨完结，先汇总当前选定候选的回归得分（若刚完成 R1 择优且胜出，合并其复测得分）
        reg_agg: dict[QuestionCoord, float] = {}
        if b_done:
            _, reg_agg = collect_track_scores_by_coord(
                self._eval_repo, avatar, exp, step_state, EvalTrack.REGRESSION,
                candidate_id="main",
            )
            if step_state.selected_candidate_id != "main":
                _, rv_agg = collect_track_scores_by_coord(
                    self._eval_repo, avatar, exp, step_state, EvalTrack.REPAIR_VERIFY,
                    candidate_id=step_state.selected_candidate_id,
                )
                reg_agg = {**reg_agg, **rv_agg}
        reg_mean = (sum(reg_agg.values()) / len(reg_agg)) if reg_agg else None
        reg_eff = len(reg_agg)

        # 若 B 轨已完结且尚未触发过 R1，先按回补策略判断是否触发 R1 错题回补
        if b_done and not step_state.repair_attempted and reg_agg:
            repair_strategy = resolve_repair_feedback_strategy(
                v01_policy.repair_feedback_strategy,
            )
            r_plan = repair_strategy.plan_repair(
                PlanRepairParam(
                    question_scores=reg_agg,
                    repair_trigger_score=v01_policy.repair_trigger_score,
                    repair_max_failed_questions=v01_policy.repair_max_failed_questions,
                    repair_anchor_count=v01_policy.repair_anchor_count,
                ),
            )
            if r_plan.should_repair:
                step_state.repair_attempted = True
                step_state.sub_phase = StepSubPhase.REPAIRING
                step_state.repair_failed_coords = r_plan.failed_coords
                step_state.repair_anchor_coords = r_plan.anchor_coords

                evo_strategy = resolve_candidate_evolution_strategy(
                    v01_policy.candidate_evolution_strategy,
                )
                r_branches = evo_strategy.plan_branches(
                    PlanCandidateBranchesParam(
                        stage="R1",
                        candidate_parallel_k=v01_policy.candidate_parallel_k,
                        trainer_model_profile=v01_policy.trainer_model_profile,
                        extractor_model_profiles=v01_policy.extractor_model_profiles,
                        repairer_model_profiles=v01_policy.repairer_model_profiles,
                        consolidator_model_profile=v01_policy.consolidator_model_profile,
                        eval_model_profiles=v01_policy.eval_model_profiles,
                    ),
                )
                base_cand_dir = self._snapshot_repo.candidate_skill_dir(
                    avatar, exp, step_state.step, _GenRef(step_state.candidate_generation_id),
                    candidate_id=step_state.selected_candidate_id,
                )
                new_cids = list(step_state.candidate_ids)
                repair_keys = tuple(dict.fromkeys((*r_plan.failed_coords, *r_plan.anchor_coords)))
                used_r_peers: list[str] = []
                for br in r_branches:
                    self._snapshot_repo.prepare_workspace(
                        avatar,
                        exp,
                        step_state.step,
                        None,
                        skill_version=exp.skill_version,
                        candidate_id=br.candidate_id,
                        source_skill_dir=base_cand_dir,
                    )
                    if br.candidate_id not in new_cids:
                        new_cids.append(br.candidate_id)
                    sid = f"repair_{br.candidate_id}"
                    actual_prof, req_prof, fb_reason = resolve_model_with_circuit_breaker(
                        exp,
                        v01_policy,
                        br.model_profile,
                        now=now,
                        peer_profiles=tuple(used_r_peers),
                        seed=f"{exp.experiment_id}:{step_state.step}:{sid}",
                    )
                    used_r_peers.append(actual_prof)
                    t_str = ShardTokenEntity.mint_token(
                        WorkerRole.R1_REPAIRER, step_state.step, sid, 1,
                    )
                    step_state.tokens[t_str] = ShardTokenEntity(
                        token=t_str,
                        role=WorkerRole.R1_REPAIRER,
                        shard_id=sid,
                        attempt=1,
                        status=TokenStatus.ISSUED,
                        keys=repair_keys,
                        target_generation_id=step_state.candidate_generation_id,
                        issued_at=now,
                        candidate_id=br.candidate_id,
                        pass_index=1,
                        model_profile=actual_prof,
                        requested_model_profile=req_prof,
                        fallback_reason=fb_reason,
                        repair_operator=br.operator,
                    )
                step_state.candidate_ids = tuple(new_cids)
                updated_exp = self._state_repo.commit_step_state(
                    avatar, exp, step_state, expected_revision=param.expected_revision,
                )
                gate = StepGateDecisionEntity(
                    step=step_state.step,
                    decision=GateDecisionKind.WAIT_REPAIR,
                    generation_id=None,
                    forward_score=fwd_mean,
                    forward_effective_questions=fwd_eff,
                    regression_score=reg_mean,
                    regression_effective_questions=reg_eff,
                    reason=r_plan.reason,
                    decided_at=now,
                )
                return StepGateDecisionDetail.from_entity(gate, updated_exp, ledger)

        # 单轨短路预检：前向连败熔断
        if a_done:
            proj_streak = ledger.projected_forward_failures(policy, fwd_mean, fwd_eff)
            if proj_streak >= policy.max_forward_fail_streak:
                reason = (
                    f"前向未见新题连续 {proj_streak} 步低于合格线 {policy.forward_pass_score:.2f}"
                    f"（当步均分={fwd_mean:.4f}），触发前向连败熔断"
                )
                exp.status = ExperimentStatus.FAILED_FORWARD_STREAK
                exp.failure_reason = reason
                updated_exp = self._state_repo.commit_step_state(
                    avatar, exp, step_state, expected_revision=param.expected_revision,
                )
                gate = StepGateDecisionEntity(
                    step=step_state.step,
                    decision=GateDecisionKind.HALT_FORWARD_STREAK,
                    generation_id=None,
                    forward_score=fwd_mean,
                    forward_effective_questions=fwd_eff,
                    regression_score=reg_mean if b_done else None,
                    regression_effective_questions=reg_eff if b_done else 0,
                    reason=reason,
                    decided_at=now,
                )
                self._state_repo.record_gate_decision(avatar, updated_exp, gate)
                return StepGateDecisionDetail.from_entity(
                    gate, updated_exp, ledger.with_appended(gate),
                )

        # 单轨短路预检：历史回归退化熔断
        reg_verdict = None
        if b_done:
            gate_strategy = resolve_regression_gate_strategy(policy.regression_gate_strategy)
            reg_verdict = gate_strategy.evaluate(
                EvaluateRegressionGateParam(
                    step=step_state.step,
                    current_regression_score=reg_mean,
                    current_effective_questions=reg_eff,
                    gate_policy=policy,
                    ledger=ledger,
                ),
            )
            if reg_verdict.should_halt:
                reason = reg_verdict.halt_reason or "历史回归未达门禁标准，触发回归熔断"
                exp.status = ExperimentStatus.FAILED_REGRESSION
                exp.failure_reason = reason
                updated_exp = self._state_repo.commit_step_state(
                    avatar, exp, step_state, expected_revision=param.expected_revision,
                )
                gate = StepGateDecisionEntity(
                    step=step_state.step,
                    decision=GateDecisionKind.HALT_REGRESSION,
                    generation_id=None,
                    forward_score=fwd_mean if a_done else None,
                    forward_effective_questions=fwd_eff if a_done else 0,
                    regression_score=reg_mean,
                    regression_effective_questions=reg_eff,
                    reason=reason,
                    decided_at=now,
                )
                self._state_repo.record_gate_decision(avatar, updated_exp, gate)
                return StepGateDecisionDetail.from_entity(
                    gate, updated_exp, ledger.with_appended(gate), regression_verdict=reg_verdict,
                )

        if not (a_done and b_done):
            gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.WAIT_OTHER_TRACK,
                generation_id=None,
                forward_score=fwd_mean if a_done else None,
                forward_effective_questions=fwd_eff if a_done else 0,
                regression_score=reg_mean if b_done else None,
                regression_effective_questions=reg_eff if b_done else 0,
                reason="已完结单轨预检通过，等待另一轨判分完成",
                decided_at=now,
            )
            return StepGateDecisionDetail.from_entity(
                gate, exp, ledger, regression_verdict=reg_verdict,
            )

        # ---- 双轨达标：正式晋升候选版本并合入回归题池 ----
        promoted_dir = self._snapshot_repo.promote_candidate(
            avatar, exp, step_state.step, _GenRef(step_state.candidate_generation_id),
            candidate_id=step_state.selected_candidate_id,
        )
        self._merge_step_into_pool(avatar, exp, step_state, reg_agg, fwd_agg)
        exp.active_generation_id = step_state.candidate_generation_id

        gate = StepGateDecisionEntity(
            step=step_state.step,
            decision=GateDecisionKind.PROMOTE,
            generation_id=step_state.candidate_generation_id,
            forward_score=fwd_mean,
            forward_effective_questions=fwd_eff,
            regression_score=reg_mean,
            regression_effective_questions=reg_eff,
            reason=None,
            decided_at=now,
        )
        self._state_repo.record_gate_decision(avatar, exp, gate)
        new_ledger = ledger.with_appended(gate)

        # ---- 晋升后检查整理触发策略：是否触发 S1 周期睡眠整理 ----
        if not step_state.consolidation_attempted:
            c_trigger = resolve_consolidation_trigger_strategy(
                v01_policy.consolidation_trigger_strategy,
            )
            md_chars = measure_skill_markdown_chars(Path(promoted_dir))
            t_dec = c_trigger.should_trigger(
                CheckConsolidationTriggerParam(
                    step=step_state.step,
                    markdown_chars=md_chars,
                    sleep_interval_steps=v01_policy.sleep_interval_steps,
                    size_chars_threshold=v01_policy.consolidation_size_chars_threshold,
                ),
            )
            if t_dec.should_consolidate:
                step_state.consolidation_attempted = True
                step_state.sub_phase = StepSubPhase.CONSOLIDATING
                self._snapshot_repo.prepare_workspace(
                    avatar,
                    exp,
                    step_state.step,
                    None,
                    skill_version=exp.skill_version,
                    candidate_id="consolidate",
                    source_skill_dir=promoted_dir,
                )
                # 严格优先从已实测回归（last_score_source == "regression"）的老题中预估验收样本，避免学前分错配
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
                sample_cap = min(v01_policy.consolidation_verify_sample_size, len(verify_candidates))
                verify_refs = verify_candidates[-sample_cap:] if sample_cap > 0 else []
                step_state.consolidation_verify_coords = tuple(r.coord for r in verify_refs)
                actual_prof, req_prof, fb_reason = resolve_model_with_circuit_breaker(
                    exp,
                    v01_policy,
                    v01_policy.consolidator_model_profile,
                    now=now,
                    seed=f"{exp.experiment_id}:{step_state.step}:consolidate",
                )
                t_str = ShardTokenEntity.mint_token(
                    WorkerRole.S1_CONSOLIDATOR, step_state.step, "consolidate", 1,
                )
                step_state.tokens[t_str] = ShardTokenEntity(
                    token=t_str,
                    role=WorkerRole.S1_CONSOLIDATOR,
                    shard_id="consolidate",
                    attempt=1,
                    status=TokenStatus.ISSUED,
                    keys=(),
                    target_generation_id=step_state.candidate_generation_id,
                    issued_at=now,
                    candidate_id="consolidate",
                    pass_index=1,
                    model_profile=actual_prof,
                    requested_model_profile=req_prof,
                    fallback_reason=fb_reason,
                    repair_operator="consolidate",
                )
                updated_exp = self._state_repo.commit_step_state(
                    avatar, exp, step_state, expected_revision=param.expected_revision,
                )
                wait_gate = StepGateDecisionEntity(
                    step=step_state.step,
                    decision=GateDecisionKind.WAIT_CONSOLIDATION,
                    generation_id=step_state.candidate_generation_id,
                    forward_score=fwd_mean,
                    forward_effective_questions=fwd_eff,
                    regression_score=reg_mean,
                    regression_effective_questions=reg_eff,
                    reason=t_dec.reason,
                    decided_at=now,
                )
                return StepGateDecisionDetail.from_entity(
                    wait_gate,
                    updated_exp,
                    new_ledger,
                    promoted_skill_dir=promoted_dir,
                    regression_verdict=reg_verdict,
                )

        # 无需整理：推进步号或正常完结
        if step_state.step >= exp.max_step:
            exp.status = ExperimentStatus.COMPLETED
        else:
            exp.current_step = step_state.step + 1
            exp.status = (
                ExperimentStatus.WARMUP
                if exp.is_warmup_step(exp.current_step)
                else ExperimentStatus.RUNNING
            )
        updated_exp = self._state_repo.commit_step_state(
            avatar, exp, step_state, expected_revision=param.expected_revision,
        )
        return StepGateDecisionDetail.from_entity(
            gate,
            updated_exp,
            new_ledger,
            promoted_skill_dir=promoted_dir,
            regression_verdict=reg_verdict,
        )

    async def evaluate_step_gate(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        param: EvaluateStepGateParam,
    ) -> StepGateDecisionDetail:
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._evaluate_step_gate_sync, resolved, experiment, param,
        )
