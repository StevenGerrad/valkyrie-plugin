"""定义参考 CRSP CIZ `StkShareHist` 与 ISO 20022 `ShrsOutstndg` 标准的股本结构变动领域实体。"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from scenario.common.index import SecurityCoord


@dataclass(frozen=True)
class ShareCapitalRecordEntity:
    """单条上市证券股本结构变动事件事实实体（不落盘任何市值或换手率派生值）。"""

    #: 股本结构生效日期（区间左闭起点）。
    effective_date: date
    #: 官方披露公告日（港股常见，A 股数据源未提供时为空）。
    announced_at: date | None
    #: 总股本（单位：股）。
    total_shares: Decimal
    #: 可流通股本（单位：股；A 股为已上市流通 A 股，港股为港股发行股本）。
    float_shares: Decimal
    #: 限售股本（单位：股），港股或无分项时为空。
    restricted_shares: Decimal | None
    #: 股本变动原因原文（如 IPO、股份回购注销、限售股解禁、增发），缺失时为空。
    change_reason: str | None
    #: 溯源数据来源标识（如 `eastmoney_datacenter`）。
    source: str


@dataclass(frozen=True)
class ShareCapitalScheduleEntity:
    """单只上市证券全历史股本变动表聚合根，按 `effective_date` 严格升序排列。"""

    #: 目标上市证券唯一坐标（用于与物理目录交叉校验防错位）。
    coord: SecurityCoord
    #: 最近一次落盘更新时间戳（UTC）。
    updated_at: datetime
    #: 按 `effective_date` 严格升序排列的股本变动记录元组。
    records: tuple[ShareCapitalRecordEntity, ...]

    def records_up_to(self, as_of: date) -> tuple[ShareCapitalRecordEntity, ...]:
        """在 `as_of` 时间锁下返回所有 `effective_date <= as_of` 的股本变动记录。

        :param as_of: 时间锁截止日（含当天）。
        :returns: 按 `effective_date` 升序排列的可见股本变动记录元组。
        """
        if not self.records:
            return ()
        dates = [rec.effective_date for rec in self.records]
        cutoff = bisect_right(dates, as_of)
        return self.records[:cutoff]

    def active_record_on(self, target_date: date) -> ShareCapitalRecordEntity | None:
        """通过二分查找定位 `target_date` 当日处于生效状态的最新一条股本记录（As-Of Join）。

        :param target_date: 目标交易日。
        :returns: `effective_date <= target_date` 的最新股本记录；早于首条记录时返回 None。
        """
        if not self.records:
            return None
        dates = [rec.effective_date for rec in self.records]
        idx = bisect_right(dates, target_date) - 1
        if idx < 0:
            return None
        return self.records[idx]
