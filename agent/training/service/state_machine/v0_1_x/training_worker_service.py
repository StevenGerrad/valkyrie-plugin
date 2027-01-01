"""定义面向 `0.1.x` 七类上下文隔离子代理槽位的异步工作者服务协议。"""

from typing import Protocol

from agent.common.index import AvatarIndex, DispatchTokenIndex
from agent.training.service.state_machine.v0_1_x.dto.training_worker_service_dto import (
    CandidateCommitResult,
    CommitCandidateParam,
    ConsolidationPacketDetail,
    ExamShardDetail,
    ExtractionNoteSubmitResult,
    GetTrainingInfoParam,
    PredictionSubmitResult,
    RepairPacketDetail,
    ScoreSubmitResult,
    ScoringShardDetail,
    SubmitExtractionNoteParam,
    SubmitPredictionsParam,
    SubmitScoresParam,
    TrainingInfoDetail,
)


class TrainingWorkerService(Protocol):
    """`0.1.x` 七角色（A1/A2/B1/B2/B3/R1/S1）隔离工作者协议，凭一次性令牌提供任务包与提交封存。"""

    async def get_exam_questions(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> ExamShardDetail:
        """供盲测作答子代理（A1/B2）读取本分片脱敏题面。"""
        ...

    async def submit_exam_predictions(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitPredictionsParam,
    ) -> PredictionSubmitResult:
        """供作答子代理（A1/B2）封存分片答卷并派生下游独立裁判令牌。"""
        ...

    async def get_scoring_packet(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> ScoringShardDetail:
        """供独立裁判子代理（A2/B3）读取本分片题面、考生答卷与官方采分点。"""
        ...

    async def submit_exam_scores(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitScoresParam,
    ) -> ScoreSubmitResult:
        """供独立裁判子代理（A2/B3）提交逐采分点判分并触发仲裁补签或轨道推进。"""
        ...

    async def get_training_info(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: GetTrainingInfoParam,
    ) -> TrainingInfoDetail:
        """供训练子代理（B1_EXTRACTOR / B1_TRAINER）读取当步及可选已解锁历史步训练段落、提炼笔记与健康体检单。"""
        ...

    async def submit_extraction_note(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitExtractionNoteParam,
    ) -> ExtractionNoteSubmitResult:
        """供 `B1_EXTRACTOR` 只读提炼子代理提交结构化要点与拆合建议，全员收齐后自动签发 `B1_TRAINER` 架构师令牌。"""
        ...

    async def get_repair_packet(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> RepairPacketDetail:
        """供 R1 错题回补子代理读取已学历史错题、原候选答卷与守门好题约束包。"""
        ...

    async def get_consolidation_packet(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> ConsolidationPacketDetail:
        """供 S1 周期睡眠整理子代理读取隔离整理工作区与当前规则目录摘要。"""
        ...

    async def commit_candidate_generation(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: CommitCandidateParam,
    ) -> CandidateCommitResult:
        """供 B1/R1/S1 写角色封存沙箱候选快照并自动触发下游回归或验收分片。"""
        ...
