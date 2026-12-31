"""实现令牌门控客观背景只读服务：按 `dispatch_token` 严格收窄合法 `seq` 并映射至 `(bvid, cid)`。"""

from __future__ import annotations

import asyncio

from agent.common.avatar_guard import require_registered_avatar
from agent.common.errors import InvalidStateTransitionError, TokenPermissionError
from agent.common.index import (
    AvatarIndex,
    DispatchTokenIndex,
    ResolvedAvatarIndex,
)
from agent.dataset.service.background_read.background_read_service import (
    BackgroundReadService,
)
from agent.dataset.service.background_read.dto.background_read_service_dto import (
    BackgroundMarketPricesDetail,
    BackgroundOverviewDetail,
    BackgroundPdfInfoDetail,
    BackgroundPdfPagesDetail,
    BackgroundPdfSearchDetail,
    CompanyBackgroundDetail,
    GetBackgroundMarketPricesParam,
)
from agent.dataset.storage.frozen_dataset_repository import FrozenDatasetRepository
from agent.training.entity.experiment_entity import (
    TokenStatus,
    WorkerRole,
)
from agent.training.storage.experiment_state_repository import (
    ExperimentStateRepository,
)
from ingestion.service.avatar_read.avatar_read_service import AvatarReadService

#: 允许读取客观世界背景的子代理角色（严格排除 A2/B3 裁判角色，防止裁判偏离官方采分点）。
_ALLOWED_BACKGROUND_ROLES = frozenset({
    WorkerRole.A1_FORWARD_ACTOR,
    WorkerRole.B2_REGRESSION_ACTOR,
    WorkerRole.B1_TRAINER,
})


