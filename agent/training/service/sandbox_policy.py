"""按子代理角色槽位与目标数字人版本实时解析读写沙箱目录的领域策略。"""

from agent.common.index import ResolvedAvatarIndex
from agent.training.entity.experiment_entity import (
    ExperimentEntity,
    ShardTokenEntity,
    WorkerRole,
)
from agent.training.storage.generation_snapshot_repository import (
    GenerationSnapshotRepository,
)

COLD_START_GENERATION_ID = "v0000"


def resolve_token_sandbox(
    snapshot_repo: GenerationSnapshotRepository,
    avatar: ResolvedAvatarIndex,
    experiment: ExperimentEntity,
    step: int,
    token: ShardTokenEntity,
) -> tuple[str | None, str | None]:
    """根据令牌角色与关联代际实时计算 `(allowed_read_dir, allowed_write_dir)`，避免状态文件持久化宿主机绝对路径。

    :param snapshot_repo: 数字人版本快照仓储。
    :param avatar: 已核验携带 `slug` 的数字人身份索引。
    :param experiment: 实验主实体（用于按 `skill_version` 解析冷启动骨架）。
    :param step: 令牌所属的 1 基训练步号。
    :param token: 分片派工令牌实体。
    :returns: `(唯一只读目录路径或 None, 唯一可写目录路径或 None)`。
    """
    if token.role == WorkerRole.B1_TRAINER:
        ws = snapshot_repo.step_workspace_dir(avatar, experiment, step)
        return ws, ws
    if token.role == WorkerRole.A1_FORWARD_ACTOR:
        if token.target_generation_id == COLD_START_GENERATION_ID:
            return snapshot_repo.skeleton_skill_dir(experiment.skill_version), None
        return snapshot_repo.generation_skill_dir(avatar, experiment, token), None
    if token.role == WorkerRole.B2_REGRESSION_ACTOR:
        return snapshot_repo.candidate_skill_dir(avatar, experiment, step, token), None
    return None, None
