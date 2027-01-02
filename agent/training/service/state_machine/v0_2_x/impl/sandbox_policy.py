"""定义 `0.2.x` 沙箱路径解析、轻耦合教授蓝图只读授权、精确物理时间锁 `max_as_of` 与宏观步分片切分。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from agent.common.index import QuestionCoord, ResolvedAvatarIndex
from agent.common.time_lock import format_cst_iso
from agent.dataset.entity.dataset_entity import DatasetUnitEntity, FrozenDatasetEntity
from agent.training.entity.experiment_entity import (
    EvalTrack,
    ExperimentEntity,
    ShardTokenEntity,
    StepStateEntity,
    WorkerRole,
    skill_version_dir_parts,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.dto.quota_fallback_strategy_dto import (
    QuotaFallbackStrategyCode,
    ResolveQuotaFallbackParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.impl.quota_fallback_strategy_registry import (
    resolve_quota_fallback_strategy,
)
from agent.training.service.state_machine.v0_2_x.dto.v02_policy_model import (
    V02StrategyPolicyEntity,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.dto.material_mask_strategy_dto import (
    TrainingMaterialMaskStrategyCode,
)
from agent.training.storage.generation_snapshot_repository import (
    GenerationSnapshotRepository,
)


class GenRef:
    """将版本号字符串适配为 `GenerationIndex` 协议的轻量适配器。"""

    def __init__(self, generation_id: str) -> None:
        self._id = generation_id

    def get_generation_index(self) -> str:
        return self._id


def utc_now() -> datetime:
    """生成无微秒的 UTC 当前时间戳。"""
    return datetime.now(timezone.utc).replace(microsecond=0)


def next_generation_id(active_generation_id: str | None) -> str:
    """根据当前正式代际版本号递增生成下一步候选版本号。"""
    if not active_generation_id:
        return "v0001"
    num = int(active_generation_id.lstrip("v"))
    return f"v{num + 1:04d}"


def chunk_coords(
    coords: tuple[QuestionCoord, ...], chunk_size: int,
) -> list[tuple[QuestionCoord, ...]]:
    """按固定上限切分有序题目坐标元组（用于无背景权限的裁判或 V1 探针分片）。"""
    size = max(1, chunk_size)
    return [coords[i : i + size] for i in range(0, len(coords), size)]


def chunk_coords_by_time_bucket(
    coords: tuple[QuestionCoord, ...],
    catalog: FrozenDatasetEntity,
    chunk_size: int,
) -> list[tuple[QuestionCoord, ...]]:
    """按每道题对应的精确发布时刻（东八区 ISO 时间戳）先硬分桶再切分，杜绝同分片跨日穿越泄露。

    :param coords: 待分片的有序题目坐标元组。
    :param catalog: 当前冻结数据集聚合根实体。
    :param chunk_size: 单分片最大题数上限。
    :returns: 严格同秒时间桶隔离的题目坐标分片列表。
    """
    if not coords:
        return []
    size = max(1, chunk_size)
    buckets: dict[str, list[QuestionCoord]] = {}
    for coord in coords:
        item = catalog.get_item_by_seq(coord.seq)
        bucket_key = (
            format_cst_iso(item.published_at)
            if item is not None
            else f"unknown_seq_{coord.seq}"
        )
        buckets.setdefault(bucket_key, []).append(coord)

    chunks: list[tuple[QuestionCoord, ...]] = []
    for bucket_coords in buckets.values():
        tup = tuple(bucket_coords)
        for idx in range(0, len(tup), size):
            chunks.append(tup[idx : idx + size])
    return chunks


def split_units_into_extractor_chunks(
    units: list[DatasetUnitEntity],
    max_chars: int,
) -> list[tuple[int, ...]]:
    """将宏观步内的多期训练资料按字数软上限切分为均衡的 `seq` 分片列表，供 Map-Reduce 并发提炼。

    :param units: 当前步按 `seq` 升序排列的资料单元列表。
    :param max_chars: 单个提炼分片最大场景稿字数上限。
    :returns: 每个分片包含的 `seq` 元组列表（至少返回 1 组）。
    """
    if not units:
        return [()]
    cap = max(2000, max_chars)
    chunks: list[tuple[int, ...]] = []
    cur_seqs: list[int] = []
    cur_chars = 0
    for unit in units:
        u_chars = sum(len(sec.content) for sec in unit.sections)
        if cur_seqs and cur_chars + u_chars > cap:
            chunks.append(tuple(cur_seqs))
            cur_seqs = [unit.seq]
            cur_chars = u_chars
        else:
            cur_seqs.append(unit.seq)
            cur_chars += u_chars
    if cur_seqs:
        chunks.append(tuple(cur_seqs))
    return chunks


def resolve_v02_token_max_as_of(
    catalog: FrozenDatasetEntity | None,
    step_state: StepStateEntity,
    token: ShardTokenEntity,
    v02_policy: V02StrategyPolicyEntity,
) -> str | None:
    """按 `v0.2.x` 角色槽位、评测轨道与脱敏策略计算唯一合法的物理时间锁上限（东八区 ISO 8601）。

    - `A2 / B3 / S1`：零客观背景权限，返回 `None`；
    - `EvalTrack.LEAKAGE_PROBE`（V1 盲测与反事实探针）：零背景权限，返回 `None`；
    - `B1_EXTRACTOR` 在 `entity_and_date_masked` 全脱敏模式下：禁止查具名背景，返回 `None`；
    - `A1 / B2`（含回补复测与整理验收）：严格等于该时间桶分片内题目共同的 `published_at`；
    - `B1_TRAINER`（非全脱敏模式）与 `B1_EXTRACTOR`（非全脱敏模式）：等于当前步 `published_to`；
    - `R1_REPAIRER`：等于回补包关联历史题目的最大 `published_at`（不超过当前步 `published_to`）。
    """
    if catalog is None:
        return None
    if token.role in (
        WorkerRole.A2_FORWARD_JUDGE,
        WorkerRole.B3_REGRESSION_JUDGE,
        WorkerRole.S1_CONSOLIDATOR,
    ):
        return None
    if token.eval_track_override == EvalTrack.LEAKAGE_PROBE:
        return None
    if (
        token.role == WorkerRole.B1_EXTRACTOR
        and v02_policy.training_material_mask_strategy
        == TrainingMaterialMaskStrategyCode.ENTITY_AND_DATE_MASKED
    ):
        return None

    step_entity = catalog.get_step(step_state.step)
    step_ceiling = step_entity.published_to if step_entity is not None else None

    if token.role in (WorkerRole.B1_TRAINER, WorkerRole.B1_EXTRACTOR):
        if (
            v02_policy.training_material_mask_strategy
            == TrainingMaterialMaskStrategyCode.ENTITY_AND_DATE_MASKED
        ):
            return None
        return format_cst_iso(step_ceiling) if step_ceiling is not None else None

    if token.role == WorkerRole.R1_REPAIRER:
        coords = (*step_state.repair_failed_coords, *step_state.repair_anchor_coords)
        dts = [
            it.published_at
            for c in coords
            if (it := catalog.get_item_by_seq(c.seq)) is not None
        ]
        if not dts:
            return format_cst_iso(step_ceiling) if step_ceiling is not None else None
        latest = max(dts)
        if step_ceiling is not None and latest > step_ceiling:
            latest = step_ceiling
        return format_cst_iso(latest)

    if token.role in (WorkerRole.A1_FORWARD_ACTOR, WorkerRole.B2_REGRESSION_ACTOR):
        dts = [
            it.published_at
            for c in token.keys
            if (it := catalog.get_item_by_seq(c.seq)) is not None
        ]
        if not dts:
            return None
        return format_cst_iso(min(dts))

    return None


def resolve_v02_sandbox_dirs(
    snapshot_repo: GenerationSnapshotRepository,
    avatar: ResolvedAvatarIndex,
    experiment: ExperimentEntity,
    step_state: StepStateEntity,
    token: ShardTokenEntity,
) -> tuple[str | None, str | None]:
    """按 `0.2.x` 角色槽位解析 `(allowed_read_dir, allowed_write_dir)`。"""
    if token.role in (WorkerRole.A2_FORWARD_JUDGE, WorkerRole.B3_REGRESSION_JUDGE):
        return None, None
    if token.role == WorkerRole.B1_EXTRACTOR:
        wdir = snapshot_repo.step_workspace_dir(
            avatar, experiment, step_state.step, candidate_id=token.candidate_id,
        )
        return wdir, None
    if token.role in (
        WorkerRole.B1_TRAINER,
        WorkerRole.R1_REPAIRER,
        WorkerRole.S1_CONSOLIDATOR,
    ):
        wdir = snapshot_repo.step_workspace_dir(
            avatar, experiment, step_state.step, candidate_id=token.candidate_id,
        )
        return wdir, wdir
    if token.eval_track_override == EvalTrack.LEAKAGE_PROBE:
        return snapshot_repo.generation_skill_dir(
            avatar, experiment, GenRef(token.target_generation_id),
        ), None
    if token.role == WorkerRole.A1_FORWARD_ACTOR:
        if token.target_generation_id == "v0000":
            if experiment.avatar_blueprint_version:
                return None, None
            return snapshot_repo.skeleton_skill_dir(
                experiment.skill_version,
                avatar=avatar,
                avatar_blueprint_version=experiment.avatar_blueprint_version,
            ), None
        return snapshot_repo.generation_skill_dir(
            avatar, experiment, GenRef(token.target_generation_id),
        ), None
    if token.role == WorkerRole.B2_REGRESSION_ACTOR:
        return snapshot_repo.candidate_skill_dir(
            avatar,
            experiment,
            step_state.step,
            GenRef(token.target_generation_id),
            candidate_id=token.candidate_id,
        ), None
    return None, None


def resolve_v02_extra_read_dirs(
    snapshot_repo: GenerationSnapshotRepository,
    skill_root: Path | None,
    avatar: ResolvedAvatarIndex,
    experiment: ExperimentEntity,
    token: ShardTokenEntity,
) -> list[str]:
    """为 `B1/R1/S1` 角色计算额外的只读目录列表（含通用角色 Skill 目录与博主专属教授蓝图目录）。"""
    dirs: list[str] = []
    if skill_root is not None:
        p_maj, p_min, p_pat = skill_version_dir_parts(experiment.skill_version)
        ver_root = skill_root.resolve() / p_maj / p_min / p_pat
        role_skill_map = {
            WorkerRole.B1_EXTRACTOR: "distill-avatar",
            WorkerRole.B1_TRAINER: "distill-avatar",
            WorkerRole.R1_REPAIRER: "repair-avatar",
            WorkerRole.S1_CONSOLIDATOR: "consolidate-avatar",
        }
        sub = role_skill_map.get(token.role)
        if sub is not None:
            dirs.append((ver_root / sub).as_posix())
    if (
        experiment.avatar_blueprint_version
        and token.role
        in (
            WorkerRole.B1_EXTRACTOR,
            WorkerRole.B1_TRAINER,
            WorkerRole.R1_REPAIRER,
            WorkerRole.S1_CONSOLIDATOR,
        )
    ):
        dirs.append(
            snapshot_repo.avatar_blueprint_dir(avatar, experiment.avatar_blueprint_version),
        )
    return dirs


def resolve_v02_model_with_circuit_breaker(
    experiment: ExperimentEntity,
    v02_policy: V02StrategyPolicyEntity,
    requested_profile: str,
    *,
    now: datetime,
    peer_profiles: tuple[str, ...] = (),
    seed: str = "",
) -> tuple[str, str, str | None]:
    """在签发令牌前检查熔断冷却表；若请求档案尚在冷却期，按兜底策略自动解析健康替补模型。"""
    if not requested_profile:
        return "", "", None
    exhausted = experiment.active_exhausted_profiles(now)
    if requested_profile not in exhausted:
        return requested_profile, requested_profile, None
    if v02_policy.quota_fallback_strategy == QuotaFallbackStrategyCode.FAIL_FAST:
        return requested_profile, requested_profile, None

    fb_strategy = resolve_quota_fallback_strategy(v02_policy.quota_fallback_strategy)
    res = fb_strategy.resolve_fallback(
        ResolveQuotaFallbackParam(
            requested_model_profile=requested_profile,
            fallback_model_profiles=v02_policy.fallback_model_profiles,
            exhausted_profiles=exhausted,
            peer_model_profiles=peer_profiles,
            seed=seed,
        ),
    )
    if res.should_fallback and res.selected_model_profile:
        return (
            res.selected_model_profile,
            requested_profile,
            f"circuit_breaker_active ({res.reason})",
        )
    return requested_profile, requested_profile, None
