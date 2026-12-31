"""装配历史封存版 `0.0.x` 数字人滚动训练状态机独立 MCP 服务（`valkyrie-training-v0-0`）。"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from agent.common.errors import AgentError
from agent.dataset.storage.impl.local_file.frozen_dataset_repository_impl import (
    LocalFrozenDatasetRepository,
)
from agent.dataset.storage.impl.local_file.scenario_background_repository_impl import (
    LocalScenarioBackgroundRepository,
)
from agent.training.service.state_machine.v0_0_x.dto.training_control_service_dto import (
    EvaluateStepGateParam,
    ExperimentStatusDetail,
    GatePolicySpec,
    InitExperimentParam,
    NonNegativeInt,
    PositiveInt,
    PrepareStepParam,
    ReportViolationParam,
    SkillVersionText,
    SlugIdentifier,
    StepGateDecisionDetail,
    ViolationResolutionDetail,
)
from agent.training.service.state_machine.v0_0_x.dto.training_worker_service_dto import (
    CandidateCommitResult,
    CommitCandidateParam,
    ExamShardDetail,
    GetTrainingInfoParam,
    PredictionSubmitResult,
    ProvenancePatchInput,
    QuestionPredictionInput,
    QuestionScoreInput,
    ScoreSubmitResult,
    ScoringShardDetail,
    SubmitPredictionsParam,
    SubmitScoresParam,
    TrainingInfoDetail,
)
from agent.training.service.state_machine.v0_0_x.impl import (
    STATE_MACHINE_VERSION,
    TrainingControlServiceImpl,
    TrainingWorkerServiceImpl,
)
from agent.training.service.state_machine.v0_0_x.training_control_service import (
    TrainingControlService,
)
from agent.training.service.state_machine.v0_0_x.training_worker_service import (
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
from core import configure_logging, log_run
from ingestion.service.avatar_read.impl.avatar_read_service_impl import (
    AvatarReadServiceImpl,
)
from ingestion.storage.impl.local_file.avatar_repository_impl import (
    LocalAvatarRepository,
)

logger = logging.getLogger("agent.training.interaction.mcp.v0_0_x")
type LocalId = Annotated[int, Field(strict=True, gt=0)]
type TokenText = Annotated[str, Field(min_length=1, max_length=256)]
type ServerMode = Literal["all", "control", "worker"]


@dataclass(frozen=True)
class _AvatarId:
    value: int

    def get_avatar_index(self) -> int:
        return self.value


@dataclass(frozen=True)
class _DatasetId:
    value: str

    def get_dataset_index(self) -> str:
        return self.value


@dataclass(frozen=True)
class _ExperimentId:
    value: str

    def get_experiment_index(self) -> str:
        return self.value


@dataclass(frozen=True)
class _TokenId:
    value: str

    def get_dispatch_token_index(self) -> str:
        return self.value


class _BgProbeAdapter:
    """轻量 `has_background` 探测适配器。"""

    def __init__(self, bg_repo: LocalScenarioBackgroundRepository) -> None:
        self._bg_repo = bg_repo

    def has_background(self, avatar: object, bvid: str, cid: str) -> bool:
        return self._bg_repo.has_background(avatar, bvid, cid)  # type: ignore[arg-type]


@contextmanager
def _training_tool_errors() -> Iterator[None]:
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
    """创建 `valkyrie-training-v0-0` 历史封存版 MCP 服务端实例（5 主代理 + 6 子代理共 11 工具）。"""
    server = MCPServer("valkyrie-training-v0-0")

    def require_avatar(avatar_id: int) -> _AvatarId:
        if avatar_scope is not None and avatar_id != avatar_scope:
            raise ToolError("数字人超出此训练 MCP 实例的授权范围")
        return _AvatarId(avatar_id)

    if mode in ("all", "control"):
        @server.tool(
            description="【主代理专用 · 0.0.x 封存版】创建 0.0.x 滚动训练实验并返回初始状态。",
        )
        async def init_experiment(
            avatar_id: LocalId,
            dataset_id: SlugIdentifier,
            experiment_id: SlugIdentifier,
            skill_version: SkillVersionText = "v0.0.5",
            warmup_end_step: NonNegativeInt = 1,
            max_step: PositiveInt | None = None,
            gate_policy: GatePolicySpec | None = None,
        ) -> ExperimentStatusDetail:
            with log_run(), _training_tool_errors():
                return await control_service.init_experiment(
                    require_avatar(avatar_id),
                    _DatasetId(dataset_id),
                    InitExperimentParam(
                        experiment_id=experiment_id,
                        skill_version=skill_version,
                        warmup_end_step=warmup_end_step,
                        max_step=max_step,
                        gate_policy=gate_policy or GatePolicySpec(),
                    ),
                )

        @server.tool(description="【主代理专用 · 0.0.x】只读查询实验全局状态与活跃令牌进度。")
        async def get_experiment_status(
            avatar_id: LocalId, experiment_id: SlugIdentifier,
        ) -> ExperimentStatusDetail | None:
            with log_run(), _training_tool_errors():
                return await control_service.get_experiment_status(
                    require_avatar(avatar_id), _ExperimentId(experiment_id),
                )

        @server.tool(description="【主代理专用 · 0.0.x】幂等初始化当步沙箱并签发初始双轨令牌。")
        async def prepare_step(
            avatar_id: LocalId,
            experiment_id: SlugIdentifier,
            expected_revision: PositiveInt,
        ) -> ExperimentStatusDetail:
            with log_run(), _training_tool_errors():
                return await control_service.prepare_step(
                    require_avatar(avatar_id),
                    _ExperimentId(experiment_id),
                    PrepareStepParam(expected_revision=expected_revision),
                )

        @server.tool(description="【主代理专用 · 0.0.x】上报子代理越界并重签分片或熔断实验。")
        async def report_subagent_violation(
            avatar_id: LocalId,
            experiment_id: SlugIdentifier,
            dispatch_token: TokenText,
            expected_revision: PositiveInt,
            violation_reason: Annotated[str, Field(min_length=1, max_length=2000)],
        ) -> ViolationResolutionDetail:
            with log_run(), _training_tool_errors():
                return await control_service.report_subagent_violation(
                    require_avatar(avatar_id),
                    _ExperimentId(experiment_id),
                    _TokenId(dispatch_token),
                    ReportViolationParam(
                        expected_revision=expected_revision,
                        violation_reason=violation_reason,
                    ),
                )

        @server.tool(description="【主代理专用 · 0.0.x】执行单步独立持久化门禁裁决与晋升。")
        async def evaluate_step_gate(
            avatar_id: LocalId,
            experiment_id: SlugIdentifier,
            expected_revision: PositiveInt,
        ) -> StepGateDecisionDetail:
            with log_run(), _training_tool_errors():
                return await control_service.evaluate_step_gate(
                    require_avatar(avatar_id),
                    _ExperimentId(experiment_id),
                    EvaluateStepGateParam(expected_revision=expected_revision),
                )

    if mode in ("all", "worker"):
        @server.tool(description="【作答子代理 A1/B2 专用 · 0.0.x】读取分片脱敏考题。")
        async def get_exam_questions(
            avatar_id: LocalId, dispatch_token: TokenText,
        ) -> ExamShardDetail:
            with log_run(), _training_tool_errors():
                return await worker_service.get_exam_questions(
                    require_avatar(avatar_id), _TokenId(dispatch_token),
                )

        @server.tool(description="【作答子代理 A1/B2 专用 · 0.0.x】提交分片答卷并派生裁判令牌。")
        async def submit_exam_predictions(
            avatar_id: LocalId,
            dispatch_token: TokenText,
            answers: Annotated[list[QuestionPredictionInput], Field(min_length=1)],
        ) -> PredictionSubmitResult:
            with log_run(), _training_tool_errors():
                return await worker_service.submit_exam_predictions(
                    require_avatar(avatar_id),
                    _TokenId(dispatch_token),
                    SubmitPredictionsParam(answers=answers),
                )

        @server.tool(description="【独立裁判 A2/B3 专用 · 0.0.x】读取分片判分数据包。")
        async def get_scoring_packet(
            avatar_id: LocalId, dispatch_token: TokenText,
        ) -> ScoringShardDetail:
            with log_run(), _training_tool_errors():
                return await worker_service.get_scoring_packet(
                    require_avatar(avatar_id), _TokenId(dispatch_token),
                )

        @server.tool(description="【独立裁判 A2/B3 专用 · 0.0.x】提交分片逐采分点判分结果。")
        async def submit_exam_scores(
            avatar_id: LocalId,
            dispatch_token: TokenText,
            scores: Annotated[list[QuestionScoreInput], Field(min_length=1)],
        ) -> ScoreSubmitResult:
            with log_run(), _training_tool_errors():
                return await worker_service.submit_exam_scores(
                    require_avatar(avatar_id),
                    _TokenId(dispatch_token),
                    SubmitScoresParam(scores=scores),
                )

        @server.tool(description="【训练子代理 B1 专用 · 0.0.x】读取当步及已解锁历史步训练资料。")
        async def get_training_info(
            avatar_id: LocalId,
            dispatch_token: TokenText,
            lookback_steps: list[PositiveInt] | None = None,
        ) -> TrainingInfoDetail:
            with log_run(), _training_tool_errors():
                return await worker_service.get_training_info(
                    require_avatar(avatar_id),
                    _TokenId(dispatch_token),
                    GetTrainingInfoParam(lookback_steps=lookback_steps),
                )

        @server.tool(description="【训练子代理 B1 专用 · 0.0.x】封存候选数字人快照并触发历史回归抽样。")
        async def commit_candidate_generation(
            avatar_id: LocalId,
            dispatch_token: TokenText,
            change_summary: Annotated[str, Field(min_length=1, max_length=4000)],
            provenance_patch: ProvenancePatchInput | None = None,
        ) -> CandidateCommitResult:
            with log_run(), _training_tool_errors():
                return await worker_service.commit_candidate_generation(
                    require_avatar(avatar_id),
                    _TokenId(dispatch_token),
                    CommitCandidateParam(
                        change_summary=change_summary,
                        provenance_patch=provenance_patch,
                    ),
                )

    return server


def main() -> None:
    """解析命令行参数并启动 `valkyrie-training-v0-0` 历史封存版 stdio MCP。"""
    parser = argparse.ArgumentParser(description="Valkyrie 数字人滚动训练 0.0.x 封存版状态机 MCP")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--avatar-id", type=int)
    parser.add_argument("--mode", choices=("all", "control", "worker"), default="all")
    parser.add_argument("--skeleton-dir", type=Path, default=None)
    args = parser.parse_args()
    if args.avatar_id is not None and args.avatar_id <= 0:
        parser.error("--avatar-id 必须是正整数")

    workspace = args.workspace.resolve()
    skill_root = (workspace / "agent" / "training" / "skill").resolve()
    skeleton_override = args.skeleton_dir.resolve() if args.skeleton_dir is not None else None
    training_root = workspace / "training"

    avatar_service = AvatarReadServiceImpl(LocalAvatarRepository(workspace / "data"))
    dataset_repo = LocalFrozenDatasetRepository(workspace / "dataset")
    state_repo = LocalExperimentStateRepository(training_root)
    eval_repo = LocalEvaluationShardRepository(training_root)
    snapshot_repo = LocalGenerationSnapshotRepository(
        training_root, skill_root, skeleton_dir_override=skeleton_override,
    )
    bg_probe = _BgProbeAdapter(LocalScenarioBackgroundRepository(workspace))

    control_service = TrainingControlServiceImpl(
        avatar_service, dataset_repo, state_repo, eval_repo, snapshot_repo,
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
            "启动 valkyrie-training-v0-0 stdio MCP 服务 state_machine=%s mode=%s workspace=%s",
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
