"""定义双轨盲测答卷分片、独立判分分片与历史回归题池的持久化仓储接口。"""

from typing import Protocol

from agent.common.index import ExperimentIndex, QuestionCoord, ResolvedAvatarIndex
from agent.training.entity.evaluation_entity import (
    PredictionShardEntity,
    QuestionAnswerEntity,
    ScoreShardEntity,
)
from agent.training.entity.experiment_entity import EvalTrack
from agent.training.entity.regression_pool_entity import (
    RegressionPoolEntity,
    RegressionSampleEntity,
)


class EvaluationShardRepository(Protocol):
    """按强类型评测轨道（`EvalTrack`）读写盲测答卷分片、判分分片与历史累积回归题池。"""

    def save_prediction_shard(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        track: EvalTrack,
        shard: PredictionShardEntity,
    ) -> None:
        """原子封存单个作答分片的答卷实体。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param track: 评测轨道枚举。
        :param shard: 作答分片实体。
        """
        ...

    def load_predictions_map(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        track: EvalTrack,
    ) -> dict[QuestionCoord, QuestionAnswerEntity]:
        """汇总指定步与轨道下所有已封存分片中的单题回答映射。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param track: 评测轨道枚举。
        :returns: `QuestionCoord -> QuestionAnswerEntity` 映射字典。
        """
        ...

    def delete_prediction_shard(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        track: EvalTrack,
        shard_id: str,
    ) -> None:
        """删除因越界违规而作废的单个作答分片文件。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param track: 评测轨道枚举。
        :param shard_id: 作答分片标识。
        """
        ...

    def save_score_shard(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        track: EvalTrack,
        shard: ScoreShardEntity,
    ) -> None:
        """原子保存单个独立裁判分片的判分实体。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param track: 评测轨道枚举。
        :param shard: 判分分片实体。
        """
        ...

    def list_score_shards(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        track: EvalTrack,
        shard_ids: list[str],
    ) -> list[ScoreShardEntity]:
        """按有效分片 ID 顺序读取已落盘的判分分片列表（未落盘分片不计入返回）。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param track: 评测轨道枚举。
        :param shard_ids: 目标裁判分片 ID 列表。
        :returns: 已存在的判分分片实体列表。
        """
        ...

    def delete_score_shard(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        track: EvalTrack,
        shard_id: str,
    ) -> None:
        """删除因越界违规或上游重跑而作废的单个裁判分片文件。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param track: 评测轨道枚举。
        :param shard_id: 裁判分片标识。
        """
        ...

    def get_regression_pool(
        self, avatar: ResolvedAvatarIndex, experiment: ExperimentIndex,
    ) -> RegressionPoolEntity:
        """读取实验持久化的累积历史回归题池实体（尚未落盘时返回初始空池）。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :returns: 历史累积回归题池实体。
        """
        ...

    def save_regression_pool(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        pool: RegressionPoolEntity,
    ) -> None:
        """原子保存更新后的累积历史回归题池实体。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param pool: 回归题池实体。
        """
        ...

    def save_regression_sample(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        sample: RegressionSampleEntity,
    ) -> None:
        """原子保存单步抽取的历史回归题样本清单实体。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param sample: 回归抽样清单实体。
        """
        ...
