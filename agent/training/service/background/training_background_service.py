"""定义面向训练与盲测子代理的令牌门控客观背景异步只读服务协议（跨状态机版本通用）。"""

from typing import Protocol

from agent.common.index import AvatarIndex, DispatchTokenIndex
from agent.dataset.service.background_read.dto.background_read_service_dto import (
    BackgroundMarketPricesDetail,
    BackgroundOverviewDetail,
    BackgroundPdfInfoDetail,
    BackgroundPdfPagesDetail,
    BackgroundPdfSearchDetail,
    CompanyBackgroundDetail,
    GetBackgroundMarketPricesParam,
)


class TrainingBackgroundService(Protocol):
    """凭一次性 `dispatch_token` 与授权 `seq` 向 A1/B2/B1 等子代理提供零泄露客观背景与 PDF 分页读取。"""

    async def get_background_overview(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        seq: int,
    ) -> BackgroundOverviewDetail:
        """读取授权 `seq` 对应的客观背景轻概览（不含 `bvid`/`video_title`）。

        :param avatar: 数字人身份索引。
        :param token: 子代理一次性派工令牌索引。
        :param seq: 目标资料 1 基连续序号（必须处于令牌授权范围内）。
        :returns: 客观背景轻概览 DTO。
        """
        ...

    async def get_company_background(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        seq: int,
        company_query: str,
        *,
        include_price_summary: bool = True,
    ) -> CompanyBackgroundDetail:
        """读取授权 `seq` 下单家公司的客观背景索引与实时计算行情技术摘要。

        :param avatar: 数字人身份索引。
        :param token: 子代理一次性派工令牌索引。
        :param seq: 目标资料 1 基连续序号。
        :param company_query: 公司 ID、简称、别名或证券代码。
        :param include_price_summary: 是否实时计算均线与涨跌幅技术摘要。
        :returns: 单家公司背景详情 DTO。
        """
        ...

    async def get_background_market_prices(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        seq: int,
        param: GetBackgroundMarketPricesParam,
    ) -> BackgroundMarketPricesDetail:
        """在硬锁该 `seq` 历史发布日的约束下，实时读取白名单证券的 K 线明细。

        :param avatar: 数字人身份索引。
        :param token: 子代理一次性派工令牌索引。
        :param seq: 目标资料 1 基连续序号。
        :param param: 证券标识、周期、复权口径与回溯根数参数。
        :returns: K 线序列详情 DTO。
        """
        ...

    async def get_background_pdf_info(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        seq: int,
        doc_id: str,
    ) -> BackgroundPdfInfoDetail:
        """经白名单与 SHA-256 校验后返回目标 PDF 的总页数与书签目录。

        :param avatar: 数字人身份索引。
        :param token: 子代理一次性派工令牌索引。
        :param seq: 目标资料 1 基连续序号。
        :param doc_id: 白名单文档句柄。
        :returns: PDF 元信息详情 DTO。
        """
        ...

    async def search_background_pdf(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        seq: int,
        doc_id: str,
        query: str,
        *,
        max_hits: int = 15,
    ) -> BackgroundPdfSearchDetail:
        """在授权 PDF 内按关键词检索命中页码与上下文摘录。

        :param avatar: 数字人身份索引。
        :param token: 子代理一次性派工令牌索引。
        :param seq: 目标资料 1 基连续序号。
        :param doc_id: 白名单文档句柄。
        :param query: 检索关键词。
        :param max_hits: 最多返回命中条数（1~30）。
        :returns: PDF 检索结果详情 DTO。
        """
        ...

    async def read_background_pdf_pages(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        seq: int,
        doc_id: str,
        *,
        start_page: int,
        end_page: int,
    ) -> BackgroundPdfPagesDetail:
        """按页码区间分页读取授权 PDF 正文（单次硬上限 10 页）。

        :param avatar: 数字人身份索引。
        :param token: 子代理一次性派工令牌索引。
        :param seq: 目标资料 1 基连续序号。
        :param doc_id: 白名单文档句柄。
        :param start_page: 1 基起始页码（含）。
        :param end_page: 1 基结束页码（含）。
        :returns: PDF 分页正文详情 DTO。
        """
        ...
