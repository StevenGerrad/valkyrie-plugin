"""定义交易所一手官方其他法定公告条目及目录聚合根领域实体。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from scenario.common.enums import AnnouncementCategory
from scenario.common.index import SecurityCoord


@dataclass(frozen=True)
class AnnouncementEntity:
    """交易所一手官方其他法定公告条目，1:1 映射 `announcements/index.json` 单条记录。"""

    #: 交易所官方唯一公告编号（巨潮 `announcementId` / 披露易 `NEWS_ID` / SEC `accn`）。
    announcement_id: str
    #: 交易所官方发布日期（时间锁主字段）。
    published_at: date
    #: 交易所精确到分钟的发布时间文本（`YYYY-MM-DD HH:MM`，交易所当地时区）；缺失时为空。
    published_datetime: str | None
    #: 跨市场统一的 10+2 法定公告分类枚举。
    category: AnnouncementCategory
    #: 交易所官方原文标题。
    title: str
    #: 原样保留的交易所官方分类标签元组（如港交所 `("翌日披露報表", "股份購回")`）。
    exchange_tags: tuple[str, ...]
    #: 官方披露平台标识（如 `cninfo`、`hkexnews`、`sec_edgar`）。
    source: str
    #: 一手官方原件 URL 非空元组（支持记录多个官方直链或镜像）。
    source_urls: tuple[str, ...]
    #: 相对当前 `announcements/` 目录的本地 PDF 路径；仅存 JSON 元数据或该公告无原件文件时为空。
    local_pdf: str | None


@dataclass(frozen=True)
class AnnouncementCatalogEntity:
    """单个上市市场的交易所其他法定公告全局目录聚合根，实现 `CompanyIndex` 与 `SecurityIndex`。"""

    #: 所属公司 ID 身份锚点（须与公司总表交叉核验一致）。
    company_id: int
    #: 所属上市证券坐标身份锚点（须与所在市场目录交叉核验一致）。
    coord: SecurityCoord
    #: 落盘记录的公司标准中文简称（供人工核对）。
    canonical_name: str
    #: 索引文件最近落盘更新时间（UTC）。
    updated_at: datetime
    #: 按 `(published_at, published_datetime, announcement_id)` 倒序排列的公告条目元组。
    announcements: tuple[AnnouncementEntity, ...]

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

    def announcements_up_to(
        self,
        as_of: date,
        *,
        start_date: date | None = None,
        categories: frozenset[AnnouncementCategory] | None = None,
        keyword: str | None = None,
        only_with_local_pdf: bool = False,
    ) -> tuple[AnnouncementEntity, ...]:
        """在 `as_of` 时间锁下筛选已公开披露（`published_at <= as_of`）的法定公告子集。

        :param as_of: 时间锁截止日（含当天）。
        :param start_date: 可选起始发布日期（含当天），为空时不限起点。
        :param categories: 可选分类枚举白名单集合，为空时不按分类过滤。
        :param keyword: 可选标题或交易所标签子串关键词（大小写不敏感），为空时不按关键词过滤。
        :param only_with_local_pdf: 为 True 时仅保留已落盘本地 PDF 原件的公告。
        :returns: 保持原有倒序排列的已公开公告元组。
        """
        kw_lower = keyword.strip().lower() if keyword else None
        matched: list[AnnouncementEntity] = []
        for item in self.announcements:
            if item.published_at > as_of:
                continue
            if start_date is not None and item.published_at < start_date:
                continue
            if categories is not None and item.category not in categories:
                continue
            if only_with_local_pdf and item.local_pdf is None:
                continue
            if kw_lower is not None:
                in_title = kw_lower in item.title.lower()
                in_tags = any(kw_lower in tag.lower() for tag in item.exchange_tags)
                if not (in_title or in_tags):
                    continue
            matched.append(item)
        return tuple(matched)
