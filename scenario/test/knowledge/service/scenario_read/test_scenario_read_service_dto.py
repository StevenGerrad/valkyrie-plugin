"""验证 ScenarioReadService 的业务入参校验、实体转 DTO 工厂方法与 JSON 数值序列化约定。"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import unittest

from pydantic import ValidationError

from scenario.common.enums import (
    BarPeriod,
    CorporateActionType,
    Currency,
    Exchange,
    PriceAdjustmentMode,
    ReportType,
)
from scenario.common.index import SecurityCoord
from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    CompanyDetail,
    CompanyInfo,
    CorporateActionListDetail,
    FinancialReportListDetail,
    GetMarketPricesParam,
    ListCorporateActionsParam,
    ListFinancialReportsParam,
    MarketPriceSeriesDetail,
    PriceBarInfo,
    ResolveCompanyParam,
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
from scenario.schema.entity.market_price_entity import ComputedPriceBarEntity


class TestScenarioReadServiceDto(unittest.TestCase):
    """覆盖全部 Param 边界检验、DTO 索引协议与 `from_entity()` 工厂行为。"""

    def setUp(self) -> None:
        """构造复用的公司与两地上市证券领域实体夹具。"""
        self.a_sec = SecurityEntity(
            coord=SecurityCoord(exchange=Exchange.SZSE, code="000002"),
            issuer_name="万科企业股份有限公司",
            currency=Currency.CNY,
            cninfo_org_id="gssz0000002",
        )
        self.h_sec = SecurityEntity(
            coord=SecurityCoord(exchange=Exchange.HKEX, code="02202"),
            issuer_name="萬科企業股份有限公司",
            currency=Currency.HKD,
            hkex_stock_id="107641",
        )
        self.company = CompanyEntity(
            company_id=3,
            dir_name="0003_wan_ke_a",
            canonical_name="万科A",
            aliases=("万科企业", "萬科企業"),
            securities=(self.a_sec, self.h_sec),
        )

    def test_param_validation_rules(self) -> None:
        """验证入参空白清理、起止日期倒挂拦截与条数上限约束。"""
        resolved = ResolveCompanyParam(query="  万科A  ")
        self.assertEqual(resolved.query, "万科A")
        self.assertEqual(resolved.limit, 10)

        with self.assertRaises(ValidationError):
            ResolveCompanyParam(query="   ")

        with self.assertRaises(ValidationError):
            GetMarketPricesParam(as_of=date(2021, 6, 10), start_date=date(2021, 6, 11))

        with self.assertRaises(ValidationError):
            ListCorporateActionsParam(as_of=date(2021, 6, 10), start_date=date(2021, 6, 11))

        with self.assertRaises(ValidationError):
            ListFinancialReportsParam(as_of=date(2021, 6, 10), limit=0)

    def test_company_info_and_detail_from_entity(self) -> None:
        """验证 `CompanyInfo` 屏蔽物理目录名，而 `CompanyDetail` 满足 `ResolvedCompanyIndex`。"""
        info = CompanyInfo.from_entity(self.company)
        self.assertEqual(info.get_company_index(), 3)
        self.assertEqual(len(info.securities), 2)
        self.assertEqual(info.securities[0].get_security_coord(), self.a_sec.coord)
        self.assertNotIn("dir_name", info.model_dump())

        detail = CompanyDetail.from_entity(self.company)
        self.assertEqual(detail.get_company_index(), 3)
        self.assertEqual(detail.get_company_dir_name(), "0003_wan_ke_a")
        self.assertEqual(self.company.get_security(info.securities[1]), self.h_sec)

    def test_price_bar_quantization_and_plain_decimal_json(self) -> None:
        """验证不复权保留原精度、复权量化至 4/6 位小数且 JSON 序列化无科学计数法。"""
        computed = ComputedPriceBarEntity(
            trade_date=date(2021, 6, 10),
            period_start_date=date(2021, 6, 10),
            open=Decimal("20.000000"),
            high=Decimal("20.123456"),
            low=Decimal("19.99994"),
            close=Decimal("19.93"),
            volume=Decimal("44219900"),
            amount=Decimal("881254321.00"),
            adjustment_factor=Decimal("0.0000014"),
        )

        raw_dto = PriceBarInfo.from_entity(computed, adjustment=PriceAdjustmentMode.NONE)
        self.assertEqual(raw_dto.high, Decimal("20.123456"))

        adj_dto = PriceBarInfo.from_entity(
            computed,
            adjustment=PriceAdjustmentMode.FORWARD_AS_OF,
        )
        self.assertEqual(adj_dto.high, Decimal("20.1235"))
        self.assertEqual(adj_dto.low, Decimal("19.9999"))
        self.assertEqual(adj_dto.adjustment_factor, Decimal("0.000001"))

        payload = adj_dto.model_dump(mode="json")
        self.assertEqual(payload["open"], "20")
        self.assertEqual(payload["high"], "20.1235")
        self.assertEqual(payload["volume"], "44219900")
        self.assertEqual(payload["adjustment_factor"], "0.000001")

        series = MarketPriceSeriesDetail.from_entity(
            self.company,
            self.a_sec,
            [computed],
            as_of=date(2021, 6, 10),
            adjustment=PriceAdjustmentMode.FORWARD_AS_OF,
            period=BarPeriod.DAILY,
        )
        self.assertEqual(series.get_company_index(), 3)
        self.assertEqual(series.get_security_coord(), self.a_sec.coord)

    def test_corporate_action_and_financial_report_details(self) -> None:
        """验证除权事件与官方财报目录实体的时间锁过滤与详情 DTO 投影。"""
        now_utc = datetime(2026, 12, 29, 15, 0, tzinfo=timezone.utc)
        schedule = CorporateActionScheduleEntity(
            coord=self.a_sec.coord,
            currency=Currency.CNY,
            updated_at=now_utc,
            events=(
                CorporateActionEntity(
                    event_type=CorporateActionType.CASH_DIVIDEND,
                    ex_date=date(2020, 8, 14),
                    cash_amount=Decimal("1.0166131"),
                    source="eastmoney",
                ),
                CorporateActionEntity(
                    event_type=CorporateActionType.CASH_DIVIDEND,
                    ex_date=date(2021, 8, 20),
                    cash_amount=Decimal("1.25"),
                    source="eastmoney",
                ),
            ),
        )
        visible_events = list(schedule.events_up_to(date(2021, 6, 10)))
        action_detail = CorporateActionListDetail.from_entity(
            self.company,
            self.a_sec,
            visible_events,
            as_of=date(2021, 6, 10),
            schedule=schedule,
        )
        self.assertEqual(len(action_detail.events), 1)
        self.assertEqual(action_detail.events[0].ex_date, date(2020, 8, 14))
        self.assertEqual(action_detail.get_security_coord(), self.a_sec.coord)

        catalog = FinancialReportCatalogEntity(
            company_id=3,
            coord=self.a_sec.coord,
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
        )
        visible_reports = catalog.reports_up_to(date(2021, 6, 10))
        self.assertEqual(len(visible_reports), 1)
        self.assertEqual(visible_reports[0].report_type, ReportType.Q1)

        report_detail = FinancialReportListDetail.from_entity(
            self.company,
            self.a_sec,
            [
                (
                    visible_reports[0],
                    "data/scenario/companies/0003_wan_ke_a/markets/SZSE.000002/financial_reports/2021-04-23/2021-03-31_Q1.pdf",
                ),
            ],
            as_of=date(2021, 6, 10),
            catalog=catalog,
        )
        self.assertEqual(report_detail.get_company_index(), 3)
        self.assertEqual(report_detail.get_security_coord(), self.a_sec.coord)
        self.assertEqual(len(report_detail.reports), 1)
        self.assertTrue(report_detail.reports[0].local_pdf_path.endswith("2021-03-31_Q1.pdf"))


if __name__ == "__main__":
    unittest.main()
