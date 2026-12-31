"""定义冻结数据集只读查询与 `seq` 物理锚点解析服务协议（跨一切实验版本复用）。"""

from typing import Protocol

from agent.common.index import AvatarIndex, DatasetIndex, ResolvedAvatarIndex
from agent.dataset.service.dataset_read.dto.dataset_read_service_dto import (
    DatasetOverviewDetail,
    DatasetStepsPageDetail,
    ListDatasetStepsParam,
)


class DatasetReadService(Protocol):
    """面向规划与客观背景查询的冻结数据集脱敏只读服务协议（零训练状态依赖）。"""

    async def get_dataset_overview(
        self,
        avatar: AvatarIndex,
        dataset: DatasetIndex,
    ) -> DatasetOverviewDetail:
        """读取指定冻结数据集的整体概览与伴生客观背景覆盖概况。

        :param avatar: 数字人身份索引。
        :param dataset: 冻结数据集身份索引。
        :returns: 数据集脱敏概览 DTO。
        :raises LookupError: 数字人未登记或数据集不存在。
        """
        ...

    async def list_dataset_steps(
        self,
        avatar: AvatarIndex,
        dataset: DatasetIndex,
        param: ListDatasetStepsParam,
    ) -> DatasetStepsPageDetail:
        """按步号区间读取冻结数据集的 step 划分与背景覆盖详情（不含来源视频号与题面）。

        :param avatar: 数字人身份索引。
        :param dataset: 冻结数据集身份索引。
        :param param: 步号起止区间参数。
        :returns: 步骤元信息分页 DTO。
        :raises LookupError: 数字人未登记或数据集不存在。
        :raises ValueError: `end_step < start_step`。
        """
        ...

    async def resolve_seq_anchor(
        self,
        avatar: AvatarIndex,
        dataset: DatasetIndex,
        seq: int,
    ) -> tuple[ResolvedAvatarIndex, str, str]:
        """将 `(avatar, dataset, seq)` 安全解析为已核验数字人索引与物理 `(bvid, cid)` 锚点。

        :param avatar: 数字人身份索引。
        :param dataset: 冻结数据集身份索引。
        :param seq: 1 基资料连续序号。
        :returns: `(ResolvedAvatarIndex, bvid, cid)` 三元组。
        :raises LookupError: 数字人、数据集或目标 `seq` 不存在。
        """
        ...
