"""实现冻结数据集伴生客观背景只读组合服务（实时行情指标计算 + 三道铁闸 PDF 代理）。"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
import logging

from agent.common.index import ResolvedAvatarIndex
from agent.dataset.entity.background_entity import BackgroundManifestEntity
from agent.dataset.service.background_read.dto.background_read_service_dto import (
    BackgroundAnnouncementInfo,
    BackgroundCompanyCatalogItem,
    BackgroundMarketPricesDetail,
    BackgroundOverviewDetail,
    BackgroundPdfInfoDetail,
    BackgroundPdfPagesDetail,
    BackgroundPdfSearchDetail,
    BackgroundReportInfo,
    CompanyBackgroundDetail,
    CompanyMarketBackgroundInfo,
    GetBackgroundMarketPricesParam,
    LivePriceTechnicalSummary,
    MarketDataRefInfo,
)
from agent.dataset.storage.scenario_background_repository import (
    ScenarioBackgroundRepository,
)
from scenario.common.enums import BarPeriod, PriceAdjustmentMode
from scenario.common.index import SecurityCoord
from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    CorporateActionInfo,
    GetMarketPricesParam,
    ListCorporateActionsParam,
    PriceBarInfo,
)
from scenario.knowledge.service.scenario_read.scenario_read_service import (
    ScenarioReadService,
)

logger = logging.getLogger(__name__)


def _to_float(raw: object) -> float | None:
    """将 Decimal/字符串安全转为浮点数。"""
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _compute_live_price_summary(
    fwd_bars: list[PriceBarInfo],
    raw_latest: PriceBarInfo | None,
) -> LivePriceTechnicalSummary | None:
    """在内存中由定点前复权日线与当日原始 bar 实时计算高信息密度技术摘要。

    :param fwd_bars: 按 `trade_date` 升序排列的 `forward_as_of` 日线列表（最多 260 根）。
    :param raw_latest: 最新交易日的不复权原始日线 bar。
    :returns: 实时技术摘要 DTO；无行情数据时返回 None。
    """
    if not fwd_bars:
        return None

    latest_fwd = fwd_bars[-1]
    latest_raw = raw_latest or latest_fwd
    closes = [float(bar.close) for bar in fwd_bars]
    highs = [float(bar.high) for bar in fwd_bars]
    lows = [float(bar.low) for bar in fwd_bars]
    n = len(closes)
    cur_close = closes[-1]

    def _pct_change(offset: int) -> float | None:
        if n <= offset:
            return None
        base = closes[-1 - offset]
        if base <= 0:
            return None
        return round((cur_close / base - 1.0) * 100.0, 2)

    def _ma(window: int) -> float | None:
        if n < window:
            return None
        return round(sum(closes[-window:]) / window, 4)

    high_60 = round(max(highs[-60:]), 4) if n >= 1 else None
    low_60 = round(min(lows[-60:]), 4) if n >= 1 else None
    high_250 = round(max(highs[-250:]), 4) if n >= 1 else None
    low_250 = round(min(lows[-250:]), 4) if n >= 1 else None

    drawdown_250: float | None = None
    if high_250 is not None and high_250 > 0:
        drawdown_250 = round((cur_close / high_250 - 1.0) * 100.0, 2)

    vol_ratio_20: float | None = None
    latest_vol = _to_float(latest_raw.volume)
    if latest_vol is not None and n >= 2:
        recent_vols = [
            v for v in (_to_float(b.volume) for b in fwd_bars[-20:])
            if v is not None and v > 0
        ]
        if recent_vols:
            avg_vol = sum(recent_vols) / len(recent_vols)
            if avg_vol > 0:
                vol_ratio_20 = round(latest_vol / avg_vol, 2)

    return LivePriceTechnicalSummary(
        latest_trade_date=latest_raw.trade_date,
        latest_raw_close=round(float(latest_raw.close), 4),
        latest_raw_high=round(float(latest_raw.high), 4),
        latest_raw_low=round(float(latest_raw.low), 4),
        latest_volume=latest_vol,
        latest_amount=_to_float(latest_raw.amount),
        pct_change_1d=_pct_change(1),
        pct_change_5d=_pct_change(5),
        pct_change_20d=_pct_change(20),
        pct_change_60d=_pct_change(60),
        pct_change_120d=_pct_change(120),
        pct_change_250d=_pct_change(250),
        ma5=_ma(5),
        ma10=_ma(10),
        ma20=_ma(20),
        ma60=_ma(60),
        ma120=_ma(120),
        ma250=_ma(250),
        high_60d=high_60,
        low_60d=low_60,
        high_250d=high_250,
        low_250d=low_250,
        drawdown_from_250d_high_pct=drawdown_250,
        volume_ratio_20d=vol_ratio_20,
    )


class BackgroundReadServiceImpl:
    """组合客观背景仓储与 `ScenarioReadService`，向上交付零泄露、零冗余的按需背景查询服务。"""

    def __init__(
        self,
        bg_repo: ScenarioBackgroundRepository,
        scenario_service: ScenarioReadService,
    ) -> None:
        """注入伴生背景只读仓储与场景客观行情只读服务。

        :param bg_repo: 本地 `scenario_background/` 只读仓储。
        :param scenario_service: `scenario` 模块提供的 `as_of` 时间锁行情与除权只读服务。
        """
        #: 客观背景只读仓储。
        self._bg_repo = bg_repo
        #: 跨模块场景客观知识只读服务。
        self._scenario_service = scenario_service

    def has_background(
        self, avatar: ResolvedAvatarIndex, bvid: str, cid: str,
    ) -> bool:
        """轻量检查指定 `(bvid, cid)` 是否已存在背景快照。"""
        return self._bg_repo.has_background(avatar, bvid, cid)

    async def _require_manifest(
        self, avatar: ResolvedAvatarIndex, bvid: str, cid: str,
    ) -> BackgroundManifestEntity:
        """异步加载并校验单期背景总表；缺失时抛出 `LookupError`。"""
        manifest = await asyncio.to_thread(self._bg_repo.get_manifest, avatar, bvid, cid)
        if manifest is None:
            raise LookupError(f"视频 ({bvid}, {cid}) 尚未生成客观背景快照")
        return manifest

    async def get_overview(
        self, avatar: ResolvedAvatarIndex, bvid: str, cid: str,
    ) -> BackgroundOverviewDetail:
        """读取单期视频的客观背景轻概览（无背景时优雅返回 `available=False`）。"""
        manifest = await asyncio.to_thread(self._bg_repo.get_manifest, avatar, bvid, cid)
        if manifest is None:
            return BackgroundOverviewDetail(available=False)
        return BackgroundOverviewDetail(
            available=True,
            as_of=manifest.as_of,
            companies=[
                BackgroundCompanyCatalogItem.from_entity(item)
                for item in manifest.companies
            ],
            allowed_pdf_count=len(manifest.allowed_docs),
        )

    async def _fetch_market_live_context(
        self,
        security_id: str,
        as_of: date,
        *,
        include_price_summary: bool,
    ) -> tuple[LivePriceTechnicalSummary | None, list[CorporateActionInfo]]:
        """在硬锁 `as_of` 下从 `ScenarioReadService` 实时计算单只证券行情摘要与近一年除权。"""
        coord = SecurityCoord.parse(security_id)
        actions_param = ListCorporateActionsParam(
            as_of=as_of,
            start_date=as_of - timedelta(days=365),
        )
        try:
            actions_detail = await self._scenario_service.list_corporate_actions(
                coord, actions_param,
            )
            recent_actions = list(actions_detail.events)
        except Exception as exc:
            logger.warning("读取除权事件失败 security=%s as_of=%s err=%s", security_id, as_of, exc)
            recent_actions = []

        if not include_price_summary:
            return None, recent_actions

        try:
            fwd_series, raw_series = await asyncio.gather(
                self._scenario_service.get_market_prices(
                    coord,
                    GetMarketPricesParam(
                        as_of=as_of,
                        adjustment=PriceAdjustmentMode.FORWARD_AS_OF,
                        period=BarPeriod.DAILY,
                        limit=260,
                    ),
                ),
                self._scenario_service.get_market_prices(
                    coord,
                    GetMarketPricesParam(
                        as_of=as_of,
                        adjustment=PriceAdjustmentMode.NONE,
                        period=BarPeriod.DAILY,
                        limit=1,
                    ),
                ),
            )
            raw_latest = raw_series.bars[-1] if raw_series.bars else None
            summary = _compute_live_price_summary(fwd_series.bars, raw_latest)
            return summary, recent_actions
        except Exception as exc:
            logger.warning("实时计算行情摘要失败 security=%s as_of=%s err=%s", security_id, as_of, exc)
            return None, recent_actions

    async def get_company_background(
        self,
        avatar: ResolvedAvatarIndex,
        bvid: str,
        cid: str,
        company_query: str,
        *,
        include_price_summary: bool = True,
    ) -> CompanyBackgroundDetail:
        """按公司查询词加载单家公司背景索引，并实时计算行情技术摘要与近一年除权。"""
        manifest = await self._require_manifest(avatar, bvid, cid)
        entry = manifest.find_company(company_query)
        if entry is None:
            names = ", ".join(c.canonical_name for c in manifest.companies)
            raise LookupError(
                f"未在当期客观背景白名单中找到公司 '{company_query}'（本期可选：{names}）",
            )

        company_bg = await asyncio.to_thread(
            self._bg_repo.get_company_background, avatar, manifest, entry.file,
        )

        # 并发为该公司所有活跃上市市场（如 A+H）实时拉取行情摘要与除权。
        live_results = await asyncio.gather(
            *(
                self._fetch_market_live_context(
                    mkt.security_id,
                    manifest.as_of,
                    include_price_summary=include_price_summary,
                )
                for mkt in company_bg.markets
            ),
        )

        markets_out: list[CompanyMarketBackgroundInfo] = []
        for mkt, (summary, actions) in zip(company_bg.markets, live_results):
            markets_out.append(
                CompanyMarketBackgroundInfo(
                    security_id=mkt.security_id,
                    exchange=mkt.exchange,
                    code=mkt.code,
                    currency=mkt.currency,
                    market_data_ref=MarketDataRefInfo.from_entity(mkt.market_data_ref),
                    price_summary=summary,
                    recent_corporate_actions=actions,
                    financial_reports=[
                        BackgroundReportInfo.from_entity(r) for r in mkt.financial_reports
                    ],
                    announcements=[
                        BackgroundAnnouncementInfo.from_entity(a) for a in mkt.announcements
                    ],
                ),
            )

        return CompanyBackgroundDetail(
            as_of=manifest.as_of,
            company_id=company_bg.company_id,
            canonical_name=company_bg.canonical_name,
            aliases=list(company_bg.aliases),
            markets=markets_out,
        )

    async def get_market_prices(
        self,
        avatar: ResolvedAvatarIndex,
        bvid: str,
        cid: str,
        param: GetBackgroundMarketPricesParam,
    ) -> BackgroundMarketPricesDetail:
        """校验目标证券属于当期白名单公司后，在硬锁 `as_of` 下实时返回 K 线明细。"""
        manifest = await self._require_manifest(avatar, bvid, cid)
        allowed_securities = {
            sec.upper(): sec
            for comp in manifest.companies
            for sec in comp.active_markets
        }
        canonical_sec = allowed_securities.get(param.security_id.strip().upper())
        if canonical_sec is None:
            raise LookupError(
                f"证券 '{param.security_id}' 不在当期客观背景白名单市场内",
            )

        coord = SecurityCoord.parse(canonical_sec)
        series = await self._scenario_service.get_market_prices(
            coord,
            GetMarketPricesParam(
                as_of=manifest.as_of,
                adjustment=param.adjustment,
                period=param.period,
                limit=param.lookback_bars,
            ),
        )
        return BackgroundMarketPricesDetail(
            security_id=series.security_id,
            canonical_name=series.canonical_name,
            currency=series.currency.value,
            as_of=series.as_of,
            adjustment=series.adjustment,
            period=series.period,
            bars=series.bars,
        )

    async def get_pdf_info(
        self, avatar: ResolvedAvatarIndex, bvid: str, cid: str, doc_id: str,
    ) -> BackgroundPdfInfoDetail:
        """读取当期白名单 PDF 元信息与书签大纲。"""
        manifest = await self._require_manifest(avatar, bvid, cid)
        entity = await asyncio.to_thread(self._bg_repo.get_pdf_info, manifest, doc_id)
        return BackgroundPdfInfoDetail.from_entity(entity)

    async def search_pdf(
        self,
        avatar: ResolvedAvatarIndex,
        bvid: str,
        cid: str,
        doc_id: str,
        query: str,
        *,
        max_hits: int = 15,
    ) -> BackgroundPdfSearchDetail:
        """在当期白名单 PDF 内按关键词检索命中页码与局部上下文摘录。"""
        manifest = await self._require_manifest(avatar, bvid, cid)
        entity = await asyncio.to_thread(
            self._bg_repo.search_pdf, manifest, doc_id, query, max_hits=max_hits,
        )
        return BackgroundPdfSearchDetail.from_entity(entity)

    async def read_pdf_pages(
        self,
        avatar: ResolvedAvatarIndex,
        bvid: str,
        cid: str,
        doc_id: str,
        *,
        start_page: int,
        end_page: int,
    ) -> BackgroundPdfPagesDetail:
        """按页码区间分页读取当期白名单 PDF 正文（硬上限 10 页）。"""
        manifest = await self._require_manifest(avatar, bvid, cid)
        entity = await asyncio.to_thread(
            self._bg_repo.read_pdf_pages,
            manifest,
            doc_id,
            start_page=start_page,
            end_page=end_page,
        )
        return BackgroundPdfPagesDetail.from_entity(entity)
