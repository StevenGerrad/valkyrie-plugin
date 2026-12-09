"""装配本地只读服务，并通过官方 SDK 的 stdio 传输提供全量目录、系列目录和单期资料。"""

import argparse
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from core import configure_logging, log_run
from ingestion.entity.material import MaterialContentType
from ingestion.entity.platform import Platform
from ingestion.service.material_process.dto.material_process_service_dto import (
    ListProcessedMaterialParam, ListSeriesMaterialParam, SeriesId, ProcessedMaterialDetail, ProcessedMaterialPage,
)
from ingestion.service.material_process.impl.material_process_service_impl import MaterialProcessServiceImpl
from ingestion.service.material_process.material_process_service import IngestionError, MaterialProcessService
from ingestion.service.material_read.dto.material_read_service_dto import (
    Cursor, ListMaterialsParam, MaterialDetail, MaterialPage, PageLimit, SeriesId as ReadSeriesId,
)
from ingestion.service.material_read.impl.material_read_service_impl import MaterialReadServiceImpl
from ingestion.service.material_read.material_read_service import MaterialReadService
from ingestion.service.material_read.strategy import ArticleReadStrategy, SubtitleReadStrategy
from ingestion.storage.impl.local_file.article_repository import LocalArticleMaterialRepository
from ingestion.storage.impl.local_file.material_repository_impl import LocalSubtitleMaterialRepository

logger = logging.getLogger("ingestion.interaction.mcp")
type LocalId = Annotated[int, Field(strict=True, gt=0)]


@dataclass(frozen=True)
class _AvatarId:
    """将一个数字人 ID 适配为服务的身份索引。"""

    #: 由本地登记文件取得的稳定标识。
    value: int

    def get_avatar_index(self) -> int:
        """取得身份值。

        :returns: 本地数字人 ID。
        """
        return self.value


@dataclass(frozen=True)
class _MaterialId:
    """将一个资料 ID 适配为服务的身份索引。"""

    #: 目录项中交付的资料标识。
    value: int

    def get_material_index(self) -> int:
        """取得身份值。

        :returns: 本地资料 ID。
        """
        return self.value


@contextmanager
def _material_tool_errors() -> Iterator[None]:
    """将通用读取服务的可预期错误转换为工具错误。"""
    try:
        yield
    except (LookupError, IngestionError) as exc:
        raise ToolError(str(exc)) from exc