class TrainingBackgroundServiceImpl:
    """将 `(avatar, dispatch_token, seq)` 令牌鉴权与 `(bvid, cid)` 背景读取解耦，跨状态机版本通用。"""

    def __init__(
        self,
        avatar_service: AvatarReadService,
        dataset_repo: FrozenDatasetRepository,
        state_repo: ExperimentStateRepository,
        background_read_service: BackgroundReadService,
    ) -> None:
        """注入数字人只读服务、冻结数据集仓储、实验状态仓储与伴生背景只读服务。

        :param avatar_service: 采集模块数字人身份只读服务。
        :param dataset_repo: 冻结数据集只读仓储（用于将 `seq` 映射为物理 `(bvid, cid)`）。
        :param state_repo: 实验与派工令牌状态仓储。
        :param background_read_service: 数据层伴生客观背景只读组合服务。
        """
        #: 数字人身份只读服务。
        self._avatar_service = avatar_service
        #: 冻结数据集只读仓储。
        self._dataset_repo = dataset_repo
        #: 实验主状态与派工令牌仓储。
        self._state_repo = state_repo
        #: 数据层伴生客观背景只读服务。
        self._bg_service = background_read_service

    def _authorize_seq_to_video_sync(
        self,
        avatar: ResolvedAvatarIndex,
        token: DispatchTokenIndex,
        seq: int,
    ) -> tuple[str, str]:
        """同步校验令牌角色与有效态，确认 `seq` 处于令牌授权范围内并解析为物理 `(bvid, cid)`。

        :param avatar: 已核验数字人身份索引。
        :param token: 子代理派工令牌索引。
        :param seq: 请求查询的 1 基资料序号。
        :returns: 物理来源锚点 `(bvid, cid)` 二元组。
        :raises TokenPermissionError: 令牌无效、已核销、角色无权或 `seq` 越出授权边界。
        :raises InvalidStateTransitionError: 所属实验已终态。
        :raises LookupError: 数据集或目标 `seq` 不存在。
        """
        ctx = self._state_repo.find_token_context(avatar, token)
        if ctx is None:
            raise TokenPermissionError("无效的派工令牌：未找到匹配的实验或单步记录")
        if ctx.experiment.status.is_terminal():
            raise InvalidStateTransitionError(
                f"实验已处于终态（{ctx.experiment.status.value}），拒绝继续读取背景",
            )
        if ctx.token.status != TokenStatus.ISSUED:
            raise TokenPermissionError(
                f"派工令牌已失效（当前状态：{ctx.token.status.value}），禁止重复使用",
            )
        if ctx.token.role not in _ALLOWED_BACKGROUND_ROLES:
            raise TokenPermissionError(
                f"角色越权：当前令牌角色为 {ctx.token.role.value}，仅作答/训练子代理允许读取客观背景",
            )

        catalog = self._dataset_repo.get_dataset(avatar, ctx.experiment)
        if catalog is None:
            raise LookupError(f"冻结数据集不存在：{ctx.experiment.dataset_id}")

        # 严格收窄合法 seq 范围：
        # - A1/B2 作答分片：仅允许查询本分片考题实际涉及的 seq 集合（绝不泄露同步其他题或未来题）；
        # - B1 训练槽位：仅允许查询 1..current_step 已解锁步内的 seq（绝不泄露未来步）。
        if ctx.token.role in (WorkerRole.A1_FORWARD_ACTOR, WorkerRole.B2_REGRESSION_ACTOR):
            allowed_seqs = {coord.seq for coord in ctx.token.keys}
            if seq not in allowed_seqs:
                raise TokenPermissionError(
                    f"越界背景读取被拒绝：seq={seq} 不在当前作答分片授权序号集合内",
                )
        elif ctx.token.role == WorkerRole.B1_TRAINER:
            step_entity = catalog.get_step(ctx.step_state.step)
            if step_entity is None:
                raise LookupError(f"当前步 Step {ctx.step_state.step} 在数据集中不存在")
            if seq < 1 or seq > step_entity.end_seq:
                raise TokenPermissionError(
                    f"越界背景读取被拒绝：seq={seq} 超出当前已解锁步 Step {ctx.step_state.step} 上限（end_seq={step_entity.end_seq}）",
                )

        item = catalog.get_item_by_seq(seq)
        if item is None:
            raise LookupError(f"数据集中不存在 seq={seq} 对应的资料条目")
        return item.bvid, item.cid

    async def _resolve_authorized_target(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        seq: int,
    ) -> tuple[ResolvedAvatarIndex, str, str]:
        """异步核验数字人身份并执行令牌与 `seq` 权限解析。"""
        resolved_avatar = await require_registered_avatar(self._avatar_service, avatar)
        bvid, cid = await asyncio.to_thread(
            self._authorize_seq_to_video_sync, resolved_avatar, token, seq,
        )
        return resolved_avatar, bvid, cid

    async def get_background_overview(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        seq: int,
    ) -> BackgroundOverviewDetail:
        """读取授权 `seq` 的客观背景轻概览。"""
        resolved_avatar, bvid, cid = await self._resolve_authorized_target(avatar, token, seq)
        return await self._bg_service.get_overview(resolved_avatar, bvid, cid)

    async def get_company_background(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        seq: int,
        company_query: str,
        *,
        include_price_summary: bool = True,
    ) -> CompanyBackgroundDetail:
        """读取授权 `seq` 下单家公司的客观背景索引与实时行情技术摘要。"""
        resolved_avatar, bvid, cid = await self._resolve_authorized_target(avatar, token, seq)
        return await self._bg_service.get_company_background(
            resolved_avatar,
            bvid,
            cid,
            company_query,
            include_price_summary=include_price_summary,
        )

    async def get_background_market_prices(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        seq: int,
        param: GetBackgroundMarketPricesParam,
    ) -> BackgroundMarketPricesDetail:
        """在硬锁该 `seq` 历史发布日下，实时返回白名单证券的 K 线明细。"""
        resolved_avatar, bvid, cid = await self._resolve_authorized_target(avatar, token, seq)
        return await self._bg_service.get_market_prices(resolved_avatar, bvid, cid, param)

    async def get_background_pdf_info(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        seq: int,
        doc_id: str,
    ) -> BackgroundPdfInfoDetail:
        """读取授权 `seq` 白名单 PDF 的总页数与书签目录。"""
        resolved_avatar, bvid, cid = await self._resolve_authorized_target(avatar, token, seq)
        return await self._bg_service.get_pdf_info(resolved_avatar, bvid, cid, doc_id)

    async def search_background_pdf(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        seq: int,
        doc_id: str,
        query: str,
        *,
        max_hits: int = 15,
    ) -> BackgroundPdfSearchDetail:
        """在授权 `seq` 白名单 PDF 内检索关键词命中页码与摘录。"""
        resolved_avatar, bvid, cid = await self._resolve_authorized_target(avatar, token, seq)
        return await self._bg_service.search_pdf(
            resolved_avatar, bvid, cid, doc_id, query, max_hits=max_hits,
        )

    async def read_background_pdf_pages(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        seq: int,
        doc_id: str,
        *,
        start_page: int,
        end_page: int,
    ) -> BackgroundPdfPagesDetail:
        """分页读取授权 `seq` 白名单 PDF 正文（硬上限 10 页）。"""
        resolved_avatar, bvid, cid = await self._resolve_authorized_target(avatar, token, seq)
        return await self._bg_service.read_pdf_pages(
            resolved_avatar, bvid, cid, doc_id, start_page=start_page, end_page=end_page,
        )
