"""通过独立 stdio 进程端到端验证 valkyrie-scenario-mcp 的全部只读工具、日志贯通与本地真实样本读取。"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import Client, StdioServerParameters

_WORKSPACE_ROOT = Path(__file__).resolve().parents[2]


class ScenarioMcpStdioTest(unittest.IsolatedAsyncioTestCase):
    """通过真实 stdio MCP 子进程验证隔离工作区与本地真实样本数据。"""

    async def test_isolated_workspace_stdio(self) -> None:
        """在临时隔离工作区验证 5 个只读工具、错误边界与三层日志 `run_id` 贯通。"""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            scenario_root = workspace / "data" / "scenario"
            market_dir = (
                scenario_root
                / "companies"
                / "0001_chang_jiang_dian_li"
                / "markets"
                / "SSE.600900"
            )
            reports_dir = market_dir / "financial_reports"
            pdf_path = reports_dir / "2021-04-30" / "2021-03-31_Q1.pdf"
            pdf_path.parent.mkdir(parents=True)
            pdf_path.write_bytes(b"%PDF-1.4\n" + b"0" * 1500)

            (scenario_root / "companies.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "next_company_id": 2,
                        "updated_at": "2026-12-29T15:00:00+00:00",
                        "records": {
                            "1": {
                                "company_id": 1,
                                "dir_name": "0001_chang_jiang_dian_li",
                                "canonical_name": "长江电力",
                                "aliases": [],
                                "securities": [
                                    {
                                        "security_id": "SSE.600900",
                                        "exchange": "SSE",
                                        "code": "600900",
                                        "issuer_name": "中国长江电力股份有限公司",
                                        "currency": "CNY",
                                        "cninfo_org_id": "gssh0600900",
                                    },
                                ],
                            },
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            bars = [
                {"trade_date": "2021-07-07", "open": "19.8", "high": "20.2", "low": "19.7", "close": "20.0", "volume": "1000", "amount": "20000"},
                {"trade_date": "2021-07-08", "open": "19.3", "high": "19.6", "low": "19.1", "close": "19.4", "volume": "1500", "amount": "29100"},
            ]
            (market_dir / "daily_bars.jsonl").write_text(
                "\n".join(json.dumps(r) for r in bars) + "\n",
                encoding="utf-8",
            )
            (market_dir / "corporate_actions.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "security_id": "SSE.600900",
                        "currency": "CNY",
                        "updated_at": "2026-12-29T15:00:00+00:00",
                        "events": [
                            {
                                "event_type": "cash_dividend",
                                "ex_date": "2021-07-08",
                                "cash_amount": "0.70",
                                "source": "eastmoney",
                            },
                        ],
                    },
                ),
                encoding="utf-8",
            )
            (reports_dir / "index.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "company_id": 1,
                        "security_id": "SSE.600900",
                        "canonical_name": "长江电力",
                        "updated_at": "2026-12-29T15:00:00+00:00",
                        "reports": [
                            {
                                "published_at": "2021-04-30",
                                "period_end": "2021-03-31",
                                "report_type": "Q1",
                                "title": "长江电力2021年第一季度报告",
                                "source": "cninfo",
                                "source_url": "https://example.com/q1.pdf",
                                "local_pdf": "2021-04-30/2021-03-31_Q1.pdf",
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "scenario.knowledge.interaction.mcp.server", "--workspace", directory],
            )
            async with Client(params) as client:
                tools = await client.list_tools()
                self.assertEqual(
                    {tool.name for tool in tools.tools},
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

                listed = await client.call_tool("list_companies", {})
                self.assertFalse(listed.is_error)
                self.assertEqual(len(listed.structured_content["result"]), 1)

                # 除权日前一日查询定点前复权：绝不提前泄露 2021-07-08 分红
                before_ex = await client.call_tool(
                    "get_market_prices",
                    {
                        "security_id": "SSE.600900",
                        "as_of": "2021-07-07",
                        "adjustment": "forward_as_of",
                    },
                )
                self.assertFalse(before_ex.is_error)
                self.assertEqual(before_ex.structured_content["bars"][0]["close"], "20")

                # 除权日当天查询定点前复权：前一日收盘价 20 -> 19.3
                on_ex = await client.call_tool(
                    "get_market_prices",
                    {
                        "security_id": "SSE.600900",
                        "as_of": "2021-07-08",
                        "adjustment": "forward_as_of",
                    },
                )
                self.assertFalse(on_ex.is_error)
                self.assertEqual(on_ex.structured_content["bars"][0]["close"], "19.3")
                self.assertEqual(on_ex.structured_content["bars"][1]["close"], "19.4")

                reports = await client.call_tool(
                    "list_financial_reports",
                    {
                        "security_id": "SSE.600900",
                        "as_of": "2021-06-10",
                        "latest_only": True,
                    },
                )
                self.assertFalse(reports.is_error)
                self.assertEqual(
                    reports.structured_content["reports"][0]["local_pdf_path"],
                    "data/scenario/companies/0001_chang_jiang_dian_li/markets/SSE.600900/financial_reports/2021-04-30/2021-03-31_Q1.pdf",
                )

                bad = await client.call_tool(
                    "get_market_prices",
                    {"security_id": "SSE.999999", "as_of": "2021-07-08"},
                )
                self.assertTrue(bad.is_error)

            app_logs = list((workspace / "logs" / "scenario").glob("app-*.log"))
            logged = "".join(path.read_text(encoding="utf-8") for path in app_logs)
            self.assertIn("scenario.knowledge.interaction.mcp", logged)
            self.assertIn("scenario.knowledge.service.scenario_read", logged)

    async def test_real_local_workspace_samples(self) -> None:
        """直连本项目真实 `data/scenario/` 验证 4 家公司（5 个市场）的全部 MCP 工具读回。"""
        companies_json = _WORKSPACE_ROOT / "data" / "scenario" / "companies.json"
        if not companies_json.exists():
            self.skipTest("本地工作区尚未拉取 data/scenario/companies.json 样本")

        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "scenario.knowledge.interaction.mcp.server",
                "--workspace",
                str(_WORKSPACE_ROOT),
            ],
        )
        async with Client(params) as client:
            listed = await client.call_tool("list_companies", {})
            self.assertFalse(listed.is_error)
            companies = listed.structured_content["result"]
            self.assertGreaterEqual(len(companies), 4)

            vanke = await client.call_tool("resolve_company", {"query": "万科"})
            self.assertFalse(vanke.is_error)
            vanke_secs = {
                s["security_id"] for s in vanke.structured_content["result"][0]["securities"]
            }
            self.assertEqual(vanke_secs, {"SZSE.000002", "HKEX.02202"})

            # 长江电力 2021-06-10 纯不复权收盘价 20.32
            cj_raw = await client.call_tool(
                "get_market_prices",
                {
                    "security_id": "SSE.600900",
                    "as_of": "2021-06-10",
                    "start_date": "2021-06-10",
                    "adjustment": "none",
                },
            )
            self.assertFalse(cj_raw.is_error)
            self.assertEqual(cj_raw.structured_content["bars"][0]["close"], "20.32")

            # 腾讯控股 2014-05-14 ~ 2021-06-10 拆股前复权 + 月线聚合
            tc_monthly = await client.call_tool(
                "get_market_prices",
                {
                    "security_id": "HKEX.00700",
                    "as_of": "2021-06-10",
                    "start_date": "2014-05-01",
                    "adjustment": "forward_as_of",
                    "period": "monthly",
                    "limit": 200,
                },
            )
            self.assertFalse(tc_monthly.is_error)
            self.assertGreater(len(tc_monthly.structured_content["bars"]), 80)
            self.assertEqual(tc_monthly.structured_content["bars"][-1]["close"], "600.5")

            # 万科 A 截至 2021-06-10 除权事件不含之后年份
            vk_ca = await client.call_tool(
                "list_corporate_actions",
                {"security_id": "SZSE.000002", "as_of": "2021-06-10"},
            )
            self.assertFalse(vk_ca.is_error)
            self.assertTrue(
                all(ev["ex_date"] <= "2021-06-10" for ev in vk_ca.structured_content["events"]),
            )

            # 万科 A/H 截至 2021-06-10 最新财报分别隔离且 PDF 物理存在
            vk_a_rep = await client.call_tool(
                "list_financial_reports",
                {
                    "security_id": "SZSE.000002",
                    "as_of": "2021-06-10",
                    "latest_only": True,
                },
            )
            vk_h_rep = await client.call_tool(
                "list_financial_reports",
                {
                    "security_id": "HKEX.02202",
                    "as_of": "2021-06-10",
                    "latest_only": True,
                },
            )
            self.assertFalse(vk_a_rep.is_error)
            self.assertFalse(vk_h_rep.is_error)
            a_pdf = vk_a_rep.structured_content["reports"][0]["local_pdf_path"]
            h_pdf = vk_h_rep.structured_content["reports"][0]["local_pdf_path"]
            self.assertTrue(a_pdf.endswith("2021-04-23/2021-03-31_Q1.pdf"))
            self.assertTrue(h_pdf.endswith("2021-04-21/2020-12-31_FY.pdf"))
            self.assertTrue((_WORKSPACE_ROOT / a_pdf).is_file())
            self.assertTrue((_WORKSPACE_ROOT / h_pdf).is_file())

            # 验证 Phase 1B 法定公告：腾讯回购《翌日披露报表》带本地 PDF，万科 A 债务公告仅存 JSON 元数据
            tc_repurchases = await client.call_tool(
                "list_announcements",
                {
                    "security_id": "HKEX.00700",
                    "as_of": "2022-05-01",
                    "categories": ["share_repurchase"],
                    "only_with_local_pdf": True,
                    "limit": 10,
                },
            )
            self.assertFalse(tc_repurchases.is_error)
            tc_items = tc_repurchases.structured_content["announcements"]
            self.assertEqual(len(tc_items), 10)
            self.assertTrue(all(item["local_pdf_path"] is not None for item in tc_items))
            self.assertTrue((_WORKSPACE_ROOT / tc_items[0]["local_pdf_path"]).is_file())

            vk_debt = await client.call_tool(
                "list_announcements",
                {
                    "security_id": "SZSE.000002",
                    "as_of": "2021-06-10",
                    "categories": ["debt_financing"],
                    "limit": 5,
                },
            )
            self.assertFalse(vk_debt.is_error)
            vk_debt_items = vk_debt.structured_content["announcements"]
            self.assertGreater(len(vk_debt_items), 0)
            self.assertTrue(all(item["published_at"] <= "2021-06-10" for item in vk_debt_items))
            self.assertTrue(all(item["local_pdf_path"] is None for item in vk_debt_items))
            self.assertTrue(all(len(item["source_urls"]) >= 1 for item in vk_debt_items))

            # 验证 Phase 1C-1 新增 7 个工具在真实底库上的端到端读回
            vk_cap = await client.call_tool(
                "get_security_capital_and_metrics",
                {"security_id": "SZSE.000002", "as_of": "2024-10-08", "limit": 5},
            )
            self.assertFalse(vk_cap.is_error)
            self.assertEqual(len(vk_cap.structured_content["daily_metrics"]), 5)
            self.assertIsNotNone(vk_cap.structured_content["daily_metrics"][-1]["turnover_rate_pct"])
            self.assertIsNotNone(vk_cap.structured_content["daily_metrics"][-1]["total_market_cap"])

            idx_list = await client.call_tool("list_market_indices", {})
            self.assertFalse(idx_list.is_error)
            self.assertEqual(len(idx_list.structured_content["result"]), 15)

            csi300_px = await client.call_tool(
                "get_index_prices",
                {"index_id": "CSI.000300", "as_of": "2024-10-08", "limit": 5},
            )
            self.assertFalse(csi300_px.is_error)
            self.assertEqual(csi300_px.structured_content["bars"][-1]["trade_date"], "2024-10-08")

            csi300_val = await client.call_tool(
                "get_index_valuation",
                {"index_id": "CSI.000300", "as_of": "2024-10-08", "limit": 5},
            )
            self.assertFalse(csi300_val.is_error)
            val_summary = csi300_val.structured_content["summary"]
            self.assertIsNotNone(val_summary)
            self.assertEqual(val_summary["latest_trade_date"], "2024-10-08")
            self.assertIn("5y", val_summary["windows"])
            self.assertIsNotNone(val_summary["equity_risk_premium_pct"])

            flows = await client.call_tool(
                "get_market_flows",
                {"as_of": "2024-10-08", "limit": 5},
            )
            self.assertFalse(flows.is_error)
            two_mkt = flows.structured_content["cn_two_market_turnover"][-1]
            self.assertEqual(two_mkt["trade_date"], "2024-10-08")
            # 2024-10-08 两市天量成交额 > 3.4 万亿
            self.assertGreater(float(two_mkt["total_amount"]), 3_400_000_000_000.0)
            nb_flows = [
                f for f in flows.structured_content["hsgt_flows"]
                if f["channel"] == "northbound_sh"
            ]
            self.assertTrue(all(f["net_buy_amount"] is None for f in nb_flows))

            rates = await client.call_tool(
                "get_macro_rates",
                {"as_of": "2024-10-08", "latest_only": True},
            )
            self.assertFalse(rates.is_error)
            self.assertEqual(len(rates.structured_content["cn_lpr"]), 1)
            self.assertEqual(len(rates.structured_content["cn_gov_bond"]), 1)
            self.assertEqual(len(rates.structured_content["us_fed_effr"]), 1)
            self.assertEqual(len(rates.structured_content["us_treasury"]), 1)

            fx = await client.call_tool(
                "get_macro_fx",
                {"as_of": "2024-10-08", "latest_only": True},
            )
            self.assertFalse(fx.is_error)
            self.assertEqual(len(fx.structured_content["fx_rates"]), 1)
            self.assertIsNotNone(fx.structured_content["fx_rates"][0]["hkd_cny"])
            self.assertEqual(len(fx.structured_content["dxy_bars"]), 1)


if __name__ == "__main__":
    unittest.main()
