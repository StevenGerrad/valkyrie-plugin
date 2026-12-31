"""装配冻结数据集与伴生客观背景统一只读服务，通过 stdio 提供跨实验版本复用的 `valkyrie-dataset` MCP 接口。"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from agent.common.errors import AgentError
from agent.dataset.service.background_read.background_read_service import (
    BackgroundReadService,
)
from agent.dataset.service.background_read.dto.background_read_service_dto import (
    BackgroundMarketPricesDetail,
    BackgroundOverviewDetail,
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


@dataclass(frozen=True)
class _AvatarId:
    """将工具入参中的数字人整数 ID 适配为服务层 `AvatarIndex` 协议。"""

    #: 数字人本地整数 ID。
    value: int

    def get_avatar_index(self) -> int:
        """读取数字人整数 ID。"""
        return self.value


@dataclass(frozen=True)
class _DatasetId:
    """将工具入参中的冻结数据集标识适配为服务层 `DatasetIndex` 协议。"""

    #: 冻结数据集标识。
    value: str

    def get_dataset_index(self) -> str:
        """读取数据集唯一标识。"""
        return self.value


@contextmanager
def _dataset_tool_errors() -> Iterator[None]:
    """将数据集与客观背景层的可预期领域错误统一转换为 MCP `ToolError`。"""
    try:
        yield
    except (LookupError, AgentError, ValueError, OSError) as exc:
        raise ToolError(str(exc)) from exc


def create_server(
    dataset_service: DatasetReadService,
    background_service: BackgroundReadService,
    avatar_scope: int | None = None,
    *,
    dataset_scope: str | None = None,
    allowed_seqs: frozenset[int] | None = None,
    max_seq: int | None = None,
) -> MCPServer:
    """创建并注册冻结数据集与伴生客观背景统一只读 MCP 工具（共 8 个工具）。

    :param dataset_service: 冻结数据集元信息与 `seq` 物理锚点解析服务。
    :param background_service: 伴生客观背景、锁定 `as_of` 行情与受控 PDF 分页读取服务。
    :param avatar_scope: 可选单数字人绑定范围。
    :param dataset_scope: 可选单冻结数据集绑定范围（用于子进程调用前硬拦截）。
    :param allowed_seqs: 可选允许访问的离散 `seq` 白名单（用于盲测子代理调用前硬拦截）。
    :param max_seq: 可选允许访问的最大 `seq` 上限（用于训练子代理调用前硬拦截）。
    :returns: 待运行的 MCP 服务端实例。
    """
    server = MCPServer("valkyrie-dataset")

    def require_avatar(avatar_id: int) -> _AvatarId:
        """校验调用的数字人 ID 是否位于当前实例授权范围内。"""
        if avatar_scope is not None and avatar_id != avatar_scope:
            raise ToolError("数字人超出此数据集 MCP 实例的授权范围")
        return _AvatarId(avatar_id)

    def require_dataset_and_seq(dataset_id: str, seq: int | None = None) -> _DatasetId:
        """在调用业务仓储前执行 `dataset_id` 与 `seq` 物理边界硬校验。"""
        if dataset_scope is not None and dataset_id != dataset_scope:
            raise ToolError(
                f"数据集 '{dataset_id}' 超出此数据集 MCP 实例的授权范围（仅限 '{dataset_scope}'）",
            )
        if seq is not None:
            if allowed_seqs is not None and seq not in allowed_seqs:
                raise ToolError(
                    f"期号 seq={seq} 不在此数据集 MCP 实例的授权白名单 {sorted(allowed_seqs)} 内",
                )
            if max_seq is not None and (seq < 1 or seq > max_seq):
                raise ToolError(
                    f"期号 seq={seq} 超出此数据集 MCP 实例的时间锁上限 [1, {max_seq}]",
                )
        return _DatasetId(dataset_id)

    # ---------------- 1. 冻结数据集元信息与步骤划分查询（2 个工具） ----------------

    @server.tool(
        description=(
            "读取指定冻结数据集的整体概览：总资料条数、划分总步数、已覆盖客观背景的条目数与时间区间"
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
                require_avatar(avatar_id), require_dataset_and_seq(dataset_id),
            )

    @server.tool(
        description=(
            "按步号区间分页列出冻结数据集的 step 划分（每步包含的 seq 列表、起止发布时间与背景覆盖 seq），"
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
                require_dataset_and_seq(dataset_id),
                ListDatasetStepsParam(start_step=start_step, end_step=end_step),
            )

    # ---------------- 2. 按 (dataset_id, seq) 锁定 as_of 的伴生客观背景与 PDF（6 个工具） ----------------

    @server.tool(
        description=(
            "按 (avatar_id, dataset_id, seq) 查询该资料对应的客观世界背景轻概览"
            "（含观测截止日 as_of、当期涉及公司目录与可用白名单 PDF 数量；不含视频标题与本地路径）。"
        ),
    )
    async def get_background_overview(
        avatar_id: LocalId,
        dataset_id: DatasetSlug,
        seq: PositiveInt,
    ) -> BackgroundOverviewDetail:
        """读取单期资料客观背景轻概览。"""
        with log_run(), _dataset_tool_errors():
            resolved, bvid, cid = await dataset_service.resolve_seq_anchor(
                require_avatar(avatar_id), require_dataset_and_seq(dataset_id, seq), seq,
            )
            return await background_service.get_overview(resolved, bvid, cid)

    @server.tool(
        description=(
            "按 (avatar_id, dataset_id, seq) 查询当期单家公司在观测截止日 as_of 下的客观背景："
            "实时计算的行情技术摘要（不复权现价、近 5/20/60/120/250 日涨跌幅与均线、250 日回撤、量比）、"
            "近一年除权除息、财报目录与近 90 天公告目录（PDF 以白名单 doc_id 代理）。"
        ),
    )
    async def get_company_background(
        avatar_id: LocalId,
        dataset_id: DatasetSlug,
        seq: PositiveInt,
        company_query: Annotated[str, Field(min_length=1, max_length=128)],
        include_price_summary: bool = True,
    ) -> CompanyBackgroundDetail:
        """查询单家公司背景索引与实时行情技术摘要。"""
        with log_run(), _dataset_tool_errors():
            resolved, bvid, cid = await dataset_service.resolve_seq_anchor(
                require_avatar(avatar_id), require_dataset_and_seq(dataset_id, seq), seq,
            )
            return await background_service.get_company_background(
                resolved,
                bvid,
                cid,
                company_query,
                include_price_summary=include_price_summary,
            )

    @server.tool(
        description=(
            "在服务端硬锁该 seq 历史观测日 as_of 下，按需实时查询当期白名单证券的 K 线明细"
            "（支持 daily/weekly/monthly 与 forward_as_of/none/backward，单次最多 120 根）。"
        ),
    )
    async def get_background_market_prices(
        avatar_id: LocalId,
        dataset_id: DatasetSlug,
        seq: PositiveInt,
        security_id: Annotated[str, Field(min_length=3, max_length=48)],
        period: BarPeriod = BarPeriod.DAILY,
        adjustment: PriceAdjustmentMode = PriceAdjustmentMode.FORWARD_AS_OF,
        lookback_bars: Annotated[int, Field(strict=True, ge=1, le=120)] = 60,
    ) -> BackgroundMarketPricesDetail:
        """按需实时查询当期白名单证券历史 K 线序列。"""
        with log_run(), _dataset_tool_errors():
            resolved, bvid, cid = await dataset_service.resolve_seq_anchor(
                require_avatar(avatar_id), require_dataset_and_seq(dataset_id, seq), seq,
            )
            return await background_service.get_market_prices(
                resolved,
                bvid,
                cid,
                GetBackgroundMarketPricesParam(
                    security_id=security_id,
                    period=period,
                    adjustment=adjustment,
                    lookback_bars=lookback_bars,
                ),
            )

    @server.tool(
        description=(
            "凭 (avatar_id, dataset_id, seq, doc_id) 经白名单与 SHA-256 校验后返回目标财报/公告 PDF 的总页数与书签大纲。"
        ),
    )
    async def get_background_pdf_info(
        avatar_id: LocalId,
        dataset_id: DatasetSlug,
        seq: PositiveInt,
        doc_id: Annotated[str, Field(min_length=1, max_length=256)],
    ) -> BackgroundPdfInfoDetail:
        """读取白名单 PDF 总页数与目录大纲。"""
        with log_run(), _dataset_tool_errors():
            resolved, bvid, cid = await dataset_service.resolve_seq_anchor(
                require_avatar(avatar_id), require_dataset_and_seq(dataset_id, seq), seq,
            )
            return await background_service.get_pdf_info(resolved, bvid, cid, doc_id)

    @server.tool(
        description=(
            "在当期白名单财报/公告 PDF 内按关键词检索命中页码与局部上下文摘录（绝不一次性吐出全文）。"
        ),
    )
    async def search_background_pdf(
        avatar_id: LocalId,
        dataset_id: DatasetSlug,
        seq: PositiveInt,
        doc_id: Annotated[str, Field(min_length=1, max_length=256)],
        query: Annotated[str, Field(min_length=1, max_length=128)],
        max_hits: Annotated[int, Field(strict=True, ge=1, le=30)] = 15,
    ) -> BackgroundPdfSearchDetail:
        """在白名单 PDF 内按关键词检索命中页码与摘录。"""
        with log_run(), _dataset_tool_errors():
            resolved, bvid, cid = await dataset_service.resolve_seq_anchor(
                require_avatar(avatar_id), require_dataset_and_seq(dataset_id, seq), seq,
            )
            return await background_service.search_pdf(
                resolved, bvid, cid, doc_id, query, max_hits=max_hits,
            )

    @server.tool(
        description=(
            "按页码区间分页读取当期白名单财报/公告 PDF 正文（单次硬上限最多 10 页，且受字符截断保护）。"
        ),
    )
    async def read_background_pdf_pages(
        avatar_id: LocalId,
        dataset_id: DatasetSlug,
        seq: PositiveInt,
        doc_id: Annotated[str, Field(min_length=1, max_length=256)],
        start_page: PositiveInt,
        end_page: PositiveInt,
    ) -> BackgroundPdfPagesDetail:
        """分页读取白名单 PDF 正文（硬上限 10 页）。"""
        with log_run(), _dataset_tool_errors():
            resolved, bvid, cid = await dataset_service.resolve_seq_anchor(
                require_avatar(avatar_id), require_dataset_and_seq(dataset_id, seq), seq,
            )
            return await background_service.read_pdf_pages(
                resolved, bvid, cid, doc_id, start_page=start_page, end_page=end_page,
            )

    return server


def main() -> None:
    """解析命令行参数，装配冻结数据集与伴生客观背景服务并启动 `valkyrie-dataset` stdio MCP。"""
    parser = argparse.ArgumentParser(
        description="Valkyrie 冻结数据集与伴生客观背景统一只读 MCP",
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
        help="可选：将此 MCP 实例锁定到单一冻结数据集标识（调用前物理硬拦截）",
    )
    parser.add_argument(
        "--allowed-seqs",
        type=str,
        default=None,
        help="可选：逗号分隔的允许期号白名单（如 1,2），调用前物理硬拦截越界 seq",
    )
    parser.add_argument(
        "--max-seq",
        type=int,
        default=None,
        help="可选：允许查询的最大期号上限（调用前物理硬拦截未来 seq）",
    )
    args = parser.parse_args()
    if args.avatar_id is not None and args.avatar_id <= 0:
        parser.error("--avatar-id 必须是正整数")
    if args.max_seq is not None and args.max_seq <= 0:
        parser.error("--max-seq 必须是正整数")
    parsed_allowed_seqs: frozenset[int] | None = None
    if args.allowed_seqs is not None:
        raw_parts = [p.strip() for p in args.allowed_seqs.split(",") if p.strip()]
        if not raw_parts:
            parser.error("--allowed-seqs 不能为空列表")
        try:
            seq_vals = frozenset(int(p) for p in raw_parts)
        except ValueError:
            parser.error("--allowed-seqs 必须为逗号分隔的正整数")
        if any(v <= 0 for v in seq_vals):
            parser.error("--allowed-seqs 中的每个期号必须是正整数")
        parsed_allowed_seqs = seq_vals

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
    bg_service = BackgroundReadServiceImpl(bg_repo, scenario_service)

    with configure_logging(workspace / "logs" / "dataset", logger_name="agent.dataset"):
        logger.info(
            "启动 valkyrie-dataset stdio MCP 服务 workspace=%s dataset_scope=%s allowed_seqs=%s max_seq=%s",
            workspace,
            args.dataset_id,
            sorted(parsed_allowed_seqs) if parsed_allowed_seqs is not None else None,
            args.max_seq,
        )
        create_server(
            dataset_service,
            bg_service,
            args.avatar_id,
            dataset_scope=args.dataset_id,
            allowed_seqs=parsed_allowed_seqs,
            max_seq=args.max_seq,
        ).run(transport="stdio")


if __name__ == "__main__":
    main()
