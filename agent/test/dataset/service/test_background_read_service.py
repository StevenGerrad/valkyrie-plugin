"""测试纯物理时间锁 `as_of` 驱动的客观背景只读服务（盘中 T-1、当日盘后过滤、全历史检索与未来 PDF 硬拦截）。"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

import pymupdf

from agent.dataset.service.background_read.dto.background_read_service_dto import (
    GetBackgroundMarketPricesParam,
)
from agent.dataset.service.background_read.impl.background_read_service_impl import (
    BackgroundReadServiceImpl,
    make_announcement_doc_id,
    make_report_doc_id,
)
from agent.dataset.storage.impl.local_file.scenario_background_repository_impl import (
    LocalScenarioBackgroundRepository,
)
from scenario.common.enums import (
    AnnouncementCategory,
    BarPeriod,
    Currency,
    Exchange,
    PriceAdjustmentMode,
    ReportType,
)
from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    AnnouncementInfo,
    AnnouncementListDetail,
    CompanyInfo,
    CorporateActionListDetail,
    FinancialReportInfo,
    FinancialReportListDetail,
    MarketPriceSeriesDetail,
    PriceBarInfo,
    SecurityInfo,
)


class _FakeScenarioReadService:
    """确定性场景真源桩，用于验证实时均线、盘中 T-1 行情、同日盘后公告拦截与受控 PDF 分页。"""

    def __init__(self, pdf_rel: str, ann_pdf_rel: str, bar_count: int = 80) -> None:
        self._pdf_rel = pdf_rel
        self._ann_pdf_rel = ann_pdf_rel
        self._bar_count = bar_count
        self.last_market_as_of: date | None = None

    async def resolve_company(self, param):
        if "万科" in param.query or "000002" in param.query:
            return [
                CompanyInfo(
                    company_id=3,
                    canonical_name="万科A",
                    aliases=["万科"],
                    securities=[
                        SecurityInfo(
                            security_id="SZSE.000002",
                            exchange=Exchange.SZSE,
                            code="000002",
                            issuer_name="万科企业股份有限公司",
                            currency=Currency.CNY,
                        ),
                    ],
                ),
            ]
        return []

    async def get_market_prices(self, security, param) -> MarketPriceSeriesDetail:
        self.last_market_as_of = param.as_of
        total = min(self._bar_count, param.limit or self._bar_count)
        start_d = param.as_of - timedelta(days=total)
        bars: list[PriceBarInfo] = []
        for i in range(total):
            px = Decimal(str(round(10.0 + i * 0.1, 4)))
            d = start_d + timedelta(days=i + 1)
            bars.append(
                PriceBarInfo(
                    trade_date=d,
                    period_start_date=d,
                    open=px,
                    high=px + Decimal("0.2"),
                    low=px - Decimal("0.2"),
                    close=px,
                    volume=Decimal("1000000"),
                    amount=Decimal("15000000"),
                    adjustment_factor=Decimal("1"),
                ),
            )
        return MarketPriceSeriesDetail(
            company_id=3,
            security_id=security.get_security_coord().get_security_id(),
            canonical_name="万科A",
            currency=Currency.CNY,
            as_of=param.as_of,
            adjustment=param.adjustment,
            period=param.period,
            bars=bars,
        )

    async def list_corporate_actions(self, security, param) -> CorporateActionListDetail:
        return CorporateActionListDetail(
            company_id=3,
            security_id=security.get_security_coord().get_security_id(),
            canonical_name="万科A",
            currency=Currency.CNY,
            as_of=param.as_of,
            events=[],
        )

    async def list_financial_reports(self, security, param) -> FinancialReportListDetail:
        all_reps = [
            FinancialReportInfo(
                report_type=ReportType.FY,
                period_end=date(2020, 12, 31),
                published_at=date(2021, 3, 31),
                published_datetime="2021-03-31 08:00",
                title="2020年年度报告",
                source="cninfo",
                source_url="https://example.com/2020_fy.pdf",
                local_pdf_path=self._pdf_rel,
            ),
            FinancialReportInfo(
                report_type=ReportType.HY,
                period_end=date(2021, 6, 30),
                published_at=date(2021, 8, 30),
                published_datetime="2021-08-30 18:00",
                title="2021年半年度报告",
                source="cninfo",
                source_url="https://example.com/2021_hy.pdf",
                local_pdf_path=self._pdf_rel,
            ),
        ]
        visible = [r for r in all_reps if r.published_at <= param.as_of]
        return FinancialReportListDetail(
            company_id=3,
            security_id=security.get_security_coord().get_security_id(),
            canonical_name="万科A",
            as_of=param.as_of,
            reports=visible,
        )

    async def list_announcements(self, security, param) -> AnnouncementListDetail:
        all_anns = [
            AnnouncementInfo(
                announcement_id="ANN_MORNING",
                published_at=date(2021, 6, 10),
                published_datetime="2021-06-10 08:30",
                category=AnnouncementCategory.OTHER,
                title="早盘前历史公告",
                exchange_tags=[],
                source="cninfo",
                source_urls=["https://example.com/ann_m.pdf"],
                local_pdf_path=self._ann_pdf_rel,
            ),
            AnnouncementInfo(
                announcement_id="ANN_EVENING",
                published_at=date(2021, 6, 10),
                published_datetime="2021-06-10 18:35",
                category=AnnouncementCategory.OTHER,
                title="当日盘后晚间公告",
                exchange_tags=[],
                source="cninfo",
                source_urls=["https://example.com/ann_e.pdf"],
                local_pdf_path=self._ann_pdf_rel,
            ),
        ]
        visible = [a for a in all_anns if a.published_at <= param.as_of]
        return AnnouncementListDetail(
            company_id=3,
            security_id=security.get_security_coord().get_security_id(),
            canonical_name="万科A",
            as_of=param.as_of,
            announcements=visible,
        )


class BackgroundReadServiceTests(unittest.IsolatedAsyncioTestCase):
    """验证纯物理时间锁下公司检索、盘中 T-1 行情、同日盘后公告过滤与受控 PDF 读取。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name).resolve()
        self.pdf_rel = "data/scenario/companies/0003_wan_ke_a/markets/SZSE.000002/financial_reports/2021-03-31/2020_FY.pdf"
        self.ann_pdf_rel = "data/scenario/companies/0003_wan_ke_a/markets/SZSE.000002/announcements/2021-06-10/ann.pdf"
        for rel, body in [(self.pdf_rel, "Vanke FY2020 revenue 4191"), (self.ann_pdf_rel, "Announcement body clause")]:
            p = self.ws / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            doc = pymupdf.open()
            doc.new_page().insert_text((72, 72), body)
            doc.save(str(p))
            doc.close()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def test_intraday_market_t_minus_1_and_same_day_announcement_cutoff(self) -> None:
        """验证北京时间 15:00 前盘中观测行情回退 T-1，且当日晚间盘后公告被精确隐藏与硬拦截。"""
        fake_scenario = _FakeScenarioReadService(self.pdf_rel, self.ann_pdf_rel, bar_count=80)
        svc = BackgroundReadServiceImpl(
            LocalScenarioBackgroundRepository(self.ws),
            fake_scenario,  # type: ignore[arg-type]
            workspace_root=self.ws,
        )

        # 盘中 11:30 CST 观测：行情应自动回退至 2021-06-09 收盘；早盘 08:30 公告可见，18:35 晚间公告不可见！
        comp_intraday = await svc.get_company_background("万科A", "2021-06-10T11:30:00+08:00")
        self.assertEqual(comp_intraday.market_as_of, date(2021, 6, 9))
        self.assertEqual(fake_scenario.last_market_as_of, date(2021, 6, 9))
        summary = comp_intraday.markets[0].price_summary
        assert summary is not None
        self.assertIsNotNone(summary.ma60)
        self.assertIsNone(summary.ma120)

        ann_ids = [a.announcement_id for a in comp_intraday.markets[0].announcements]
        self.assertEqual(ann_ids, ["ANN_MORNING"])

        # 试图凭 doc_id 强读当日晚间 18:35 公告 PDF -> 精确时间锁硬拦截
        evening_doc_id = make_announcement_doc_id("SZSE.000002", date(2021, 6, 10), "ANN_EVENING")
        with self.assertRaises(LookupError):
            await svc.get_pdf_info(evening_doc_id, "2021-06-10T11:30:00+08:00")

        # 试图强读未来 2021-08-30 半年报 PDF -> 时间锁硬拦截
        future_rep_id = make_report_doc_id("SZSE.000002", date(2021, 8, 30), date(2021, 6, 30), "HY")
        with self.assertRaises(LookupError):
            await svc.get_pdf_info(future_rep_id, "2021-06-10T18:00:00+08:00")

        # 历史合法 2020 年报 PDF -> 放行并可检索分页读
        hist_rep_id = make_report_doc_id("SZSE.000002", date(2021, 3, 31), date(2020, 12, 31), "FY")
        info = await svc.get_pdf_info(hist_rep_id, "2021-06-10T11:30:00+08:00")
        self.assertEqual(info.total_pages, 1)
        search = await svc.search_pdf(hist_rep_id, "2021-06-10T11:30:00+08:00", "4191")
        self.assertEqual(search.hit_count, 1)
        pages = await svc.read_pdf_pages(hist_rep_id, "2021-06-10T11:30:00+08:00", start_page=1, end_page=1)
        self.assertIn("4191", pages.pages[0].text)

        # 盘后 19:00 CST 观测：行情可用 2021-06-10 收盘，18:35 公告合法可读
        series_post = await svc.get_market_prices(
            GetBackgroundMarketPricesParam(
                security_id="SZSE.000002",
                as_of="2021-06-10T19:00:00+08:00",
                period=BarPeriod.DAILY,
                adjustment=PriceAdjustmentMode.NONE,
                lookback_bars=20,
            ),
        )
        self.assertEqual(series_post.market_as_of, date(2021, 6, 10))
        self.assertEqual(len(series_post.bars), 20)
        ev_info = await svc.get_pdf_info(evening_doc_id, "2021-06-10T19:00:00+08:00")
        self.assertEqual(ev_info.total_pages, 1)


if __name__ == "__main__":
    unittest.main()
