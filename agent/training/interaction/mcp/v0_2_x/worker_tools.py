"""注册 `0.2.x` 状态机面向隔离子代理槽位的 9 个一次性令牌 MCP 工具。"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Annotated

from mcp.server import MCPServer
from pydantic import Field

from agent.common.index import AvatarIndex, DispatchTokenIndex
from agent.training.service.state_machine.v0_1_x.dto.training_worker_service_dto import (
    NonBlankText,
    PositiveInt,
)
from agent.training.service.state_machine.v0_2_x.dto.training_worker_service_dto import (
    CandidateCommitResult,
    CommitCandidateParam,
    ExamShardDetail,
    ExtractionNoteSubmitResult,
    GetTrainingInfoParam,
    PredictionSubmitResult,
    ProvenancePatchInput,
    QuestionPredictionInput,
    QuestionScoreInput,
    ScoreSubmitResult,
    ScoringShardDetail,
    SubmitExtractionNoteParam,
    SubmitPredictionsParam,
    SubmitScoresParam,
    V02ConsolidationPacketDetail,
    V02RepairPacketDetail,
    V02TrainingInfoDetail,
)
from agent.training.service.state_machine.v0_2_x.training_worker_service import (
    TrainingWorkerService,
)
from core import log_run

type LocalId = Annotated[int, Field(strict=True, gt=0)]
type TokenText = Annotated[str, Field(min_length=1, max_length=256)]


def register_v02_worker_tools(
    server: MCPServer,
    worker_service: TrainingWorkerService,
    *,
    require_avatar: Callable[[int], AvatarIndex],
    make_token_id: Callable[[str], DispatchTokenIndex],
    error_guard: Callable[[], AbstractContextManager[None]],
) -> None:
    """向 MCP Server 注册 `0.2.x` 子代理工作者工具（9 个）。"""

    @server.tool(
        description=(
            "【作答/探针子代理 A1/B2/V1 专用 · 0.2.x】凭一次性令牌读取本分片脱敏考题、所属 dataset_id 与唯一合法只读数字人目录。"
        ),
    )
    async def get_exam_questions(
        avatar_id: LocalId,
        dispatch_token: TokenText,
    ) -> ExamShardDetail:
        """读取作答分片脱敏考卷。"""
        with log_run(), error_guard():
            return await worker_service.get_exam_questions(
                require_avatar(avatar_id), make_token_id(dispatch_token),
            )

    @server.tool(
        description=(
            "【作答/探针子代理 A1/B2/V1 专用 · 0.2.x】提交本分片全部题目的结论、推理与 cited_refs，"
            "封存答卷并派生下游独立裁判令牌（V1 防泄露探针分片则直接落盘三维探针报告）。"
        ),
    )
    async def submit_exam_predictions(
        avatar_id: LocalId,
        dispatch_token: TokenText,
        answers: Annotated[list[QuestionPredictionInput], Field(min_length=1)],
    ) -> PredictionSubmitResult:
        """封存分片答卷并派生裁判令牌或结算 V1 探针。"""
        with log_run(), error_guard():
            return await worker_service.submit_exam_predictions(
                require_avatar(avatar_id),
                make_token_id(dispatch_token),
                SubmitPredictionsParam(answers=answers),
            )

    @server.tool(
        description=(
            "【独立裁判 A2/B3 专用 · 0.2.x】凭一次性令牌读取本分片题面、封存考生答卷与官方结构化采分点。"
        ),
    )
    async def get_scoring_packet(
        avatar_id: LocalId,
        dispatch_token: TokenText,
    ) -> ScoringShardDetail:
        """读取分片独立判分数据包。"""
        with log_run(), error_guard():
            return await worker_service.get_scoring_packet(
                require_avatar(avatar_id), make_token_id(dispatch_token),
            )

    @server.tool(
        description=(
            "【独立裁判 A2/B3 专用 · 0.2.x】提交本分片逐题逐采分点裁决结果，核销令牌并在需要时触发 2+1 仲裁补签或推进轨道。"
        ),
    )
    async def submit_exam_scores(
        avatar_id: LocalId,
        dispatch_token: TokenText,
        scores: Annotated[list[QuestionScoreInput], Field(min_length=1)],
    ) -> ScoreSubmitResult:
        """落盘分片判分并触发仲裁或完结推进。"""
        with log_run(), error_guard():
            return await worker_service.submit_exam_scores(
                require_avatar(avatar_id),
                make_token_id(dispatch_token),
                SubmitScoresParam(scores=scores),
            )

    @server.tool(
        description=(
            "【训练子代理 B1_EXTRACTOR / B1_TRAINER 专用 · 0.2.x】凭一次性令牌读取经脱敏策略处理后的分片/当步训练资料、"
            "博主专属教授参考菜单路径（professor_catalog_path）、既有规则摘要、上游多路提炼笔记与 L1/L2/L3 软粒度体检单。"
        ),
    )
    async def get_training_info(
        avatar_id: LocalId,
        dispatch_token: TokenText,
        lookback_steps: list[PositiveInt] | None = None,
    ) -> V02TrainingInfoDetail:
        """读取 B1 已解锁（且按策略脱敏）的训练资料包。"""
        with log_run(), error_guard():
            return await worker_service.get_training_info(
                require_avatar(avatar_id),
                make_token_id(dispatch_token),
                GetTrainingInfoParam(lookback_steps=lookback_steps),
            )

    @server.tool(
        description=(
            "【只读提炼子代理 B1_EXTRACTOR 专用 · 0.2.x】提交本分片脱敏资料提炼出的抽象规律要点、次要因果链与教授菜单挂靠建议"
            "（零写树权限）；全部分片提炼员交齐后自动签发 B1_TRAINER 单架构师令牌。"
        ),
    )
    async def submit_extraction_note(
        avatar_id: LocalId,
        dispatch_token: TokenText,
        summary: Annotated[str, Field(min_length=1, max_length=2000)],
        key_points: Annotated[list[NonBlankText], Field(min_length=1)],
        causal_chains: list[str] = [],
        refactoring_hints: list[str] = [],
    ) -> ExtractionNoteSubmitResult:
        """提交 B1 只读提炼员结构化笔记并检查架构师触发屏障。"""
        with log_run(), error_guard():
            return await worker_service.submit_extraction_note(
                require_avatar(avatar_id),
                make_token_id(dispatch_token),
                SubmitExtractionNoteParam(
                    summary=summary,
                    key_points=key_points,
                    causal_chains=causal_chains,
                    refactoring_hints=refactoring_hints,
                ),
            )

    @server.tool(
        description=(
            "【回补子代理 R1 专用 · 0.2.x】凭一次性令牌读取已学历史错题诊断包、同轨守门好题约束包、"
            "教授参考菜单路径与隔离回补沙箱路径。"
        ),
    )
    async def get_repair_packet(
        avatar_id: LocalId,
        dispatch_token: TokenText,
    ) -> V02RepairPacketDetail:
        """读取 R1 错题回补隔离数据包。"""
        with log_run(), error_guard():
            return await worker_service.get_repair_packet(
                require_avatar(avatar_id), make_token_id(dispatch_token),
            )

    @server.tool(
        description=(
            "【整理子代理 S1 专用 · 0.2.x】凭一次性令牌读取隔离整理工作区、教授参考菜单路径、正文总字符数与既有知识节点摘要。"
        ),
    )
    async def get_consolidation_packet(
        avatar_id: LocalId,
        dispatch_token: TokenText,
    ) -> V02ConsolidationPacketDetail:
        """读取 S1 周期睡眠整理数据包。"""
        with log_run(), error_guard():
            return await worker_service.get_consolidation_packet(
                require_avatar(avatar_id), make_token_id(dispatch_token),
            )

    @server.tool(
        description=(
            "【写角色 B1/R1/S1 专用 · 0.2.x】执行 AntiLeakLinter 静默校验（拦截绝对年份/标的名称/数字指纹）、"
            "服务端溯源日期自动回填、血缘合并并将隔离草稿沙箱原子封存为只读候选快照，派发聚簇回归/验收分片。"
        ),
    )
    async def commit_candidate_generation(
        avatar_id: LocalId,
        dispatch_token: TokenText,
        change_summary: Annotated[str, Field(min_length=1, max_length=4000)],
        provenance_patch: ProvenancePatchInput | None = None,
    ) -> CandidateCommitResult:
        """提交封存候选数字人快照并派发下游聚簇盲测/验收令牌。"""
        with log_run(), error_guard():
            return await worker_service.commit_candidate_generation(
                require_avatar(avatar_id),
                make_token_id(dispatch_token),
                CommitCandidateParam(
                    change_summary=change_summary,
                    provenance_patch=provenance_patch,
                ),
            )
