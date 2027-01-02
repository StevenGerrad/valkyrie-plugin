"""使用 Mock 服务层验证 valkyrie-scenario MCP 工具注册、参数透传与错误转换。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import unittest

from mcp.server.mcpserver.exceptions import ToolError

from scenario.common.enums import (
    AnnouncementCategory,
    BarPeriod,
    CorporateActionType,
    Currency,
    Exchange,
    HsgtChannel,
    MarketRegion,
    PriceAdjustmentMode,
    RateSeriesType,
    ReportType,
    ValuationWindow,
)
from scenario.common.errors import MarketIndexNotFoundError, SecurityNotFoundError
from scenario.common.index import CompanyIndex, MarketIndexId, MarketIndexIndex, SecurityCoord, SecurityIndex
from scenario.knowledge.interaction.mcp.server import create_server
from scenario.knowledge.service.scenario_read.dto.market_macro_dto import (
    CnGovBondYieldInfo,
    CnLprInfo,
    CnMarginInfo,
    CnTwoMarketTurnoverInfo,
    DxyBarInfo,
    FxRateInfo,
    GetIndexPricesParam,
    GetIndexValuationParam,
    GetMacroFxParam,
    GetMacroRatesParam,
    GetMarketFlowsParam,
    GetSecurityCapitalMetricsParam,
    HsgtFlowInfo,
    IndexValuationDetail,
    IndexValuationPointInfo,
    IndexValuationSummaryInfo,
    MacroFxDetail,
    MacroRatesDetail,
    MarketFlowsDetail,
    MarketIndexBarInfo,
    MarketIndexInfo,
    MarketIndexSeriesDetail,
    SecurityCapitalMetricsDetail,
    SecurityDailyMetricInfo,
    ShareCapitalEventInfo,
    UsFedEffrInfo,
    UsTreasuryYieldInfo,
    ValuationWindowStatsInfo,
)
from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    AnnouncementInfo,
    AnnouncementListDetail,
    CompanyDetail,
    CompanyInfo,
    CorporateActionInfo,
    CorporateActionListDetail,
    FinancialReportInfo,
    FinancialReportListDetail,
    GetMarketPricesParam,
    ListAnnouncementsParam,
    ListCorporateActionsParam,
    ListFinancialReportsParam,
    MarketPriceSeriesDetail,
    PriceBarInfo,
    ResolveCompanyParam,
    SecurityInfo,
)


class _FakeScenarioReadService:
    """用于隔离验证 MCP 交互层路由、默认值与异常转换的假服务实现。"""

    def __init__(self) -> None:
        """初始化调用记录与固定返回夹具。"""
        #: 记录最近一次接收到的调用名称与参数，供断言核对。
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        #: 预设公司信息夹具。
        self._company = CompanyInfo(
            company_id=1,
            canonical_name="长江电力",
            aliases=[],
            securities=[
                SecurityInfo(
                    security_id="SSE.600900",
                    exchange=Exchange.SSE,
                    code="600900",
                    issuer_name="中国长江电力股份有限公司",
                    currency=Currency.CNY,
                ),
            ],
        )

    async def resolve_company(self, param: ResolveCompanyParam) -> list[CompanyInfo]:
        """记录检索参数并返回预设公司列表。

        :param param: 检索参数。
        :returns: 预设公司信息列表。
        """
        self.calls.append(("resolve_company", (param,)))
        return [self._company]

    async def get_company(
        self,
        company: CompanyIndex,
        *,
        as_of: date | None = None,
    ) -> CompanyDetail | None:
        """保留协议兼容的占位实现。

        :param company: 公司索引。
        :param as_of: 可选时间锁。
        :returns: None。
        """
        _ = as_of
        self.calls.append(("get_company", (company.get_company_index(),)))
        return None

    async def list_companies(self, *, as_of: date | None = None) -> list[CompanyInfo]:
        """记录调用并返回预设公司列表。

        :param as_of: 可选时间锁。
        :returns: 预设公司列表。
        """
        _ = as_of
        self.calls.append(("list_companies", ()))
        return [self._company]

    async def get_market_prices(
        self,
        security: SecurityIndex,
        param: GetMarketPricesParam,
    ) -> MarketPriceSeriesDetail:
        """核对证券坐标并模拟未登记证券抛出领域异常。

        :param security: 证券索引。
        :param param: 行情查询参数。
        :returns: 单根测试行情序列。
        :raises SecurityNotFoundError: 请求 `SSE.999999` 时模拟抛出。
        """
        coord = security.get_security_coord()
        self.calls.append(("get_market_prices", (coord, param)))
        if coord.code == "999999":
            raise SecurityNotFoundError("未登记证券：SSE.999999")
        return MarketPriceSeriesDetail(
            company_id=1,
            security_id=coord.get_security_id(),
            canonical_name="长江电力",
            currency=Currency.CNY,
            as_of=param.as_of,
            adjustment=param.adjustment,
            period=param.period,
            bars=[
                PriceBarInfo(
                    trade_date=date(2021, 6, 10),
                    period_start_date=date(2021, 6, 10),
                    open=Decimal("20.1"),
                    high=Decimal("20.5"),
                    low=Decimal("20.0"),
                    close=Decimal("20.32"),
                    volume=Decimal("1000"),
                    amount=Decimal("20320"),
                    adjustment_factor=Decimal("1"),
                ),
            ],
        )

    async def list_corporate_actions(
        self,
        security: SecurityIndex,
        param: ListCorporateActionsParam,
    ) -> CorporateActionListDetail:
        """记录除权查询参数并返回单条测试事件。

        :param security: 证券索引。
        :param param: 除权查询参数。
        :returns: 单条测试除权详情。
        """
        coord = security.get_security_coord()
        self.calls.append(("list_corporate_actions", (coord, param)))
        return CorporateActionListDetail(
            company_id=1,
            security_id=coord.get_security_id(),
            canonical_name="长江电力",
            currency=Currency.CNY,
            as_of=param.as_of,
            events=[
                CorporateActionInfo(
                    event_type=CorporateActionType.CASH_DIVIDEND,
                    ex_date=date(2020, 7, 16),
                    record_date=date(2020, 7, 15),
                    pay_date=date(2020, 7, 16),
                    announced_at=date(2020, 7, 10),
                    cash_amount=Decimal("0.68"),
                    split_from=None,
                    split_to=None,
                    rights_price=None,
                    description="10派6.80元",
                    source="eastmoney",
                ),
            ],
        )

    async def list_financial_reports(
        self,
        security: SecurityIndex,
        param: ListFinancialReportsParam,
    ) -> FinancialReportListDetail:
        """记录财报查询参数并返回单条测试原件目录。

        :param security: 证券索引。
        :param param: 财报查询参数。
        :returns: 单条测试财报目录详情。
        """
        coord = security.get_security_coord()
        self.calls.append(("list_financial_reports", (coord, param)))
        return FinancialReportListDetail(
            company_id=1,
            security_id=coord.get_security_id(),
            canonical_name="长江电力",
            as_of=param.as_of,
            reports=[
                FinancialReportInfo(
                    published_at=date(2021, 4, 30),
                    published_datetime=None,
                    period_end=date(2021, 3, 31),
                    report_type=ReportType.Q1,
                    title="长江电力2021年第一季度报告",
                    source="cninfo",
                    source_url="https://example.com/q1.pdf",
                    local_pdf_path="data/scenario/companies/0001_chang_jiang_dian_li/markets/SSE.600900/financial_reports/2021-04-30/2021-03-31_Q1.pdf",
                ),
            ],
        )

    async def list_announcements(
        self,
        security: SecurityIndex,
        param: ListAnnouncementsParam,
    ) -> AnnouncementListDetail:
        """记录法定公告查询参数并返回单条测试公告。

        :param security: 证券索引。
        :param param: 法定公告查询参数。
        :returns: 单条测试法定公告详情。
        """
        coord = security.get_security_coord()
        self.calls.append(("list_announcements", (coord, param)))
        return AnnouncementListDetail(
            company_id=1,
            security_id=coord.get_security_id(),
            canonical_name="长江电力",
            as_of=param.as_of,
            announcements=[
                AnnouncementInfo(
                    announcement_id="ann_001",
                    published_at=date(2021, 4, 10),
                    published_datetime="2021-04-10 00:00",
                    category=AnnouncementCategory.OPERATING_UPDATE,
                    title="2021年第一季度发电量完成情况公告",
                    exchange_tags=[],
                    source="cninfo",
                    source_urls=["https://example.com/ann_001.pdf"],
                    local_pdf_path="data/scenario/companies/0001_chang_jiang_dian_li/markets/SSE.600900/announcements/2021-04-10/ann_001_operating_update.pdf",
                ),
            ],
        )

    async def get_security_capital_and_metrics(
        self,
        security: SecurityIndex,
        param: GetSecurityCapitalMetricsParam,
    ) -> SecurityCapitalMetricsDetail:
        """记录股本与指标查询参数并返回测试结果。

        :param security: 证券索引。
        :param param: 股本与指标查询参数。
        :returns: 单条测试股本与指标详情。
        """
        coord = security.get_security_coord()
        self.calls.append(("get_security_capital_and_metrics", (coord, param)))
        return SecurityCapitalMetricsDetail(
            company_id=1,
            security_id=coord.get_security_id(),
            canonical_name="长江电力",
            currency=Currency.CNY,
            as_of=param.as_of,
            capital_events=[
                ShareCapitalEventInfo(
                    effective_date=date(2020, 1, 1),
                    announced_at=None,
                    total_shares=Decimal("22000000000"),
                    float_shares=Decimal("22000000000"),
                    restricted_shares=Decimal("0"),
                    change_reason="初始",
                    source="eastmoney_datacenter",
                ),
            ],
            daily_metrics=[
                SecurityDailyMetricInfo(
                    trade_date=date(2021, 6, 10),
                    close=Decimal("20.32"),
                    volume=Decimal("110000000"),
                    amount=Decimal("2235200000"),
                    vwap=Decimal("20.3200"),
                    total_shares=Decimal("22000000000"),
                    float_shares=Decimal("22000000000"),
                    turnover_rate_pct=Decimal("0.5000"),
                    total_market_cap=Decimal("447040000000.00"),
                    float_market_cap=Decimal("447040000000.00"),
                ),
            ],
        )

    async def list_market_indices(self) -> list[MarketIndexInfo]:
        """返回预设宽基指数列表。"""
        self.calls.append(("list_market_indices", ()))
        return [
            MarketIndexInfo(
                index_id="CSI.000300",
                code="000300",
                name="沪深300",
                market=MarketRegion.CN,
                currency=Currency.CNY,
                provider="csindex",
                has_official_valuation=True,
            ),
        ]

    async def get_index_prices(
        self,
        index: MarketIndexIndex,
        param: GetIndexPricesParam,
    ) -> MarketIndexSeriesDetail:
        """记录指数行情参数并模拟未登记指数抛错。

        :param index: 指数身份索引。
        :param param: 指数行情查询参数。
        :returns: 测试指数行情详情。
        """
        iid = index.get_index_id()
        self.calls.append(("get_index_prices", (iid, param)))
        if iid == "CSI.999999":
            raise MarketIndexNotFoundError("未登记指数：CSI.999999")
        return MarketIndexSeriesDetail(
            index_id=iid,
            name="沪深300",
            market=MarketRegion.CN,
            currency=Currency.CNY,
            as_of=param.as_of,
            period=param.period,
            bars=[
                MarketIndexBarInfo(
                    trade_date=date(2024, 10, 8),
                    period_start_date=date(2024, 10, 8),
                    open=Decimal("4450"),
                    high=Decimal("4450"),
                    low=Decimal("4094"),
                    close=Decimal("4256"),
                    volume=Decimal("58986789400"),
                    amount=Decimal("1130387437130"),
                ),
            ],
        )

    async def get_index_valuation(
        self,
        index: MarketIndexIndex,
        param: GetIndexValuationParam,
    ) -> IndexValuationDetail:
        """记录指数估值查询参数并返回测试分位与股债性价比。

        :param index: 指数身份索引。
        :param param: 估值查询参数。
        :returns: 测试估值详情。
        """
        iid = index.get_index_id()
        self.calls.append(("get_index_valuation", (iid, param)))
        return IndexValuationDetail(
            index_id=iid,
            name="沪深300",
            as_of=param.as_of,
            has_official_valuation=True,
            summary=IndexValuationSummaryInfo(
                latest_trade_date=date(2024, 10, 8),
                latest_pe_ttm=Decimal("14.21"),
                windows={
                    ValuationWindow.YEARS_5: ValuationWindowStatsInfo(
                        sample_count=1200,
                        min_pe=Decimal("10.5"),
                        median_pe=Decimal("12.3000"),
                        max_pe=Decimal("17.5"),
                        percentile_pct=Decimal("78.50"),
                    ),
                },
                cn_10y_yield_date=date(2024, 10, 8),
                cn_10y_yield_pct=Decimal("2.15"),
                equity_risk_premium_pct=Decimal("4.8873"),
            ),
            series=[
                IndexValuationPointInfo(
                    trade_date=date(2024, 10, 8),
                    pe_ttm=Decimal("14.21"),
                    pb=None,
                    dividend_yield=None,
                    source="csindex",
                ),
            ],
        )

    async def get_market_flows(self, param: GetMarketFlowsParam) -> MarketFlowsDetail:
        """记录全市场资金面查询参数并返回测试数据。"""
        self.calls.append(("get_market_flows", (param,)))
        return MarketFlowsDetail(
            as_of=param.as_of,
            cn_margin=[
                CnMarginInfo(
                    trade_date=date(2024, 10, 8),
                    margin_balance=Decimal("1500000000000"),
                    short_balance=Decimal("10000000000"),
                    total_balance=Decimal("1510000000000"),
                    float_market_cap=Decimal("75000000000000"),
                    leverage_ratio_pct=Decimal("2.0000"),
                    currency=Currency.CNY,
                ),
            ],
            hsgt_flows=[
                HsgtFlowInfo(
                    trade_date=date(2024, 10, 8),
                    channel=HsgtChannel.NORTHBOUND_SH,
                    currency=Currency.CNY,
                    buy_amount=None,
                    sell_amount=None,
                    total_turnover=Decimal("150000000000"),
                    net_buy_amount=None,
                ),
            ],
            cn_two_market_turnover=[
                CnTwoMarketTurnoverInfo(
                    trade_date=date(2024, 10, 8),
                    sse_amount=Decimal("1510513250817"),
                    szse_amount=Decimal("1941425791423"),
                    total_amount=Decimal("3451939042240"),
                    currency=Currency.CNY,
                ),
            ],
        )

    async def get_macro_rates(self, param: GetMacroRatesParam) -> MacroRatesDetail:
        """记录宏观利率查询参数并返回测试数据。"""
        self.calls.append(("get_macro_rates", (param,)))
        return MacroRatesDetail(
            as_of=param.as_of,
            cn_lpr=[CnLprInfo(effective_date=date(2024, 10, 21), lpr_1y=Decimal("3.1"), lpr_5y=Decimal("3.6"))],
            cn_gov_bond=[CnGovBondYieldInfo(trade_date=date(2024, 10, 8), y2=Decimal("1.5"), y5=Decimal("1.8"), y10=Decimal("2.15"), y30=Decimal("2.35"))],
            us_fed_effr=[UsFedEffrInfo(effective_date=date(2024, 10, 8), effr=Decimal("4.83"), target_rate_lower=Decimal("4.75"), target_rate_upper=Decimal("5.0"))],
            us_treasury=[UsTreasuryYieldInfo(trade_date=date(2024, 10, 8), m3=Decimal("4.7"), y2=Decimal("3.9"), y5=Decimal("3.8"), y10=Decimal("4.02"), y30=Decimal("4.31"))],
        )

    async def get_macro_fx(self, param: GetMacroFxParam) -> MacroFxDetail:
        """记录宏观汇率与 DXY 查询参数并返回测试数据。"""
        self.calls.append(("get_macro_fx", (param,)))
        return MacroFxDetail(
            as_of=param.as_of,
            fx_rates=[
                FxRateInfo(
                    trade_date=date(2024, 10, 8),
                    usd_cny=Decimal("7.06"),
                    usd_hkd=Decimal("7.77"),
                    hkd_cny=Decimal("0.908623"),
                    eur_usd=Decimal("1.098"),
                    usd_jpy=Decimal("148.1"),
                    source="frankfurter_ecb",
                ),
            ],
            dxy_bars=[
                DxyBarInfo(
                    trade_date=date(2024, 10, 8),
                    open=Decimal("102.5000"),
                    high=Decimal("102.6000"),
                    low=Decimal("102.3000"),
                    close=Decimal("102.5500"),
                ),
            ],
        )


class TestScenarioMcpServer(unittest.IsolatedAsyncioTestCase):
    """验证 MCP 工具清单、参数默认策略与领域异常转换。"""

    async def test_all_tools_dispatch_and_error_translation(self) -> None:
        """验证 6 个只读工具注册完整、参数正确透传且非法输入转为 ToolError。"""
        fake_service = _FakeScenarioReadService()
        server = create_server(fake_service)

        tools = await server.list_tools()
        self.assertEqual(
            {tool.name for tool in tools},
            {
                "list_companies",
                "resolve_company",
                "get_market_prices",
                "list_corporate_actions",
                "list_financial_reports",
                "list_announcements",
                "get_security_capital_and_metrics",
                "list_market_indices",
                "get_index_prices",
                "get_index_valuation",
                "get_market_flows",
                "get_macro_rates",
                "get_macro_fx",
            },
        )

        listed = await server.call_tool("list_companies", {})
        self.assertFalse(listed.is_error)
        self.assertEqual(listed.structured_content["result"][0]["company_id"], 1)

        resolved = await server.call_tool("resolve_company", {"query": "长江电力"})
        self.assertFalse(resolved.is_error)
        self.assertEqual(resolved.structured_content["result"][0]["canonical_name"], "长江电力")

        prices = await server.call_tool(
            "get_market_prices",
            {
                "security_id": "SSE.600900",
                "as_of": "2021-06-10",
                "adjustment": "forward_as_of",
                "period": "weekly",
            },
        )
        self.assertFalse(prices.is_error)
        self.assertEqual(prices.structured_content["security_id"], "SSE.600900")
        self.assertEqual(prices.structured_content["bars"][0]["close"], "20.32")
        # 核对 MCP 层默认 limit=120 正确下传至服务参数
        price_call_param = fake_service.calls[-1][1][1]
        self.assertIsInstance(price_call_param, GetMarketPricesParam)
        self.assertEqual(price_call_param.limit, 120)
        self.assertEqual(price_call_param.adjustment, PriceAdjustmentMode.FORWARD_AS_OF)
        self.assertEqual(price_call_param.period, BarPeriod.WEEKLY)

        actions = await server.call_tool(
            "list_corporate_actions",
            {"security_id": "SSE.600900", "as_of": "2021-06-10"},
        )
        self.assertFalse(actions.is_error)
        self.assertEqual(actions.structured_content["events"][0]["cash_amount"], "0.68")

        reports = await server.call_tool(
            "list_financial_reports",
            {
                "security_id": "SSE.600900",
                "as_of": "2021-06-10",
                "latest_only": True,
            },
        )
        self.assertFalse(reports.is_error)
        self.assertEqual(reports.structured_content["reports"][0]["report_type"], "Q1")

        announcements = await server.call_tool(
            "list_announcements",
            {
                "security_id": "SSE.600900",
                "as_of": "2021-06-10",
                "categories": ["operating_update"],
                "keyword": "发电量",
                "only_with_local_pdf": True,
            },
        )
        self.assertFalse(announcements.is_error)
        self.assertEqual(
            announcements.structured_content["announcements"][0]["category"],
            "operating_update",
        )

        # 验证新增 7 个 Phase 1C-1 只读工具正确透传
        cap_res = await server.call_tool(
            "get_security_capital_and_metrics",
            {"security_id": "SSE.600900", "as_of": "2021-06-10"},
        )
        self.assertFalse(cap_res.is_error)
        self.assertEqual(cap_res.structured_content["daily_metrics"][0]["turnover_rate_pct"], "0.5")

        idx_list = await server.call_tool("list_market_indices", {})
        self.assertFalse(idx_list.is_error)
        self.assertEqual(idx_list.structured_content["result"][0]["index_id"], "CSI.000300")

        idx_px = await server.call_tool(
            "get_index_prices",
            {"index_id": "CSI.000300", "as_of": "2024-10-08", "period": "monthly"},
        )
        self.assertFalse(idx_px.is_error)
        self.assertEqual(idx_px.structured_content["bars"][0]["close"], "4256")

        idx_val = await server.call_tool(
            "get_index_valuation",
            {"index_id": "CSI.000300", "as_of": "2024-10-08"},
        )
        self.assertFalse(idx_val.is_error)
        self.assertEqual(idx_val.structured_content["summary"]["equity_risk_premium_pct"], "4.8873")

        flows_res = await server.call_tool(
            "get_market_flows",
            {"as_of": "2024-10-08"},
        )
        self.assertFalse(flows_res.is_error)
        self.assertEqual(flows_res.structured_content["cn_two_market_turnover"][0]["total_amount"], "3451939042240")

        rates_res = await server.call_tool(
            "get_macro_rates",
            {"as_of": "2024-10-08", "latest_only": True},
        )
        self.assertFalse(rates_res.is_error)
        self.assertEqual(rates_res.structured_content["cn_gov_bond"][0]["y10"], "2.15")

        fx_res = await server.call_tool(
            "get_macro_fx",
            {"as_of": "2024-10-08", "latest_only": True},
        )
        self.assertFalse(fx_res.is_error)
        self.assertEqual(fx_res.structured_content["fx_rates"][0]["hkd_cny"], "0.908623")

        with self.assertRaises(ToolError):
            await server.call_tool("get_index_prices", {"index_id": "CSI.999999", "as_of": "2024-10-08"})

        # 验证格式非法、日期倒挂及领域未命中均被统一转换为 ToolError
        for bad_args in (
            {"security_id": "BAD_FORMAT", "as_of": "2021-06-10"},
            {
                "security_id": "SSE.600900",
                "as_of": "2021-06-10",
                "start_date": "2021-06-11",
            },
            {"security_id": "SSE.999999", "as_of": "2021-06-10"},
        ):
            with self.subTest(bad_args=bad_args):
                with self.assertRaises(ToolError):
                    await server.call_tool("get_market_prices", bad_args)


if __name__ == "__main__":
    unittest.main()
