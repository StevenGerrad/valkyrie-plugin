"""场景底库全局服务层读回验收与磁盘空间统计脚本（基于 ScenarioReadServiceImpl）。"""

from __future__ import annotations

import argparse
import asyncio
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scenario.common.enums import BarPeriod, PriceAdjustmentMode
from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    GetMarketPricesParam,
    ListAnnouncementsParam,
    ListCorporateActionsParam,
    ListFinancialReportsParam,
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


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dir_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


async def verify_store(workspace: Path, *, as_of: date, report_out: Path | None) -> dict[str, Any]:
    """对工作区 data/scenario/ 全部已登记公司执行 ScenarioReadServiceImpl 读回校验与空间统计。"""
    scenario_root = workspace.resolve() / "data" / "scenario"
    comp_repo = LocalCompanyRepository(scenario_root)
    mkt_repo = LocalMarketDataRepository(scenario_root)
    fr_repo = LocalFinancialReportRepository(scenario_root)
    ann_repo = LocalAnnouncementRepository(scenario_root)
    svc = ScenarioReadServiceImpl(
        comp_repo, mkt_repo, fr_repo, ann_repo, workspace_root=workspace.resolve()
    )

    companies = comp_repo.list_companies()
    total_markets = 0
    grand_bars_ca = 0
    grand_ann = 0
    grand_fr = 0
    company_stats: list[dict[str, Any]] = []

    for comp in companies:
        comp_dir = scenario_root / "companies" / comp.dir_name
        c_bars_ca = 0
        c_ann = 0
        c_fr = 0
        m_stats: list[dict[str, Any]] = []

        for sec in comp.securities:
            total_markets += 1
            sid = sec.coord.get_security_id()
            mdir = comp_dir / "markets" / sid

            raw_res = await svc.get_market_prices(
                sec,
                GetMarketPricesParam(
                    as_of=as_of,
                    adjustment=PriceAdjustmentMode.NONE,
                    period=BarPeriod.DAILY,
                    limit=5,
                ),
            )
            fwd_res = await svc.get_market_prices(
                sec,
                GetMarketPricesParam(
                    as_of=as_of,
                    adjustment=PriceAdjustmentMode.FORWARD_AS_OF,
                    period=BarPeriod.MONTHLY,
                    limit=12,
                ),
            )
            ca_res = await svc.list_corporate_actions(sec, ListCorporateActionsParam(as_of=as_of))
            fr_res = await svc.list_financial_reports(sec, ListFinancialReportsParam(as_of=as_of, limit=50))
            ann_res = await svc.list_announcements(sec, ListAnnouncementsParam(as_of=as_of, limit=100))

            if len(raw_res.bars) == 0:
                print(f"  [warn] {sid} ({comp.canonical_name}) has 0 daily bars!", flush=True)
            else:
                assert len(fwd_res.bars) > 0, f"{sid} has 0 monthly forward bars!"

            b_ca = _dir_bytes(mdir / "daily_bars.jsonl") + _dir_bytes(mdir / "corporate_actions.json")
            b_ann = _dir_bytes(mdir / "announcements")
            b_fr = _dir_bytes(mdir / "financial_reports")
            c_bars_ca += b_ca
            c_ann += b_ann
            c_fr += b_fr

            m_stats.append(
                {
                    "security_id": sid,
                    "latest_trade_date": raw_res.bars[-1].trade_date.isoformat() if raw_res.bars else None,
                    "ca_count": len(ca_res.events),
                    "fr_count": len(fr_res.reports),
                    "ann_count_top100": len(ann_res.announcements),
                    "excl_fr_mb": round((b_ca + b_ann) / 1048576, 2),
                    "incl_fr_mb": round((b_ca + b_ann + b_fr) / 1048576, 2),
                }
            )

        grand_bars_ca += c_bars_ca
        grand_ann += c_ann
        grand_fr += c_fr
        company_stats.append(
            {
                "company_id": comp.company_id,
                "dir_name": comp.dir_name,
                "canonical_name": comp.canonical_name,
                "excl_fr_mb": round((c_bars_ca + c_ann) / 1048576, 2),
                "incl_fr_mb": round((c_bars_ca + c_ann + c_fr) / 1048576, 2),
                "markets": m_stats,
            }
        )

    totals = {
        "total_companies": len(companies),
        "total_markets": total_markets,
        "bars_and_ca_mb": round(grand_bars_ca / 1048576, 2),
        "announcements_mb": round(grand_ann / 1048576, 2),
        "financial_reports_mb": round(grand_fr / 1048576, 2),
        "total_excl_fr_mb": round((grand_bars_ca + grand_ann) / 1048576, 2),
        "total_incl_fr_mb": round((grand_bars_ca + grand_ann + grand_fr) / 1048576, 2),
    }
    out = {"verified_at": _utc_now(), "as_of": as_of.isoformat(), "totals": totals, "companies": company_stats}
    if report_out is not None:
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(totals, ensure_ascii=False, indent=2))
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="对 data/scenario/ 执行全库服务层验收与空间统计。")
    parser.add_argument("--workspace", type=Path, default=REPO_ROOT, help="工作区根目录")
    parser.add_argument("--as-of", type=str, default=date.today().isoformat(), help="冒烟查询时间锁 YYYY-MM-DD")
    parser.add_argument("--report-out", type=Path, help="可选完整验收报告 JSON 输出路径")
    args = parser.parse_args()
    asyncio.run(verify_store(args.workspace, as_of=date.fromisoformat(args.as_of), report_out=args.report_out))


if __name__ == "__main__":
    main()
