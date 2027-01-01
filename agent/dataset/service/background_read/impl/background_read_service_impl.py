"""实现纯物理时间锁 `as_of` 驱动的客观背景与 PDF 只读服务（直连 `ScenarioReadService`，彻底去 `seq` 化）。"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
import logging
from pathlib import Path

from agent.common.index import ResolvedAvatarIndex
from agent.common.time_lock import (
    effective_market_as_of_date,
    is_announcement_visible,
    is_report_visible,
    parse_as_of_cutoff,
)
from agent.dataset.entity.background_entity import (
    PdfInfoEntity,
    PdfPageContentEntity,
    PdfPagesEntity,
    PdfSearchHitEntity,
    PdfSearchResultEntity,
    PdfTocEntryEntity,
)
from agent.dataset.service.background_read.dto.background_read_service_dto import (
    BackgroundAnnouncementInfo,
    BackgroundCompanyCatalogItem,
    BackgroundCompanySearchDetail,
    BackgroundMarketPricesDetail,
    BackgroundPdfInfoDetail,
    BackgroundPdfPagesDetail,
    BackgroundPdfSearchDetail,
    BackgroundReportInfo,
    CompanyBackgroundDetail,
    CompanyMarketBackgroundInfo,
    GetBackgroundMarketPricesParam,
    LivePriceTechnicalSummary,
)
from agent.dataset.storage.impl.local_file.scenario_background_repository_impl import (
    MAX_BACKGROUND_PDF_CHARS_PER_READ,
    MAX_BACKGROUND_PDF_PAGES_PER_READ,
)
from agent.dataset.storage.scenario_background_repository import (
    ScenarioBackgroundRepository,
)
from core.file import contained_path
from scenario.common.enums import BarPeriod, PriceAdjustmentMode
from scenario.common.index import SecurityCoord
from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    CorporateActionInfo,
    GetMarketPricesParam,
    ListAnnouncementsParam,
    ListCorporateActionsParam,
    ListFinancialReportsParam,
    PriceBarInfo,
    ResolveCompanyParam,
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


def make_report_doc_id(
    security_id: str, published_at: date, period_end: date, report_type: str,
) -> str:
    """生成财报 PDF 的确定性受控文档句柄。"""
    return f"fr:{security_id}:{published_at.isoformat()}:{period_end.isoformat()}_{report_type}"


def make_announcement_doc_id(
    security_id: str, published_at: date, announcement_id: str,
) -> str:
    """生成法定公告 PDF 的确定性受控文档句柄（携带披露日期以支持任意历史跨度 O(1) 定位）。"""
    return f"ann:{security_id}:{published_at.isoformat()}:{announcement_id}"


def _compute_live_price_summary(
    fwd_bars: list[PriceBarInfo],
    raw_latest: PriceBarInfo | None,
) -> LivePriceTechnicalSummary | None:
    """在内存中由定点前复权日线与当日原始 bar 实时计算高信息密度技术摘要。"""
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


def _open_verified_pdf(
    workspace_root: Path,
    scenario_root: Path,
    rel_pdf_path: str,
    doc_id: str,
):
    """校验 PDF 严格落在受控 `data/scenario/` 内、后缀合法且具备 `%PDF` 魔数后以 `pymupdf` 打开。"""
    try:
        full_path = contained_path(workspace_root, *Path(rel_pdf_path).parts)
    except ValueError as exc:
        raise OSError(f"PDF 路径越界或存在非法跳转：{doc_id}") from exc
    if not full_path.is_relative_to(scenario_root) or full_path.suffix.lower() != ".pdf":
        raise OSError(f"PDF 路径不在受控场景目录内：{doc_id}")
    if not full_path.is_file():
        raise OSError(f"本地 PDF 原件缺失：{doc_id}")

    raw_bytes = full_path.read_bytes()
    if not raw_bytes.startswith(b"%PDF"):
        raise OSError(f"目标文件不是合法 PDF 原件：{doc_id}")
    try:
        import pymupdf
    except ImportError as exc:
        raise OSError("未安装 pymupdf 依赖，无法按需读取本地 PDF 原件") from exc
    return pymupdf.open(stream=raw_bytes, filetype="pdf")


class BackgroundReadServiceImpl:
    """直连 `ScenarioReadService` 真源，以精确东八区物理时间锁交付公司背景、行情与全历史受控 PDF。"""

    def __init__(
        self,
        bg_repo: ScenarioBackgroundRepository,
        scenario_service: ScenarioReadService,
        *,
        workspace_root: Path | None = None,
    ) -> None:
        """注入可选历史快照仓储与场景客观知识真源服务。

        :param bg_repo: 历史 `scenario_background/` 只读仓储（仅用于兼容 `has_background` 概览统计）。
        :param scenario_service: `scenario` 模块提供的客观知识只读服务真源。
        :param workspace_root: 本地工作区根目录（用于校验受控 `data/scenario/` PDF 边界）。
        """
        #: 历史伴生背景仓储（兼容 `has_background`）。
        self._bg_repo = bg_repo
        #: 跨模块场景客观知识只读服务真源。
        self._scenario_service = scenario_service
        ws = workspace_root
        if ws is None:
            ws = getattr(bg_repo, "_workspace_root", None) or getattr(
                scenario_service, "_workspace_root", Path.cwd(),
            )
        self._workspace_root = Path(ws).resolve()
        self._scenario_root = (self._workspace_root / "data" / "scenario").resolve()

    def has_background(
        self, avatar: ResolvedAvatarIndex, bvid: str, cid: str,
    ) -> bool:
        """轻量探测指定视频是否具备已登记伴生背景快照（兼容旧版数据集概览统计）。"""
        return self._bg_repo.has_background(avatar, bvid, cid)

    async def _is_market_active_on(
        self,
        security_id: str,
        market_as_of: date,
        doc_as_of_date: date,
    ) -> bool:
        """判断某证券市场在 `as_of` 当时是否已存在公开记录（自动屏蔽未来 IPO 市场，如未上市的北交所或 H 股）。"""
        coord = SecurityCoord.parse(security_id)
        try:
            bars_res, rep_res, ann_res = await asyncio.gather(
                self._scenario_service.get_market_prices(
                    coord,
                    GetMarketPricesParam(
                        as_of=market_as_of,
                        adjustment=PriceAdjustmentMode.NONE,
                        period=BarPeriod.DAILY,
                        limit=1,
                    ),
                ),
                self._scenario_service.list_financial_reports(
                    coord,
                    ListFinancialReportsParam(as_of=doc_as_of_date, latest_only=True, limit=1),
                ),
                self._scenario_service.list_announcements(
                    coord,
                    ListAnnouncementsParam(as_of=doc_as_of_date, limit=1),
                ),
            )
            return bool(bars_res.bars or rep_res.reports or ann_res.announcements)
        except Exception as exc:
            logger.warning("探测市场上市状态失败 security=%s as_of=%s err=%s", security_id, doc_as_of_date, exc)
            return False

    async def resolve_companies(
        self,
        query: str,
        as_of: str | date | datetime,
        *,
        limit: int = 10,
    ) -> BackgroundCompanySearchDetail:
        """在严格 `as_of` 时间锁下检索已登记公司，透传 `as_of` 遮蔽未来更名/换号并屏蔽未来未上市市场。"""
        cutoff_cst = parse_as_of_cutoff(as_of)
        doc_as_of_date = cutoff_cst.date()
        market_as_of = effective_market_as_of_date(cutoff_cst)
        capped = max(1, min(30, limit))
        matched = await self._scenario_service.resolve_company(
            ResolveCompanyParam(query=query, limit=capped, as_of=doc_as_of_date),
        )

        async def _project_item(info) -> BackgroundCompanyCatalogItem:
            active_ids: list[str] = []
            if info.securities:
                flags = await asyncio.gather(
                    *(
                        self._is_market_active_on(sec.security_id, market_as_of, doc_as_of_date)
                        for sec in info.securities
                    ),
                )
                active_ids = [
                    sec.security_id
                    for sec, ok in zip(info.securities, flags, strict=True)
                    if ok
                ]
            return BackgroundCompanyCatalogItem.from_company_info(
                info, active_markets=active_ids,
            )

        projected = await asyncio.gather(*(_project_item(item) for item in matched))
        return BackgroundCompanySearchDetail(
            as_of_cutoff=cutoff_cst,
            query=query.strip(),
            companies=list(projected),
        )

    async def _fetch_market_live_context(
        self,
        security_id: str,
        market_as_of: date,
        *,
        include_price_summary: bool,
    ) -> tuple[LivePriceTechnicalSummary | None, list[CorporateActionInfo]]:
        """在无盘中泄露的截止日 `market_as_of` 下实时计算单只证券行情摘要与近一年除权。"""
        coord = SecurityCoord.parse(security_id)
        actions_param = ListCorporateActionsParam(
            as_of=market_as_of,
            start_date=market_as_of - timedelta(days=365),
        )
        try:
            actions_detail = await self._scenario_service.list_corporate_actions(
                coord, actions_param,
            )
            recent_actions = list(actions_detail.events)
        except Exception as exc:
            logger.warning("读取除权事件失败 security=%s as_of=%s err=%s", security_id, market_as_of, exc)
            recent_actions = []

        if not include_price_summary:
            return None, recent_actions

        try:
            fwd_series, raw_series = await asyncio.gather(
                self._scenario_service.get_market_prices(
                    coord,
                    GetMarketPricesParam(
                        as_of=market_as_of,
                        adjustment=PriceAdjustmentMode.FORWARD_AS_OF,
                        period=BarPeriod.DAILY,
                        limit=260,
                    ),
                ),
                self._scenario_service.get_market_prices(
                    coord,
                    GetMarketPricesParam(
                        as_of=market_as_of,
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
            logger.warning("实时计算行情摘要失败 security=%s as_of=%s err=%s", security_id, market_as_of, exc)
            return None, recent_actions

    async def get_company_background(
        self,
        company_query: str,
        as_of: str | date | datetime,
        *,
        include_price_summary: bool = True,
        report_limit: int = 12,
        announcement_limit: int = 30,
        announcement_start_date: date | None = None,
        announcement_keyword: str | None = None,
    ) -> CompanyBackgroundDetail:
        """在精确物理时间锁 `as_of` 下查询单家公司的行情技术摘要、全历史财报与可检索历史公告。"""
        cutoff_cst = parse_as_of_cutoff(as_of)
        market_as_of = effective_market_as_of_date(cutoff_cst)
        doc_as_of_date = cutoff_cst.date()

        if announcement_start_date is not None and announcement_start_date > doc_as_of_date:
            raise ValueError(
                f"announcement_start_date ({announcement_start_date}) 不能晚于 as_of 日期 ({doc_as_of_date})",
            )

        matched = await self._scenario_service.resolve_company(
            ResolveCompanyParam(query=company_query, limit=3, as_of=doc_as_of_date),
        )
        if not matched:
            raise LookupError(f"未在客观场景库中找到匹配公司：{company_query!r}")
        company = matched[0]

        rep_cap = max(1, min(50, report_limit))
        ann_cap = max(1, min(100, announcement_limit))
        # 默认回溯 180 天；若用户指定关键词或显式起始日则按指定起点查更早全量历史
        effective_ann_start = announcement_start_date
        if effective_ann_start is None and announcement_keyword is None:
            effective_ann_start = doc_as_of_date - timedelta(days=180)

        async def _load_one_market(sec) -> CompanyMarketBackgroundInfo | None:
            sec_id = sec.security_id
            coord = SecurityCoord.parse(sec_id)
            (summary, actions), rep_detail, ann_detail = await asyncio.gather(
                self._fetch_market_live_context(
                    sec_id,
                    market_as_of,
                    include_price_summary=include_price_summary,
                ),
                self._scenario_service.list_financial_reports(
                    coord,
                    ListFinancialReportsParam(as_of=doc_as_of_date, limit=rep_cap),
                ),
                self._scenario_service.list_announcements(
                    coord,
                    ListAnnouncementsParam(
                        as_of=doc_as_of_date,
                        start_date=effective_ann_start,
                        keyword=announcement_keyword,
                        limit=min(100, ann_cap + 20),
                    ),
                ),
            )

            reports_out = [
                BackgroundReportInfo(
                    doc_id=make_report_doc_id(
                        sec_id, r.published_at, r.period_end, r.report_type.value,
                    ),
                    published_at=r.published_at,
                    period_end=r.period_end,
                    report_type=r.report_type.value,
                    title=r.title,
                )
                for r in rep_detail.reports
                if is_report_visible(r.published_at, cutoff_cst, r.published_datetime)
            ][:rep_cap]

            anns_out = [
                BackgroundAnnouncementInfo(
                    doc_id=(
                        make_announcement_doc_id(sec_id, a.published_at, a.announcement_id)
                        if a.local_pdf_path
                        else None
                    ),
                    announcement_id=a.announcement_id,
                    published_at=a.published_at,
                    published_datetime=a.published_datetime,
                    category=a.category.value,
                    title=a.title,
                )
                for a in ann_detail.announcements
                if is_announcement_visible(a.published_at, a.published_datetime, cutoff_cst)
            ][:ann_cap]

            # 自动屏蔽截至 as_of 尚未上市的未来市场（如拟上市北交所或未来增发 H 股；忽略新三板上市前除权记录）
            if summary is None and not reports_out and not anns_out:
                if include_price_summary or not await self._is_market_active_on(
                    sec_id, market_as_of, doc_as_of_date,
                ):
                    return None

            return CompanyMarketBackgroundInfo(
                security_id=sec_id,
                exchange=sec.exchange.value,
                code=sec.code,
                currency=sec.currency.value,
                market_segment=sec.market_segment.value if sec.market_segment else None,
                listing_history=list(sec.listing_history),
                predecessor_security_id=sec.predecessor_security_id,
                successor_security_id=sec.successor_security_id,
                price_summary=summary,
                recent_corporate_actions=actions,
                financial_reports=reports_out,
                announcements=anns_out,
            )

        raw_markets = await asyncio.gather(
            *(_load_one_market(sec) for sec in company.securities),
        )
        markets_out = [m for m in raw_markets if m is not None]
        return CompanyBackgroundDetail(
            as_of_cutoff=cutoff_cst,
            market_as_of=market_as_of,
            company_id=company.company_id,
            canonical_name=company.canonical_name,
            aliases=list(company.aliases),
            markets=markets_out,
        )

    async def get_market_prices(
        self,
        param: GetBackgroundMarketPricesParam,
    ) -> BackgroundMarketPricesDetail:
        """在无盘中泄露的物理时间锁下实时返回指定证券的 K 线明细。"""
        cutoff_cst = parse_as_of_cutoff(param.as_of)
        market_as_of = effective_market_as_of_date(cutoff_cst)
        coord = SecurityCoord.parse(param.security_id.strip().upper())
        series = await self._scenario_service.get_market_prices(
            coord,
            GetMarketPricesParam(
                as_of=market_as_of,
                adjustment=param.adjustment,
                period=param.period,
                limit=param.lookback_bars,
            ),
        )
        return BackgroundMarketPricesDetail(
            security_id=series.security_id,
            canonical_name=series.canonical_name,
            currency=series.currency.value,
            as_of_cutoff=cutoff_cst,
            market_as_of=market_as_of,
            adjustment=series.adjustment,
            period=series.period,
            bars=series.bars,
        )

    async def _resolve_verified_pdf_rel_path(
        self,
        doc_id: str,
        cutoff_cst: datetime,
    ) -> str:
        """依据 `doc_id` 向 `ScenarioReadService` 反查原件路径，并强制校验披露时刻 `<= cutoff_cst`。"""
        cleaned = doc_id.strip()
        parts = cleaned.split(":")
        if len(parts) < 3:
            raise LookupError(f"非法文档句柄格式：{doc_id!r}")

        prefix = parts[0].lower()
        security_id = parts[1].strip().upper()
        try:
            coord = SecurityCoord.parse(security_id)
        except ValueError as exc:
            raise LookupError(f"文档句柄中的证券标识非法：{doc_id!r}") from exc

        if prefix == "fr":
            if len(parts) != 4:
                raise LookupError(f"非法财报文档句柄格式：{doc_id!r}")
            pub_date = date.fromisoformat(parts[2])
            if not is_report_visible(pub_date, cutoff_cst):
                raise LookupError(
                    f"时间锁拦截：财报 {doc_id} 披露日 {pub_date.isoformat()} 晚于当前观测时刻 {cutoff_cst.isoformat()}",
                )
            period_type_tag = parts[3]
            rep_list = await self._scenario_service.list_financial_reports(
                coord,
                ListFinancialReportsParam(as_of=pub_date, limit=50),
            )
            for item in rep_list.reports:
                tag = f"{item.period_end.isoformat()}_{item.report_type.value}"
                if item.published_at == pub_date and tag == period_type_tag:
                    if not is_report_visible(item.published_at, cutoff_cst, item.published_datetime):
                        raise LookupError(
                            f"精确时间锁拦截：财报 {doc_id} 披露时间 ({item.published_datetime or item.published_at}) "
                            f"晚于当前观测时刻 {cutoff_cst.isoformat()}",
                        )
                    return item.local_pdf_path
            raise LookupError(f"未在客观场景库中找到截至 {cutoff_cst.isoformat()} 已披露的财报：{doc_id}")

        if prefix == "ann":
            if len(parts) == 4:
                pub_date = date.fromisoformat(parts[2])
                ann_id = parts[3]
                if pub_date > cutoff_cst.date():
                    raise LookupError(
                        f"时间锁拦截：公告 {doc_id} 披露日 {pub_date.isoformat()} 晚于当前观测时刻 {cutoff_cst.isoformat()}",
                    )
                ann_list = await self._scenario_service.list_announcements(
                    coord,
                    ListAnnouncementsParam(
                        as_of=pub_date,
                        start_date=pub_date,
                        only_with_local_pdf=True,
                        limit=100,
                    ),
                )
            elif len(parts) == 3:
                # 兼容旧版 3 段式 ann:<security_id>:<announcement_id>
                ann_id = parts[2]
                ann_list = await self._scenario_service.list_announcements(
                    coord,
                    ListAnnouncementsParam(
                        as_of=cutoff_cst.date(),
                        only_with_local_pdf=True,
                        limit=100,
                    ),
                )
            else:
                raise LookupError(f"非法公告文档句柄格式：{doc_id!r}")

            for item in ann_list.announcements:
                if item.announcement_id != ann_id:
                    continue
                if not is_announcement_visible(item.published_at, item.published_datetime, cutoff_cst):
                    raise LookupError(
                        f"精确时间锁拦截：公告 {doc_id} 披露时间 ({item.published_datetime or item.published_at}) "
                        f"晚于当前观测时刻 {cutoff_cst.isoformat()}",
                    )
                if not item.local_pdf_path:
                    raise LookupError(f"公告 {doc_id} 无本地 PDF 原件")
                return item.local_pdf_path
            raise LookupError(
                f"未找到截至 {cutoff_cst.isoformat()} 已公开披露的公告 PDF：{doc_id}（不存在或晚于当前时间锁）",
            )

        raise LookupError(f"不支持的文档句柄前缀：{doc_id!r}")

    def _get_pdf_info_sync(self, rel_pdf_path: str, doc_id: str) -> PdfInfoEntity:
        doc = _open_verified_pdf(self._workspace_root, self._scenario_root, rel_pdf_path, doc_id)
        try:
            toc = tuple(
                PdfTocEntryEntity(level=int(lv), title=str(title).strip(), page=int(pg))
                for lv, title, pg in doc.get_toc()[:200]
            )
            cover_preview = ""
            if not toc and len(doc) > 0:
                cover_preview = doc[0].get_text("text").strip()[:400]
            return PdfInfoEntity(
                doc_id=doc_id,
                total_pages=len(doc),
                toc=toc,
                cover_preview=cover_preview,
            )
        finally:
            doc.close()

    def _search_pdf_sync(
        self, rel_pdf_path: str, doc_id: str, query: str, max_hits: int,
    ) -> PdfSearchResultEntity:
        cleaned_q = query.strip()
        if not cleaned_q:
            raise ValueError("检索关键词 query 不能为空")
        capped = max(1, min(30, max_hits))
        doc = _open_verified_pdf(self._workspace_root, self._scenario_root, rel_pdf_path, doc_id)
        try:
            hits: list[PdfSearchHitEntity] = []
            lower_q = cleaned_q.lower()
            for idx in range(len(doc)):
                text = doc[idx].get_text("text")
                pos = text.lower().find(lower_q)
                if pos == -1:
                    continue
                left = max(0, pos - 80)
                right = min(len(text), pos + len(cleaned_q) + 140)
                snippet = text[left:right].replace("\n", " ").strip()
                hits.append(PdfSearchHitEntity(page=idx + 1, snippet=snippet))
                if len(hits) >= capped:
                    break
            return PdfSearchResultEntity(
                doc_id=doc_id,
                query=cleaned_q,
                total_pages=len(doc),
                hits=tuple(hits),
            )
        finally:
            doc.close()

    def _read_pdf_pages_sync(
        self, rel_pdf_path: str, doc_id: str, start_page: int, end_page: int,
    ) -> PdfPagesEntity:
        if start_page < 1 or end_page < start_page:
            raise ValueError(f"非法页码区间：{start_page}..{end_page}")
        if end_page - start_page + 1 > MAX_BACKGROUND_PDF_PAGES_PER_READ:
            raise ValueError(
                f"单次最多读取 {MAX_BACKGROUND_PDF_PAGES_PER_READ} 页 PDF（当前请求 {start_page}..{end_page}），"
                "请先用 get_background_pdf_info 或 search_background_pdf 定位页码后再分页读取",
            )
        doc = _open_verified_pdf(self._workspace_root, self._scenario_root, rel_pdf_path, doc_id)
        try:
            total = len(doc)
            if start_page > total:
                raise ValueError(f"起始页 {start_page} 超过文档总页数 {total}")
            actual_end = min(total, end_page)
            pages_out: list[PdfPageContentEntity] = []
            acc_chars = 0
            truncated = False
            for page_no in range(start_page, actual_end + 1):
                text = doc[page_no - 1].get_text("text").strip()
                if acc_chars + len(text) > MAX_BACKGROUND_PDF_CHARS_PER_READ:
                    remain = max(0, MAX_BACKGROUND_PDF_CHARS_PER_READ - acc_chars)
                    text = text[:remain] + "\n...[达到单次字符上限，请缩小页码范围续读]"
                    pages_out.append(PdfPageContentEntity(page=page_no, text=text))
                    truncated = True
                    break
                pages_out.append(PdfPageContentEntity(page=page_no, text=text))
                acc_chars += len(text)
            return PdfPagesEntity(
                doc_id=doc_id,
                total_pages=total,
                start_page=start_page,
                end_page=actual_end,
                truncated=truncated,
                pages=tuple(pages_out),
            )
        finally:
            doc.close()

    async def get_pdf_info(
        self, doc_id: str, as_of: str | date | datetime,
    ) -> BackgroundPdfInfoDetail:
        """读取经物理时间锁校验后的受控 PDF 元信息与书签大纲。"""
        cutoff_cst = parse_as_of_cutoff(as_of)
        rel_path = await self._resolve_verified_pdf_rel_path(doc_id, cutoff_cst)
        entity = await asyncio.to_thread(self._get_pdf_info_sync, rel_path, doc_id)
        return BackgroundPdfInfoDetail.from_entity(entity)

    async def search_pdf(
        self,
        doc_id: str,
        as_of: str | date | datetime,
        query: str,
        *,
        max_hits: int = 15,
    ) -> BackgroundPdfSearchDetail:
        """在经物理时间锁校验后的受控 PDF 内按关键词检索命中页码与上下文摘录。"""
        cutoff_cst = parse_as_of_cutoff(as_of)
        rel_path = await self._resolve_verified_pdf_rel_path(doc_id, cutoff_cst)
        entity = await asyncio.to_thread(self._search_pdf_sync, rel_path, doc_id, query, max_hits)
        return BackgroundPdfSearchDetail.from_entity(entity)

    async def read_pdf_pages(
        self,
        doc_id: str,
        as_of: str | date | datetime,
        *,
        start_page: int,
        end_page: int,
    ) -> BackgroundPdfPagesDetail:
        """按页码区间分页读取经物理时间锁校验后的受控 PDF 正文（硬上限 10 页）。"""
        cutoff_cst = parse_as_of_cutoff(as_of)
        rel_path = await self._resolve_verified_pdf_rel_path(doc_id, cutoff_cst)
        entity = await asyncio.to_thread(
            self._read_pdf_pages_sync, rel_path, doc_id, start_page, end_page,
        )
        return BackgroundPdfPagesDetail.from_entity(entity)
