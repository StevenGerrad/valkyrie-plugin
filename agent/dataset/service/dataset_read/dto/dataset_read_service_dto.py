"""定义冻结数据集只读服务（`DatasetReadService`）的业务入参模型与脱敏输出 DTO。"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Self

from pydantic import BaseModel, Field

from agent.dataset.entity.dataset_entity import (
    DatasetStepEntity,
    FrozenDatasetEntity,
)


class ListDatasetStepsParam(BaseModel, frozen=True):
    """分页查询冻结数据集步骤划分元信息的入参模型。"""

    #: 起始 1 基训练步号（含）。
    start_step: Annotated[int, Field(strict=True, ge=1)] = 1
    #: 结束 1 基训练步号（含）；为空时默认返回自 `start_step` 起最多 50 步。
    end_step: Annotated[int, Field(strict=True, ge=1)] | None = None


class DatasetOverviewDetail(BaseModel, frozen=True):
    """冻结数据集整体概览与客观背景覆盖情况 DTO（不含任何视频标题、来源号或考题正文）。"""

    #: 数据集唯一标识。
    dataset_id: str
    #: 数据集显示名称。
    title: str
    #: 所属数字人本地整数 ID。
    avatar_id: int
    #: 快照导出创建时间。
    created_at: datetime
    #: 资料条目总数（按实时条目长度计算）。
    total_units: int
    #: 划分训练总步数（按实时步骤长度计算）。
    total_steps: int
    #: 已落盘伴生客观背景快照的连续起始资料总数（供阶段 0 评估背景覆盖步数区间）。
    background_covered_units: int
    #: 首步发布时间；空数据集时为空。
    earliest_published_at: datetime | None = None
    #: 末步发布时间；空数据集时为空。
    latest_published_at: datetime | None = None

    @classmethod
    def from_entity(
        cls,
        entity: FrozenDatasetEntity,
        *,
        background_covered_units: int,
    ) -> Self:
        """从冻结数据集聚合根构造概览输出 DTO。

        :param entity: 冻结数据集实体。
        :param background_covered_units: 已具备伴生客观背景快照的资料条目计数。
        :returns: 数据集概览 DTO。
        """
        earliest = entity.items[0].published_at if entity.items else None
        latest = entity.items[-1].published_at if entity.items else None
        return cls(
            dataset_id=entity.dataset_id,
            title=entity.title,
            avatar_id=entity.avatar_id,
            created_at=entity.created_at,
            total_units=entity.unit_count(),
            total_steps=entity.step_count(),
            background_covered_units=background_covered_units,
            earliest_published_at=earliest,
            latest_published_at=latest,
        )


class DatasetStepMetaInfo(BaseModel, frozen=True):
    """单步训练区间脱敏元信息 DTO（不含 `bvid`/`cid` 与考题正文）。"""

    #: 1 基训练步号。
    step: int
    #: 本步起始资料序号（含）。
    start_seq: int
    #: 本步结束资料序号（含）。
    end_seq: int
    #: 本步包含的 1 基资料序号列表。
    seqs: list[int]
    #: 本步首条资料发布时间。
    published_from: datetime
    #: 本步末条资料发布时间。
    published_to: datetime
    #: 本步已具备伴生客观背景快照的资料序号列表。
    background_seqs: list[int]

    @classmethod
    def from_entity(
        cls,
        entity: DatasetStepEntity,
        *,
        background_seqs: list[int],
    ) -> Self:
        """从单步实体构造脱敏元信息 DTO。

        :param entity: 单步划分实体。
        :param background_seqs: 本步已有背景快照的资料序号列表。
        :returns: 单步元信息 DTO。
        """
        return cls(
            step=entity.step,
            start_seq=entity.start_seq,
            end_seq=entity.end_seq,
            seqs=list(entity.seqs),
            published_from=entity.published_from,
            published_to=entity.published_to,
            background_seqs=background_seqs,
        )


class DatasetStepsPageDetail(BaseModel, frozen=True):
    """冻结数据集步骤区间查询结果 DTO。"""

    #: 数据集唯一标识。
    dataset_id: str
    #: 数据集划分总步数。
    total_steps: int
    #: 返回区间内的步骤元信息列表。
    steps: list[DatasetStepMetaInfo]
