"""定义冻结数据集伴生客观背景的异步只读组合服务协议（跨状态机版本与数据集版本复用）。"""

from typing import Protocol

from agent.common.index import ResolvedAvatarIndex
from agent.dataset.service.background_read.dto.background_read_service_dto import (
    BackgroundMarketPricesDetail,
    BackgroundOverviewDetail,
    BackgroundPdfInfoDetail,
    BackgroundPdfPagesDetail,
    BackgroundPdfSearchDetail,
    CompanyBackgroundDetail,
    GetBackgroundMarketPricesParam,
)


class BackgroundReadService(Protocol):
    """以 `(avatar, bvid, cid)` 为物理锚点，组合背景索引仓储与场景行情真源提供零泄露只读查询。"""

    def has_background(
        self, avatar: ResolvedAvatarIndex, bvid: str, cid: str,
    ) -> bool:
        """轻量探测指定视频分 P 是否存在客观背景快照。

        :param avatar: 已核验数字人身份索引。
        :param bvid: 视频投稿标识。
        :param cid: 分 P 标识。
        :returns: 存在返回 True，否则返回 False。
        """
        ...

    async def get_overview(
        self, avatar: ResolvedAvatarIndex, bvid: str, cid: str,
    ) -> BackgroundOverviewDetail:
        """读取单期视频的客观背景轻概览（缺失背景时返回 `available=False`）。

        :param avatar: 已核验数字人身份索引。
        :param bvid: 视频投稿标识。
        :param cid: 分 P 标识。
        :returns: 客观背景轻概览 DTO。
        """
        ...

    async def get_company_background(
        self,
        avatar: ResolvedAvatarIndex,
        bvid: str,
        cid: str,
        company_query: str,
        *,
        include_price_summary: bool = True,
    ) -> CompanyBackgroundDetail:
        """按公司标识/简称/别名/代码查询当期单家公司背景索引，并实时计算行情技术摘要。

        :param avatar: 已核验数字人身份索引。
        :param bvid: 视频投稿标识。
        :param cid: 分 P 标识。
        :param company_query: 公司 ID、中文简称、别名或证券代码。
        :param include_price_summary: 是否实时从客观行情库计算均线与区间涨跌幅摘要。
        :returns: 单家公司客观背景详情 DTO。
        :raises LookupError: 该期无背景快照或目标公司不在该期白名单内。
        """
        ...

    async def get_market_prices(
        self,
        avatar: ResolvedAvatarIndex,
        bvid: str,
        cid: str,
        param: GetBackgroundMarketPricesParam,
    ) -> BackgroundMarketPricesDetail:
        """在硬锁 `as_of` 下，从客观行情真源实时计算并返回当期白名单证券的 K 线明细。

        :param avatar: 已核验数字人身份索引。
        :param bvid: 视频投稿标识。
        :param cid: 分 P 标识。
        :param param: 证券标识、周期、复权口径与回溯根数参数。
        :returns: K 线序列详情 DTO。
        :raises LookupError: 该期无背景快照或证券不在该期白名单公司内。
        """
        ...

    async def get_pdf_info(
        self, avatar: ResolvedAvatarIndex, bvid: str, cid: str, doc_id: str,
    ) -> BackgroundPdfInfoDetail:
        """读取当期白名单 PDF 的总页数、书签章节目录与封面摘要。

        :param avatar: 已核验数字人身份索引。
        :param bvid: 视频投稿标识。
        :param cid: 分 P 标识。
        :param doc_id: 白名单文档句柄。
        :returns: PDF 元信息详情 DTO。
        :raises LookupError: 该期无背景快照或 `doc_id` 不在白名单内。
        """
        ...

    async def search_pdf(
        self,
        avatar: ResolvedAvatarIndex,
        bvid: str,
        cid: str,
        doc_id: str,
        query: str,
        *,
        max_hits: int = 15,
    ) -> BackgroundPdfSearchDetail:
        """在当期白名单 PDF 内按关键词检索命中页码与上下文摘录。

        :param avatar: 已核验数字人身份索引。
        :param bvid: 视频投稿标识。
        :param cid: 分 P 标识。
        :param doc_id: 白名单文档句柄。
        :param query: 检索关键词。
        :param max_hits: 最多返回命中条数（1~30）。
        :returns: PDF 检索结果详情 DTO。
        """
        ...

    async def read_pdf_pages(
        self,
        avatar: ResolvedAvatarIndex,
        bvid: str,
        cid: str,
        doc_id: str,
        *,
        start_page: int,
        end_page: int,
    ) -> BackgroundPdfPagesDetail:
        """按页码区间分页读取当期白名单 PDF 正文（单次硬上限 10 页）。

        :param avatar: 已核验数字人身份索引。
        :param bvid: 视频投稿标识。
        :param cid: 分 P 标识。
        :param doc_id: 白名单文档句柄。
        :param start_page: 1 基起始页码（含）。
        :param end_page: 1 基结束页码（含）。
        :returns: PDF 分页正文详情 DTO。
        """
        ...
