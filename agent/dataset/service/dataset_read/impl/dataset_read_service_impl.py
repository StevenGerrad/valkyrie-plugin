"""实现冻结数据集脱敏只读查询与 `(avatar, dataset, seq)` 物理锚点解析服务。"""

from __future__ import annotations

import asyncio

from agent.common.avatar_guard import require_registered_avatar
from agent.common.index import AvatarIndex, DatasetIndex, ResolvedAvatarIndex
from agent.dataset.service.dataset_read.dto.dataset_read_service_dto import (
    DatasetOverviewDetail,
    DatasetStepMetaInfo,
    DatasetStepsPageDetail,
    ListDatasetStepsParam,
)
from agent.dataset.storage.frozen_dataset_repository import FrozenDatasetRepository
from agent.dataset.storage.scenario_background_repository import (
    ScenarioBackgroundRepository,
)
from ingestion.service.avatar_read.avatar_read_service import AvatarReadService

_MAX_STEPS_PER_QUERY = 50


class DatasetReadServiceImpl:
    """组合数字人只读服务、冻结数据集仓储与客观背景仓储，提供零训练耦合的数据集只读能力。"""

    def __init__(
        self,
        avatar_service: AvatarReadService,
        dataset_repo: FrozenDatasetRepository,
        background_repo: ScenarioBackgroundRepository,
    ) -> None:
        """注入数字人只读服务、冻结数据集仓储与客观背景仓储。

        :param avatar_service: 采集模块数字人身份只读服务。
        :param dataset_repo: 冻结数据集只读仓储。
        :param background_repo: 伴生客观背景只读仓储。
        """
        #: 数字人只读服务。
        self._avatar_service = avatar_service
        #: 冻结数据集只读仓储。
        self._dataset_repo = dataset_repo
        #: 伴生客观背景只读仓储。
        self._background_repo = background_repo

    def _get_overview_sync(
        self,
        avatar: ResolvedAvatarIndex,
        dataset: DatasetIndex,
    ) -> DatasetOverviewDetail:
        """同步读取数据集聚合根并统计已落盘客观背景快照的条目数量。"""
        catalog = self._dataset_repo.get_dataset(avatar, dataset)
        if catalog is None:
            raise LookupError(f"冻结数据集不存在：{dataset.get_dataset_index()}")
        covered = sum(
            1
            for item in catalog.items
            if self._background_repo.has_background(avatar, item.bvid, item.cid)
        )
        return DatasetOverviewDetail.from_entity(
            catalog, background_covered_units=covered,
        )

    def _list_steps_sync(
        self,
        avatar: ResolvedAvatarIndex,
        dataset: DatasetIndex,
        param: ListDatasetStepsParam,
    ) -> DatasetStepsPageDetail:
        """同步查询指定步号区间的脱敏步骤划分与伴生背景覆盖序号。"""
        catalog = self._dataset_repo.get_dataset(avatar, dataset)
        if catalog is None:
            raise LookupError(f"冻结数据集不存在：{dataset.get_dataset_index()}")
        total = catalog.step_count()
        end_step = (
            min(total, param.end_step)
            if param.end_step is not None
            else min(total, param.start_step + _MAX_STEPS_PER_QUERY - 1)
        )
        if param.end_step is not None and param.end_step < param.start_step:
            raise ValueError(
                f"end_step ({param.end_step}) 不能小于 start_step ({param.start_step})",
            )
        if end_step - param.start_step + 1 > _MAX_STEPS_PER_QUERY:
            end_step = param.start_step + _MAX_STEPS_PER_QUERY - 1

        steps_out: list[DatasetStepMetaInfo] = []
        for step_no in range(param.start_step, end_step + 1):
            st = catalog.get_step(step_no)
            if st is None:
                continue
            bg_seqs: list[int] = []
            for seq_no in st.seqs:
                item = catalog.get_item_by_seq(seq_no)
                if item is not None and self._background_repo.has_background(
                    avatar, item.bvid, item.cid,
                ):
                    bg_seqs.append(seq_no)
            steps_out.append(
                DatasetStepMetaInfo.from_entity(st, background_seqs=bg_seqs),
            )

        return DatasetStepsPageDetail(
            dataset_id=catalog.dataset_id,
            total_steps=total,
            steps=steps_out,
        )

    def _resolve_seq_anchor_sync(
        self,
        avatar: ResolvedAvatarIndex,
        dataset: DatasetIndex,
        seq: int,
    ) -> tuple[str, str]:
        """同步将 `(avatar, dataset, seq)` 解析为物理 `(bvid, cid)` 锚点。"""
        catalog = self._dataset_repo.get_dataset(avatar, dataset)
        if catalog is None:
            raise LookupError(f"冻结数据集不存在：{dataset.get_dataset_index()}")
        item = catalog.get_item_by_seq(seq)
        if item is None:
            raise LookupError(f"数据集 {catalog.dataset_id} 中不存在 seq={seq} 对应的资料条目")
        return item.bvid, item.cid

    async def get_dataset_overview(
        self,
        avatar: AvatarIndex,
        dataset: DatasetIndex,
    ) -> DatasetOverviewDetail:
        """异步读取冻结数据集概览与背景覆盖统计。"""
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._get_overview_sync, resolved, dataset)

    async def list_dataset_steps(
        self,
        avatar: AvatarIndex,
        dataset: DatasetIndex,
        param: ListDatasetStepsParam,
    ) -> DatasetStepsPageDetail:
        """异步分页读取冻结数据集步骤划分与背景覆盖详情。"""
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        return await asyncio.to_thread(self._list_steps_sync, resolved, dataset, param)

    async def resolve_seq_anchor(
        self,
        avatar: AvatarIndex,
        dataset: DatasetIndex,
        seq: int,
    ) -> tuple[ResolvedAvatarIndex, str, str]:
        """异步核验数字人身份并将 `(dataset, seq)` 映射为物理 `(bvid, cid)` 锚点。"""
        resolved = await require_registered_avatar(self._avatar_service, avatar)
        bvid, cid = await asyncio.to_thread(
            self._resolve_seq_anchor_sync, resolved, dataset, seq,
        )
        return resolved, bvid, cid
