"""使用内存假仓储验证 ScenarioReadServiceImpl 的检索排序、时间锁复权防漂移与原件路径解析。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from scenario.common.enums import (
    AnnouncementCategory,
    BarPeriod,
    CorporateActionType,
    Currency,
    Exchange,
    PriceAdjustmentMode,
    ReportType,
)
from scenario.common.errors import SecurityNotFoundError
from scenario.common.index import (
    CompanyIndex,
    ResolvedCompanyIndex,
    SecurityCoord,
    SecurityIndex,
)
from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    GetMarketPricesParam,
    ListAnnouncementsParam,
    ListCorporateActionsParam,
    ListFinancialReportsParam,
    ResolveCompanyParam,
)
from scenario.knowledge.service.scenario_read.impl.scenario_read_service_impl import (
    ScenarioReadServiceImpl,
)
from scenario.schema.entity.announcement_entity import (
    AnnouncementCatalogEntity,
    AnnouncementEntity,
)
from scenario.schema.entity.company_entity import CompanyEntity, SecurityEntity
from scenario.schema.entity.corporate_action_entity import (
    CorporateActionEntity,
    CorporateActionScheduleEntity,
)
from scenario.schema.entity.financial_report_entity import (
    FinancialReportCatalogEntity,
    FinancialReportFilingEntity,
)
from scenario.schema.entity.market_price_entity import MarketPriceBarEntity


@dataclass(frozen=True)
class _CompanyRef:
    """测试用公司整数索引轻量实现。"""

    #: 公司 ID。
    company_id: int

    def get_company_index(self) -> int:
        """读取公司整数 ID。

        :returns: 公司 ID。
        """
        return self.company_id


class _InMemoryRepos:
    """在内存中同时扮演三套同步只读仓储的测试夹具。"""

    def __init__(self, workspace_root: Path) -> None:
        """构造包含万科 A/H 与腾讯控股的多市场测试数据。

        :param workspace_root: 临时工作区根目录。
        """
        self._root = workspace_root
        self.vk_a = SecurityEntity(
            coord=SecurityCoord(Exchange.SZSE, "000002"),
            issuer_name="万科企业股份有限公司",
            currency=Currency.CNY,
            cninfo_org_id="gssz0000002",
        )
        self.vk_h = SecurityEntity(
            coord=SecurityCoord(Exchange.HKEX, "02202"),
            issuer_name="萬科企業股份有限公司",
            currency=Currency.HKD,
            hkex_stock_id="107641",
        )
        self.tc_h = SecurityEntity(
            coord=SecurityCoord(Exchange.HKEX, "00700"),
            issuer_name="騰訊控股有限公司",
            currency=Currency.HKD,
            hkex_stock_id="7609",
        )
        self.companies = [
            CompanyEntity(
                company_id=3,
                dir_name="0003_wan_ke_a",
                canonical_name="万科A",
                aliases=("万科企业", "萬科企業"),
                securities=(self.vk_a, self.vk_h),
            ),
            CompanyEntity(
                company_id=4,
                dir_name="0004_teng_xun_kong_gu",
                canonical_name="腾讯控股",
                aliases=("騰訊控股", "Tencent"),
                securities=(self.tc_h,),
            ),
        ]
        # 腾讯 2014-05-15 1 拆 5 前后各一条日线 + 2021-06-10 一条日线
        self.bars_by_sec: dict[SecurityCoord, list[MarketPriceBarEntity]] = {
            self.tc_h.coord: [
                MarketPriceBarEntity(
                    trade_date=date(2014, 5, 14),
                    open=Decimal("510"),
                    high=Decimal("520"),
                    low=Decimal("500"),
                    close=Decimal("514"),
                    volume=Decimal("1000"),
                    amount=Decimal("514000"),
                ),
                MarketPriceBarEntity(
                    trade_date=date(2014, 5, 15),
                    open=Decimal("105"),
                    high=Decimal("110"),
                    low=Decimal("104"),
                    close=Decimal("108.8"),
                    volume=Decimal("5000"),
                    amount=Decimal("544000"),
                ),
                MarketPriceBarEntity(
                    trade_date=date(2021, 6, 10),
                    open=Decimal("598"),
                    high=Decimal("605"),
                    low=Decimal("595"),
                    close=Decimal("600.5"),
                    volume=Decimal("2000"),
                    amount=Decimal("1201000"),
                ),
            ],
        }
        now_utc = datetime(2026, 12, 29, 15, 0, tzinfo=timezone.utc)
        self.actions_by_sec: dict[SecurityCoord, CorporateActionScheduleEntity] = {
            self.tc_h.coord: CorporateActionScheduleEntity(
                coord=self.tc_h.coord,
                currency=Currency.HKD,
                updated_at=now_utc,
                events=(
                    CorporateActionEntity(
                        event_type=CorporateActionType.SPLIT,
                        ex_date=date(2014, 5, 15),
                        split_from=Decimal("1"),
                        split_to=Decimal("5"),
                        source="yahoo_finance",
                    ),
                    CorporateActionEntity(
                        event_type=CorporateActionType.CASH_DIVIDEND,
                        ex_date=date(2022, 5, 20),
                        cash_amount=Decimal("1.6"),
                        source="yahoo_finance",
                    ),
                ),
            ),
        }
        self.catalog_by_sec: dict[SecurityCoord, FinancialReportCatalogEntity] = {
            self.vk_a.coord: FinancialReportCatalogEntity(
                company_id=3,
                coord=self.vk_a.coord,
                canonical_name="万科A",
                updated_at=now_utc,
                reports=(
                    FinancialReportFilingEntity(
                        published_at=date(2021, 8, 30),
                        published_datetime=None,
                        period_end=date(2021, 6, 30),
                        report_type=ReportType.HY,
                        title="万科A2021年半年度报告",
                        source="cninfo",
                        source_url="https://example.com/hy.pdf",
                        local_pdf="2021-08-30/2021-06-30_HY.pdf",
                    ),
                    FinancialReportFilingEntity(
                        published_at=date(2021, 4, 23),
                        published_datetime=None,
                        period_end=date(2021, 3, 31),
                        report_type=ReportType.Q1,
                        title="万科A2021年第一季度报告",
                        source="cninfo",
                        source_url="https://example.com/q1.pdf",
                        local_pdf="2021-04-23/2021-03-31_Q1.pdf",
                    ),
                ),
            ),
        }
        self.ann_catalog_by_sec: dict[SecurityCoord, AnnouncementCatalogEntity] = {
            self.vk_a.coord: AnnouncementCatalogEntity(
                company_id=3,
                coord=self.vk_a.coord,
                canonical_name="万科A",
                updated_at=now_utc,
                announcements=(
                    AnnouncementEntity(
                        announcement_id="ann_future",
                        published_at=date(2022, 4, 29),
                        published_datetime="2022-04-29 00:00",
                        category=AnnouncementCategory.SHARE_REPURCHASE,
                        title="关于首次回购公司A股股份的公告",
                        exchange_tags=(),
                        source="cninfo",
                        source_urls=("https://example.com/future.pdf",),
                        local_pdf="2022-04-29/ann_future_share_repurchase.pdf",
                    ),
                    AnnouncementEntity(
                        announcement_id="ann_core",
                        published_at=date(2021, 5, 10),
                        published_datetime="2021-05-10 00:00",
                        category=AnnouncementCategory.SHAREHOLDER_CHANGE,
                        title="关于重要股东增持计划的公告",
                        exchange_tags=(),
                        source="cninfo",
                        source_urls=("https://example.com/core.pdf",),
                        local_pdf="2021-05-10/ann_core_shareholder_change.pdf",
                    ),
                    AnnouncementEntity(
                        announcement_id="ann_debt",
                        published_at=date(2021, 3, 1),
                        published_datetime="2021-03-01 00:00",
                        category=AnnouncementCategory.DEBT_FINANCING,
                        title="2021年公司债券募集说明书",
                        exchange_tags=(),
                        source="cninfo",
                        source_urls=("https://example.com/debt.pdf",),
                        local_pdf=None,
                    ),
                ),
            ),
        }

    def get_company(self, company: CompanyIndex) -> CompanyEntity | None:
        """按公司 ID 查找内存测试公司。

        :param company: 公司索引。
        :returns: 匹配公司实体或 None。
        """
        cid = company.get_company_index()
        return next((c for c in self.companies if c.company_id == cid), None)

    def get_company_by_security(self, security: SecurityIndex) -> CompanyEntity | None:
        """按证券坐标反查内存测试公司。

        :param security: 证券索引。
        :returns: 匹配公司实体或 None。
        """
        coord = security.get_security_coord()
        return next((c for c in self.companies if c.get_security(coord) is not None), None)

    def list_companies(self) -> list[CompanyEntity]:
        """返回全部内存测试公司列表。

        :returns: 按 ID 升序的公司列表。
        """
        return list(self.companies)

    def list_daily_bars(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[MarketPriceBarEntity]:
        """按日期范围过滤返回内存测试日线。

        :param company: 已解析公司索引。
        :param security: 证券索引。
        :param start_date: 起始日期。
        :param end_date: 截止日期。
        :returns: 匹配的日线列表。
        """
        _ = company
        rows = self.bars_by_sec.get(security.get_security_coord(), [])
        return [
            row
            for row in rows
            if (start_date is None or row.trade_date >= start_date)
            and (end_date is None or row.trade_date <= end_date)
        ]

    def get_corporate_actions(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
    ) -> CorporateActionScheduleEntity | None:
        """返回内存测试除权事件集合。

        :param company: 已解析公司索引。
        :param security: 证券索引。
        :returns: 除权事件集合或 None。
        """
        _ = company
        return self.actions_by_sec.get(security.get_security_coord())

    def get_report_catalog(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
    ) -> FinancialReportCatalogEntity | None:
        """返回内存测试财报目录集合。

        :param company: 已解析公司索引。
        :param security: 证券索引。
        :returns: 财报目录或 None。
        """
        _ = company
        return self.catalog_by_sec.get(security.get_security_coord())

    def resolve_report_pdf_path(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
        local_pdf: str,
    ) -> Path:
        """构造工作区内的测试 PDF 绝对路径。

        :param company: 已解析公司索引。
        :param security: 证券索引。
        :param local_pdf: 相对 `financial_reports/` 的路径。
        :returns: 绝对路径。
        """
        return (
            self._root
            / "data"
            / "scenario"
            / "companies"
            / company.get_company_dir_name()
            / "markets"
            / security.get_security_coord().get_security_id()
            / "financial_reports"
            / local_pdf
        )

    def get_announcement_catalog(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
    ) -> AnnouncementCatalogEntity | None:
        """返回内存测试法定公告目录集合。

        :param company: 已解析公司索引。
        :param security: 证券索引。
        :returns: 法定公告目录或 None。
        """
        _ = company
        return self.ann_catalog_by_sec.get(security.get_security_coord())

    def resolve_announcement_pdf_path(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
        local_pdf: str,
    ) -> Path:
        """构造工作区内的测试公告 PDF 绝对路径。

        :param company: 已解析公司索引。
        :param security: 证券索引。
        :param local_pdf: 相对 `announcements/` 的路径。
        :returns: 绝对路径。
        """
        return (
            self._root
            / "data"
            / "scenario"
            / "companies"
            / company.get_company_dir_name()
            / "markets"
            / security.get_security_coord().get_security_id()
            / "announcements"
            / local_pdf
        )


class TestScenarioReadServiceImpl(unittest.IsolatedAsyncioTestCase):
    """覆盖 ScenarioReadServiceImpl 的全部核心方法与防漂移边界。"""

    async def test_resolve_and_get_company(self) -> None:
        """验证纯代码、去前导零代码、别名与全称检索优先级及公司详情读回。"""
        with tempfile.TemporaryDirectory() as tmp:
            repos = _InMemoryRepos(Path(tmp))
            service = ScenarioReadServiceImpl(repos, repos, repos, repos, workspace_root=Path(tmp))

            self.assertEqual(len(await service.list_companies()), 2)
            # 港股去前导零代码 "700" 应精准命中腾讯控股
            by_short_code = await service.resolve_company(ResolveCompanyParam(query="700"))
            self.assertEqual([c.company_id for c in by_short_code], [4])

            by_alias = await service.resolve_company(ResolveCompanyParam(query="萬科企業"))
            self.assertEqual([c.company_id for c in by_alias], [3])

            detail = await service.get_company(_CompanyRef(3))
            self.assertIsNotNone(detail)
            assert detail is not None
            self.assertEqual(detail.dir_name, "0003_wan_ke_a")
            self.assertIsNone(await service.get_company(_CompanyRef(999)))

    async def test_backward_adjustment_slice_does_not_drift(self) -> None:
        """验证传入 `start_date` 切片查询后复权时仍完整保留早期拆股基准，不发生基准漂移。"""
        with tempfile.TemporaryDirectory() as tmp:
            repos = _InMemoryRepos(Path(tmp))
            service = ScenarioReadServiceImpl(repos, repos, repos, repos, workspace_root=Path(tmp))

            # 仅请求 2021-01-01 之后，但 2014-05-15 的 1 拆 5 仍必须作用于 2021-06-10 的后复权价（600.5 * 5 = 3002.5）
            sliced = await service.get_market_prices(
                repos.tc_h.coord,
                GetMarketPricesParam(
                    as_of=date(2021, 6, 10),
                    start_date=date(2021, 1, 1),
                    adjustment=PriceAdjustmentMode.BACKWARD,
                    period=BarPeriod.DAILY,
                ),
            )
            self.assertEqual(len(sliced.bars), 1)
            self.assertEqual(sliced.bars[0].close, Decimal("3002.5000"))
            self.assertEqual(sliced.bars[0].adjustment_factor, Decimal("5.000000"))

            # limit 截断应保留最靠近 as_of 的末尾 N 根
            limited = await service.get_market_prices(
                repos.tc_h.coord,
                GetMarketPricesParam(
                    as_of=date(2021, 6, 10),
                    adjustment=PriceAdjustmentMode.NONE,
                    limit=2,
                ),
            )
            self.assertEqual(
                [b.trade_date for b in limited.bars],
                [date(2014, 5, 15), date(2021, 6, 10)],
            )

    async def test_corporate_actions_and_financial_reports_time_lock(self) -> None:
        """验证除权事件与财报原件均受 `as_of` 时间锁保护，且返回工作区相对 PDF 路径。"""
        with tempfile.TemporaryDirectory() as tmp:
            repos = _InMemoryRepos(Path(tmp))
            service = ScenarioReadServiceImpl(repos, repos, repos, repos, workspace_root=Path(tmp))

            actions = await service.list_corporate_actions(
                repos.tc_h.coord,
                ListCorporateActionsParam(as_of=date(2021, 6, 10)),
            )
            # 2022-05-20 分红被截断，仅可见 2014-05-15 拆股
            self.assertEqual([ev.ex_date for ev in actions.events], [date(2014, 5, 15)])

            reports = await service.list_financial_reports(
                repos.vk_a.coord,
                ListFinancialReportsParam(as_of=date(2021, 6, 10), latest_only=True),
            )
            self.assertEqual(len(reports.reports), 1)
            self.assertEqual(reports.reports[0].report_type, ReportType.Q1)
            self.assertEqual(
                reports.reports[0].local_pdf_path,
                "data/scenario/companies/0003_wan_ke_a/markets/SZSE.000002/financial_reports/2021-04-23/2021-03-31_Q1.pdf",
            )

            with self.assertRaises(SecurityNotFoundError):
                await service.get_market_prices(
                    SecurityCoord(Exchange.SSE, "999999"),
                    GetMarketPricesParam(as_of=date(2021, 6, 10)),
                )

            # 验证法定公告时间锁、双形态（含 PDF 与仅 JSON 元数据）及过滤条件
            anns_all = await service.list_announcements(
                repos.vk_a.coord,
                ListAnnouncementsParam(as_of=date(2021, 6, 10)),
            )
            self.assertEqual([a.announcement_id for a in anns_all.announcements], ["ann_core", "ann_debt"])
            self.assertIsNotNone(anns_all.announcements[0].local_pdf_path)
            self.assertIsNone(anns_all.announcements[1].local_pdf_path)

            anns_pdf_only = await service.list_announcements(
                repos.vk_a.coord,
                ListAnnouncementsParam(
                    as_of=date(2021, 6, 10),
                    only_with_local_pdf=True,
                    keyword="增持",
                ),
            )
            self.assertEqual([a.announcement_id for a in anns_pdf_only.announcements], ["ann_core"])


if __name__ == "__main__":
    unittest.main()