def create_server(
    service: MaterialReadService, legacy_subtitles: MaterialProcessService, avatar_scope: int | None = None,
) -> MCPServer:
    """注册分页目录与单期详情。

    :param service: 当前工作区的通用资料读取服务。
    :param legacy_subtitles: 既有 Bilibili 工具的字幕兼容入口。
    :param avatar_scope: 单博主实例允许访问的 ID，空值按调用方明确传入的博主隔离查询。
    :returns: 待运行的 MCP 服务端。
    """
    server = MCPServer("valkyrie-ingestion")

    def require_avatar(avatar_id: int) -> _AvatarId:
        """把调用的数字人 ID 限制在实例的授权范围内。

        :param avatar_id: 工具入参中的数字人 ID。
        :returns: 经校验的服务层身份索引。
        :raises ToolError: 调用试图读取实例范围之外的博主。
        """
        if avatar_scope is not None and avatar_id != avatar_scope:
            raise ToolError("数字人超出此 MCP 实例的读取范围")
        return _AvatarId(avatar_id)

    @server.tool(description="按博主、渠道和正文类型分页列出可读资料。目录按发布时间从新到旧。")
    async def list_materials(
        avatar_id: LocalId, platform: Platform, content_type: MaterialContentType,
        cursor: Cursor | None = None, limit: PageLimit = 10,
    ) -> MaterialPage:
        """读取指定渠道的平铺目录页。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 正文类型。
        :param cursor: 同一目录返回的续页游标。
        :param limit: 每页条数，范围 1 至 20。
        :returns: 本页目录项和下一页游标。
        """
        with log_run(), _material_tool_errors():
            return await service.list_materials(
                require_avatar(avatar_id).value, platform, content_type, ListMaterialsParam(cursor=cursor, limit=limit),
            )

    @server.tool(description="按指定系列的顺序分页列出可读资料，返回平铺目录。series_id 必填。")
    async def list_series_materials(
        avatar_id: LocalId, platform: Platform, content_type: MaterialContentType, series_id: ReadSeriesId,
        cursor: Cursor | None = None, limit: PageLimit = 10,
    ) -> MaterialPage:
        """读取一页指定系列目录。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 正文类型。
        :param series_id: 所选系列 ID。
        :param cursor: 同一系列返回的续页游标。
        :param limit: 每页条数，范围 1 至 20。
        :returns: 本页目录项和下一页游标。
        """
        with log_run(), _material_tool_errors():
            return await service.list_series_materials(
                require_avatar(avatar_id).value, platform, content_type, series_id,
                ListMaterialsParam(cursor=cursor, limit=limit),
            )

    @server.tool(description="按博主、渠道、正文类型和资料 ID 读取一份字幕或图文文章。")
    async def get_material(
        avatar_id: LocalId, platform: Platform, content_type: MaterialContentType, material_id: LocalId,
    ) -> MaterialDetail | None:
        """读取单份资料。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 正文类型。
        :param material_id: 渠道内的资料 ID。
        :returns: 字幕或文章详情，未命中时为空。
        """
        with log_run(), _material_tool_errors():
            return await service.get_material(require_avatar(avatar_id).value, platform, content_type, material_id)

    @server.tool(description="按博主列出已加工期目，返回资料 ID、投稿与分 P 信息及下一页游标。")
    async def list_processed_materials(
        avatar_id: LocalId, after_id: LocalId | None = None,
        limit: Annotated[int, Field(strict=True, ge=1, le=20)] = 10,
    ) -> ProcessedMaterialPage:
        """读取目录页。

        :param avatar_id: 本地数字人 ID。
        :param after_id: 上一页末项 ID。
        :param limit: 每页条数，范围 1 至 20。
        :returns: 当前页和后续游标。
        """
        with log_run():
            logger.info("MCP list_processed_materials avatar_id=%d after_id=%s limit=%d", avatar_id, after_id, limit)
            return await legacy_subtitles.list_processed_materials(
                require_avatar(avatar_id), ListProcessedMaterialParam(after_id=after_id, limit=limit),
            )

    @server.tool(description="按指定系列分页列出该博主已加工的资料。series_id 必填，后续页沿用同一系列。")
    async def list_series_processed_materials(
        avatar_id: LocalId, series_id: SeriesId, after_id: LocalId | None = None,
        limit: Annotated[int, Field(strict=True, ge=1, le=20)] = 10,
    ) -> ProcessedMaterialPage:
        """读取指定系列的加工目录页。"""
        with log_run():
            param = ListSeriesMaterialParam(series_id=series_id, after_id=after_id, limit=limit)
            logger.info("读取系列目录 avatar_id=%d series_id=%s", avatar_id, param.series_id)
            try:
                return await legacy_subtitles.list_processed_materials(require_avatar(avatar_id), param)
            except LookupError as exc:
                raise ToolError(str(exc)) from exc

    @server.tool(description="按数字人和资料 ID 读取一期加工字幕、来源及全文关键词。")
    async def get_processed_material(avatar_id: LocalId, material_id: LocalId) -> ProcessedMaterialDetail | None:
        """读取单期加工稿。

        :param avatar_id: 目标数字人 ID。
        :param material_id: 目标资料 ID。
        :returns: 已加工资料或空结果。
        """
        with log_run():
            logger.info("MCP get_processed_material avatar_id=%d material_id=%d", avatar_id, material_id)
            return await legacy_subtitles.get_processed_material(require_avatar(avatar_id), _MaterialId(material_id))

    return server


def main() -> None:
    """从指定工作区加载数据，以标准输入输出提供 MCP 服务。"""
    parser = argparse.ArgumentParser(description="Valkyrie 本地资料 MCP")
    parser.add_argument("--workspace", type=Path, default=Path.cwd(), help="包含 data/ 的用户工作区")
    parser.add_argument("--avatar-id", type=int, help="将此 MCP 实例绑定到指定数字人")
    args = parser.parse_args()
    if args.avatar_id is not None and args.avatar_id <= 0:
        parser.error("--avatar-id 必须是正整数")
    workspace = args.workspace.resolve()
    subtitles = LocalSubtitleMaterialRepository(workspace / "data")
    articles = LocalArticleMaterialRepository(workspace / "data")
    material_service = MaterialReadServiceImpl((SubtitleReadStrategy(subtitles), ArticleReadStrategy(articles)))
    legacy_subtitles = MaterialProcessServiceImpl(subtitles)
    with configure_logging(workspace / "logs" / "ingestion", logger_name="ingestion"):
        logger.info("启动本地 stdio 服务")
        create_server(material_service, legacy_subtitles, args.avatar_id).run(transport="stdio")


if __name__ == "__main__":
    main()
