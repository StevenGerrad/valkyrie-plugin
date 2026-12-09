"""装配本地只读服务，并通过官方 SDK 的 stdio 传输提供全量目录、系列目录和单期资料。"""

import argparse
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from core import configure_logging, log_run
from ingestion.service.material_process.dto.material_process_service_dto import (
    ListProcessedMaterialParam, ListSeriesMaterialParam, SeriesId, ProcessedMaterialDetail, ProcessedMaterialPage,
)
from ingestion.service.material_process.impl.material_process_service_impl import MaterialProcessServiceImpl
from ingestion.service.material_process.material_process_service import MaterialProcessService
from ingestion.storage.impl.local_file.material_repository_impl import MaterialRepositoryImpl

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


def create_server(service: MaterialProcessService, avatar_scope: int | None = None) -> MCPServer:
    """注册分页目录与单期详情。

    :param service: 当前工作区的加工资料服务。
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
            return await service.list_processed_materials(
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
                return await service.list_processed_materials(require_avatar(avatar_id), param)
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
            return await service.get_processed_material(require_avatar(avatar_id), _MaterialId(material_id))

    return server


def main() -> None:
    """从指定工作区加载数据，以标准输入输出提供 MCP 服务。"""
    parser = argparse.ArgumentParser(description="Valkyrie 加工资料 MCP")
    parser.add_argument("--workspace", type=Path, default=Path.cwd(), help="包含 data/ 的用户工作区")
    parser.add_argument("--avatar-id", type=int, help="将此 MCP 实例绑定到指定数字人")
    args = parser.parse_args()
    if args.avatar_id is not None and args.avatar_id <= 0:
        parser.error("--avatar-id 必须是正整数")
    workspace = args.workspace.resolve()
    material_service = MaterialProcessServiceImpl(MaterialRepositoryImpl(workspace / "data"))
    with configure_logging(workspace / "logs" / "ingestion", logger_name="ingestion"):
        logger.info("启动本地 stdio 服务")
        create_server(material_service, args.avatar_id).run(transport="stdio")


if __name__ == "__main__":
    main()
