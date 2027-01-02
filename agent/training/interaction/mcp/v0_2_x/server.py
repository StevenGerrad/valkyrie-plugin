"""装配 `0.2.x` 数字人滚动训练状态机独立 MCP 服务（`valkyrie-training-v0-2`，支持 `--mode all|control|worker`）。"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from agent.common.errors import AgentError
from agent.dataset.storage.impl.local_file.frozen_dataset_repository_impl import (
    LocalFrozenDatasetRepository,
)
from agent.dataset.storage.impl.local_file.scenario_background_repository_impl import (
    LocalScenarioBackgroundRepository,
)
from agent.training.interaction.mcp.v0_2_x.control_tools import (
    register_v02_control_tools,
)
from agent.training.interaction.mcp.v0_2_x.worker_tools import (
    register_v02_worker_tools,
)
from agent.training.service.state_machine.v0_2_x.impl import (
    STATE_MACHINE_VERSION,
    TrainingControlServiceImpl,
    TrainingWorkerServiceImpl,
)
from agent.training.service.state_machine.v0_2_x.training_control_service import (
    TrainingControlService,
)
from agent.training.service.state_machine.v0_2_x.training_worker_service import (
    TrainingWorkerService,
)
from agent.training.storage.impl.local_file.evaluation_shard_repository_impl import (
    LocalEvaluationShardRepository,
)
from agent.training.storage.impl.local_file.experiment_state_repository_impl import (
    LocalExperimentStateRepository,
)
from agent.training.storage.impl.local_file.generation_snapshot_repository_impl import (
    LocalGenerationSnapshotRepository,
)
from core import configure_logging
from ingestion.service.avatar_read.impl.avatar_read_service_impl import (
    AvatarReadServiceImpl,
)
from ingestion.storage.impl.local_file.avatar_repository_impl import (
    LocalAvatarRepository,
)

logger = logging.getLogger("agent.training.interaction.mcp.v0_2_x")
type ServerMode = Literal["all", "control", "worker"]


@dataclass(frozen=True)
class _AvatarId:
    """将工具入参数字人 ID 适配为 `AvatarIndex`。"""

    value: int

    def get_avatar_index(self) -> int:
        return self.value


@dataclass(frozen=True)
class _DatasetId:
    """将工具入参数据集 ID 适配为 `DatasetIndex`。"""

    value: str

    def get_dataset_index(self) -> str:
        return self.value


@dataclass(frozen=True)
class _ExperimentId:
    """将工具入参实验 ID 适配为 `ExperimentIndex`。"""

    value: str

    def get_experiment_index(self) -> str:
        return self.value


@dataclass(frozen=True)
class _TokenId:
    """将工具入参派工令牌适配为 `DispatchTokenIndex`。"""

    value: str

    def get_dispatch_token_index(self) -> str:
        return self.value


class _BgProbeAdapter:
    """仅向 Worker 提供轻量 `has_background` 布尔探测，避免状态机 MCP 耦合行情服务。"""

    def __init__(self, bg_repo: LocalScenarioBackgroundRepository) -> None:
        self._bg_repo = bg_repo

    def has_background(self, avatar: object, bvid: str, cid: str) -> bool:
        return self._bg_repo.has_background(avatar, bvid, cid)  # type: ignore[arg-type]


@contextmanager
def _training_tool_errors() -> Iterator[None]:
    """将训练领域异常与参数校验错误统一转换为 MCP `ToolError`。"""
    try:
        yield
    except (LookupError, AgentError, ValueError, FileExistsError, OSError) as exc:
        raise ToolError(str(exc)) from exc


def create_server(
    control_service: TrainingControlService,
    worker_service: TrainingWorkerService,
    *,
    avatar_scope: int | None = None,
    mode: ServerMode = "all",
) -> MCPServer:
    """按指定模式创建 `valkyrie-training-v0-2` MCP 服务端实例。

    :param control_service: `0.2.x` 主代理管控服务。
    :param worker_service: `0.2.x` 隔离子代理工作者服务。
    :param avatar_scope: 可选单数字人绑定范围。
    :param mode: 工具暴露模式：`all`（7+9=16 工具）、`control`（仅 7 主代理工具）或 `worker`（仅 9 子代理工具）。
    :returns: 待运行的 MCP 服务端实例。
    """
    server = MCPServer("valkyrie-training-v0-2")

    def require_avatar(avatar_id: int) -> _AvatarId:
        if avatar_scope is not None and avatar_id != avatar_scope:
            raise ToolError("数字人超出此训练 MCP 实例的授权范围")
        return _AvatarId(avatar_id)

    if mode in ("all", "control"):
        register_v02_control_tools(
            server,
            control_service,
            require_avatar=require_avatar,
            make_dataset_id=_DatasetId,
            make_experiment_id=_ExperimentId,
            make_token_id=_TokenId,
            error_guard=_training_tool_errors,
        )
    if mode in ("all", "worker"):
        register_v02_worker_tools(
            server,
            worker_service,
            require_avatar=require_avatar,
            make_token_id=_TokenId,
            error_guard=_training_tool_errors,
        )
    return server


def main() -> None:
    """解析命令行参数，装配 `0.2.x` 状态机服务并通过 stdio 启动 `valkyrie-training-v0-2` MCP。"""
    parser = argparse.ArgumentParser(description="Valkyrie 数字人滚动训练 0.2.x 状态机 MCP")
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path.cwd(),
        help="包含 data/avatar.json、dataset/ 与 training/ 的工作区根目录",
    )
    parser.add_argument("--avatar-id", type=int, help="可选：绑定单一数字人整数 ID")
    parser.add_argument(
        "--mode",
        choices=("all", "control", "worker"),
        default="all",
        help="工具暴露范围：all（全量 16 工具）、control（仅主代理 7 工具）或 worker（仅子代理 9 工具）",
    )
    parser.add_argument(
        "--skeleton-dir",
        type=Path,
        default=None,
        help="可选：覆盖冷启动空白数字人骨架目录",
    )
    args = parser.parse_args()
    if args.avatar_id is not None and args.avatar_id <= 0:
        parser.error("--avatar-id 必须是正整数")

    workspace = args.workspace.resolve()
    skill_root = (workspace / "agent" / "training" / "skill").resolve()
    avatars_root = (workspace / "agent" / "training" / "avatars").resolve()
    skeleton_override = args.skeleton_dir.resolve() if args.skeleton_dir is not None else None
    training_root = workspace / "training"

    avatar_service = AvatarReadServiceImpl(LocalAvatarRepository(workspace / "data"))
    dataset_repo = LocalFrozenDatasetRepository(workspace / "dataset")
    state_repo = LocalExperimentStateRepository(training_root)
    eval_repo = LocalEvaluationShardRepository(training_root)
    snapshot_repo = LocalGenerationSnapshotRepository(
        training_root,
        skill_root,
        avatars_root=avatars_root,
        skeleton_dir_override=skeleton_override,
    )
    bg_probe = _BgProbeAdapter(LocalScenarioBackgroundRepository(workspace))

    control_service = TrainingControlServiceImpl(
        avatar_service,
        dataset_repo,
        state_repo,
        eval_repo,
        snapshot_repo,
        skill_root=skill_root,
    )
    worker_service = TrainingWorkerServiceImpl(
        avatar_service,
        dataset_repo,
        state_repo,
        eval_repo,
        snapshot_repo,
        background_service=bg_probe,  # type: ignore[arg-type]
    )

    with configure_logging(workspace / "logs" / "training", logger_name="agent.training"):
        logger.info(
            "启动 valkyrie-training-v0-2 stdio MCP 服务 state_machine=%s mode=%s workspace=%s",
            STATE_MACHINE_VERSION,
            args.mode,
            workspace,
        )
        create_server(
            control_service,
            worker_service,
            avatar_scope=args.avatar_id,
            mode=args.mode,
        ).run(transport="stdio")


if __name__ == "__main__":
    main()
