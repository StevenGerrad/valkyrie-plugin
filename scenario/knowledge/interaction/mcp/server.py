"""装配场景知识只读服务，并通过官方 SDK 的 stdio 传输提供强制时间锁的客观金融数据 MCP 接口。"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
import logging
from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from core import configure_logging, log_run
from scenario.common.enums import (
    AnnouncementCategory,
    BarPeriod,
    CorporateActionType,
    PriceAdjustmentMode,
    ReportType,
)
from scenario.common.errors import ScenarioError
from scenario.common.index import SecurityCoord
from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    AnnouncementListDetail,
    CompanyInfo,
    CorporateActionListDetail,
    FinancialReportListDetail,
    GetMarketPricesParam,
    ListAnnouncementsParam,
    ListCorporateActionsParam,
    ListFinancialReportsParam,
    MarketPriceSeriesDetail,
    ResolveCompanyParam,
)
from scenario.knowledge.service.scenario_read.scenario_read_service import (
    ScenarioReadService,
)

logger = logging.getLogger("scenario.knowledge.interaction.mcp")

type QueryText = Annotated[str, Field(min_length=1, max_length=128)]
type SecurityIdText = Annotated[str, Field(min_length=3, max_length=48)]
type ResolveLimit = Annotated[int, Field(strict=True, ge=1, le=20)]
type PriceLimit = Annotated[int, Field(strict=True, ge=1, le=1000)]
type ReportLimit = Annotated[int, Field(strict=True, ge=1, le=50)]
type AnnouncementLimit = Annotated[int, Field(strict=True, ge=1, le=100)]
type KeywordText = Annotated[str, Field(min_length=1, max_length=64)]


@contextmanager
def _scenario_tool_errors() -> Iterator[None]:
    """将场景服务层的领域异常、参数校验错误与持久化错误统一转换为 MCP `ToolError`。"""
    try:
        yield
    except (ScenarioError, LookupError, ValueError, OSError) as exc:
        logger.warning("场景 MCP 工具调用失败：%s", exc)
        raise ToolError(str(exc)) from exc


def create_server(service: ScenarioReadService) -> MCPServer:
    """创建并注册场景知识库全部只读 MCP 工具。

    :param service: 已装配的场景客观知识只读服务实例。
    :returns: 待运行的 MCP 服务端实例。
    """
    server = MCPServer("valkyrie-scenario")

    @server.tool(
        description=(
            "按 company_id 升序列出本地场景知识库中全部已入库公司及旗下上市证券列表。"
            "传入可选 as_of 时按 CRSP 时间窗投影历史简称与证券代码，避免未来更名/换号剧透。"
        ),
    )
    async def list_companies(as_of: date | None = None) -> list[CompanyInfo]:
        """列出工作区内全部已登记公司。

        :param as_of: 可选时间锁截止日（`YYYY-MM-DD`）。
        :returns: 按 `company_id` 升序排列的公司精简信息列表。
        """
        with log_run(), _scenario_tool_errors():
            logger.info("MCP list_companies 开始 as_of=%s", as_of)
            result = await service.list_companies(as_of=as_of)
            logger.info("MCP list_companies 完成 count=%d", len(result))
            return result

    @server.tool(
        description=(
            "按公司中文简称、别名、发行人全称、纯证券代码（如 600900 / 00700 / 833427）"
            "或标准标识（如 SSE.600900）检索本地已入库公司及旗下全部上市市场。"
            "支持传入可选 as_of 时间锁防止检索与返回未来更名/换号。"
        ),
    )
    async def resolve_company(
        query: QueryText,
        limit: ResolveLimit = 10,
        as_of: date | None = None,
    ) -> list[CompanyInfo]:
        """按名称或代码检索已登记公司。

        :param query: 公司名称、别名、全称、纯代码或标准证券标识。
        :param limit: 最多返回的候选公司条数（1 至 20，默认 10）。
        :param as_of: 可选时间锁截止日（`YYYY-MM-DD`）。
        :returns: 按匹配优先级排序的公司精简信息列表。
        """
        with log_run(), _scenario_tool_errors():
            logger.info("MCP resolve_company query=%r limit=%d as_of=%s", query, limit, as_of)
            param = ResolveCompanyParam(query=query, limit=limit, as_of=as_of)
            result = await service.resolve_company(param)
            logger.info("MCP resolve_company 完成 matched=%d", len(result))
            return result

    @server.tool(
        description=(
            "在强制 as_of 时间锁下查询单只上市证券（如 SSE.600900、HKEX.00700）的历史行情序列。"
            "支持纯不复权（none）、以 as_of 为锚点的零泄露定点等比前复权（forward_as_of）"
            "与等比后复权（backward），以及日线（daily）、自然周线（weekly）和自然月线（monthly）。"
        ),
    )
    async def get_market_prices(
        security_id: SecurityIdText,
        as_of: date,
        start_date: date | None = None,
        adjustment: PriceAdjustmentMode = PriceAdjustmentMode.NONE,
        period: BarPeriod = BarPeriod.DAILY,
        limit: PriceLimit | None = 120,
    ) -> MarketPriceSeriesDetail:
        """在时间锁下查询单只证券的历史行情序列。

        :param security_id: 标准证券标识（格式 `<EXCHANGE>.<CODE>`，如 `SSE.600900`）。
        :param as_of: 必填时间锁截止日（`YYYY-MM-DD`，含当天）。
        :param start_date: 可选起始日期（`YYYY-MM-DD`，含当天），为空时不限起点。
        :param adjustment: 复权口径（`none` / `forward_as_of` / `backward`，默认 `none`）。
        :param period: K 线周期（`daily` / `weekly` / `monthly`，默认 `daily`）。
        :param limit: 最多返回靠近 `as_of` 的最近 N 根 K 线（默认 120，最大 1000；传空返回区间全量）。
        :returns: 含复权与周期元信息的行情序列详情。
        """
        with log_run(), _scenario_tool_errors():
            logger.info(
                "MCP get_market_prices security_id=%s as_of=%s start_date=%s adj=%s period=%s limit=%s",
                security_id,
                as_of,
                start_date,
                adjustment.value,
                period.value,
                limit,
            )
            coord = SecurityCoord.parse(security_id)
            param = GetMarketPricesParam(
                as_of=as_of,
                start_date=start_date,
                adjustment=adjustment,
                period=period,
                limit=limit,
            )
            result = await service.get_market_prices(coord, param)
            logger.info(
                "MCP get_market_prices 完成 security_id=%s bars=%d",
                result.security_id,
                len(result.bars),
            )
            return result

    @server.tool(
        description=(
            "在强制 as_of 时间锁下查询单只上市证券已除权生效（ex_date <= as_of）的"
            "ISO 20022 标准除权除息事件（分红、送转、拆合股、配股、实物分派）。"
        ),
    )
    async def list_corporate_actions(
        security_id: SecurityIdText,
        as_of: date,
        start_date: date | None = None,
        event_types: list[CorporateActionType] | None = None,
    ) -> CorporateActionListDetail:
        """在时间锁下查询单只证券的除权除息事件列表。

        :param security_id: 标准证券标识（如 `SZSE.000002`）。
        :param as_of: 必填时间锁截止日（`YYYY-MM-DD`，含当天）。
        :param start_date: 可选起始除权日（含当天），为空时不限起点。
        :param event_types: 可选事件类型白名单，为空时返回全部 5 类。
        :returns: 已除权生效的事件详情列表。
        """
        with log_run(), _scenario_tool_errors():
            logger.info(
                "MCP list_corporate_actions security_id=%s as_of=%s start_date=%s",
                security_id,
                as_of,
                start_date,
            )
            coord = SecurityCoord.parse(security_id)
            param = ListCorporateActionsParam(
                as_of=as_of,
                start_date=start_date,
                event_types=event_types,
            )
            result = await service.list_corporate_actions(coord, param)
            logger.info(
                "MCP list_corporate_actions 完成 security_id=%s events=%d",
                result.security_id,
                len(result.events),
            )
            return result

    @server.tool(
        description=(
            "在强制 as_of 时间锁下查询单个上市市场已公开披露（published_at <= as_of）的"
            "交易所一手官方财报原件目录及本地 PDF 路径。设 latest_only=true 可一键定位截至 as_of 的最新财报。"
        ),
    )
    async def list_financial_reports(
        security_id: SecurityIdText,
        as_of: date,
        latest_only: bool = False,
        report_types: list[ReportType] | None = None,
        limit: ReportLimit = 20,
    ) -> FinancialReportListDetail:
        """在时间锁下查询单个上市市场的官方财报原件目录。

        :param security_id: 标准证券标识（按上市市场隔离查询，如 `SZSE.000002` 或 `HKEX.02202`）。
        :param as_of: 必填时间锁截止日（`YYYY-MM-DD`，含当天）。
        :param latest_only: 为 True 时仅返回截至 `as_of` 最近发布的一份符合条件财报。
        :param report_types: 可选财报类型白名单（如 `["FY", "HY", "Q1", "Q3"]`）。
        :param limit: 最大返回条数（1 至 50，默认 20；`latest_only=True` 时至多返回 1 条）。
        :returns: 按发布日期倒序排列的已公开财报原件目录详情。
        """
        with log_run(), _scenario_tool_errors():
            logger.info(
                "MCP list_financial_reports security_id=%s as_of=%s latest_only=%s limit=%d",
                security_id,
                as_of,
                latest_only,
                limit,
            )
            coord = SecurityCoord.parse(security_id)
            param = ListFinancialReportsParam(
                as_of=as_of,
                latest_only=latest_only,
                report_types=report_types,
                limit=limit,
            )
            result = await service.list_financial_reports(coord, param)
            logger.info(
                "MCP list_financial_reports 完成 security_id=%s reports=%d",
                result.security_id,
                len(result.reports),
            )
            return result

    @server.tool(
        description=(
            "在强制 as_of 时间锁下查询单个上市市场已公开披露（published_at <= as_of）的"
            "非定期财报类交易所强制法定公告（如股份回购与注销、业绩预告、并购重组、大股东增减持、"
            "股权再融资、监管问询、经营简报等）。结果按发布时间倒序返回，支持按时间起点、分类、"
            "关键词过滤；10 类核心权益公告附带本地原件 local_pdf_path，普通债与杂项仅含元数据与官方 source_urls。"
        ),
    )
    async def list_announcements(
        security_id: SecurityIdText,
        as_of: date,
        start_date: date | None = None,
        categories: list[AnnouncementCategory] | None = None,
        keyword: KeywordText | None = None,
        only_with_local_pdf: bool = False,
        limit: AnnouncementLimit = 20,
    ) -> AnnouncementListDetail:
        """在时间锁下查询单个上市市场的其他法定公告目录。

        :param security_id: 标准证券标识（按上市市场隔离查询，如 `SZSE.000002`、`HKEX.00700`）。
        :param as_of: 必填时间锁截止日（`YYYY-MM-DD`，含当天）。
        :param start_date: 可选起始发布日期（`YYYY-MM-DD`，含当天），为空时不限起点。
        :param categories: 可选 10+2 公告分类白名单（如 `["share_repurchase", "ma_restructuring"]`）。
        :param keyword: 可选标题或交易所标签子串过滤词。
        :param only_with_local_pdf: 为 True 时仅返回本地已落盘 PDF 原件的核心公告。
        :param limit: 最大返回条数（1 至 100，默认 20）。
        :returns: 按发布时间倒序排列的已公开法定公告列表详情。
        """
        with log_run(), _scenario_tool_errors():
            logger.info(
                "MCP list_announcements security_id=%s as_of=%s start_date=%s only_pdf=%s limit=%d",
                security_id,
                as_of,
                start_date,
                only_with_local_pdf,
                limit,
            )
            coord = SecurityCoord.parse(security_id)
            param = ListAnnouncementsParam(
                as_of=as_of,
                start_date=start_date,
                categories=categories,
                keyword=keyword,
                only_with_local_pdf=only_with_local_pdf,
                limit=limit,
            )
            result = await service.list_announcements(coord, param)
            logger.info(
                "MCP list_announcements 完成 security_id=%s announcements=%d",
                result.security_id,
                len(result.announcements),
            )
            return result

    return server


def main() -> None:
    """解析命令行工作区路径，装配场景仓储与只读服务并通过 stdio 启动场景知识 MCP 服务。"""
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

    parser = argparse.ArgumentParser(description="Valkyrie 场景客观金融知识只读 MCP")
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path.cwd(),
        help="包含 data/scenario/ 的本地工作区根目录",
    )
    args = parser.parse_args()

    workspace = args.workspace.resolve()
    scenario_root = workspace / "data" / "scenario"
    company_repo = LocalCompanyRepository(scenario_root)
    market_repo = LocalMarketDataRepository(scenario_root)
    report_repo = LocalFinancialReportRepository(scenario_root)
    announcement_repo = LocalAnnouncementRepository(scenario_root)
    service = ScenarioReadServiceImpl(
        company_repo,
        market_repo,
        report_repo,
        announcement_repo,
        workspace_root=workspace,
    )

    with configure_logging(workspace / "logs" / "scenario", logger_name="scenario"):
        logger.info("启动 valkyrie-scenario stdio MCP 服务 workspace=%s", workspace)
        create_server(service).run(transport="stdio")


if __name__ == "__main__":
    main()
