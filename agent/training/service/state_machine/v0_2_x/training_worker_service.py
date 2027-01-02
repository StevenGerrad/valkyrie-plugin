"""定义 `0.2.x` 系列数字人滚动训练子代理工作者服务接口（`Protocol`）。"""

from __future__ import annotations

from typing import Protocol

from agent.common.index import AvatarIndex, DispatchTokenIndex
from agent.training.service.state_machine.v0_2_x.dto.training_worker_service_dto import (
    CandidateCommitResult,
    CommitCandidateParam,
    ExamShardDetail,
    ExtractionNoteSubmitResult,
    GetTrainingInfoParam,
    PredictionSubmitResult,
    ScoreSubmitResult,
    ScoringShardDetail,
    SubmitExtractionNoteParam,
    SubmitPredictionsParam,
    SubmitScoresParam,
    V02ConsolidationPacketDetail,
    V02RepairPacketDetail,
    V02TrainingInfoDetail,
)


class TrainingWorkerService(Protocol):
    """`0.2.x` 隔离子代理工作者服务协议。"""

    async def get_exam_questions(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> ExamShardDetail:
        """拉取本分片脱敏考题（支持 A1/B2/REPAIR_VERIFY/CONSOLIDATION_VERIFY/LEAKAGE_PROBE）。"""
        ...

    async def submit_exam_predictions(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitPredictionsParam,
    ) -> PredictionSubmitResult:
        """提交盲测答卷并自动派生下游裁判令牌或计算 V1 防泄露探针报告。"""
        ...

    async def get_scoring_packet(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> ScoringShardDetail:
        """拉取本分片标准采分点与考生封存答卷。"""
        ...

    async def submit_exam_scores(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitScoresParam,
    ) -> ScoreSubmitResult:
        """提交逐采分点裁判结果并自动处理 2+1 破平票仲裁。"""
        ...

    async def get_training_info(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: GetTrainingInfoParam,
    ) -> V02TrainingInfoDetail:
        """拉取经脱敏策略处理后的分片/当步训练资料与博主专属教授参考菜单路径。"""
        ...

    async def submit_extraction_note(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitExtractionNoteParam,
    ) -> ExtractionNoteSubmitResult:
        """提交 B1_EXTRACTOR 分片只读提炼笔记，全员收齐后自动签发 B1_TRAINER 架构师令牌。"""
        ...

    async def get_repair_packet(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> V02RepairPacketDetail:
        """拉取 R1 错题回补包与教授参考菜单路径。"""
        ...

    async def get_consolidation_packet(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> V02ConsolidationPacketDetail:
        """拉取 S1 周期睡眠整理包与教授参考菜单路径。"""
        ...

    async def commit_candidate_generation(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: CommitCandidateParam,
    ) -> CandidateCommitResult:
        """执行防泄露 Linter 校验、服务端溯源日期自动回填、血缘合并并封存候选快照。"""
        ...
