"""定义纯物理时间锁 `as_of` 驱动的客观背景与 PDF 只读服务协议（完全解耦 `seq` 与数据集编号）。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Protocol

from agent.common.index import ResolvedAvatarIndex
from agent.dataset.service.background_read.dto.background_read_service_dto import (
    BackgroundCompanySearchDetail,
    BackgroundMarketPricesDetail,
    BackgroundPdfInfoDetail,
    BackgroundPdfPagesDetail,
    BackgroundPdfSearchDetail,
    CompanyBackgroundDetail,
    GetBackgroundMarketPricesParam,
)


class BackgroundReadService(Protocol):
    """直连客观场景真源（`ScenarioReadService`），以精确物理时间戳 `as_of` 施加零未来泄露硬锁。"""

    def has_background(
        self, avatar: ResolvedAvatarIndex, bvid: str, cid: str,
    ) -> bool:
        """轻量探测指定视频分 P 是否存在历史伴生背景快照（供数据集概览统计兼容）。"""
        ...

    async def resolve_companies(
        self,
        query: str,
        as_of: str | date | datetime,
        *,
        limit: int = 10,
    ) -> BackgroundCompanySearchDetail:
        """按公司中文简称、别名、全称或证券代码检索客观场景库中已登记公司。"""
        ...

    async def get_company_background(
        self,
        company_query: str,
        as_of: str | date | datetime,
        *,
        include_price_summary: bool = True,
        report_limit: int = 12,
        announcement_limit: int = 30,
        announcement_start_date: date | None = None,
        announcement_keyword: str | None = None,
    ) -> CompanyBackgroundDetail:
        """在精确时间锁 `as_of` 下查询单家公司全历史财报、可检索历史公告与实时行情技术摘要。"""
        ...

    async def get_market_prices(
        self,
        param: GetBackgroundMarketPricesParam,
    ) -> BackgroundMarketPricesDetail:
        """在无盘中泄露的物理时间锁下实时计算并返回指定证券的 K 线明细。"""
        ...

    async def get_pdf_info(
        self,
        doc_id: str,
        as_of: str | date | datetime,
    ) -> BackgroundPdfInfoDetail:
        """在时间锁与路径边界校验通过后返回目标历史财报/公告 PDF 的总页数与书签大纲。"""
        ...

    async def search_pdf(
        self,
        doc_id: str,
        as_of: str | date | datetime,
        query: str,
        *,
        max_hits: int = 15,
    ) -> BackgroundPdfSearchDetail:
        """在时间锁校验通过后的历史财报/公告 PDF 内按关键词检索命中页码与上下文摘录。"""
        ...

    async def read_pdf_pages(
        self,
        doc_id: str,
        as_of: str | date | datetime,
        *,
        start_page: int,
        end_page: int,
    ) -> BackgroundPdfPagesDetail:
        """在时间锁校验通过后按页码区间分页读取历史财报/公告 PDF 正文（单次硬上限 10 页）。"""
        ...
