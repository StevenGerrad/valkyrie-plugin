"""定义静态冻结数据集的同步只读仓储接口。"""

from typing import Protocol

from agent.common.index import DatasetIndex, ResolvedAvatarIndex
from agent.dataset.entity.dataset_entity import (
    DatasetUnitEntity,
    EvalSampleEntity,
    FrozenDatasetEntity,
)


class FrozenDatasetRepository(Protocol):
    """同步只读访问工作区 `dataset/<slug>/` 下已冻结的数据集索引、训练资料单元与评测样本实体。"""

    def get_dataset(
        self, avatar: ResolvedAvatarIndex, dataset: DatasetIndex,
    ) -> FrozenDatasetEntity | None:
        """读取指定数字人下某份冻结数据集的索引与步骤划分，并执行身份锚点交叉校验。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param dataset: 数据集身份索引。
        :returns: 冻结数据集实体；目标数据集索引文件不存在时返回 None。
        :raises LookupError: 数据集标识格式非法。
        :raises OSError: 索引文件损坏、归属不符或 steps 与 items 身份锚点不一致。
        """
        ...

    def list_units_by_step(
        self, avatar: ResolvedAvatarIndex, dataset: DatasetIndex, step: int,
    ) -> list[DatasetUnitEntity]:
        """按发布时间正序加载指定 step 内全部资料单元的通用训练段落，并核对文件 SHA-256。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param dataset: 数据集身份索引。
        :param step: 1 基训练步号。
        :returns: 该步包含的训练资料单元列表；数据集或步号不存在时返回空列表。
        :raises OSError: 底层训练材料缺失、JSON 损坏或 SHA-256 与冻结索引不匹配。
        """
        ...

    def get_eval_samples_by_seqs(
        self, avatar: ResolvedAvatarIndex, dataset: DatasetIndex, seqs: list[int],
    ) -> dict[int, list[EvalSampleEntity]]:
        """按资料序号批量读取冻结评测样本与采分点，并核对文件 SHA-256。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param dataset: 数据集身份索引。
        :param seqs: 待读取的 1 基资料序号列表。
        :returns: 以 `seq` 为键、该期按顺序排列的评测样本列表为值的字典；未命中的序号不包含在结果中。
        :raises LookupError: 数据集不存在。
        :raises OSError: 评测文件或关联训练文件缺失、损坏或 SHA-256 校验失败。
        """
        ...
