"""实现主代理训练管控服务：双轨分片签发、越界分片核销重试、账本实时算分短路熔断与门禁晋升。"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from agent.common.avatar_guard import require_registered_avatar
from agent.common.errors import (
    InvalidStateTransitionError,
    RevisionConflictError,
    TokenPermissionError,
)
from agent.common.index import (
    AvatarIndex,
    DatasetIndex,
    DispatchTokenIndex,
    ExperimentIndex,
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
    TokenStatus,
    TrackAStatus,
    TrackBStatus,
    ViolationAction,
    WorkerRole,
    parse_skill_version,
)
from agent.training.entity.regression_pool_entity import (
    PoolQuestionRefEntity,
    RegressionPoolEntity,
)
from agent.training.service.strategy.gate.regression_gate.dto.regression_gate_strategy_dto import (
    EvaluateRegressionGateParam,
    RegressionGateVerdictResult,
)
from agent.training.service.strategy.gate.regression_gate.impl.regression_gate_strategy_registry import (
    build_default_regression_gate_strategies,
    index_regression_gate_strategies,
    resolve_regression_gate_strategy,
)
from agent.training.service.strategy.gate.regression_gate.regression_gate_strategy import (
    RegressionGateStrategy,
)
from agent.training.service.state_machine.v0_0_x.sandbox_policy import (
    COLD_START_GENERATION_ID,
    resolve_token_sandbox,
)
from agent.training.service.state_machine.v0_0_x.dto.training_control_service_dto import (
    ActiveTokenInfo,
    EvaluateStepGateParam,
    ExperimentStatusDetail,
    InitExperimentParam,
    PrepareStepParam,
    ReportViolationParam,
    StepGateDecisionDetail,
    ViolationResolutionDetail,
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


@dataclass(frozen=True)
class _GenerationRef:
    """将版本号字符串适配为 `GenerationIndex` 协议。"""

    #: 数字人代际版本号。
    generation_id: str

    def get_generation_index(self) -> str:
        """读取版本号标识。

        :returns: 版本号字符串。
        """
        return self.generation_id


class TrainingControlServiceImpl:
    """基于独立的数据集仓储、实验状态仓储、评测分片仓储与代际快照仓储实现 `0.0.x` 主代理训练管控状态机。"""

    #: 当前实现归属的实验状态机系列版本。
    STATE_MACHINE_VERSION = "0.0.x"
    #: 当前状态机兼容的 `(major, minor)` 驱动 Skill 版本前缀。
    COMPATIBLE_SERIES = (0, 0)

    def __init__(
        self,
        avatar_service: AvatarReadService,
        dataset_repo: FrozenDatasetRepository,
        state_repo: ExperimentStateRepository,
        eval_repo: EvaluationShardRepository,
        snapshot_repo: GenerationSnapshotRepository,
        *,
        regression_gate_strategies: Iterable[RegressionGateStrategy] | None = None,
    ) -> None:
        """注入跨模块数字人只读服务、四类高内聚领域仓储与可插拔回归门禁策略表。

        :param avatar_service: 采集模块提供的数字人登记只读服务。
        :param dataset_repo: 冻结数据集只读仓储。
        :param state_repo: 实验主状态、单步令牌与门禁账本仓储。
        :param eval_repo: 盲测答卷、判分分片与回归题池仓储。
        :param snapshot_repo: 数字人代际版本快照仓储。
        :param regression_gate_strategies: 可选的自定义回归门禁策略集合；为空时加载全部内置策略。
        """
        #: 采集模块数字人只读查询服务。
        self._avatar_service = avatar_service
        #: 冻结数据集只读仓储。
        self._dataset_repo = dataset_repo
        #: 实验状态与账本仓储。
        self._state_repo = state_repo
        #: 评测分片与回归题池仓储。
        self._eval_repo = eval_repo
        #: 数字人代际版本快照仓储。
        self._snapshot_repo = snapshot_repo
        #: 按策略唯一编码索引的训后历史回归门禁策略表。
        self._regression_gate_strategies = (
            index_regression_gate_strategies(regression_gate_strategies)
            if regression_gate_strategies is not None
            else build_default_regression_gate_strategies()
        )

    async def init_experiment(
        self,
        avatar: AvatarIndex,
        dataset: DatasetIndex,
        param: InitExperimentParam,
    ) -> ExperimentStatusDetail:
        """异步核验数字人身份后在显式指定的数据集上创建新实验。

        :param avatar: 数字人身份索引。
        :param dataset: 冻结数据集身份索引。
        :param param: 实验初始化参数。
        :returns: 初始实验状态详情。
        """
        resolved_avatar = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._init_experiment_sync, resolved_avatar, dataset, param,
        )

    async def get_experiment_status(
        self, avatar: AvatarIndex, experiment: ExperimentIndex,
    ) -> ExperimentStatusDetail | None:
        """异步核验数字人身份后查询实验全局状态及当前步双轨进度。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :returns: 实验状态详情或 None。
        """
        resolved_avatar = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._get_experiment_status_sync, resolved_avatar, experiment,
        )

    async def prepare_step(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        param: PrepareStepParam,
    ) -> ExperimentStatusDetail:
        """异步核验数字人身份后准备当前训练步沙箱并签发初始双轨分片令牌。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param param: 开步乐观锁参数。
        :returns: 更新后的实验状态详情。
        """
        resolved_avatar = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._prepare_step_sync, resolved_avatar, experiment, param,
        )

    async def report_subagent_violation(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        token: DispatchTokenIndex,
        param: ReportViolationParam,
    ) -> ViolationResolutionDetail:
        """异步核验数字人身份后处置越界违规子代理：单分片清理重签或二次越界熔断。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param token: 违规子代理所持令牌索引。
        :param param: 乐观锁前置版本与审计原因参数。
        :returns: 违规处置结果。
        """
        resolved_avatar = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._report_violation_sync, resolved_avatar, experiment, token, param,
        )

    async def evaluate_step_gate(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        param: EvaluateStepGateParam,
    ) -> StepGateDecisionDetail:
        """异步核验数字人身份后执行当前步独立门禁裁决。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param param: 门禁乐观锁参数。
        :returns: 门禁裁决详情。
        """
        resolved_avatar = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(
            self._evaluate_step_gate_sync, resolved_avatar, experiment, param,
        )

    def _evaluate_regression_verdict(
        self,
        exp: ExperimentEntity,
        ledger: ExperimentLedgerEntity,
        *,
        step: int,
        reg_score: float | None,
        reg_n: int,
    ) -> RegressionGateVerdictResult:
        """委派实验绑定的可插拔回归门禁策略，对历史账本与当步回归得分执行实时裁决。

        :param exp: 实验主实体。
        :param ledger: 历史门禁账本实体。
        :param step: 待裁决或查询的 1 基训练步号。
        :param reg_score: 当步有效回归均分；仅查询快照或尚未完结时为空。
        :param reg_n: 当步有效回归题数。
        :returns: 门禁策略裁决与实时统计快照。
        """
        strategy = resolve_regression_gate_strategy(
            exp.gate_policy.regression_gate_strategy,
            self._regression_gate_strategies,
        )
        return strategy.evaluate(
            EvaluateRegressionGateParam(
                step=step,
                current_regression_score=reg_score,
                current_effective_questions=reg_n,
                gate_policy=exp.gate_policy,
                ledger=ledger,
            ),
        )

    def _build_status_detail(
        self,
        avatar: ResolvedAvatarIndex,
        exp: ExperimentEntity,
        ledger: ExperimentLedgerEntity,
        step_state: StepStateEntity | None,
    ) -> ExperimentStatusDetail:
        """结合实时沙箱路径解析器将实验实体、账本实体与单步状态组装为输出 DTO。

        :param avatar: 已核验数字人索引。
        :param exp: 实验主实体。
        :param ledger: 门禁历史账本实体。
        :param step_state: 当前步状态实体或 None。
        :returns: 实验状态详情 DTO。
        """
        reg_snapshot = self._evaluate_regression_verdict(
            exp,
            ledger,
            step=exp.current_step,
            reg_score=None,
            reg_n=0,
        )
        if step_state is None:
            return ExperimentStatusDetail.from_entity(
                exp, ledger, regression_verdict=reg_snapshot,
            )
        ws_dir = self._snapshot_repo.step_workspace_dir(avatar, exp, step_state.step)
        return ExperimentStatusDetail.from_entity(
            exp,
            ledger,
            step_state,
            workspace_dir=ws_dir,
            sandbox_resolver=lambda tok: resolve_token_sandbox(
                self._snapshot_repo, avatar, exp, step_state.step, tok,
            ),
            regression_verdict=reg_snapshot,
        )

    def _init_experiment_sync(
        self,
        avatar: ResolvedAvatarIndex,
        dataset: DatasetIndex,
        param: InitExperimentParam,
    ) -> ExperimentStatusDetail:
        """同步校验数据集步数边界并初始化新实验与空回归题池。

        :param avatar: 已核验数字人索引。
        :param dataset: 冻结数据集身份索引。
        :param param: 实验初始化参数。
        :returns: 初始实验状态详情。
        """
        dataset_id = dataset.get_dataset_index()
        catalog = self._dataset_repo.get_dataset(avatar, dataset)
        if catalog is None:
            raise LookupError(f"冻结数据集不存在: {dataset_id}")
        total_steps = catalog.step_count()
        if total_steps < 1:
            raise ValueError(f"冻结数据集 {dataset_id} 不包含任何训练步")
        resolved_max_step = param.max_step if param.max_step is not None else total_steps
        if resolved_max_step > total_steps:
            raise ValueError(
                f"max_step ({resolved_max_step}) 超出数据集总步数 ({total_steps})",
            )
        if param.warmup_end_step > resolved_max_step:
            raise ValueError(
                f"warmup_end_step ({param.warmup_end_step}) 不能大于 max_step ({resolved_max_step})",
            )

        maj, minor, _ = parse_skill_version(param.skill_version)
        if (maj, minor) != self.COMPATIBLE_SERIES:
            raise ValueError(
                f"skill_version ({param.skill_version}) 与当前状态机版本 "
                f"{self.STATE_MACHINE_VERSION} 不兼容",
            )
        skeleton_path = Path(self._snapshot_repo.skeleton_skill_dir(param.skill_version))
        if not skeleton_path.exists():
            raise LookupError(
                f"驱动 Skill 版本 {param.skill_version} 对应的空白骨架目录不存在：{skeleton_path}",
            )

        now = datetime.now(timezone.utc)
        initial_status = (
            ExperimentStatus.WARMUP
            if param.warmup_end_step >= 1
            else ExperimentStatus.RUNNING
        )
        entity = ExperimentEntity(
            experiment_id=param.experiment_id,
            avatar_id=avatar.get_avatar_index(),
            dataset_id=dataset_id,
            state_machine_version=self.STATE_MACHINE_VERSION,
            skill_version=param.skill_version,
            status=initial_status,
            warmup_end_step=param.warmup_end_step,
            max_step=resolved_max_step,
            current_step=1,
            active_generation_id=None,
            failure_reason=None,
            gate_policy=param.gate_policy.to_entity(),
            revision=1,
            created_at=now,
            updated_at=now,
        )
        created = self._state_repo.create_experiment(avatar, entity)
        self._eval_repo.save_regression_pool(
            avatar,
            created,
            RegressionPoolEntity(company_slots={}, general_slots=(), updated_step=0),
        )
        return self._build_status_detail(avatar, created, ExperimentLedgerEntity(), None)

    def _get_experiment_status_sync(
        self, avatar: ResolvedAvatarIndex, experiment: ExperimentIndex,
    ) -> ExperimentStatusDetail | None:
        """同步读取实验主实体、门禁历史账本与当前步状态。

        :param avatar: 已核验数字人索引。
        :param experiment: 实验身份索引。
        :returns: 状态详情或 None。
        """
        exp = self._state_repo.get_experiment(avatar, experiment)
        if exp is None:
            return None
        ledger = self._state_repo.get_ledger(avatar, exp)
        step_state = self._state_repo.get_step_state(avatar, exp, exp.current_step)
        return self._build_status_detail(avatar, exp, ledger, step_state)

    def _prepare_step_sync(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        param: PrepareStepParam,
    ) -> ExperimentStatusDetail:
        """幂等准备当前训练步沙箱并原子提交初始双轨分片令牌。

        :param avatar: 已核验数字人索引。
        :param experiment: 实验身份索引。
        :param param: 开步乐观锁参数。
        :returns: 更新后的实验状态详情。
        """
        exp = self._require_experiment(avatar, experiment)
        if exp.status.is_terminal():
            raise InvalidStateTransitionError(
                f"实验已处于终态 {exp.status}，无法再初始化训练步",
            )
        if exp.revision != param.expected_revision:
            raise RevisionConflictError(
                f"乐观锁版本冲突：期望 {param.expected_revision}，当前为 {exp.revision}",
            )

        ledger = self._state_repo.get_ledger(avatar, exp)
        existing = self._state_repo.get_step_state(avatar, exp, exp.current_step)
        if existing is not None:
            return self._build_status_detail(avatar, exp, ledger, existing)

        catalog = self._dataset_repo.get_dataset(avatar, exp)
        if catalog is None:
            raise LookupError(f"绑定的冻结数据集不存在: {exp.dataset_id}")
        step_meta = catalog.get_step(exp.current_step)
        if step_meta is None:
            raise LookupError(f"冻结数据集中不存在 Step {exp.current_step}")

        parent_gen = exp.active_generation_id
        candidate_gen = f"v{exp.current_step:04d}"
        self._snapshot_repo.prepare_workspace(
            avatar,
            exp,
            exp.current_step,
            _GenerationRef(parent_gen) if parent_gen is not None else None,
            skill_version=exp.skill_version,
        )

        now = datetime.now(timezone.utc)
        tokens: dict[str, ShardTokenEntity] = {}
        b1_tok = ShardTokenEntity(
            token=ShardTokenEntity.mint_token(
                WorkerRole.B1_TRAINER, exp.current_step, "train", 1,
            ),
            role=WorkerRole.B1_TRAINER,
            shard_id="train",
            attempt=1,
            status=TokenStatus.ISSUED,
            keys=(),
            target_generation_id=candidate_gen,
            issued_at=now,
        )
        tokens[b1_tok.token] = b1_tok

        if exp.is_warmup_step(exp.current_step):
            track_a_status = TrackAStatus.SKIPPED_WARMUP
        else:
            samples_by_seq = self._dataset_repo.get_eval_samples_by_seqs(
                avatar, exp, list(step_meta.seqs),
            )
            coords = [
                sample.coord
                for seq in step_meta.seqs
                for sample in samples_by_seq.get(seq, [])
            ]
            if not coords:
                track_a_status = TrackAStatus.DONE
            else:
                tested_gen = parent_gen if parent_gen is not None else COLD_START_GENERATION_ID
                shard_size = exp.gate_policy.actor_shard_size
                for idx, offset in enumerate(range(0, len(coords), shard_size), start=1):
                    shard_id = f"fwd_a_{idx:02d}"
                    chunk = tuple(coords[offset : offset + shard_size])
                    a1_tok = ShardTokenEntity(
                        token=ShardTokenEntity.mint_token(
                            WorkerRole.A1_FORWARD_ACTOR, exp.current_step, shard_id, 1,
                        ),
                        role=WorkerRole.A1_FORWARD_ACTOR,
                        shard_id=shard_id,
                        attempt=1,
                        status=TokenStatus.ISSUED,
                        keys=chunk,
                        target_generation_id=tested_gen,
                        issued_at=now,
                    )
                    tokens[a1_tok.token] = a1_tok
                track_a_status = TrackAStatus.FORWARD_TESTING

        step_state = StepStateEntity(
            step=exp.current_step,
            parent_generation_id=parent_gen,
            candidate_generation_id=candidate_gen,
            track_a_status=track_a_status,
            track_b_status=TrackBStatus.TRAINING,
            tokens=tokens,
            created_at=now,
        )
        saved_exp = self._state_repo.commit_step_state(
            avatar, exp, step_state, expected_revision=param.expected_revision,
        )
        return self._build_status_detail(avatar, saved_exp, ledger, step_state)

    def _report_violation_sync(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        token: DispatchTokenIndex,
        param: ReportViolationParam,
    ) -> ViolationResolutionDetail:
        """校验乐观锁版本后吊销越界令牌、清理脏产物并执行单分片重签或实验熔断。

        :param avatar: 已核验数字人索引。
        :param experiment: 实验身份索引。
        :param token: 违规令牌索引。
        :param param: 乐观锁版本与违规原因参数。
        :returns: 违规处置详情。
        """
        exp = self._require_experiment(avatar, experiment)
        if exp.status.is_terminal():
            raise InvalidStateTransitionError(
                f"实验已处于终态 {exp.status}，无法再处置越界事件",
            )
        if exp.revision != param.expected_revision:
            raise RevisionConflictError(
                f"乐观锁版本冲突：期望 {param.expected_revision}，当前为 {exp.revision}",
            )
        step_state = self._state_repo.get_step_state(avatar, exp, exp.current_step)
        if step_state is None:
            raise InvalidStateTransitionError(f"Step {exp.current_step} 尚未初始化")

        token_id = token.get_dispatch_token_index()
        target = step_state.tokens.get(token_id)
        if target is None:
            raise TokenPermissionError(f"未知的派工令牌: {token_id}")
        if target.status == TokenStatus.REVOKED:
            raise TokenPermissionError(f"派工令牌已被吊销: {token_id}")

        target.status = TokenStatus.REVOKED
        target.violation_reason = param.violation_reason
        self._cleanup_violated_role(avatar, exp, step_state, target)

        now = datetime.now(timezone.utc)
        if target.attempt >= 2:
            self._revoke_remaining_tokens(step_state, "因同批分片二次越界熔断连带作废")
            abort_reason = (
                f"Step {exp.current_step} 分片 {target.shard_id} ({target.role}) "
                f"第 {target.attempt} 次越界触发熔断: {param.violation_reason}"
            )
            exp.status = ExperimentStatus.ABORTED_VIOLATION
            exp.failure_reason = abort_reason
            saved_exp = self._state_repo.commit_step_state(
                avatar, exp, step_state, expected_revision=param.expected_revision,
            )
            return ViolationResolutionDetail(
                action=ViolationAction.ABORTED_EXPERIMENT,
                experiment_status=saved_exp.status,
                revision=saved_exp.revision,
                replacement_token=None,
                reason=abort_reason,
            )

        next_attempt = target.attempt + 1
        replacement = ShardTokenEntity(
            token=ShardTokenEntity.mint_token(
                target.role, exp.current_step, target.shard_id, next_attempt,
            ),
            role=target.role,
            shard_id=target.shard_id,
            attempt=next_attempt,
            status=TokenStatus.ISSUED,
            keys=target.keys,
            target_generation_id=target.target_generation_id,
            issued_at=now,
        )
        step_state.tokens[replacement.token] = replacement
        saved_exp = self._state_repo.commit_step_state(
            avatar, exp, step_state, expected_revision=param.expected_revision,
        )
        r_dir, w_dir = resolve_token_sandbox(
            self._snapshot_repo, avatar, saved_exp, step_state.step, replacement,
        )
        return ViolationResolutionDetail(
            action=ViolationAction.RETRY_SHARD,
            experiment_status=saved_exp.status,
            revision=saved_exp.revision,
            replacement_token=ActiveTokenInfo.from_entity(
                replacement, allowed_read_dir=r_dir, allowed_write_dir=w_dir,
            ),
            reason=param.violation_reason,
        )

    def _cleanup_violated_role(
        self,
        avatar: ResolvedAvatarIndex,
        exp: ExperimentEntity,
        step_state: StepStateEntity,
        target: ShardTokenEntity,
    ) -> None:
        """按越界令牌所属槽位清理污染分片、下游衍生令牌与草稿沙箱。

        :param avatar: 已核验数字人索引。
        :param exp: 实验主实体。
        :param step_state: 当前步状态实体。
        :param target: 被吊销的目标令牌。
        """
        step = exp.current_step
        if target.role == WorkerRole.A1_FORWARD_ACTOR:
            self._eval_repo.delete_prediction_shard(
                avatar, exp, step, EvalTrack.FORWARD, target.shard_id,
            )
            child_prefix = f"{target.shard_id}_j"
            for tok in step_state.tokens.values():
                if (
                    tok.role == WorkerRole.A2_FORWARD_JUDGE
                    and tok.shard_id.startswith(child_prefix)
                ):
                    tok.status = TokenStatus.REVOKED
                    tok.violation_reason = f"上游作答分片 {target.shard_id} 越界重跑作废"
                    self._eval_repo.delete_score_shard(
                        avatar, exp, step, EvalTrack.FORWARD, tok.shard_id,
                    )
            step_state.track_a_status = TrackAStatus.FORWARD_TESTING
        elif target.role == WorkerRole.A2_FORWARD_JUDGE:
            self._eval_repo.delete_score_shard(
                avatar, exp, step, EvalTrack.FORWARD, target.shard_id,
            )
            step_state.track_a_status = (
                TrackAStatus.FORWARD_TESTING
                if step_state.has_issued_tokens(WorkerRole.A1_FORWARD_ACTOR)
                else TrackAStatus.FORWARD_SCORING
            )
        elif target.role == WorkerRole.B1_TRAINER:
            parent_gen = step_state.parent_generation_id
            self._snapshot_repo.prepare_workspace(
                avatar,
                exp,
                step,
                _GenerationRef(parent_gen) if parent_gen is not None else None,
                skill_version=exp.skill_version,
            )
            reg_actor_ids = step_state.active_shard_ids(WorkerRole.B2_REGRESSION_ACTOR)
            reg_judge_ids = step_state.active_shard_ids(WorkerRole.B3_REGRESSION_JUDGE)
            for tok in step_state.tokens.values():
                if tok.role in (WorkerRole.B2_REGRESSION_ACTOR, WorkerRole.B3_REGRESSION_JUDGE):
                    tok.status = TokenStatus.REVOKED
                    tok.violation_reason = "上游 B1 训练越界重跑作废"
            for sid in reg_actor_ids:
                self._eval_repo.delete_prediction_shard(
                    avatar, exp, step, EvalTrack.REGRESSION, sid,
                )
            for sid in reg_judge_ids:
                self._eval_repo.delete_score_shard(
                    avatar, exp, step, EvalTrack.REGRESSION, sid,
                )
            step_state.track_b_status = TrackBStatus.TRAINING
        elif target.role == WorkerRole.B2_REGRESSION_ACTOR:
            self._eval_repo.delete_prediction_shard(
                avatar, exp, step, EvalTrack.REGRESSION, target.shard_id,
            )
            child_prefix = f"{target.shard_id}_j"
            for tok in step_state.tokens.values():
                if (
                    tok.role == WorkerRole.B3_REGRESSION_JUDGE
                    and tok.shard_id.startswith(child_prefix)
                ):
                    tok.status = TokenStatus.REVOKED
                    tok.violation_reason = f"上游回归作答分片 {target.shard_id} 越界重跑作废"
                    self._eval_repo.delete_score_shard(
                        avatar, exp, step, EvalTrack.REGRESSION, tok.shard_id,
                    )
            step_state.track_b_status = TrackBStatus.REGRESSION_TESTING
        elif target.role == WorkerRole.B3_REGRESSION_JUDGE:
            self._eval_repo.delete_score_shard(
                avatar, exp, step, EvalTrack.REGRESSION, target.shard_id,
            )
            step_state.track_b_status = (
                TrackBStatus.REGRESSION_TESTING
                if step_state.has_issued_tokens(WorkerRole.B2_REGRESSION_ACTOR)
                else TrackBStatus.REGRESSION_SCORING
            )

    def _evaluate_step_gate_sync(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        param: EvaluateStepGateParam,
    ) -> StepGateDecisionDetail:
        """基于落盘判分文件与历史账本实体执行单步门禁裁决、单轨短路熔断或候选晋升。

        :param avatar: 已核验数字人索引。
        :param experiment: 实验身份索引。
        :param param: 门禁乐观锁参数。
        :returns: 门禁裁决详情。
        """
        exp = self._require_experiment(avatar, experiment)
        if exp.revision != param.expected_revision:
            raise RevisionConflictError(
                f"乐观锁版本冲突：期望 {param.expected_revision}，当前为 {exp.revision}",
            )
        ledger = self._state_repo.get_ledger(avatar, exp)
        now = datetime.now(timezone.utc)
        if exp.status.is_terminal():
            terminated_gate = StepGateDecisionEntity(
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
            return StepGateDecisionDetail.from_entity(terminated_gate, exp, ledger)

        step_state = self._state_repo.get_step_state(avatar, exp, exp.current_step)
        if step_state is None:
            raise InvalidStateTransitionError(
                f"Step {exp.current_step} 尚未调用 prepare_step 初始化",
            )

        if exp.is_warmup_step(step_state.step):
            return self._evaluate_warmup_gate(avatar, exp, ledger, step_state, param, now)
        return self._evaluate_running_gate(avatar, exp, ledger, step_state, param, now)

    def _evaluate_warmup_gate(
        self,
        avatar: ResolvedAvatarIndex,
        exp: ExperimentEntity,
        ledger: ExperimentLedgerEntity,
        step_state: StepStateEntity,
        param: EvaluateStepGateParam,
        now: datetime,
    ) -> StepGateDecisionDetail:
        """裁决热身步：等待 B1 封存或直接晋升至 generations 并合入回归题池。

        :param avatar: 已核验数字人索引。
        :param exp: 实验主实体。
        :param ledger: 门禁历史账本实体。
        :param step_state: 当前步状态实体。
        :param param: 门禁乐观锁参数。
        :param now: 当前 UTC 时间。
        :returns: 门禁裁决详情。
        """
        if step_state.track_b_status != TrackBStatus.WARMUP_READY:
            wait_gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.WAIT_PENDING,
                generation_id=step_state.candidate_generation_id,
                forward_score=None,
                forward_effective_questions=0,
                regression_score=None,
                regression_effective_questions=0,
                reason="热身步训练子代理 B1 尚未提交候选版本",
                decided_at=now,
            )
            return StepGateDecisionDetail.from_entity(wait_gate, exp, ledger)

        cand_ref = _GenerationRef(step_state.candidate_generation_id)
        promoted_dir = self._snapshot_repo.promote_candidate(
            avatar, exp, step_state.step, cand_ref,
        )
        self._merge_step_into_pool(avatar, exp, step_state.step)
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
        self._state_repo.record_gate_decision(avatar, exp, gate)
        saved_exp = self._state_repo.save_experiment(
            avatar, exp, expected_revision=param.expected_revision,
        )
        return StepGateDecisionDetail.from_entity(
            gate,
            saved_exp,
            ledger.with_appended(gate),
            promoted_skill_dir=promoted_dir,
        )

    def _evaluate_running_gate(
        self,
        avatar: ResolvedAvatarIndex,
        exp: ExperimentEntity,
        ledger: ExperimentLedgerEntity,
        step_state: StepStateEntity,
        param: EvaluateStepGateParam,
        now: datetime,
    ) -> StepGateDecisionDetail:
        """裁决常规双轨步：支持任一轨率先完结时的短路熔断与双轨达标后的正式晋升。

        :param avatar: 已核验数字人索引。
        :param exp: 实验主实体。
        :param ledger: 门禁历史账本实体。
        :param step_state: 当前步状态实体。
        :param param: 门禁乐观锁参数。
        :param now: 当前 UTC 时间。
        :returns: 门禁裁决详情。
        """
        pol = exp.gate_policy
        fwd_done = step_state.track_a_status == TrackAStatus.DONE
        reg_done = step_state.track_b_status == TrackBStatus.DONE

        fwd_score: float | None = None
        fwd_n = 0
        if fwd_done:
            fwd_score, fwd_n = self._compute_track_mean(
                avatar,
                exp,
                step_state.step,
                EvalTrack.FORWARD,
                step_state.active_shard_ids(WorkerRole.A2_FORWARD_JUDGE),
            )
        projected_failures = ledger.projected_forward_failures(pol, fwd_score, fwd_n)

        reg_score: float | None = None
        reg_n = 0
        if reg_done:
            reg_score, reg_n = self._compute_track_mean(
                avatar,
                exp,
                step_state.step,
                EvalTrack.REGRESSION,
                step_state.active_shard_ids(WorkerRole.B3_REGRESSION_JUDGE),
            )

        # 单轨短路 1：委派可插拔回归门禁策略裁决轨道 B 历史回归是否触发熔断
        reg_verdict = self._evaluate_regression_verdict(
            exp,
            ledger,
            step=step_state.step,
            reg_score=reg_score if reg_done else None,
            reg_n=reg_n if reg_done else 0,
        )
        if reg_done and reg_verdict.should_halt:
            reg_halt_reason = (
                reg_verdict.halt_reason
                or f"Step {step_state.step} 触发回归门禁策略 {reg_verdict.strategy_code.value} 熔断"
            )
            self._revoke_remaining_tokens(step_state, "因回归熔断短路停批作废")
            exp.status = ExperimentStatus.FAILED_REGRESSION
            exp.failure_reason = reg_halt_reason
            gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.HALT_REGRESSION,
                generation_id=step_state.candidate_generation_id,
                forward_score=fwd_score,
                forward_effective_questions=fwd_n,
                regression_score=reg_score,
                regression_effective_questions=reg_n,
                reason=reg_halt_reason,
                decided_at=now,
            )
            saved_exp = self._state_repo.commit_step_state(
                avatar, exp, step_state, expected_revision=param.expected_revision,
            )
            self._state_repo.record_gate_decision(avatar, saved_exp, gate)
            return StepGateDecisionDetail.from_entity(
                gate,
                saved_exp,
                ledger.with_appended(gate),
                regression_verdict=reg_verdict,
            )

        # 单轨短路 2：轨道 A 前向未见新题连续失利达到上限，立即停批
        if fwd_done and projected_failures >= pol.max_forward_fail_streak:
            fwd_halt_reason = (
                f"Step {step_state.step} 前向盲测均分 {fwd_score:.4f} "
                f"低于合格线 {pol.forward_pass_score:.4f}，"
                f"连续未达标步数达到上限 {projected_failures}"
            )
            self._revoke_remaining_tokens(step_state, "因前向连败熔断短路停批作废")
            exp.status = ExperimentStatus.FAILED_FORWARD_STREAK
            exp.failure_reason = fwd_halt_reason
            gate = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.HALT_FORWARD_STREAK,
                generation_id=step_state.candidate_generation_id,
                forward_score=fwd_score,
                forward_effective_questions=fwd_n,
                regression_score=reg_score,
                regression_effective_questions=reg_n,
                reason=fwd_halt_reason,
                decided_at=now,
            )
            saved_exp = self._state_repo.commit_step_state(
                avatar, exp, step_state, expected_revision=param.expected_revision,
            )
            self._state_repo.record_gate_decision(avatar, saved_exp, gate)
            return StepGateDecisionDetail.from_entity(
                gate,
                saved_exp,
                ledger.with_appended(gate),
                regression_verdict=reg_verdict,
            )

        if not fwd_done and not reg_done:
            wait_both = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.WAIT_PENDING,
                generation_id=step_state.candidate_generation_id,
                forward_score=None,
                forward_effective_questions=0,
                regression_score=None,
                regression_effective_questions=0,
                reason="轨道 A 与轨道 B 均尚未完成全部判分",
                decided_at=now,
            )
            return StepGateDecisionDetail.from_entity(
                wait_both, exp, ledger, regression_verdict=reg_verdict,
            )

        if not fwd_done or not reg_done:
            pending_name = "轨道 A（前向盲测）" if not fwd_done else "轨道 B（训练与回归）"
            wait_other = StepGateDecisionEntity(
                step=step_state.step,
                decision=GateDecisionKind.WAIT_OTHER_TRACK,
                generation_id=step_state.candidate_generation_id,
                forward_score=fwd_score,
                forward_effective_questions=fwd_n,
                regression_score=reg_score,
                regression_effective_questions=reg_n,
                reason=f"已完成轨预检通过，等待 {pending_name} 完结",
                decided_at=now,
            )
            return StepGateDecisionDetail.from_entity(
                wait_other,
                exp,
                ledger.with_appended(wait_other) if fwd_done else ledger,
                regression_verdict=reg_verdict,
            )

        # 双轨均完结且通过门禁：正式晋升候选版本并更新回归题池
        cand_ref = _GenerationRef(step_state.candidate_generation_id)
        promoted_dir = self._snapshot_repo.promote_candidate(
            avatar, exp, step_state.step, cand_ref,
        )
        self._merge_step_into_pool(avatar, exp, step_state.step)
        exp.active_generation_id = step_state.candidate_generation_id
        if step_state.step >= exp.max_step:
            exp.status = ExperimentStatus.COMPLETED
        else:
            exp.current_step = step_state.step + 1

        gate = StepGateDecisionEntity(
            step=step_state.step,
            decision=GateDecisionKind.PROMOTE,
            generation_id=step_state.candidate_generation_id,
            forward_score=fwd_score,
            forward_effective_questions=fwd_n,
            regression_score=reg_score,
            regression_effective_questions=reg_n,
            reason=None,
            decided_at=now,
        )
        saved_exp = self._state_repo.save_experiment(
            avatar, exp, expected_revision=param.expected_revision,
        )
        self._state_repo.record_gate_decision(avatar, saved_exp, gate)
        return StepGateDecisionDetail.from_entity(
            gate,
            saved_exp,
            ledger.with_appended(gate),
            promoted_skill_dir=promoted_dir,
            regression_verdict=reg_verdict,
        )

    def _compute_track_mean(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        track: EvalTrack,
        shard_ids: list[str],
    ) -> tuple[float | None, int]:
        """读取指定轨道全部有效判分分片并计算剔除噪声题后的算术平均分。

        :param avatar: 已核验数字人索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param track: 评测轨道枚举。
        :param shard_ids: 该轨道有效裁判分片 ID 列表。
        :returns: `(平均分或 None, 有效计分题数)`。
        """
        if not shard_ids:
            return None, 0
        shards = self._eval_repo.list_score_shards(
            avatar, experiment, step, track, shard_ids,
        )
        valid_scores: list[float] = []
        for shard in shards:
            for item in shard.scores:
                val = item.compute_score()
                if val is not None:
                    valid_scores.append(val)
        if not valid_scores:
            return None, 0
        return round(sum(valid_scores) / len(valid_scores), 6), len(valid_scores)

    def _merge_step_into_pool(
        self,
        avatar: ResolvedAvatarIndex,
        exp: ExperimentEntity,
        step: int,
    ) -> None:
        """在指定步正式晋升后将当步全部评测题合入持久化历史累积回归题池。

        :param avatar: 已核验数字人索引。
        :param exp: 实验主实体。
        :param step: 刚晋升的训练步号。
        """
        catalog = self._dataset_repo.get_dataset(avatar, exp)
        if catalog is None:
            return
        step_meta = catalog.get_step(step)
        if step_meta is None:
            return
        samples_by_seq = self._dataset_repo.get_eval_samples_by_seqs(
            avatar, exp, list(step_meta.seqs),
        )
        new_refs = [
            PoolQuestionRefEntity(
                coord=sample.coord,
                step=step,
                topic_key=sample.topic_key,
                published_at=sample.published_at,
                related_topics=sample.related_topics,
            )
            for seq in step_meta.seqs
            for sample in samples_by_seq.get(seq, [])
        ]
        pool = self._eval_repo.get_regression_pool(avatar, exp)
        pool.merge_promoted_step(
            step,
            new_refs,
            general_window_cap=exp.gate_policy.general_window_cap,
        )
        self._eval_repo.save_regression_pool(avatar, exp, pool)

    @staticmethod
    def _revoke_remaining_tokens(step_state: StepStateEntity, reason: str) -> None:
        """在实验熔断停批时作废当前步所有尚未消费的派工令牌。

        :param step_state: 当前步状态实体。
        :param reason: 吊销原因。
        """
        for tok in step_state.tokens.values():
            if tok.status == TokenStatus.ISSUED:
                tok.status = TokenStatus.REVOKED
                tok.violation_reason = reason

    def _require_experiment(
        self, avatar: ResolvedAvatarIndex, experiment: ExperimentIndex,
    ) -> ExperimentEntity:
        """读取指定实验主实体，不存在时抛出 LookupError。

        :param avatar: 已核验数字人索引。
        :param experiment: 实验身份索引。
        :returns: 实验主实体。
        :raises LookupError: 实验不存在。
        """
        exp = self._state_repo.get_experiment(avatar, experiment)
        if exp is None:
            raise LookupError(f"训练实验不存在: {experiment.get_experiment_index()}")
        return exp
