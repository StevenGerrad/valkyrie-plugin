"""注册 `0.1.x` 状态机面向主代理编排器的 5 个零正文管控 MCP 工具。"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Annotated

from mcp.server import MCPServer
from pydantic import Field

from agent.common.index import AvatarIndex, DatasetIndex, DispatchTokenIndex, ExperimentIndex
from agent.training.service.state_machine.v0_1_x.dto.training_control_service_dto import (
    CoreGatePolicySpec,
    EvaluateStepGateParam,
    ExperimentStatusDetail,
    InitExperimentParam,
    NonNegativeInt,
    PositiveInt,
    PrepareStepParam,
    ReportViolationParam,
    SkillVersionText,
    SlugIdentifier,
    StepGateDecisionDetail,
    V01StrategyPolicySpec,
    ViolationResolutionDetail,
)
from agent.training.service.state_machine.v0_1_x.training_control_service import (
    TrainingControlService,
)
from core import log_run

type LocalId = Annotated[int, Field(strict=True, gt=0)]
type TokenText = Annotated[str, Field(min_length=1, max_length=256)]


def register_v01_control_tools(
    server: MCPServer,
    control_service: TrainingControlService,
    *,
    require_avatar: Callable[[int], AvatarIndex],
    make_dataset_id: Callable[[str], DatasetIndex],
    make_experiment_id: Callable[[str], ExperimentIndex],
    make_token_id: Callable[[str], DispatchTokenIndex],
    error_guard: Callable[[], AbstractContextManager[None]],
) -> None:
    """向 MCP Server 注册 `0.1.x` 主代理编排管控工具（5 个）。"""

    @server.tool(
        description=(
            "【主代理专用 · 0.1.x】在显式指定的冻结数据集与驱动 Skill 版本（v0.1.Z）上创建新实验。"
            "超参按 core_policy（跨版本核心分片/门禁/抽样）与 v01_policy（0.1.x 节点策略）两组结构化传入，均带合理默认值。"
        ),
    )
    async def init_experiment(
        avatar_id: LocalId,
        dataset_id: SlugIdentifier,
        experiment_id: SlugIdentifier,
        skill_version: SkillVersionText = "v0.1.0",
        warmup_end_step: NonNegativeInt = 1,
        max_step: PositiveInt | None = None,
        core_policy: CoreGatePolicySpec | None = None,
        v01_policy: V01StrategyPolicySpec | None = None,
    ) -> ExperimentStatusDetail:
        """创建新的 `0.1.x` 滚动训练实验并返回初始状态与乐观锁 revision。"""
        with log_run(), error_guard():
            param = InitExperimentParam(
                experiment_id=experiment_id,
                skill_version=skill_version,
                warmup_end_step=warmup_end_step,
                max_step=max_step,
                core_policy=core_policy or CoreGatePolicySpec(),
                v01_policy=v01_policy or V01StrategyPolicySpec(),
            )
            return await control_service.init_experiment(
                require_avatar(avatar_id), make_dataset_id(dataset_id), param,
            )

    @server.tool(
        description=(
            "【主代理专用 · 0.1.x】只读查询实验全局状态、账本统计、当前步子阶段及所有待派发活跃令牌元数据。"
        ),
    )
    async def get_experiment_status(
        avatar_id: LocalId,
        experiment_id: SlugIdentifier,
    ) -> ExperimentStatusDetail | None:
        """读取 `0.1.x` 实验全局状态与当前步活跃令牌列表。"""
        with log_run(), error_guard():
            return await control_service.get_experiment_status(
                require_avatar(avatar_id), make_experiment_id(experiment_id),
            )

    @server.tool(
        description=(
            "【主代理专用 · 0.1.x】幂等初始化当前训练步草稿沙箱，并按策略签发轨道 A 前向盲测令牌与轨道 B 训练令牌。"
        ),
    )
    async def prepare_step(
        avatar_id: LocalId,
        experiment_id: SlugIdentifier,
        expected_revision: PositiveInt,
    ) -> ExperimentStatusDetail:
        """幂等开步并返回初始活跃令牌。"""
        with log_run(), error_guard():
            return await control_service.prepare_step(
                require_avatar(avatar_id),
                make_experiment_id(experiment_id),
                PrepareStepParam(expected_revision=expected_revision),
            )

    @server.tool(
        description=(
            "【主代理专用 · 0.1.x】核销越界违规子代理令牌并清理污染产物；单分片首次越界重签替换令牌，二次越界熔断实验。"
        ),
    )
    async def report_subagent_violation(
        avatar_id: LocalId,
        experiment_id: SlugIdentifier,
        dispatch_token: TokenText,
        expected_revision: PositiveInt,
        violation_reason: Annotated[str, Field(min_length=1, max_length=2000)],
    ) -> ViolationResolutionDetail:
        """上报越界违规并执行确定性重签或熔断处置。"""
        with log_run(), error_guard():
            return await control_service.report_subagent_violation(
                require_avatar(avatar_id),
                make_experiment_id(experiment_id),
                make_token_id(dispatch_token),
                ReportViolationParam(
                    expected_revision=expected_revision,
                    violation_reason=violation_reason,
                ),
            )

    @server.tool(
        description=(
            "【主代理专用 · 0.1.x】执行单步独立持久化门禁裁决（含单轨短路、R1 双路回补触发与帕累托择优、正式晋升与 S1 周期整理验收）。"
        ),
    )
    async def evaluate_step_gate(
        avatar_id: LocalId,
        experiment_id: SlugIdentifier,
        expected_revision: PositiveInt,
    ) -> StepGateDecisionDetail:
        """执行 `0.1.x` 单步门禁裁决与阶段流转。"""
        with log_run(), error_guard():
            return await control_service.evaluate_step_gate(
                require_avatar(avatar_id),
                make_experiment_id(experiment_id),
                EvaluateStepGateParam(expected_revision=expected_revision),
            )
