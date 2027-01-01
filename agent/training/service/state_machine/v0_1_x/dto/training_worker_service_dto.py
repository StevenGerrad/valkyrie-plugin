"""定义子代理工作者服务的业务入参模型与最小权限防泄漏输出 DTO。"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Self

from pydantic import BaseModel, Field

from agent.common.enums import ScoringPointType
from agent.common.index import QuestionCoord
from agent.dataset.entity.dataset_entity import (
    DatasetUnitEntity,
    EvalSampleEntity,
    OriginalQuoteEntity,
    ScoringPointEntity,
    TrainingSectionEntity,
)
from agent.training.entity.evaluation_entity import PointVerdict, QuestionAnswerEntity
from agent.training.entity.experiment_entity import EvalTrack
from agent.training.entity.generation_entity import (
    ProvenanceMergeEntity,
    ProvenanceNodeLayer,
    ProvenanceNodeUpsertEntity,
    ProvenancePatchEntity,
    ProvenanceSourceAnchor,
    ProvenanceSplitEntity,
)

type PositiveInt = Annotated[int, Field(strict=True, ge=1)]
type NonBlankText = Annotated[str, Field(min_length=1)]


class QuestionCoordModel(BaseModel, frozen=True):
    """跨发卷、交卷与判分统一复用的题目唯一坐标 DTO，实现 `QuestionIndex`。"""

    #: 冻结数据集中的 1 基连续资料序号。
    seq: PositiveInt
    #: 该份资料评测集内的 1 基题号。
    sample_index: PositiveInt

    def get_question_coord(self) -> QuestionCoord:
        """转换为领域层题目坐标值对象。

        :returns: 题目坐标值对象。
        """
        return QuestionCoord(seq=self.seq, sample_index=self.sample_index)

    @classmethod
    def from_entity(cls, coord: QuestionCoord) -> Self:
        """从领域层题目坐标值对象构造坐标 DTO。

        :param coord: 领域坐标对象。
        :returns: 题目坐标 DTO。
        """
        return cls(seq=coord.seq, sample_index=coord.sample_index)


class QuestionPredictionInput(BaseModel, frozen=True):
    """作答子代理（A1/B2）对单道盲测题提交的回答条目。"""

    #: 题目唯一坐标。
    key: QuestionCoordModel
    #: 数字人给出的核心判断结论。
    answer: NonBlankText
    #: 支撑该结论的推理过程、条件与风险依据。
    reasoning: NonBlankText
    #: 推理中引用的数字人规则小节或出处标签列表。
    cited_refs: list[str] = Field(default_factory=list)


class SubmitPredictionsParam(BaseModel, frozen=True):
    """作答子代理提交整份分片答卷的业务入参模型。"""

    #: 覆盖本分片全部授权题目的答卷列表。
    answers: Annotated[list[QuestionPredictionInput], Field(min_length=1)]


class PointScoreInput(BaseModel, frozen=True):
    """裁判子代理（A2/B3）对单个结构化采分点的裁决输入（采分点类别由冻结样本权威决定，无需重复输入）。"""

    #: 本题内的 1 基采分点编号。
    point_index: PositiveInt
    #: 四档定性裁决枚举。
    verdict: PointVerdict
    #: 简短客观的裁决理由。
    rationale: NonBlankText


class QuestionScoreInput(BaseModel, frozen=True):
    """裁判子代理对单道题目的完整判分输入。"""

    #: 题目唯一坐标。
    key: QuestionCoordModel
    #: 覆盖本题全部采分点的逐点裁决列表。
    point_scores: Annotated[list[PointScoreInput], Field(min_length=1)]
    #: 原题面是否存在严重泄题或残缺瑕疵（为真时剔除出统计分母）。
    noise_flag: bool = False


class SubmitScoresParam(BaseModel, frozen=True):
    """裁判子代理提交整份分片判分结果的业务入参模型。"""

    #: 覆盖本分片全部授权题目的判分列表。
    scores: Annotated[list[QuestionScoreInput], Field(min_length=1)]


class GetTrainingInfoParam(BaseModel, frozen=True):
    """训练子代理（B1）拉取当步及可选历史已解锁步资料的入参模型。"""

    #: 可选的历史回看步号列表（所有步号必须满足 `1 <= step <= current_step`）。
    lookback_steps: list[PositiveInt] | None = None


class ProvenanceSourceInput(BaseModel, frozen=True):
    """单条底层原始训练资料溯源证据锚点输入模型。"""

    #: 物理资料来源标识（如 `bilibili:BV1ev411p7Qr:350506608`）。
    ref: NonBlankText
    #: 资料内区间定位符（如 `t=176.5-334.4`）。
    locator: NonBlankText
    #: 资料原始发布日期（如 `2021-06-07`）。
    published_date: NonBlankText
    #: 可选简短证据归因备注（`<= 40` 字，说明原话支撑哪句判断）。
    claim_note: str = ""

    def to_entity(self) -> ProvenanceSourceAnchor:
        """转换为领域层溯源证据锚点值对象。

        :returns: 溯源证据锚点实体。
        """
        return ProvenanceSourceAnchor(
            ref=self.ref,
            locator=self.locator,
            published_date=self.published_date,
            claim_note=self.claim_note,
        )


class ProvenanceNodeUpsertInput(BaseModel, frozen=True):
    """单个知识节点（`F-*` / `W-*` / `R-*`）的增量新增或局部更新溯源输入。"""

    #: 知识节点唯一标识（如 `F-MASTER-01`、`W-EVT-01`、`R-VAL-01`）。
    node_id: NonBlankText
    #: 节点简短中文标题（新节点必填；既有节点未改标题时可省略）。
    title: str | None = None
    #: 节点层级枚举；省略时保留既有层级或按 `F-/W-/R-` 前缀自动推断。
    layer: ProvenanceNodeLayer | None = None
    #: 该节点直接依赖或聚合的下级知识节点 ID 列表；为 None 时保留既有派生关系。
    derived_from: list[NonBlankText] | None = None
    #: 本步为该节点新补充的底层资料证据锚点列表（自动与既有历史证据去重合并）。
    new_sources: list[ProvenanceSourceInput] = Field(default_factory=list)

    def to_entity(self) -> ProvenanceNodeUpsertEntity:
        """转换为领域层节点溯源更新指令实体。

        :returns: 节点溯源更新指令实体。
        """
        return ProvenanceNodeUpsertEntity(
            node_id=self.node_id,
            title=self.title,
            layer=self.layer,
            derived_from=(
                tuple(self.derived_from) if self.derived_from is not None else None
            ),
            new_sources=tuple(s.to_entity() for s in self.new_sources),
        )


class ProvenanceSplitInput(BaseModel, frozen=True):
    """全局重构时将单条臃肿大杂烩知识节点拆分为多条职责单一原子节点的血缘指令输入。"""

    #: 被拆分重构的既有知识节点 ID（如 `R-TRD-02`）。
    source_id: NonBlankText
    #: 拆分后产出的目标知识节点 ID 列表（至少 2 项，允许保留原 `source_id` 作为其中之一，如 `["R-TRD-02", "R-TRD-26"]`）。
    into_ids: Annotated[list[NonBlankText], Field(min_length=2)]

    def to_entity(self) -> ProvenanceSplitEntity:
        """转换为领域层节点拆分指令实体。

        :returns: 节点拆分指令实体。
        """
        return ProvenanceSplitEntity(
            source_id=self.source_id,
            into_ids=tuple(self.into_ids),
        )


class ProvenanceMergeInput(BaseModel, frozen=True):
    """全局重构时将旧知识节点合并归入目标节点的血缘继承指令输入。"""

    #: 合并后保留或新建的目标知识节点 ID。
    target_id: NonBlankText
    #: 被吸收移除的旧知识节点 ID 列表（其历史证据将自动过户至 `target_id`）。
    merged_from_ids: Annotated[list[NonBlankText], Field(min_length=1)]

    def to_entity(self) -> ProvenanceMergeEntity:
        """转换为领域层节点合并指令实体。

        :returns: 节点合并指令实体。
        """
        return ProvenanceMergeEntity(
            target_id=self.target_id,
            merged_from_ids=tuple(self.merged_from_ids),
        )


class ProvenancePatchInput(BaseModel, frozen=True):
    """训练子代理免全量读取 `references/provenance.json` 即可提交的本步溯源增量变更包。"""

    #: 本步新增或更新的知识节点溯源列表。
    upserts: list[ProvenanceNodeUpsertInput] = Field(default_factory=list)
    #: 本步执行的复合节点一拆多原子化拆分列表（原节点快照自动归档入冷文件，上层派生引用自动展开）。
    splits: list[ProvenanceSplitInput] = Field(default_factory=list)
    #: 本步执行的节点合并继承列表。
    merges: list[ProvenanceMergeInput] = Field(default_factory=list)
    #: 本步经全局自我回归确认淘汰移除的节点 ID 列表。
    deleted_node_ids: list[NonBlankText] = Field(default_factory=list)

    def to_entity(self) -> ProvenancePatchEntity:
        """转换为领域层溯源增量补丁实体。

        :returns: 溯源增量补丁实体。
        """
        return ProvenancePatchEntity(
            upserts=tuple(u.to_entity() for u in self.upserts),
            splits=tuple(s.to_entity() for s in self.splits),
            merges=tuple(m.to_entity() for m in self.merges),
            deleted_node_ids=tuple(self.deleted_node_ids),
        )


class CommitCandidateParam(BaseModel, frozen=True):
    """训练子代理提交封存当步候选数字人快照的入参模型。"""

    #: 本步全局自我回归重构、新增或裁剪的核心知识变更摘要。
    change_summary: Annotated[str, Field(min_length=1, max_length=4000)]
    #: 可选的本步多层溯源图增量变更包（在启用 `references/provenance.json` 的版本中自动增量合并并校验零断链）。
    provenance_patch: ProvenancePatchInput | None = None


class ExamQuestionInfo(BaseModel, frozen=True):
    """交付盲测作答子代理（A1/B2）的脱敏单题视图（严格物理剥离标题、来源号、答案与采分点）。"""

    #: 题目唯一坐标。
    key: QuestionCoordModel
    #: 提问所属的历史发布时点（作为合法时点背景，严禁使用此后后见之明）。
    published_at: datetime
    #: 可独立作答的中文题面。
    question: str
    #: 该题所属资料是否已配有本地客观背景快照（为真时可凭令牌与 `key.seq` 按需查询行情/财报/公告）。
    has_background: bool = False

    @classmethod
    def from_entity(cls, sample: EvalSampleEntity, *, has_background: bool = False) -> Self:
        """将完整评测样本脱敏投影为盲测考题视图。

        :param sample: 评测样本实体。
        :param has_background: 该题所属资料是否存在客观背景快照。
        :returns: 盲测考题 DTO。
        """
        return cls(
            key=QuestionCoordModel.from_entity(sample.coord),
            published_at=sample.published_at,
            question=sample.question,
            has_background=has_background,
        )


class ExamShardDetail(BaseModel, frozen=True):
    """交付作答子代理的分片盲测考卷与唯一合法只读数字人目录详情。"""

    #: 实验唯一标识。
    experiment_id: str
    #: 绑定的冻结数据集标识（供调用 valkyrie-dataset 查询客观背景）。
    dataset_id: str = ""
    #: 当前 1 基训练步号。
    step: int
    #: 当前作答分片标识。
    shard_id: str
    #: 被测数字人版本号。
    target_generation_id: str
    #: 该子代理唯一允许只读访问的数字人 Skill 目录路径。
    allowed_skill_dir: str | None
    #: 本分片待作答的有序盲测题列表。
    questions: list[ExamQuestionInfo]
    #: 所属候选沙箱标识（单路时为 `"main"`）。
    candidate_id: str = "main"
    #: 评测遍次（1 基）。
    pass_index: int = 1
    #: 本分片唯一合法的精确物理时间锁天花板（东八区 ISO 8601，调用 `valkyrie-dataset` 客观背景与 PDF 工具时直接传入 `as_of`）。
    as_of_cutoff: str | None = None


class PredictionSubmitResult(BaseModel, frozen=True):
    """作答子代理封存分片答卷后的极简回执（不向隔离子代理暴露乐观锁或下游编排拓扑）。"""

    #: 已封存核销的作答分片标识。
    shard_id: str
    #: 所属评测轨道枚举。
    track: EvalTrack


class SubmittedPredictionInfo(BaseModel, frozen=True):
    """交付独立裁判核对的已封存考生单题回答 DTO。"""

    #: 数字人给出的核心判断结论。
    answer: str
    #: 支撑结论的推理过程与条件依据。
    reasoning: str
    #: 考生自报引用的规则或卡片出处标签列表。
    cited_refs: list[str]

    @classmethod
    def from_entity(cls, entity: QuestionAnswerEntity) -> Self:
        """从单题答卷实体构造裁判核对视图。

        :param entity: 单题答卷实体。
        :returns: 封存答卷 DTO。
        """
        return cls(
            answer=entity.answer,
            reasoning=entity.reasoning,
            cited_refs=list(entity.cited_refs),
        )


class QuoteRubricInfo(BaseModel, frozen=True):
    """交付独立裁判的原话证据摘录 DTO。"""

    #: 原话通用区间定位符。
    locator: str
    #: 逐字原话文本。
    text: str

    @classmethod
    def from_entity(cls, entity: OriginalQuoteEntity) -> Self:
        """从原话实体构造输出 DTO。

        :param entity: 原话摘录实体。
        :returns: 原话证据 DTO。
        """
        return cls(locator=entity.locator, text=entity.text)


class ScoringPointRubricInfo(BaseModel, frozen=True):
    """交付独立裁判的结构化采分点标准 DTO。"""

    #: 本题内的 1 基采分点编号。
    point_index: int
    #: 采分点语义类别枚举。
    point_type: ScoringPointType
    #: 可独立核对的判分语义描述。
    text: str
    #: 支撑该采分点的通用定位符列表。
    locators: list[str]

    @classmethod
    def from_entity(cls, entity: ScoringPointEntity) -> Self:
        """从采分点实体构造裁判评分标准项。

        :param entity: 采分点领域实体。
        :returns: 采分点标准 DTO。
        """
        return cls(
            point_index=entity.point_index,
            point_type=entity.point_type,
            text=entity.text,
            locators=list(entity.locators),
        )


class ScoringQuestionInfo(BaseModel, frozen=True):
    """交付独立裁判子代理（A2/B3）的单题判分数据包（题面 + 封存答卷 + 官方评分标准）。"""

    #: 题目唯一坐标。
    key: QuestionCoordModel
    #: 原始资料发布时点。
    published_at: datetime
    #: 中文题面。
    question: str
    #: 已封存的考生答卷。
    prediction: SubmittedPredictionInfo
    #: 官方参考简短结论。
    reference_conclusion: str
    #: 官方参考完整判断与理由说明。
    reference_text: str
    #: 支撑判断的原话摘录列表。
    reference_quotes: list[QuoteRubricInfo]
    #: 需逐项给出裁决的结构化采分点列表。
    scoring_points: list[ScoringPointRubricInfo]

    @classmethod
    def from_entity(
        cls,
        sample: EvalSampleEntity,
        prediction: QuestionAnswerEntity,
    ) -> Self:
        """合并官方评测样本实体与考生封存答卷实体构造单题判分包。

        :param sample: 官方评测样本实体。
        :param prediction: 考生封存答卷实体。
        :returns: 单题判分包 DTO。
        """
        return cls(
            key=QuestionCoordModel.from_entity(sample.coord),
            published_at=sample.published_at,
            question=sample.question,
            prediction=SubmittedPredictionInfo.from_entity(prediction),
            reference_conclusion=sample.conclusion,
            reference_text=sample.judgment_text,
            reference_quotes=[QuoteRubricInfo.from_entity(q) for q in sample.quotes],
            scoring_points=[ScoringPointRubricInfo.from_entity(p) for p in sample.scoring_points],
        )


class ScoringShardDetail(BaseModel, frozen=True):
    """交付独立裁判子代理的分片判分数据包详情。"""

    #: 实验唯一标识。
    experiment_id: str
    #: 当前 1 基训练步号。
    step: int
    #: 当前裁判分片标识。
    shard_id: str
    #: 所属评测轨道枚举。
    track: EvalTrack
    #: 被评判的数字人版本号。
    evaluated_generation_id: str
    #: 本分片待逐采分点裁决的题目列表。
    items: list[ScoringQuestionInfo]


class ScoreSubmitResult(BaseModel, frozen=True):
    """独立裁判子代理提交分片判分后的极简回执（不暴露全局轨道或乐观锁状态）。"""

    #: 已核销的裁判分片标识。
    shard_id: str
    #: 所属评测轨道枚举。
    track: EvalTrack


class TrainingSectionInfo(BaseModel, frozen=True):
    """交付训练子代理（B1）的跨模态通用训练段落 DTO。"""

    #: 单元内的 1 基段落序号。
    section_index: int
    #: 段落归属的主题或标准主体（公司）名称。
    topic_key: str
    #: 通用区间定位符（用于构建 `[source_id@locator | YYYY-MM-DD]` 溯源标签）。
    locator: str
    #: 经校对的段落完整正文。
    content: str

    @classmethod
    def from_entity(cls, entity: TrainingSectionEntity) -> Self:
        """从训练段落领域实体构造输出 DTO。

        :param entity: 训练段落实体。
        :returns: 训练段落 DTO。
        """
        return cls(
            section_index=entity.section_index,
            topic_key=entity.topic_key,
            locator=entity.locator,
            content=entity.content,
        )


class TrainingUnitInfo(BaseModel, frozen=True):
    """交付训练子代理的单份已解锁训练资料单元 DTO。"""

    #: 所属 1 基训练步号。
    step: int
    #: 冻结数据集中的 1 基连续资料序号。
    seq: int
    #: 跨渠道统一物理来源标识。
    source_id: str
    #: 原始资料发布时间。
    published_at: datetime
    #: 原始资料标题。
    title: str
    #: 按原始顺序排列的训练段落列表。
    sections: list[TrainingSectionInfo]
    #: 该资料是否已配有本地客观背景快照（为真时可凭令牌与 `seq` 按需查询行情/财报/公告）。
    has_background: bool = False

    @classmethod
    def from_entity(cls, entity: DatasetUnitEntity, *, has_background: bool = False) -> Self:
        """从资料单元领域实体构造训练输入 DTO。

        :param entity: 资料单元实体。
        :param has_background: 该资料是否存在客观背景快照。
        :returns: 训练单元 DTO。
        """
        return cls(
            step=entity.step,
            seq=entity.seq,
            source_id=entity.source_id,
            published_at=entity.published_at,
            title=entity.title,
            sections=[TrainingSectionInfo.from_entity(sec) for sec in entity.sections],
            has_background=has_background,
        )


class SubmitExtractionNoteParam(BaseModel, frozen=True):
    """`B1_EXTRACTOR` 异构只读提炼子代理提交当步要点与拆合建议的业务入参。"""

    #: 本步资料的核心观点与新增机制简述。
    summary: Annotated[str, Field(min_length=1, max_length=2000)]
    #: 提炼出的候选规则要点与边界条件列表（含对应原始资料锚点）。
    key_points: Annotated[list[NonBlankText], Field(min_length=1)]
    #: 重点挖掘的次要因果链、隐含前提与豁免条件列表。
    causal_chains: list[str] = Field(default_factory=list)
    #: 针对既有知识树的合并、拆分胖规则或新建中文子流程建议列表。
    refactoring_hints: list[str] = Field(default_factory=list)


class ExtractionNoteInfo(BaseModel, frozen=True):
    """交付单架构师（`B1_TRAINER`）审阅的单路只读提炼员结构化笔记 DTO。"""

    #: 提炼分片标识（如 `extract_01`）。
    shard_id: str
    #: 产出该笔记的模型档案编码。
    model_profile: str
    #: 核心摘要。
    summary: str
    #: 候选规则要点列表。
    key_points: list[str] = Field(default_factory=list)
    #: 次要因果链与豁免边界列表。
    causal_chains: list[str] = Field(default_factory=list)
    #: 合并/拆分/新建子流程建议列表。
    refactoring_hints: list[str] = Field(default_factory=list)
    #: 提交时间戳。
    submitted_at: str = ""


class ExtractionNoteSubmitResult(BaseModel, frozen=True):
    """`B1_EXTRACTOR` 提交只读提炼笔记后的极简回执。"""

    #: 所属 1 基训练步号。
    step: int
    #: 已核销的提炼分片标识。
    shard_id: str
    #: 本步全部提炼员是否已收齐并自动签发 `B1_TRAINER` 架构师令牌。
    architect_ready: bool


class TrainingInfoDetail(BaseModel, frozen=True):
    """交付训练子代理（B1_EXTRACTOR / B1_TRAINER）的当步及可选已解锁历史步训练资料包详情。"""

    #: 实验唯一标识。
    experiment_id: str
    #: 绑定的冻结数据集标识（供调用 valkyrie-dataset 查询客观背景）。
    dataset_id: str = ""
    #: 当前正在训练的 1 基步号。
    current_step: int
    #: 待构建的候选数字人版本号。
    candidate_generation_id: str
    #: B1 唯一允许访问的草稿沙箱目录路径（`B1_EXTRACTOR` 只读，`B1_TRAINER` 可读写）。
    workspace_dir: str
    #: 按发布时间正序排列的已解锁训练资料单元列表。
    units: list[TrainingUnitInfo]
    #: v0.1.x 既有知识库中按最近更新排序的规则摘要（供 B1 预检同轨旧规则，防止平铺重复）。
    existing_rule_summaries: list[dict[str, str]] = Field(default_factory=list)
    #: 本训练步允许调用 `valkyrie-dataset` 客观背景与 PDF 工具的精确物理时间锁上限（东八区 ISO 8601）。
    as_of_cutoff: str | None = None
    #: v0.1.1+ 上游多路异构只读提炼员提交的结构化笔记（仅 `B1_TRAINER` 架构师收到）。
    extraction_notes: list[ExtractionNoteInfo] = Field(default_factory=list)
    #: v0.1.1+ 当前知识库 L1/L2/L3 软粒度健康体检单（`fat_rules` 与 `oversized_workflows`，仅提示不硬报错）。
    structural_health: dict[str, Any] = Field(default_factory=dict)


class RepairFailureItemInfo(BaseModel, frozen=True):
    """交付 R1 回补子代理的单道已学历史错题诊断包（零未来泄露）。"""

    #: 题目唯一坐标。
    key: QuestionCoordModel
    #: 原始发布时点。
    published_at: datetime
    #: 中文题面。
    question: str
    #: 当前候选在该题上的得分。
    score: float
    #: 当前候选此前提交的错误/不足回答。
    previous_prediction: SubmittedPredictionInfo
    #: 官方参考简短结论。
    reference_conclusion: str
    #: 官方参考完整判断与理由说明。
    reference_text: str
    #: 支撑该题的原话摘录列表。
    reference_quotes: list[QuoteRubricInfo]
    #: 该题所属资料是否存在客观背景快照（R1 可凭令牌与 `key.seq` 查阅历史背景）。
    has_background: bool = False


class RepairAnchorItemInfo(BaseModel, frozen=True):
    """交付 R1 回补子代理的单道守门好题约束包（防止修补错题时改坏已有强项）。"""

    #: 题目唯一坐标。
    key: QuestionCoordModel
    #: 中文题面。
    question: str
    #: 当前候选在该题上的高分表现。
    score: float
    #: 当前候选此前提交的正确回答摘要。
    previous_prediction: SubmittedPredictionInfo


class RepairPacketDetail(BaseModel, frozen=True):
    """交付 R1 错题回补子代理的隔离回补数据包详情。"""

    #: 实验唯一标识。
    experiment_id: str
    #: 绑定的冻结数据集标识（供调用 valkyrie-dataset 查询客观背景）。
    dataset_id: str = ""
    #: 当前 1 基训练步号。
    current_step: int
    #: 候选版本号。
    candidate_generation_id: str
    #: 当前回补分支候选标识（如 `repair_a` / `repair_b`）。
    candidate_id: str
    #: 分配给本分支的互补修补算子（如 `refine_exception` / `generalize_merge`）。
    repair_operator: str
    #: R1 唯一允许读写的隔离草稿沙箱目录路径。
    workspace_dir: str
    #: 需重点修补的已学历史错题列表。
    failed_items: list[RepairFailureItemInfo]
    #: 严禁改坏的同轨守门好题列表。
    anchor_items: list[RepairAnchorItemInfo]
    #: 本回补包允许调用 `valkyrie-dataset` 客观背景与 PDF 工具的精确物理时间锁上限（东八区 ISO 8601）。
    as_of_cutoff: str | None = None
    #: 本回补包错题对应的合法原始资料溯源锚点清单（`bilibili:<bvid>:<cid>`，严禁杜撰路径 ref）。
    valid_source_anchors: list[dict[str, str]] = Field(default_factory=list)


class ConsolidationPacketDetail(BaseModel, frozen=True):
    """交付 S1 周期睡眠整理子代理的隔离整理数据包详情（脱离新视频纯结构瘦身）。"""

    #: 实验唯一标识。
    experiment_id: str
    #: 当前 1 基训练步号。
    current_step: int
    #: 待整理的当前正式版本号。
    target_generation_id: str
    #: 整理候选标识（默认 `consolidate`）。
    candidate_id: str
    #: S1 唯一允许读写的隔离整理沙箱目录路径。
    workspace_dir: str
    #: 当前知识库业务 Markdown 总字符数。
    current_markdown_chars: int
    #: 既有知识节点摘要清单。
    existing_rule_summaries: list[dict[str, str]]
    #: 整理验收将抽测的关联历史老题数量。
    verify_question_count: int
    #: v0.1.1+ 全库 L1/L2/L3 软粒度体检单（高亮 `fat_rules` 与 `oversized_workflows` 优先整理目标）。
    structural_health: dict[str, Any] = Field(default_factory=dict)


class CandidateCommitResult(BaseModel, frozen=True):
    """训练/回补/整理子代理封存候选数字人快照后的极简回执，实现 `GenerationIndex`。"""

    #: 所属 1 基训练步号。
    step: int
    #: 已原子封存的只读候选版本号。
    candidate_generation_id: str
    #: 已封存的候选分支标识（单路时为 `"main"`）。
    candidate_id: str = "main"

    def get_generation_index(self) -> str:
        """读取已封存候选数字人的版本标识。

        :returns: 候选版本号。
        """
        return self.candidate_generation_id
