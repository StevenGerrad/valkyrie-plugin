"""共享分页与工作线程调度，按资料类型调用读取策略。"""

import asyncio
import json
import logging
import re
from base64 import b64decode, urlsafe_b64encode
from collections.abc import Iterable

from ingestion.entity.material import MaterialContentType
from ingestion.entity.platform import Platform
from ...material_process.material_process_service import IngestionError
from ..dto.material_read_service_dto import ListMaterialsParam, MaterialDetail, MaterialInfo, MaterialPage
from ..strategy import MaterialReadStrategy

logger = logging.getLogger(__name__)


class MaterialReadServiceImpl:
    """按资料类型路由目录查询与单份详情。"""

    def __init__(self, strategies: Iterable[MaterialReadStrategy]) -> None:
        """注册各类型的读取策略。

        :param strategies: 装配时提供的策略实例。
        :raises ValueError: 同一类型注册了多个策略。
        """
        self._strategies: dict[MaterialContentType, MaterialReadStrategy] = {}
        for strategy in strategies:
            if strategy.content_type in self._strategies:
                raise ValueError(f"资料类型重复注册 {strategy.content_type}")
            self._strategies[strategy.content_type] = strategy

    def _strategy(self, content_type: MaterialContentType) -> MaterialReadStrategy:
        """取得已注册的资料策略。

        :param content_type: 请求的正文类型。
        :returns: 匹配的读取策略。
        :raises LookupError: 当前进程未注册该类型。
        """
        strategy = self._strategies.get(content_type)
        if strategy is None:
            raise LookupError("当前实例未提供此资料类型的读取")
        return strategy

    @staticmethod
    def _decode_cursor(
        avatar_id: int, platform: Platform, content_type: MaterialContentType, series_id: str | None, cursor: str,
    ) -> tuple[int, str]:
        """读取续页位置和版本，并核对游标来自同一查询。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 正文类型。
        :param series_id: 系列 ID，空值表示全量目录。
        :param cursor: 上一页的续页游标。
        :returns: 上页末项位置和目录版本。
        :raises LookupError: 游标格式错误或与本次查询范围不同。
        """
        try:
            owner, source, kind, series, position, revision = json.loads(b64decode(cursor, altchars=b"-_", validate=True))
            if (type(owner) is not int or (owner, source, kind, series) != (avatar_id, platform, content_type, series_id)
                    or type(position) is not int or position < 0
                    or not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{64}", revision)):
                raise ValueError("游标和目录不匹配")
        except (TypeError, ValueError) as exc:
            raise LookupError("目录游标无效或不属于本次查询，请从第一页重新查询") from exc
        return position, revision

    async def _list(
        self, avatar_id: int, platform: Platform, content_type: MaterialContentType, series_id: str | None,
        param: ListMaterialsParam,
    ) -> MaterialPage:
        """共用分页流程并调用该类型的目录入口。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 正文类型。
        :param series_id: 系列 ID，空值表示全量目录。
        :param param: 分页参数。
        :returns: 本页目录和下一页游标。
        """
        strategy = self._strategy(content_type)
        after, revision = self._decode_cursor(avatar_id, platform, content_type, series_id, param.cursor) if param.cursor else (None, None)
        kwargs = dict(after_position=after, limit=param.limit + 1, expected_revision=revision)
        try:
            if series_id is None:
                page = await asyncio.to_thread(strategy.list_entries, avatar_id, platform, **kwargs)
            else:
                page = await asyncio.to_thread(strategy.list_series_entries, avatar_id, platform, series_id, **kwargs)
        except OSError as exc:
            logger.error("目录读取失败 author_id=%d platform=%s content_type=%s", avatar_id, platform, content_type)
            raise IngestionError("无法读取本地资料目录") from exc
        cursor = None
        if len(page.entries) > param.limit:
            position = page.first_position + param.limit - 1
            data = json.dumps([avatar_id, platform, content_type, series_id, position, page.revision]).encode()
            cursor = urlsafe_b64encode(data).decode()
        items = [MaterialInfo.from_entity(entry, content_type) for entry in page.entries[:param.limit]]
        logger.info("返回资料目录 author_id=%d platform=%s content_type=%s count=%d", avatar_id, platform, content_type, len(items))
        return MaterialPage(items=items, next_cursor=cursor)

    async def list_materials(
        self, avatar_id: int, platform: Platform, content_type: MaterialContentType, param: ListMaterialsParam,
    ) -> MaterialPage:
        """读取该渠道的平铺目录页。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 正文类型。
        :param param: 分页参数。
        :returns: 当前目录页。
        """
        return await self._list(avatar_id, platform, content_type, None, param)

    async def list_series_materials(
        self, avatar_id: int, platform: Platform, content_type: MaterialContentType,
        series_id: str, param: ListMaterialsParam,
    ) -> MaterialPage:
        """读取指定系列的目录页。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 正文类型。
        :param series_id: 系列 ID。
        :param param: 分页参数。
        :returns: 当前系列目录页。
        """
        return await self._list(avatar_id, platform, content_type, series_id, param)

    async def get_material(
        self, avatar_id: int, platform: Platform, content_type: MaterialContentType, material_id: int,
    ) -> MaterialDetail | None:
        """由选定策略读取并组装一份资料。

        :param avatar_id: 数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 正文类型。
        :param material_id: 渠道内的资料 ID。
        :returns: 对应类型的正文详情，未命中时为空。
        """
        strategy = self._strategy(content_type)
        try:
            detail = await asyncio.to_thread(strategy.get_material_detail, avatar_id, platform, material_id)
        except OSError as exc:
            logger.error("资料读取失败 author_id=%d material_id=%d", avatar_id, material_id)
            raise IngestionError("无法读取本地指定资料") from exc
        logger.info("返回资料详情 author_id=%d platform=%s material_id=%d found=%s", avatar_id, platform, material_id, detail is not None)
        return detail
