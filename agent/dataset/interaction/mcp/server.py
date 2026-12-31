"""装配冻结数据集与纯物理时间锁客观背景统一只读服务，通过 stdio 提供跨实验版本复用的 `valkyrie-dataset` MCP 接口。"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
import logging
from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from agent.common.errors import AgentError
from agent.common.time_lock import parse_as_of_cutoff
from agent.dataset.service.background_read.background_read_service import (
    BackgroundReadService,
)
from agent.dataset.service.background_read.dto.background_read_service_dto import (
    BackgroundCompanySearchDetail,
    BackgroundMarketPricesDetail,
    BackgroundPdfInfoDetail,
    BackgroundPdfPagesDetail,
    BackgroundPdfSearchDetail,
    CompanyBackgroundDetail,
    GetBackgroundMarketPricesParam,
)
from agent.dataset.service.background_read.impl.background_read_service_impl import (
    BackgroundReadServiceImpl,
)
from agent.dataset.service.dataset_read.dataset_read_service import DatasetReadService
from agent.dataset.service.dataset_read.dto.dataset_read_service_dto import (
    DatasetOverviewDetail,
    DatasetStepsPageDetail,
    ListDatasetStepsParam,
)
from agent.dataset.service.dataset_read.impl.dataset_read_service_impl import (
    DatasetReadServiceImpl,
)
from agent.dataset.storage.impl.local_file.frozen_dataset_repository_impl import (
    LocalFrozenDatasetRepository,
)
from agent.dataset.storage.impl.local_file.scenario_background_repository_impl import (
    LocalScenarioBackgroundRepository,
)
from core import configure_logging, log_run
from ingestion.service.avatar_read.impl.avatar_read_service_impl import (
    AvatarReadServiceImpl,
)
from ingestion.storage.impl.local_file.avatar_repository_impl import (
    LocalAvatarRepository,
)
from scenario.common.enums import BarPeriod, PriceAdjustmentMode
from scenario.common.errors import ScenarioError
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

logger = logging.getLogger("agent.dataset.interaction.mcp")
type LocalId = Annotated[int, Field(strict=True, gt=0)]
type PositiveInt = Annotated[int, Field(strict=True, ge=1)]
type DatasetSlug = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$")]
type IsoAsOfStr = Annotated[str, Field(min_length=10, max_length=64)]


@dataclass(frozen=True)
class _AvatarId:
    """将工具入参中的数字人整数 ID 适配为服务层 `AvatarIndex` 协议。"""

    value: int

    def get_avatar_index(self) -> int:
        return self.value


@dataclass(frozen=True)
class _DatasetId:
    """将工具入参中的冻结数据集标识适配为服务层 `DatasetIndex` 协议。"""

    value: str

    def get_dataset_index(self) -> str:
        return self.value


@contextmanager
def _dataset_tool_errors() -> Iterator[None]:
    """将数据集与客观背景层的可预期领域错误统一转换为 MCP `ToolError`。"""
    try:
        yield
    except (LookupError, AgentError, ScenarioError, ValueError, OSError) as exc:
        raise ToolError(str(exc)) from exc


def create_server(
    dataset_service: DatasetReadService,
    background_service: BackgroundReadService,
    avatar_scope: int | None = None,
    *,
    dataset_scope: str | None = None,
    max_as_of: datetime | None = None,
) -> MCPServer:
    """创建并注册冻结数据集与纯物理时间锁客观背景统一只读 MCP 工具（共 8 个工具）。

    :param dataset_service: 冻结数据集脱敏元信息与步骤划分查询服务。
    :param background_service: 纯物理时间锁 `as_of` 驱动的客观背景、实时行情与受控 PDF 服务。
    :param avatar_scope: 可选单数字人绑定范围。
    :param dataset_scope: 可选单冻结数据集绑定范围（仅用于元信息查询护栏）。
    :param max_as_of: 可选进程级物理时间锁上限（东八区 `datetime`），任何 `as_of > max_as_of` 的调用均在入口硬拒绝。
    :returns: 待运行的 MCP 服务端实例。
    """
    server = MCPServer("valkyrie-dataset")
    max_cutoff_cst = parse_as_of_cutoff(max_as_of) if max_as_of is not None else None

    def require_avatar(avatar_id: int) -> _AvatarId:
        """校验调用的数字人 ID 是否位于当前实例授权范围内。"""
        if avatar_scope is not None and avatar_id != avatar_scope:
            raise ToolError("数字人超出此数据集 MCP 实例的授权范围")
        return _AvatarId(avatar_id)

    def require_dataset(dataset_id: str) -> _DatasetId:
        """校验调用的冻结数据集标识是否位于当前实例授权范围内。"""
        if dataset_scope is not None and dataset_id != dataset_scope:
            raise ToolError(
                f"数据集 '{dataset_id}' 超出此数据集 MCP 实例的授权范围（仅限 '{dataset_scope}'）",
            )
        return _DatasetId(dataset_id)

    def require_as_of(as_of: str) -> datetime:
        """解析并强制校验请求时间锁不晚于进程级物理天花板 `max_as_of`。"""
        try:
            req_cst = parse_as_of_cutoff(as_of)
        except ValueError as exc:
            raise ToolError(f"非法的物理时间锁 as_of={as_of!r}：{exc}") from exc
        if max_cutoff_cst is not None and req_cst > max_cutoff_cst:
            raise ToolError(
                f"物理时间锁硬拦截：请求 as_of={req_cst.isoformat()} "
                f"晚于本实例授权时间天花板 max_as_of={max_cutoff_cst.isoformat()}",
            )
        return req_cst

    # ---------------- 1. 冻结数据集元信息与步骤划分查询（2 个工具） ----------------

    @server.tool(
        description=(
            "读取指定冻结数据集的整体概览：总资料条数、划分总步数、已覆盖背景快照数与时间区间"
            "（不含任何视频标题、来源号或考题正文，可供实验前阶段 0 规划安全调用）。"
        ),
    )
    async def get_dataset_overview(
        avatar_id: LocalId,
        dataset_id: DatasetSlug,
    ) -> DatasetOverviewDetail:
        """读取冻结数据集脱敏概览。"""
        with log_run(), _dataset_tool_errors():
            return await dataset_service.get_dataset_overview(
                require_avatar(avatar_id), require_dataset(dataset_id),
            )

    @server.tool(
        description=(
            "按步号区间分页列出冻结数据集的 step 划分（每步起止发布时间与条目数），"
            "不含视频标题、bvid 与考题正文（单次最多返回 50 步）。"
        ),
    )
    async def list_dataset_steps(
        avatar_id: LocalId,
        dataset_id: DatasetSlug,
        start_step: PositiveInt = 1,
        end_step: PositiveInt | None = None,
    ) -> DatasetStepsPageDetail:
        """按步号区间读取数据集步骤划分元信息。"""
        with log_run(), _dataset_tool_errors():
            return await dataset_service.list_dataset_steps(
                require_avatar(avatar_id),
                require_dataset(dataset_id),
                ListDatasetStepsParam(start_step=start_step, end_step=end_step),
            )

    # ---------------- 2. 纯物理时间锁 `as_of` 客观背景与全历史受控 PDF（6 个工具，零 seq 耦合） ----------------

    @server.tool(
        description=(
            "在物理时间锁 as_of（ISO 日期或精确时间戳）下，按公司简称、别名或证券代码检索客观场景库已登记公司与证券代码。"
        ),
    )
    async def resolve_background_companies(
        query: Annotated[str, Field(min_length=1, max_length=128)],
        as_of: IsoAsOfStr,
        limit: Annotated[int, Field(strict=True, ge=1, le=30)] = 10,
    ) -> BackgroundCompanySearchDetail:
        """按关键词检索客观场景库中已登记公司。"""
        with log_run(), _dataset_tool_errors():
            cutoff = require_as_of(as_of)
            return await background_service.resolve_companies(query, cutoff, limit=limit)

    @server.tool(
        description=(
            "在精确物理时间锁 as_of（ISO 日期或带时区时间戳）下，查询单家公司的客观背景："
            "无盘中泄露的实时行情技术摘要（15:00 前盘中自动回退 T-1 收盘）、近一年除权、"
            "多年度历史财报目录与可按起始日/关键词回查的历史公告目录（PDF 以确定性 doc_id 代理，严格过滤盘后未披露公告）。"
        ),
    )
    async def get_company_background(
        company_query: Annotated[str, Field(min_length=1, max_length=128)],
        as_of: IsoAsOfStr,
        include_price_summary: bool = True,
        report_limit: Annotated[int, Field(strict=True, ge=1, le=50)] = 12,
        announcement_limit: Annotated[int, Field(strict=True, ge=1, le=100)] = 30,
        announcement_start_date: date | None = None,
        announcement_keyword: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
    ) -> CompanyBackgroundDetail:
        """查询单家公司全历史客观背景与实时行情技术摘要。"""
        with log_run(), _dataset_tool_errors():
            cutoff = require_as_of(as_of)
            return await background_service.get_company_background(
                company_query,
                cutoff,
                include_price_summary=include_price_summary,
                report_limit=report_limit,
                announcement_limit=announcement_limit,
                announcement_start_date=announcement_start_date,
                announcement_keyword=announcement_keyword,
            )

    @server.tool(
        description=(
            "在精确物理时间锁 as_of 下实时查询指定上市证券的 K 线明细"
            "（15:00 前盘中自动回退至 T-1 收盘；支持 daily/weekly/monthly 与 forward_as_of/none/backward，单次最多 120 根）。"
        ),
    )
    async def get_background_market_prices(
        security_id: Annotated[str, Field(min_length=3, max_length=48)],
        as_of: IsoAsOfStr,
        period: BarPeriod = BarPeriod.DAILY,
        adjustment: PriceAdjustmentMode = PriceAdjustmentMode.FORWARD_AS_OF,
        lookback_bars: Annotated[int, Field(strict=True, ge=1, le=120)] = 60,
    ) -> BackgroundMarketPricesDetail:
        """按需实时查询指定证券历史 K 线序列。"""
        with log_run(), _dataset_tool_errors():
            cutoff = require_as_of(as_of)
            return await background_service.get_market_prices(
                GetBackgroundMarketPricesParam(
                    security_id=security_id,
                    as_of=cutoff,
                    period=period,
                    adjustment=adjustment,
                    lookback_bars=lookback_bars,
                ),
            )

    @server.tool(
        description=(
            "凭 (doc_id, as_of) 经物理时间锁与受控目录校验后返回目标历史财报/公告 PDF 的总页数与书签大纲。"
        ),
    )
    async def get_background_pdf_info(
        doc_id: Annotated[str, Field(min_length=1, max_length=256)],
        as_of: IsoAsOfStr,
    ) -> BackgroundPdfInfoDetail:
        """读取受控历史 PDF 总页数与目录大纲。"""
        with log_run(), _dataset_tool_errors():
            cutoff = require_as_of(as_of)
            return await background_service.get_pdf_info(doc_id, cutoff)

    @server.tool(
        description=(
            "在经物理时间锁校验的历史财报/公告 PDF 内按关键词检索命中页码与局部上下文摘录（绝不一次性吐出全文）。"
        ),
    )
    async def search_background_pdf(
        doc_id: Annotated[str, Field(min_length=1, max_length=256)],
        as_of: IsoAsOfStr,
        query: Annotated[str, Field(min_length=1, max_length=128)],
        max_hits: Annotated[int, Field(strict=True, ge=1, le=30)] = 15,
    ) -> BackgroundPdfSearchDetail:
        """在受控历史 PDF 内按关键词检索命中页码与摘录。"""
        with log_run(), _dataset_tool_errors():
            cutoff = require_as_of(as_of)
            return await background_service.search_pdf(doc_id, cutoff, query, max_hits=max_hits)

    @server.tool(
        description=(
            "按页码区间分页读取经物理时间锁校验的历史财报/公告 PDF 正文（单次硬上限最多 10 页，且受字符截断保护）。"
        ),
    )
    async def read_background_pdf_pages(
        doc_id: Annotated[str, Field(min_length=1, max_length=256)],
        as_of: IsoAsOfStr,
        start_page: PositiveInt,
        end_page: PositiveInt,
    ) -> BackgroundPdfPagesDetail:
        """分页读取受控历史 PDF 正文（硬上限 10 页）。"""
        with log_run(), _dataset_tool_errors():
            cutoff = require_as_of(as_of)
            return await background_service.read_pdf_pages(
                doc_id, cutoff, start_page=start_page, end_page=end_page,
            )

    return server


def main() -> None:
    """解析命令行参数，装配冻结数据集与纯物理时间锁客观背景服务并启动 `valkyrie-dataset` stdio MCP。"""
    parser = argparse.ArgumentParser(
        description="Valkyrie 冻结数据集与纯物理时间锁客观背景统一只读 MCP",
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path.cwd(),
        help="包含 data/avatar.json、data/scenario/ 与 dataset/ 的工作区根目录",
    )
    parser.add_argument(
        "--avatar-id",
        type=int,
        help="可选：将此 MCP 实例绑定到单一数字人整数 ID",
    )
    parser.add_argument(
        "--dataset-id",
        type=str,
        default=None,
        help="可选：将此 MCP 实例的数据集元信息查询锁定到单一冻结数据集标识",
    )
    parser.add_argument(
        "--max-as-of",
        type=str,
        default=None,
        help="可选：物理时间锁天花板（ISO 日期或精确时间戳，如 2021-07-01T16:08:44+08:00），调用前物理硬拦截未来查询",
    )
    args = parser.parse_args()
    if args.avatar_id is not None and args.avatar_id <= 0:
        parser.error("--avatar-id 必须是正整数")
    parsed_max_as_of: datetime | None = None
    if args.max_as_of is not None:
        try:
            parsed_max_as_of = parse_as_of_cutoff(args.max_as_of)
        except ValueError as exc:
            parser.error(f"--max-as-of 格式非法：{exc}")

    workspace = args.workspace.resolve()
    avatar_service = AvatarReadServiceImpl(LocalAvatarRepository(workspace / "data"))
    dataset_repo = LocalFrozenDatasetRepository(workspace / "dataset")
    bg_repo = LocalScenarioBackgroundRepository(workspace)
    scenario_root = workspace / "data" / "scenario"
    scenario_service = ScenarioReadServiceImpl(
        LocalCompanyRepository(scenario_root),
        LocalMarketDataRepository(scenario_root),
        LocalFinancialReportRepository(scenario_root),
        LocalAnnouncementRepository(scenario_root),
        workspace_root=workspace,
    )
    dataset_service = DatasetReadServiceImpl(avatar_service, dataset_repo, bg_repo)
    bg_service = BackgroundReadServiceImpl(bg_repo, scenario_service, workspace_root=workspace)

    with configure_logging(workspace / "logs" / "dataset", logger_name="agent.dataset"):
        logger.info(
            "启动 valkyrie-dataset stdio MCP 服务 workspace=%s dataset_scope=%s max_as_of=%s",
            workspace,
            args.dataset_id,
            parsed_max_as_of.isoformat() if parsed_max_as_of is not None else None,
        )
        create_server(
            dataset_service,
            bg_service,
            args.avatar_id,
            dataset_scope=args.dataset_id,
            max_as_of=parsed_max_as_of,
        ).run(transport="stdio")


if __name__ == "__main__":
    main()
