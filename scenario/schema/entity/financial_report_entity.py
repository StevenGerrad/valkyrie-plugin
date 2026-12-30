"""定义交易所一手官方财报原件条目及目录聚合根领域实体。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from scenario.common.enums import ReportType
from scenario.common.index import SecurityCoord


@dataclass(frozen=True)
class FinancialReportFilingEntity:
    """交易所一手官方财报原件登记条目，1:1 映射 `financial_reports/index.json` 的单条记录。"""

    #: 交易所官方发布日期（时间锁主字段，须严格满足 `published_at >= period_end`）。
    published_at: date
    #: 交易所精确到分钟的原始发布时间字符串（如港交所 `"2021-08-31 18:30"`；按日披露时为空）。
    published_datetime: str | None
    #: 财报会计报告期截止日。
    period_end: date
    #: 官方定期报告或港股业绩公告类型枚举。
    report_type: ReportType
    #: 交易所官方原文标题。
    title: str
    #: 官方披露平台标识（如 `cninfo`、`hkexnews`）。
    source: str
    #: 交易所原件 PDF 官方直链。
    source_url: str
    #: 相对当前 `financial_reports/` 目录的本地 PDF 路径（如 `"2022-04-30/2022-03-31_Q1.pdf"`）。
    local_pdf: str


@dataclass(frozen=True)
class FinancialReportCatalogEntity:
    """单个上市市场的交易所官方财报原件全局目录聚合根，实现 `CompanyIndex` 与 `SecurityIndex`。"""

    #: 所属公司 ID 身份锚点（须与公司总表交叉核验一致）。
    company_id: int
    #: 所属上市证券坐标身份锚点（须与所在市场目录交叉核验一致）。
    coord: SecurityCoord
    #: 落盘记录的公司标准中文简称（供人工核对）。
    canonical_name: str
    #: 索引文件最近落盘更新时间（UTC）。
    updated_at: datetime
    #: 按 `(published_at, period_end)` 倒序排列的财报原件条目元组。
    reports: tuple[FinancialReportFilingEntity, ...]

    def get_company_index(self) -> int:
        """读取所属公司整数标识。

        :returns: 正整数公司 ID。
        """
        return self.company_id

    def get_security_coord(self) -> SecurityCoord:
        """读取所属上市证券全局唯一坐标。

        :returns: 证券坐标值对象。
        """
        return self.coord

    def reports_up_to(
        self,
        as_of: date,
        *,
        report_types: frozenset[ReportType] | None = None,
    ) -> tuple[FinancialReportFilingEntity, ...]:
        """在 `as_of` 时间锁下筛选已公开披露（`published_at <= as_of`）的财报原件条目。

        :param as_of: 时间锁截止日（含当天）。
        :param report_types: 可选财报类型白名单集合，为空时返回全部类型。
        :returns: 保持 `(published_at, period_end)` 倒序排列的已公开财报条目元组。
        """
        return tuple(
            filing
            for filing in self.reports
            if filing.published_at <= as_of
            and (report_types is None or filing.report_type in report_types)
        )
