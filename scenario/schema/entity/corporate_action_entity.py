"""定义对齐 ISO 20022 标准的证券除权除息事件领域实体。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from scenario.common.enums import CorporateActionType, Currency
from scenario.common.index import SecurityCoord


@dataclass(frozen=True)
class CorporateActionEntity:
    """对齐 ISO 20022 / SWIFT MT564 标准的单条除权除息事件实体（数值统一折算为每 1 股）。"""

    #: ISO 20022 五类标准公司行为枚举。
    event_type: CorporateActionType
    #: 除权除息日（复权计算唯一生效锚点）。
    ex_date: date
    #: 股权登记日，数据源缺失时为空。
    record_date: date | None = None
    #: 派息日或新增股份上市日，数据源缺失时为空。
    pay_date: date | None = None
    #: 官方方案公告日，数据源缺失时为空。
    announced_at: date | None = None
    #: 每 1 股税前现金派息金额或实物分派折算公允价值（`cash_dividend`/`spin_off` 必填）。
    cash_amount: Decimal | None = None
    #: 股本变动前股数基数（`stock_dividend`/`split`/`rights_issue` 必填，如 `1`）。
    split_from: Decimal | None = None
    #: 股本变动后股数（`stock_dividend`/`split`/`rights_issue` 必填，如 10 送 2 为 `1.2`）。
    split_to: Decimal | None = None
    #: 每股配股认购价格（`rights_issue` 必填）。
    rights_price: Decimal | None = None
    #: 原始分配方案简述，供人工核对。
    description: str | None = None
    #: 溯源数据来源标识（如 `eastmoney`、`yahoo_finance`）。
    source: str = ""


@dataclass(frozen=True)
class CorporateActionScheduleEntity:
    """单只上市证券全历史除权除息事件集合聚合根，实现 `SecurityIndex`，映射 `corporate_actions.json`。"""

    #: 所属上市证券坐标身份锚点（须与所在市场目录名交叉核验一致）。
    coord: SecurityCoord
    #: 该证券除权除息事件计价币种枚举。
    currency: Currency
    #: 除权事件文件最近落盘更新时间（UTC）。
    updated_at: datetime
    #: 按 `(ex_date, event_type)` 升序排列的全部已确认除权事件元组。
    events: tuple[CorporateActionEntity, ...]

    def get_security_coord(self) -> SecurityCoord:
        """读取所属上市证券全局唯一坐标。

        :returns: 证券坐标值对象。
        """
        return self.coord

    def events_up_to(
        self,
        as_of: date,
        *,
        start_date: date | None = None,
        event_types: frozenset[CorporateActionType] | None = None,
    ) -> tuple[CorporateActionEntity, ...]:
        """在 `as_of` 时间锁下筛选已除权生效（`ex_date <= as_of`）的事件子集。

        :param as_of: 时间锁截止日（含当天）。
        :param start_date: 可选起始除权日（含当天），为空时不限起点。
        :param event_types: 可选事件类型白名单集合，为空时不按类型过滤。
        :returns: 保持原有升序的已生效除权事件元组。
        """
        return tuple(
            event
            for event in self.events
            if event.ex_date <= as_of
            and (start_date is None or event.ex_date >= start_date)
            and (event_types is None or event.event_type in event_types)
        )
