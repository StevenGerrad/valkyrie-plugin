"""定义 `0.2.x` 子代理工作者服务的入参与输出 DTO（新增 `professor_catalog_path`、脱敏标识与 V1 探针报告）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from agent.training.service.state_machine.v0_1_x.dto.training_worker_service_dto import (
    CandidateCommitResult,
    CommitCandidateParam,
    ExamQuestionInfo,
    ExamShardDetail,
    ExtractionNoteInfo,
    ExtractionNoteSubmitResult,
    GetTrainingInfoParam,
    PointScoreInput,
    PredictionSubmitResult,
    ProvenanceMergeInput,
    ProvenanceNodeUpsertInput,
    ProvenancePatchInput,
    ProvenanceSourceInput,
    ProvenanceSplitInput,
    QuestionCoordModel,
    QuestionPredictionInput,
    QuestionScoreInput,
    QuoteRubricInfo,
    RepairAnchorItemInfo,
    RepairFailureItemInfo,
    ScoreSubmitResult,
    ScoringQuestionInfo,
    ScoringShardDetail,
    SubmitExtractionNoteParam,
    SubmitPredictionsParam,
    SubmitScoresParam,
    SubmittedPredictionInfo,
)


class V02TrainingSectionInfo(BaseModel, frozen=True):
    """经脱敏策略处理后的单段训练场景切块 DTO。"""

    topic_key: str
    locator: str
    content: str


class V02TrainingUnitInfo(BaseModel, frozen=True):
    """经脱敏策略处理后的单期训练资料单元 DTO（`published_display` 脱敏时不含真实年份）。"""

    seq: int
    source_ref: str
    title: str
    published_display: str
    has_background: bool
    sections: list[V02TrainingSectionInfo]


class V02TrainingInfoDetail(BaseModel, frozen=True):
    """`v0.2.x` B1_EXTRACTOR / B1_TRAINER 拉取当步资料与教授蓝图路径的返回 DTO。"""

    experiment_id: str
    dataset_id: str
    current_step: int
    candidate_generation_id: str
    workspace_dir: str
    professor_catalog_path: str
    avatar_blueprint_dir: str
    material_mask_strategy: str
    assigned_unit_seqs: list[int] = Field(default_factory=list)
    units: list[V02TrainingUnitInfo]
    existing_rule_summaries: list[dict[str, Any]]
    as_of_cutoff: str | None = None
    extraction_notes: list[ExtractionNoteInfo] = Field(default_factory=list)
    structural_health: dict[str, Any] = Field(default_factory=dict)


class V02RepairPacketDetail(BaseModel, frozen=True):
    """`v0.2.x` R1_REPAIRER 拉取错题回补包返回 DTO（附教授参考菜单路径）。"""

    experiment_id: str
    dataset_id: str
    current_step: int
    candidate_generation_id: str
    candidate_id: str
    repair_operator: str
    workspace_dir: str
    professor_catalog_path: str
    failed_items: list[RepairFailureItemInfo]
    anchor_items: list[RepairAnchorItemInfo]
    as_of_cutoff: str | None = None
    valid_source_anchors: list[dict[str, str]] = Field(default_factory=list)


class V02ConsolidationPacketDetail(BaseModel, frozen=True):
    """`v0.2.x` S1_CONSOLIDATOR 拉取周期睡眠整理包返回 DTO（附教授参考菜单路径）。"""

    experiment_id: str
    current_step: int
    target_generation_id: str
    candidate_id: str
    workspace_dir: str
    professor_catalog_path: str
    current_markdown_chars: int
    existing_rule_summaries: list[dict[str, Any]]
    verify_question_count: int
    structural_health: dict[str, Any] = Field(default_factory=dict)


__all__ = [
    "CandidateCommitResult",
    "CommitCandidateParam",
    "ExamQuestionInfo",
    "ExamShardDetail",
    "ExtractionNoteInfo",
    "ExtractionNoteSubmitResult",
    "GetTrainingInfoParam",
    "PointScoreInput",
    "PredictionSubmitResult",
    "ProvenanceMergeInput",
    "ProvenanceNodeUpsertInput",
    "ProvenancePatchInput",
    "ProvenanceSourceInput",
    "ProvenanceSplitInput",
    "QuestionCoordModel",
    "QuestionPredictionInput",
    "QuestionScoreInput",
    "QuoteRubricInfo",
    "RepairAnchorItemInfo",
    "RepairFailureItemInfo",
    "ScoreSubmitResult",
    "ScoringQuestionInfo",
    "ScoringShardDetail",
    "SubmitExtractionNoteParam",
    "SubmitPredictionsParam",
    "SubmitScoresParam",
    "SubmittedPredictionInfo",
    "V02ConsolidationPacketDetail",
    "V02RepairPacketDetail",
    "V02TrainingInfoDetail",
    "V02TrainingSectionInfo",
    "V02TrainingUnitInfo",
]
