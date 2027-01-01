"""定义 `0.1.x` 七角色与多候选沙箱路径解析、时间桶无泄露分片切分与物理时间锁 `max_as_of` 计算。"""

from __future__ import annotations

from datetime import datetime, timezone

from agent.common.index import QuestionCoord, ResolvedAvatarIndex
from agent.common.time_lock import format_cst_iso
from agent.dataset.entity.dataset_entity import FrozenDatasetEntity
from agent.training.entity.experiment_entity import (
    ExperimentEntity,
    ShardTokenEntity,
    StepStateEntity,
    WorkerRole,
)
from agent.training.service.state_machine.v0_1_x.dto.v01_policy_model import (
    V01StrategyPolicyEntity,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.dto.quota_fallback_strategy_dto import (
    QuotaFallbackStrategyCode,
    ResolveQuotaFallbackParam,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.impl.quota_fallback_strategy_registry import (
    resolve_quota_fallback_strategy,
)
from agent.training.storage.generation_snapshot_repository import (
    GenerationSnapshotRepository,
)


class GenRef:
    """将版本号字符串适配为 `GenerationIndex` 协议的轻量适配器。"""

    def __init__(self, generation_id: str) -> None:
        """初始化代际版本号索引。"""
        self._id = generation_id

    def get_generation_index(self) -> str:
        """读取代际版本号。"""
        return self._id


def utc_now() -> datetime:
    """生成无微秒的 UTC 当前时间戳。"""
    return datetime.now(timezone.utc).replace(microsecond=0)


def next_generation_id(active_generation_id: str | None) -> str:
    """根据当前正式代际版本号递增生成下一步候选版本号（如 `v0001 -> v0002`）。"""
    if not active_generation_id:
        return "v0001"
    num = int(active_generation_id.lstrip("v"))
    return f"v{num + 1:04d}"


def chunk_coords(
    coords: tuple[QuestionCoord, ...], chunk_size: int,
) -> list[tuple[QuestionCoord, ...]]:
    """按固定上限切分有序题目坐标元组（用于无客观背景权限的裁判分片）。"""
    size = max(1, chunk_size)
    return [coords[i : i + size] for i in range(0, len(coords), size)]


def chunk_coords_by_time_bucket(
    coords: tuple[QuestionCoord, ...],
    catalog: FrozenDatasetEntity,
    chunk_size: int,
) -> list[tuple[QuestionCoord, ...]]:
    """按每道题对应的物理发布时刻（东八区精确时间戳）先分桶再切分，杜绝同分片跨日时间穿越泄露。

    所有落入同一作答分片的题目必然共享完全相同的 `published_at` 时间戳，
    使该作答子代理会话具备唯一且严丝合缝的物理时间锁上限 `max_as_of`。

    :param coords: 待分片的有序题目坐标元组。
    :param catalog: 当前冻结数据集聚合根实体。
    :param chunk_size: 单分片最大题数上限。
    :returns: 按时间桶隔离后的题目坐标分片列表。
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


def resolve_token_max_as_of(
    catalog: FrozenDatasetEntity | None,
    step_state: StepStateEntity,
    token: ShardTokenEntity,
) -> str | None:
    """按角色槽位计算该令牌在 `valkyrie-dataset` 中唯一合法的精确物理时间锁上限（东八区 ISO 8601）。

    - `A2/B3/S1`：零客观背景权限，返回 `None`；
    - `A1/B2`（含回补复测与整理验收）：严格等于该时间桶分片内题目共同的 `published_at`；
    - `B1`：严格等于当前训练步末条资料的 `published_to`；
    - `R1`：严格等于回补包关联历史题目的最大 `published_at`（且不超过当前步 `published_to`）。
    """
    if catalog is None:
        return None
    if token.role in (
        WorkerRole.A2_FORWARD_JUDGE,
        WorkerRole.B3_REGRESSION_JUDGE,
        WorkerRole.S1_CONSOLIDATOR,
    ):
        return None

    step_entity = catalog.get_step(step_state.step)
    step_ceiling = step_entity.published_to if step_entity is not None else None

    if token.role in (WorkerRole.B1_TRAINER, WorkerRole.B1_EXTRACTOR):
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
        # 时间桶分片保证了同分片内所有题目共享相同 published_at；取 min 进一步防御任何意外混装
        return format_cst_iso(min(dts))

    return None


def resolve_v01_sandbox_dirs(
    snapshot_repo: GenerationSnapshotRepository,
    avatar: ResolvedAvatarIndex,
    experiment: ExperimentEntity,
    step_state: StepStateEntity,
    token: ShardTokenEntity,
) -> tuple[str | None, str | None]:
    """按 `0.1.x` 七类角色槽位与候选标识实时解析 `(allowed_read_dir, allowed_write_dir)`。"""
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
    if token.role == WorkerRole.A1_FORWARD_ACTOR:
        if token.target_generation_id == "v0000":
            return snapshot_repo.skeleton_skill_dir(experiment.skill_version), None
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


def resolve_model_with_circuit_breaker(
    experiment: ExperimentEntity,
    v01_policy: V01StrategyPolicyEntity,
    requested_profile: str,
    *,
    now: datetime,
    peer_profiles: tuple[str, ...] = (),
    seed: str = "",
) -> tuple[str, str, str | None]:
    """在签发令牌前检查熔断冷却表；若请求档案尚在冷却期，按兜底策略自动解析健康替补模型。

    :param experiment: 当前实验主实体（含 `exhausted_profiles` 熔断冷却表）。
    :param v01_policy: 当前生效的 `v0.1.x` 策略配置。
    :param requested_profile: 策略原本请求的模型档案编码。
    :param now: 当前 UTC 时间戳。
    :param peer_profiles: 同分片/同题其他并发遍次正在使用的模型档案（用于尽量保持异构）。
    :param seed: 确定性随机种子。
    :returns: `(actual_model_profile, requested_model_profile, fallback_reason)` 三元组。
    """
    if not requested_profile:
        return "", "", None
    exhausted = experiment.active_exhausted_profiles(now)
    if requested_profile not in exhausted:
        return requested_profile, requested_profile, None
    if v01_policy.quota_fallback_strategy == QuotaFallbackStrategyCode.FAIL_FAST:
        return requested_profile, requested_profile, None

    fb_strategy = resolve_quota_fallback_strategy(v01_policy.quota_fallback_strategy)
    res = fb_strategy.resolve_fallback(
        ResolveQuotaFallbackParam(
            requested_model_profile=requested_profile,
            fallback_model_profiles=v01_policy.fallback_model_profiles,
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
