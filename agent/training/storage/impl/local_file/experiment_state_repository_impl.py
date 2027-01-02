"""基于本地 `training/` 文件系统的实验状态、单步令牌表与门禁历史账本仓储实现。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from typing import Any

from agent.common.errors import RevisionConflictError
from agent.common.index import (
    DispatchTokenIndex,
    ExperimentIndex,
    QuestionCoord,
    ResolvedAvatarIndex,
)
from agent.training.entity.evaluation_entity import (
    ExperimentLedgerEntity,
    GateDecisionKind,
    StepGateDecisionEntity,
)
from agent.training.entity.experiment_entity import (
    EvalTrack,
    ExperimentEntity,
    ExperimentStatus,
    GatePolicyEntity,
    RegressionGateStrategyCode,
    RegressionSampleSizeStrategyCode,
    ShardTokenEntity,
    StepStateEntity,
    StepSubPhase,
    TokenExecutionContext,
    TokenStatus,
    TrackAStatus,
    TrackBStatus,
    WorkerRole,
)
from agent.training.storage.impl.local_file.training_paths import (
    experiment_dir,
    shared_training_lock,
    step_dir,
)
from core.file import contained_path, read_json, read_jsonc, save

logger = logging.getLogger(__name__)


class LocalExperimentStateRepository:
    """在 `training/<slug>/<experiment_id>/` 下原子持久化无派生冗余的实验主状态、单步令牌表与门禁账本。"""

    def __init__(self, training_root: Path) -> None:
        """绑定本地训练状态根目录（`workspace / "training"`）。

        :param training_root: 一级 `training/` 目录路径。
        """
        #: 已解析的 `training/` 根目录。
        self._training_root = training_root.resolve()
        #: 与同目录其他本地仓储共享的可重入排他写锁。
        self._lock = shared_training_lock(self._training_root)

    @staticmethod
    def _serialize_experiment(entity: ExperimentEntity) -> dict[str, Any]:
        """将实验主实体序列化为无派生冗余的持久化字典。

        :param entity: 实验主实体。
        :returns: JSON 字典。
        """
        pol = entity.gate_policy
        return {
            "schema_version": 1,
            "experiment_id": entity.experiment_id,
            "avatar_id": entity.avatar_id,
            "dataset_id": entity.dataset_id,
            "state_machine_version": entity.state_machine_version,
            "skill_version": entity.skill_version,
            "status": entity.status.value,
            "warmup_end_step": entity.warmup_end_step,
            "max_step": entity.max_step,
            "current_step": entity.current_step,
            "active_generation_id": entity.active_generation_id,
            "failure_reason": entity.failure_reason,
            "gate_policy": {
                "actor_shard_size": pol.actor_shard_size,
                "judge_shard_size": pol.judge_shard_size,
                "regression_sample_size": pol.regression_sample_size,
                "min_effective_questions": pol.min_effective_questions,
                "min_regression_questions": pol.min_regression_questions,
                "regression_drop_warmup_steps": pol.regression_drop_warmup_steps,
                "forward_pass_score": pol.forward_pass_score,
                "max_forward_fail_streak": pol.max_forward_fail_streak,
                "regression_min_score": pol.regression_min_score,
                "regression_max_drop": pol.regression_max_drop,
                "general_window_cap": pol.general_window_cap,
                "regression_gate_strategy": pol.regression_gate_strategy.value,
                "regression_patience": pol.regression_patience,
                "regression_ema_alpha": pol.regression_ema_alpha,
                "regression_z_multiplier": pol.regression_z_multiplier,
                "regression_sigma_floor": pol.regression_sigma_floor,
                "regression_sigma_ceil": pol.regression_sigma_ceil,
                "regression_sample_size_strategy": pol.regression_sample_size_strategy.value,
                "regression_base_sample_size": pol.regression_base_sample_size,
                "regression_log_growth_factor": pol.regression_log_growth_factor,
                "regression_cochran_target_size": pol.regression_cochran_target_size,
            },
            "strategy_config": dict(entity.strategy_config),
            "exhausted_profiles": dict(entity.exhausted_profiles),
            "avatar_blueprint_version": entity.avatar_blueprint_version,
            "revision": entity.revision,
            "created_at": entity.created_at.isoformat(),
            "updated_at": entity.updated_at.isoformat(),
        }

    @staticmethod
    def _deserialize_experiment(raw: dict[str, Any]) -> ExperimentEntity:
        """从持久化字典还原实验主实体（兼容历史 0.0.x 与扁平 0.1.0 落盘格式）。

        :param raw: `experiment.json` 字典。
        :returns: 实验主实体。
        """
        pol = raw["gate_policy"]
        core_keys = {
            "actor_shard_size",
            "judge_shard_size",
            "regression_sample_size",
            "min_effective_questions",
            "min_regression_questions",
            "regression_drop_warmup_steps",
            "forward_pass_score",
            "max_forward_fail_streak",
            "regression_min_score",
            "regression_max_drop",
            "general_window_cap",
            "regression_gate_strategy",
            "regression_patience",
            "regression_ema_alpha",
            "regression_z_multiplier",
            "regression_sigma_floor",
            "regression_sigma_ceil",
            "regression_sample_size_strategy",
            "regression_base_sample_size",
            "regression_log_growth_factor",
            "regression_cochran_target_size",
        }
        # 兼容早期扁平写入在 gate_policy 中的版本专属字段
        legacy_extra = {k: v for k, v in pol.items() if k not in core_keys}
        explicit_extra = raw.get("strategy_config")
        merged_strategy_config: dict[str, Any] = dict(legacy_extra)
        if isinstance(explicit_extra, dict):
            merged_strategy_config.update(explicit_extra)
        return ExperimentEntity(
            experiment_id=str(raw["experiment_id"]),
            avatar_id=int(raw["avatar_id"]),
            dataset_id=str(raw["dataset_id"]),
            state_machine_version=str(raw.get("state_machine_version", "0.0.x")),
            skill_version=str(raw.get("skill_version", "v0.0.1")),
            status=ExperimentStatus(raw["status"]),
            warmup_end_step=int(raw["warmup_end_step"]),
            max_step=int(raw["max_step"]),
            current_step=int(raw["current_step"]),
            active_generation_id=raw.get("active_generation_id"),
            failure_reason=raw.get("failure_reason"),
            gate_policy=GatePolicyEntity(
                actor_shard_size=int(pol["actor_shard_size"]),
                judge_shard_size=int(pol["judge_shard_size"]),
                regression_sample_size=int(pol["regression_sample_size"]),
                min_effective_questions=int(pol["min_effective_questions"]),
                min_regression_questions=int(pol["min_regression_questions"]),
                regression_drop_warmup_steps=int(pol.get("regression_drop_warmup_steps", 2)),
                forward_pass_score=float(pol["forward_pass_score"]),
                max_forward_fail_streak=int(pol["max_forward_fail_streak"]),
                regression_min_score=float(pol["regression_min_score"]),
                regression_max_drop=float(pol["regression_max_drop"]),
                general_window_cap=int(pol.get("general_window_cap", 60)),
                regression_gate_strategy=RegressionGateStrategyCode(
                    pol.get(
                        "regression_gate_strategy",
                        RegressionGateStrategyCode.LEGACY_MAX_DROP.value,
                    ),
                ),
                regression_patience=int(pol.get("regression_patience", 1)),
                regression_ema_alpha=float(pol.get("regression_ema_alpha", 0.30)),
                regression_z_multiplier=float(pol.get("regression_z_multiplier", 1.80)),
                regression_sigma_floor=float(pol.get("regression_sigma_floor", 0.05)),
                regression_sigma_ceil=float(pol.get("regression_sigma_ceil", 0.50)),
                regression_sample_size_strategy=RegressionSampleSizeStrategyCode(
                    pol.get(
                        "regression_sample_size_strategy",
                        RegressionSampleSizeStrategyCode.FIXED_CAP.value,
                    ),
                ),
                regression_base_sample_size=int(
                    pol.get("regression_base_sample_size", int(pol["regression_sample_size"])),
                ),
                regression_log_growth_factor=float(
                    pol.get("regression_log_growth_factor", 6.0),
                ),
                regression_cochran_target_size=int(
                    pol.get("regression_cochran_target_size", 36),
                ),
            ),
            revision=int(raw["revision"]),
            created_at=datetime.fromisoformat(str(raw["created_at"])),
            updated_at=datetime.fromisoformat(str(raw["updated_at"])),
            strategy_config=merged_strategy_config,
            exhausted_profiles={
                str(k): str(v)
                for k, v in (raw.get("exhausted_profiles") or {}).items()
                if str(k)
            },
            avatar_blueprint_version=(
                str(raw["avatar_blueprint_version"])
                if raw.get("avatar_blueprint_version")
                else None
            ),
        )

    @staticmethod
    def _serialize_step_state(entity: StepStateEntity) -> dict[str, Any]:
        """将单步状态实体序列化为无路径与无分片派生列表的纯净字典。

        :param entity: 单步状态实体。
        :returns: JSON 字典。
        """
        tokens_out: dict[str, Any] = {}
        for tok_id, tok in entity.tokens.items():
            tokens_out[tok_id] = {
                "token": tok.token,
                "role": tok.role.value,
                "shard_id": tok.shard_id,
                "attempt": tok.attempt,
                "status": tok.status.value,
                "keys": [{"seq": k.seq, "sample_index": k.sample_index} for k in tok.keys],
                "target_generation_id": tok.target_generation_id,
                "issued_at": tok.issued_at.isoformat(),
                "consumed_at": tok.consumed_at.isoformat() if tok.consumed_at else None,
                "violation_reason": tok.violation_reason,
                "candidate_id": tok.candidate_id,
                "pass_index": tok.pass_index,
                "model_profile": tok.model_profile,
                "requested_model_profile": tok.requested_model_profile or tok.model_profile,
                "fallback_reason": tok.fallback_reason,
                "repair_operator": tok.repair_operator,
                "eval_track_override": (
                    tok.eval_track_override.value if tok.eval_track_override is not None else None
                ),
                "unit_seqs": list(tok.unit_seqs),
            }
        return {
            "step": entity.step,
            "parent_generation_id": entity.parent_generation_id,
            "candidate_generation_id": entity.candidate_generation_id,
            "track_a_status": entity.track_a_status.value,
            "track_b_status": entity.track_b_status.value,
            "tokens": tokens_out,
            "created_at": entity.created_at.isoformat(),
            "sub_phase": entity.sub_phase.value,
            "candidate_ids": list(entity.candidate_ids),
            "selected_candidate_id": entity.selected_candidate_id,
            "repair_attempted": entity.repair_attempted,
            "consolidation_attempted": entity.consolidation_attempted,
            "repair_failed_coords": [
                {"seq": c.seq, "sample_index": c.sample_index} for c in entity.repair_failed_coords
            ],
            "repair_anchor_coords": [
                {"seq": c.seq, "sample_index": c.sample_index} for c in entity.repair_anchor_coords
            ],
            "consolidation_verify_coords": [
                {"seq": c.seq, "sample_index": c.sample_index}
                for c in entity.consolidation_verify_coords
            ],
            "extraction_notes": dict(entity.extraction_notes),
            "leakage_probe_attempted": entity.leakage_probe_attempted,
            "leakage_probe_report": (
                dict(entity.leakage_probe_report)
                if entity.leakage_probe_report is not None
                else None
            ),
        }

    @staticmethod
    def _deserialize_step_state(raw: dict[str, Any]) -> StepStateEntity:
        """从字典还原单步状态实体。

        :param raw: `step_state.json` 字典。
        :returns: 单步状态实体。
        """
        tokens: dict[str, ShardTokenEntity] = {}
        for tok_id, t in raw.get("tokens", {}).items():
            tokens[tok_id] = ShardTokenEntity(
                token=str(t["token"]),
                role=WorkerRole(t["role"]),
                shard_id=str(t["shard_id"]),
                attempt=int(t["attempt"]),
                status=TokenStatus(t["status"]),
                keys=tuple(
                    QuestionCoord(seq=int(k["seq"]), sample_index=int(k["sample_index"]))
                    for k in t.get("keys", [])
                ),
                target_generation_id=str(t["target_generation_id"]),
                issued_at=datetime.fromisoformat(str(t["issued_at"])),
                consumed_at=(
                    datetime.fromisoformat(str(t["consumed_at"]))
                    if t.get("consumed_at")
                    else None
                ),
                violation_reason=t.get("violation_reason"),
                candidate_id=str(t.get("candidate_id", "main")),
                pass_index=int(t.get("pass_index", 1)),
                model_profile=str(t.get("model_profile", "")),
                requested_model_profile=str(
                    t.get("requested_model_profile") or t.get("model_profile", ""),
                ),
                fallback_reason=(
                    str(t["fallback_reason"])
                    if t.get("fallback_reason") is not None
                    else None
                ),
                repair_operator=str(t.get("repair_operator", "")),
                eval_track_override=(
                    EvalTrack(t["eval_track_override"])
                    if t.get("eval_track_override")
                    else None
                ),
                unit_seqs=tuple(int(s) for s in t.get("unit_seqs", [])),
            )
        return StepStateEntity(
            step=int(raw["step"]),
            parent_generation_id=raw.get("parent_generation_id"),
            candidate_generation_id=str(raw["candidate_generation_id"]),
            track_a_status=TrackAStatus(raw["track_a_status"]),
            track_b_status=TrackBStatus(raw["track_b_status"]),
            tokens=tokens,
            created_at=datetime.fromisoformat(str(raw["created_at"])),
            sub_phase=StepSubPhase(raw.get("sub_phase", StepSubPhase.NORMAL.value)),
            candidate_ids=tuple(str(c) for c in raw.get("candidate_ids", ["main"])),
            selected_candidate_id=str(raw.get("selected_candidate_id", "main")),
            repair_attempted=bool(raw.get("repair_attempted", False)),
            consolidation_attempted=bool(raw.get("consolidation_attempted", False)),
            repair_failed_coords=tuple(
                QuestionCoord(seq=int(c["seq"]), sample_index=int(c["sample_index"]))
                for c in raw.get("repair_failed_coords", [])
            ),
            repair_anchor_coords=tuple(
                QuestionCoord(seq=int(c["seq"]), sample_index=int(c["sample_index"]))
                for c in raw.get("repair_anchor_coords", [])
            ),
            consolidation_verify_coords=tuple(
                QuestionCoord(seq=int(c["seq"]), sample_index=int(c["sample_index"]))
                for c in raw.get("consolidation_verify_coords", [])
            ),
            extraction_notes={
                str(k): dict(v)
                for k, v in (raw.get("extraction_notes") or {}).items()
                if isinstance(v, dict)
            },
            leakage_probe_attempted=bool(raw.get("leakage_probe_attempted", False)),
            leakage_probe_report=(
                dict(raw["leakage_probe_report"])
                if isinstance(raw.get("leakage_probe_report"), dict)
                else None
            ),
        )

    @staticmethod
    def _serialize_gate_decision(decision: StepGateDecisionEntity) -> dict[str, Any]:
        """序列化单步门禁裁决凭证实体。

        :param decision: 门禁裁决实体。
        :returns: JSON 字典。
        """
        return {
            "step": decision.step,
            "decision": decision.decision.value,
            "generation_id": decision.generation_id,
            "forward_score": decision.forward_score,
            "forward_effective_questions": decision.forward_effective_questions,
            "regression_score": decision.regression_score,
            "regression_effective_questions": decision.regression_effective_questions,
            "reason": decision.reason,
            "decided_at": decision.decided_at.isoformat(),
        }

    @staticmethod
    def _deserialize_gate_decision(raw: dict[str, Any]) -> StepGateDecisionEntity:
        """从账本单行或门禁文件还原门禁裁决实体。

        :param raw: 门禁记录字典。
        :returns: 门禁裁决实体。
        """
        return StepGateDecisionEntity(
            step=int(raw["step"]),
            decision=GateDecisionKind(str(raw["decision"])),
            generation_id=raw.get("generation_id"),
            forward_score=(
                float(raw["forward_score"])
                if raw.get("forward_score") is not None
                else None
            ),
            forward_effective_questions=int(raw.get("forward_effective_questions", 0)),
            regression_score=(
                float(raw["regression_score"])
                if raw.get("regression_score") is not None
                else None
            ),
            regression_effective_questions=int(raw.get("regression_effective_questions", 0)),
            reason=raw.get("reason"),
            decided_at=datetime.fromisoformat(str(raw["decided_at"])),
        )

    def get_experiment(
        self, avatar: ResolvedAvatarIndex, experiment: ExperimentIndex,
    ) -> ExperimentEntity | None:
        """读取实验主状态实体；不存在时返回 None。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :returns: 实验主实体或 None。
        """
        exp_path = experiment_dir(self._training_root, avatar, experiment) / "experiment.json"
        if not exp_path.exists():
            return None
        try:
            return self._deserialize_experiment(read_json(exp_path))
        except (KeyError, TypeError, ValueError) as exc:
            raise OSError(f"实验状态文件损坏：{exp_path}") from exc

    def create_experiment(
        self,
        avatar: ResolvedAvatarIndex,
        entity: ExperimentEntity,
    ) -> ExperimentEntity:
        """在内部排他锁保护下原子创建新实验主状态。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param entity: 待创建的实验主实体。
        :returns: 持久化后的实验主实体。
        :raises FileExistsError: 实验已存在。
        """
        with self._lock.acquire():
            edir = experiment_dir(self._training_root, avatar, entity)
            exp_path = edir / "experiment.json"
            if exp_path.exists():
                raise FileExistsError(f"训练实验已存在：{entity.experiment_id}")
            entity.revision = 1
            save(exp_path, self._serialize_experiment(entity))
            logger.info(
                "已创建训练实验 experiment_id=%s slug=%s",
                entity.experiment_id,
                avatar.get_avatar_slug(),
            )
            return entity

    def save_experiment(
        self,
        avatar: ResolvedAvatarIndex,
        entity: ExperimentEntity,
        *,
        expected_revision: int,
    ) -> ExperimentEntity:
        """在内部排他锁保护下核对乐观锁版本后递增版本号并原子保存实验主实体。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param entity: 待更新的实验主实体。
        :param expected_revision: 乐观锁前置版本号。
        :returns: `revision` 已递增的实验主实体。
        """
        with self._lock.acquire():
            current = self.get_experiment(avatar, entity)
            if current is None:
                raise LookupError(f"训练实验不存在：{entity.experiment_id}")
            if current.revision != expected_revision:
                raise RevisionConflictError(
                    f"实验状态版本冲突：期望 revision={expected_revision}，当前 revision={current.revision}",
                )
            entity.revision = expected_revision + 1
            entity.updated_at = datetime.now(timezone.utc).replace(microsecond=0)
            exp_path = experiment_dir(self._training_root, avatar, entity) / "experiment.json"
            save(exp_path, self._serialize_experiment(entity))
            return entity

    def get_step_state(
        self, avatar: ResolvedAvatarIndex, experiment: ExperimentIndex, step: int,
    ) -> StepStateEntity | None:
        """读取指定训练步的 `step_state.json`。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :returns: 单步状态实体或 None。
        """
        spath = step_dir(self._training_root, avatar, experiment, step) / "step_state.json"
        if not spath.exists():
            return None
        try:
            return self._deserialize_step_state(read_json(spath))
        except (KeyError, TypeError, ValueError) as exc:
            raise OSError(f"步骤状态文件损坏：{spath}") from exc

    def commit_step_state(
        self,
        avatar: ResolvedAvatarIndex,
        entity: ExperimentEntity,
        step_state: StepStateEntity,
        *,
        expected_revision: int,
    ) -> ExperimentEntity:
        """在同一排他锁临界区内先校验实验乐观锁版本，通过后再原子写入单步状态与实验主状态。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param entity: 实验主实体。
        :param step_state: 单步状态实体。
        :param expected_revision: 乐观锁前置版本号。
        :returns: `revision` 已递增的实验主实体。
        """
        with self._lock.acquire():
            current = self.get_experiment(avatar, entity)
            if current is None:
                raise LookupError(f"训练实验不存在：{entity.experiment_id}")
            if current.revision != expected_revision:
                raise RevisionConflictError(
                    f"实验状态版本冲突：期望 revision={expected_revision}，当前 revision={current.revision}",
                )
            spath = (
                step_dir(self._training_root, avatar, entity, step_state.step)
                / "step_state.json"
            )
            save(spath, self._serialize_step_state(step_state))
            entity.revision = expected_revision + 1
            entity.updated_at = datetime.now(timezone.utc).replace(microsecond=0)
            exp_path = experiment_dir(self._training_root, avatar, entity) / "experiment.json"
            save(exp_path, self._serialize_experiment(entity))
            return entity

    def find_token_context(
        self, avatar: ResolvedAvatarIndex, token: DispatchTokenIndex,
    ) -> TokenExecutionContext | None:
        """在指定数字人的所有实验中反查该一次性令牌所属的执行上下文。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param token: 派工令牌身份索引。
        :returns: 匹配到的上下文或 None。
        """
        tok_str = token.get_dispatch_token_index()
        avatar_troot = contained_path(self._training_root, avatar.get_avatar_slug())
        if not avatar_troot.exists():
            return None
        for edir in sorted(avatar_troot.iterdir()):
            if not edir.is_dir():
                continue
            exp_path = edir / "experiment.json"
            if not exp_path.exists():
                continue
            try:
                exp = self._deserialize_experiment(read_json(exp_path))
                spath = edir / "steps" / f"step_{exp.current_step:04d}" / "step_state.json"
                if not spath.exists():
                    continue
                sstate = self._deserialize_step_state(read_json(spath))
            except (KeyError, TypeError, ValueError, OSError):
                continue
            matched = sstate.tokens.get(tok_str)
            if matched is not None:
                return TokenExecutionContext(experiment=exp, step_state=sstate, token=matched)
        return None

    def get_ledger(
        self, avatar: ResolvedAvatarIndex, experiment: ExperimentIndex,
    ) -> ExperimentLedgerEntity:
        """读取实验已完结各步的 `ledger.jsonl` 并还原为账本实体。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :returns: 历史账本实体。
        """
        ledger_path = experiment_dir(self._training_root, avatar, experiment) / "ledger.jsonl"
        if not ledger_path.exists():
            return ExperimentLedgerEntity()
        entries: list[StepGateDecisionEntity] = []
        try:
            for line in ledger_path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if not stripped:
                    continue
                entries.append(self._deserialize_gate_decision(json.loads(stripped)))
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise OSError(f"实验门禁账本损坏：{ledger_path}") from exc
        return ExperimentLedgerEntity(entries=tuple(entries))

    def record_gate_decision(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        decision: StepGateDecisionEntity,
    ) -> None:
        """保存当步 `gate_decision.json`，并在属于正式账本事件时追加至 `ledger.jsonl`。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param decision: 单步门禁裁决凭证实体。
        """
        with self._lock.acquire():
            edir = experiment_dir(self._training_root, avatar, experiment)
            sdir = step_dir(self._training_root, avatar, experiment, decision.step)
            payload = self._serialize_gate_decision(decision)
            save(sdir / "gate_decision.json", payload)
            if decision.decision.is_ledger_event():
                ledger_path = edir / "ledger.jsonl"
                ledger_path.parent.mkdir(parents=True, exist_ok=True)
                with ledger_path.open("a", encoding="utf-8") as ledger_file:
                    ledger_file.write(json.dumps(payload, ensure_ascii=False) + "\n")

    def experiment_config_path(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
    ) -> str:
        """返回单次实验 `experiment_config.json` 的规范 POSIX 路径字符串。"""
        return (experiment_dir(self._training_root, avatar, experiment) / "experiment_config.json").as_posix()

    def save_experiment_config(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        config_payload: dict[str, Any],
    ) -> str:
        """在排他写锁保护下原子持久化单次实验全量生效配置（`experiment_config.json`）。"""
        with self._lock.acquire():
            cfg_path = experiment_dir(self._training_root, avatar, experiment) / "experiment_config.json"
            save(cfg_path, config_payload)
            return cfg_path.as_posix()

    def get_experiment_config(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
    ) -> dict[str, Any] | None:
        """读取单次实验 `experiment_config.json`（兼容注释 JSONC）；不存在时返回 None。"""
        cfg_path = experiment_dir(self._training_root, avatar, experiment) / "experiment_config.json"
        if not cfg_path.exists():
            return None
        try:
            raw = read_jsonc(cfg_path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise OSError(f"实验配置文件损坏：{cfg_path}（{exc}）") from exc
        if not isinstance(raw, dict):
            raise OSError(f"实验配置文件根节点必须为 JSON 对象：{cfg_path}")
        return raw
