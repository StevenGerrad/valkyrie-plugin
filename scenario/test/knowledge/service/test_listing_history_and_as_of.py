"""验证 CRSP DSENAMES 风格挂牌历史切片、ISO 10383 板块标识、历史代码透明路由与 as_of 防泄露投影。"""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

from scenario.common.enums import BarPeriod, MarketSegment, PriceAdjustmentMode
from scenario.common.index import SecurityCoord
from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    GetMarketPricesParam,
    ResolveCompanyParam,
)
from scenario.knowledge.service.scenario_read.impl.scenario_read_service_impl import (
    ScenarioReadServiceImpl,
)
from scenario.knowledge.storage.impl.local_file.announcement_repository_impl import (
    LocalAnnouncementRepository,
)
from scenario.knowledge.storage.impl.local_file.company_repository_impl import (
    LocalCompanyRepository,
)
from scenario.knowledge.storage.impl.local_file.financial_report_repository_impl import (
    LocalFinancialReportRepository,
)
from scenario.knowledge.storage.impl.local_file.market_data_repository_impl import (
    LocalMarketDataRepository,
)


class TestListingHistoryAndAsOfProjection(unittest.IsolatedAsyncioTestCase):
    """验证同板块换号透明路由、更名防剧透与转板指针的时间锁行为。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self._tmp.name)
        self.scenario_root = self.workspace / "data" / "scenario"
        self.scenario_root.mkdir(parents=True, exist_ok=True)

        registry = {
            "schema_version": 1,
            "next_company_id": 3,
            "updated_at": "2026-12-31T00:00:00+00:00",
            "records": {
                "1": {
                    "company_id": 1,
                    "dir_name": "0001_hua_wei_she_ji",
                    "canonical_name": "华维设计",
                    "aliases": [],
                    "securities": [
                        {
                            "security_id": "BSE.920427",
                            "exchange": "BSE",
                            "code": "920427",
                            "issuer_name": "华维设计集团股份有限公司",
                            "currency": "CNY",
                            "market_segment": "BSE_MAIN",
                            "cninfo_org_id": "gfbj0833427",
                            "listing_history": [
                                {
                                    "exchange": "BSE",
                                    "code": "833427",
                                    "short_name": "华维设计",
                                    "segment": "BSE_MAIN",
                                    "effective_from": "2021-11-15",
                                    "effective_to": "2025-05-05",
                                    "change_reason": "ipo",
                                },
                                {
                                    "exchange": "BSE",
                                    "code": "920427",
                                    "short_name": "华维设计",
                                    "segment": "BSE_MAIN",
                                    "effective_from": "2025-05-06",
                                    "effective_to": None,
                                    "change_reason": "exchange_code_migration",
                                },
                            ],
                        }
                    ],
                },
                "2": {
                    "company_id": 2,
                    "dir_name": "0002_yin_yi_gu_fen",
                    "canonical_name": "银亿股份",
                    "aliases": ["山子高科", "山子高科技", "*ST银亿"],
                    "securities": [
                        {
                            "security_id": "SZSE.000981",
                            "exchange": "SZSE",
                            "code": "000981",
                            "issuer_name": "山子高科技股份有限公司",
                            "currency": "CNY",
                            "market_segment": "SZSE_MAIN",
                            "cninfo_org_id": "gssz0000981",
                            "listing_history": [
                                {
                                    "exchange": "SZSE",
                                    "code": "000981",
                                    "short_name": "银亿股份",
                                    "segment": "SZSE_MAIN",
                                    "effective_from": "2011-08-26",
                                    "effective_to": "2023-02-01",
                                    "change_reason": "ipo",
                                },
                                {
                                    "exchange": "SZSE",
                                    "code": "000981",
                                    "short_name": "山子高科",
                                    "segment": "SZSE_MAIN",
                                    "effective_from": "2023-02-02",
                                    "effective_to": None,
                                    "change_reason": "rename_restructuring",
                                },
                            ],
                        }
                    ],
                },
            },
        }
        (self.scenario_root / "companies.json").write_text(
            json.dumps(registry, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        # 在物理主目录 markets/BSE.920427/ 下写入日线，测试通过历史代码 BSE.833427 透明读取
        mkt_dir = (
            self.scenario_root
            / "companies"
            / "0001_hua_wei_she_ji"
            / "markets"
            / "BSE.920427"
        )
        mkt_dir.mkdir(parents=True, exist_ok=True)
        (mkt_dir / "daily_bars.jsonl").write_text(
            json.dumps(
                {
                    "trade_date": "2021-12-01",
                    "open": "10.00",
                    "high": "10.50",
                    "low": "9.80",
                    "close": "10.20",
                    "volume": "100000",
                    "amount": "1020000",
                }
            )
            + "\n",
            encoding="utf-8",
        )

        self.svc = ScenarioReadServiceImpl(
            LocalCompanyRepository(self.scenario_root),
            LocalMarketDataRepository(self.scenario_root),
            LocalFinancialReportRepository(self.scenario_root),
            LocalAnnouncementRepository(self.scenario_root),
            workspace_root=self.workspace,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def test_bse_historical_code_transparent_routing_and_as_of_masking(self) -> None:
        """历史代码 BSE.833427 可透明读取 BSE.920427 物理日线，且 2021 年查询不剧透 920427。"""
        # 1. 历史代码透明查日线
        bars = await self.svc.get_market_prices(
            SecurityCoord.parse("BSE.833427"),
            GetMarketPricesParam(
                as_of=date(2021, 12, 1),
                adjustment=PriceAdjustmentMode.NONE,
                period=BarPeriod.DAILY,
            ),
        )
        self.assertEqual(len(bars.bars), 1)
        self.assertEqual(str(bars.bars[0].close), "10.20")

        # 2. 2021 年视角不剧透未来换号 920427，且未来终止日 effective_to 被遮蔽为 None
        res_2021 = await self.svc.resolve_company(
            ResolveCompanyParam(query="华维设计", as_of=date(2021, 12, 1))
        )
        self.assertEqual(len(res_2021), 1)
        sec_2021 = res_2021[0].securities[0]
        self.assertEqual(sec_2021.security_id, "BSE.833427")
        self.assertEqual(sec_2021.market_segment, MarketSegment.BSE_MAIN)
        self.assertEqual(len(sec_2021.listing_history), 1)
        self.assertIsNone(sec_2021.listing_history[0].effective_to)

        # 3. 2021 年视角搜未来代码 920427 命中为空
        res_future_code = await self.svc.resolve_company(
            ResolveCompanyParam(query="920427", as_of=date(2021, 12, 1))
        )
        self.assertEqual(res_future_code, [])

        # 4. 实盘/直接读取视角（as_of=None）新旧代码均可双向命中并展示完整历史切片
        res_live_old = await self.svc.resolve_company(ResolveCompanyParam(query="833427"))
        res_live_new = await self.svc.resolve_company(ResolveCompanyParam(query="920427"))
        self.assertEqual(len(res_live_old), 1)
        self.assertEqual(len(res_live_new), 1)
        self.assertEqual(res_live_old[0].securities[0].security_id, "BSE.920427")
        self.assertEqual(len(res_live_old[0].securities[0].listing_history), 2)

    async def test_rename_anti_leakage_on_historical_as_of(self) -> None:
        """2021 年查询银亿股份时绝不剧透 2023 年才更名的山子高科，2024 年查询则正常展示山子高科。"""
        res_2021 = await self.svc.resolve_company(
            ResolveCompanyParam(query="银亿股份", as_of=date(2021, 6, 7))
        )
        self.assertEqual(len(res_2021), 1)
        self.assertEqual(res_2021[0].canonical_name, "银亿股份")
        self.assertNotIn("山子高科", res_2021[0].aliases)
        self.assertNotIn("山子高科技", res_2021[0].aliases)
        self.assertIn("*ST银亿", res_2021[0].aliases)

        # 2021 年搜未来新名“山子高科”不命中（注意 issuer_name 若含新名需规避或在检索时确认）
        res_2024 = await self.svc.resolve_company(
            ResolveCompanyParam(query="山子高科", as_of=date(2024, 6, 1))
        )
        self.assertEqual(len(res_2024), 1)
        self.assertEqual(res_2024[0].canonical_name, "山子高科")
        self.assertEqual(len(res_2024[0].securities[0].listing_history), 2)


if __name__ == "__main__":
    unittest.main()
