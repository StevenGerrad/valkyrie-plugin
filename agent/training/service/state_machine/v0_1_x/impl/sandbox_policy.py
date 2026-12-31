"""定义 `0.1.x` 七角色与多候选沙箱路径解析策略及轻量共享辅助函数。"""

from __future__ import annotations

from datetime import datetime, timezone

from agent.common.index import QuestionCoord, ResolvedAvatarIndex
from agent.training.entity.experiment_entity import (
    ExperimentEntity,
    ShardTokenEntity,
    StepStateEntity,
    WorkerRole,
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
    """按固定上限切分有序题目坐标元组。"""
    size = max(1, chunk_size)
    return [coords[i : i + size] for i in range(0, len(coords), size)]


def resolve_v01_sandbox_dirs(
    snapshot_repo: GenerationSnapshotRepository,
    avatar: ResolvedAvatarIndex,
    experiment: ExperimentEntity,
    step_state: StepStateEntity,
    token: ShardTokenEntity,
) -> tuple[str | None, str | None]:
    """按 `0.1.x` 七类角色槽位与候选标识实时解析 `(allowed_read_dir, allowed_write_dir)`。

    :param snapshot_repo: 数字人代际版本快照仓储。
    :param avatar: 已核验数字人身份索引。
    :param experiment: 实验主实体。
    :param step_state: 当前步状态实体。
    :param token: 派工令牌实体。
    :returns: `(唯一只读目录或 None, 唯一可写目录或 None)`。
    """
    if token.role in (WorkerRole.A2_FORWARD_JUDGE, WorkerRole.B3_REGRESSION_JUDGE):
        return None, None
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
