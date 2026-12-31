"""测试伴生客观背景只读组合服务（`BackgroundReadServiceImpl`）实时行情指标计算与白名单隔离。"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import pymupdf

from agent.dataset.service.background_read.dto.background_read_service_dto import (
    GetBackgroundMarketPricesParam,
)
from agent.dataset.service.background_read.impl.background_read_service_impl import (
    BackgroundReadServiceImpl,
)
from agent.dataset.storage.impl.local_file.scenario_background_repository_impl import (
    LocalScenarioBackgroundRepository,
)
from scenario.common.enums import BarPeriod, Currency, PriceAdjustmentMode
from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    CorporateActionListDetail,
    MarketPriceSeriesDetail,
    PriceBarInfo,
)


class _StubAvatar:
    def get_avatar_index(self) -> int:
        return 1

    def get_avatar_slug(self) -> str:
        return "demo_avatar"


class _FakeScenarioReadService:
    """确定性场景行情服务桩，用于验证实时均线、涨跌幅与次新股边界。"""

    def __init__(self, bar_count: int = 80) -> None:
        self._bar_count = bar_count
        self.last_as_of: date | None = None

    async def get_market_prices(self, security, param) -> MarketPriceSeriesDetail:
        self.last_as_of = param.as_of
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


class BackgroundReadServiceTests(unittest.IsolatedAsyncioTestCase):
    """验证轻概览降级、单公司实时行情指标（含不足 120 日边界）及白名单证券拦截。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name).resolve()
        self.avatar = _StubAvatar()
        self.bvid = "BV1svc0001"
        self.cid = "20001"

        pdf_rel = "data/scenario/companies/0003_wan_ke_a/markets/SZSE.000002/financial_reports/2021-03-31/2020_FY.pdf"
        pdf_path = self.ws / pdf_rel
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 72), "Vanke FY2020")
        doc.save(str(pdf_path))
        doc.close()
        sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()

        bg_dir = self.ws / "dataset" / "demo_avatar" / "scenario_background" / self.bvid / self.cid
        (bg_dir / "companies").mkdir(parents=True, exist_ok=True)
        (bg_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "bvid": self.bvid,
                    "cid": self.cid,
                    "video_title": "测试",
                    "published_at": "2021-06-10T10:00:00+00:00",
                    "as_of": "2021-06-10",
                    "generated_at": "2026-12-31T08:00:00+00:00",
                    "companies": [
                        {
                            "company_id": 3,
                            "dir_name": "0003_wan_ke_a",
                            "canonical_name": "万科A",
                            "aliases": [],
                            "active_markets": ["SZSE.000002"],
                            "file": "companies/0003_wan_ke_a.json",
                        },
                    ],
                    "allowed_reference_files": {
                        "fr:SZSE.000002:2021-03-31:2020-12-31_FY": {
                            "company_id": 3,
                            "security_id": "SZSE.000002",
                            "doc_type": "financial_report",
                            "published_at": "2021-03-31",
                            "local_pdf_path": pdf_rel,
                            "pdf_sha256": sha,
                        },
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (bg_dir / "companies" / "0003_wan_ke_a.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "bvid": self.bvid,
                    "cid": self.cid,
                    "as_of": "2021-06-10",
                    "company_id": 3,
                    "dir_name": "0003_wan_ke_a",
                    "canonical_name": "万科A",
                    "aliases": [],
                    "markets": [
                        {
                            "security_id": "SZSE.000002",
                            "exchange": "SZSE",
                            "code": "000002",
                            "currency": "CNY",
                            "market_data_ref": {
                                "earliest_trade_date": "2021-02-01",
                                "latest_trade_date": "2021-06-10",
                                "bars_count_up_to_as_of": 80,
                                "corporate_actions_count_up_to_as_of": 0,
                            },
                            "financial_reports": [],
                            "announcements": [],
                        },
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def test_overview_live_metrics_and_security_whitelist(self) -> None:
        """验证实时均线计算（80 根日线时 ma60 有值、ma120 为 None）与白名单拦截。"""
        fake_scenario = _FakeScenarioReadService(bar_count=80)
        svc = BackgroundReadServiceImpl(
            LocalScenarioBackgroundRepository(self.ws),
            fake_scenario,  # type: ignore[arg-type]
        )

        # 无背景优雅降级。
        missing = await svc.get_overview(self.avatar, "BV_NONE", "0")
        self.assertFalse(missing.available)

        ov = await svc.get_overview(self.avatar, self.bvid, self.cid)
        self.assertTrue(ov.available)
        self.assertEqual(ov.as_of, date(2021, 6, 10))
        self.assertEqual(ov.allowed_pdf_count, 1)

        comp = await svc.get_company_background(self.avatar, self.bvid, self.cid, "万科A")
        summary = comp.markets[0].price_summary
        assert summary is not None
        self.assertIsNotNone(summary.ma5)
        self.assertIsNotNone(summary.ma60)
        self.assertIsNone(summary.ma120)
        self.assertIsNone(summary.ma250)
        self.assertEqual(fake_scenario.last_as_of, date(2021, 6, 10))

        # 白名单内证券按需读 K 线成功。
        series = await svc.get_market_prices(
            self.avatar,
            self.bvid,
            self.cid,
            GetBackgroundMarketPricesParam(
                security_id="SZSE.000002",
                period=BarPeriod.DAILY,
                adjustment=PriceAdjustmentMode.NONE,
                lookback_bars=20,
            ),
        )
        self.assertEqual(len(series.bars), 20)
        self.assertEqual(series.as_of, date(2021, 6, 10))

        # 白名单外证券被拒。
        with self.assertRaises(LookupError):
            await svc.get_market_prices(
                self.avatar,
                self.bvid,
                self.cid,
                GetBackgroundMarketPricesParam(security_id="SSE.600519"),
            )


if __name__ == "__main__":
    unittest.main()
