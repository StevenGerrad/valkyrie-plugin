"""定义静态冻结数据集的领域实体，向上屏蔽底层媒体格式差异并消除派生统计冗余。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from agent.common.enums import ScoringPointType
from agent.common.index import QuestionCoord
from ingestion.entity.platform import Platform


@dataclass(frozen=True)
class SourceVideoAnchor:
    """冻结步骤中用于交叉核验顺序防漂移的来源身份锚点对。"""

    #: 外部视频投稿标识（如 B 站 BV 号）。
    bvid: str
    #: 分 P 标识（如 B 站 CID）。
    cid: str


@dataclass(frozen=True)
class DatasetItemMetaEntity:
    """冻结数据集索引中的单条资料元数据。"""

    #: 按发布时间正序展平的 1 基连续序号。
    seq: int
    #: 原始投稿序列中的期号。
    ep: int
    #: 外部视频投稿标识。
    bvid: str
    #: 分 P 标识。
    cid: str
    #: 渠道内登记的资料 ID，未登记时为空。
    material_id: int | None
    #: 原始投稿标题。
    title: str
    #: 平台标注的发布时间。
    published_at: datetime
    #: 相对博主数据集目录的训练材料文件路径。
    scenario_file: str
    #: 训练材料文件完整字节的小写十六进制 SHA-256。
    scenario_sha256: str
    #: 相对博主数据集目录的评测样本文件路径。
    dataset_file: str
    #: 评测样本文件完整字节的小写十六进制 SHA-256。
    dataset_sha256: str


@dataclass(frozen=True)
class DatasetStepEntity:
    """冻结数据集中预先划分的单步连续资料区间。"""

    #: 1 基连续训练步序号。
    step: int
    #: 本步起始资料序号（含）。
    start_seq: int
    #: 本步结束资料序号（含）。
    end_seq: int
    #: 本步按发布时间正序排列的资料序号元组。
    seqs: tuple[int, ...]
    #: 与 seqs 一一对齐的物理来源身份锚点元组。
    videos: tuple[SourceVideoAnchor, ...]
    #: 本步首条资料发布时间。
    published_from: datetime
    #: 本步末条资料发布时间。
    published_to: datetime


@dataclass(frozen=True)
class FrozenDatasetEntity:
    """一份完整冻结数据集的目录与步骤划分聚合根，实现 `DatasetIndex` 与 `ResolvedAvatarIndex`。"""

    #: 数据集唯一标识。
    dataset_id: str
    #: 数据集显示名称。
    title: str
    #: 所属数字人的本地整数 ID。
    avatar_id: int
    #: 所属数字人的稳定目录名（用于与登记表交叉核验归属防错位）。
    slug: str
    #: 来源渠道枚举。
    source_channel: Platform
    #: 导出所依据的来源系列标识。
    source_series: str
    #: 快照导出创建时间。
    created_at: datetime
    #: 按 seq 严格连续排列的资料条目元组。
    items: tuple[DatasetItemMetaEntity, ...]
    #: 按 step 严格连续排列的步骤划分元组。
    steps: tuple[DatasetStepEntity, ...]

    def get_dataset_index(self) -> str:
        """读取冻结数据集标识。

        :returns: 数据集 ID。
        """
        return self.dataset_id

    def get_avatar_index(self) -> int:
        """读取所属数字人整数标识。

        :returns: 数字人 ID。
        """
        return self.avatar_id

    def get_avatar_slug(self) -> str:
        """读取所属数字人目录标识。

        :returns: 目录名 slug。
        """
        return self.slug

    def unit_count(self) -> int:
        """实时计算数据集包含的资料单元总数。

        :returns: 资料条目数量。
        """
        return len(self.items)

    def step_count(self) -> int:
        """实时计算数据集划分的训练总步数。

        :returns: 训练步数量。
        """
        return len(self.steps)

    def get_step(self, step: int) -> DatasetStepEntity | None:
        """按 1 基步序号定位单步定义。

        :param step: 目标步序号。
        :returns: 匹配的步实体；超出范围时返回 None。
        """
        if 1 <= step <= len(self.steps):
            candidate = self.steps[step - 1]
            if candidate.step == step:
                return candidate
        return next((s for s in self.steps if s.step == step), None)

    def get_item_by_seq(self, seq: int) -> DatasetItemMetaEntity | None:
        """按 1 基连续序号定位单条资料元数据。

        :param seq: 目标资料序号。
        :returns: 匹配的资料元数据实体；超出范围时返回 None。
        """
        if 1 <= seq <= len(self.items):
            candidate = self.items[seq - 1]
            if candidate.seq == seq:
                return candidate
        return next((it for it in self.items if it.seq == seq), None)


@dataclass(frozen=True)
class TrainingSectionEntity:
    """跨模态通用的单段训练材料内容与出处定位。"""

    #: 单元内的 1 基段落序号。
    section_index: int
    #: 段落归属的主题或标准主体（公司）名称。
    topic_key: str
    #: 通用区间定位符（如视频秒数区间 `t=12.5-48.0` 或图文段落区间）。
    locator: str
    #: 经校对的段落完整正文。
    content: str


@dataclass(frozen=True)
class DatasetUnitEntity:
    """供增量训练消费的单份资料单元实体。"""

    #: 所属的 1 基训练步号。
    step: int
    #: 资料在冻结数据集中的 1 基连续序号。
    seq: int
    #: 跨渠道统一的物理来源标识（如 `bilibili:BV...:CID`）。
    source_id: str
    #: 资料原始发布时间。
    published_at: datetime
    #: 资料标题。
    title: str
    #: 按原始顺序排列的训练段落元组。
    sections: tuple[TrainingSectionEntity, ...]


@dataclass(frozen=True)
class OriginalQuoteEntity:
    """支撑参考判断的原话摘录及通用定位。"""

    #: 原话所在的通用定位符。
    locator: str
    #: 逐字原话文本。
    text: str


@dataclass(frozen=True)
class ScoringPointEntity:
    """单道评测题下的结构化采分点实体。"""

    #: 本题内的 1 基采分点编号。
    point_index: int
    #: 采分点语义类别枚举。
    point_type: ScoringPointType
    #: 可独立核对的判分语义描述。
    text: str
    #: 支撑该采分点的通用定位符元组。
    locators: tuple[str, ...]


@dataclass(frozen=True)
class EvalSampleEntity:
    """单道冻结判断评测样本实体，实现 `QuestionIndex`。"""

    #: 全局唯一的题目坐标（`seq` + `sample_index`）。
    coord: QuestionCoord
    #: 资料原始发布时间（作为盲测合法时点背景）。
    published_at: datetime
    #: 由证据区间反查出的主要关联主体或主题标签（用于同主体历史题覆盖）。
    topic_key: str
    #: 可独立作答的中文题面。
    question: str
    #: 作者的简短判断结论。
    conclusion: str
    #: 供裁判理解完整逻辑的判断与理由概括。
    judgment_text: str
    #: 原话摘录元组。
    quotes: tuple[OriginalQuoteEntity, ...]
    #: 结构化采分点元组。
    scoring_points: tuple[ScoringPointEntity, ...]
    #: 本题关联的全部规范命名主体元组（含证据块主体与综合段落题面提及的已知主体）。
    related_topics: tuple[str, ...] = ()

    def get_question_coord(self) -> QuestionCoord:
        """读取题目全局唯一坐标。

        :returns: 题目坐标值对象。
        """
        return self.coord
