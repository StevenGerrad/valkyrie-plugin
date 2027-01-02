"""定义单市场不复权日线股价与标准除权除息事件的同步只读仓储接口。"""

from datetime import date
from typing import Protocol

from scenario.common.index import ResolvedCompanyIndex, SecurityIndex
from scenario.schema.entity.corporate_action_entity import CorporateActionScheduleEntity
from scenario.schema.entity.market_price_entity import MarketPriceBarEntity
from scenario.schema.entity.share_capital_entity import ShareCapitalScheduleEntity


class MarketDataRepository(Protocol):
    """同步只读访问单个上市市场目录 `markets/<EXCHANGE>.<CODE>/` 下的日线股价与除权事件。"""

    def list_daily_bars(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[MarketPriceBarEntity]:
        """按 `trade_date` 升序读取纯不复权日线实体列表（起止边界均包含）。

        :param company: 经总表核验携带冻结目录名的公司身份索引。
        :param security: 目标上市证券身份索引。
        :param start_date: 可选起始交易日（含当天），为空时从最早记录开始。
        :param end_date: 可选截止交易日（含当天），为空时读取至最新记录。
        :returns: 按 `trade_date` 严格递增排列的日线实体列表；日线文件不存在或区间无记录时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、数值非合法十进制或 `trade_date` 非严格递增。
        """
        ...

    def get_corporate_actions(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
    ) -> CorporateActionScheduleEntity | None:
        """读取指定上市证券的全历史标准除权除息事件聚合根，并交叉核验 `security_id` 锚点。

        :param company: 经总表核验携带冻结目录名的公司身份索引。
        :param security: 目标上市证券身份索引。
        :returns: 除权事件集合实体；`corporate_actions.json` 文件不存在时返回 None。
        :raises ScenarioDataIntegrityError: JSON 损坏、`security_id` 与目录不匹配、排序乱序或事件字段非法。
        """
        ...

    def get_share_capital(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
    ) -> ShareCapitalScheduleEntity | None:
        """读取指定上市证券的全历史股本结构变动表聚合根，并交叉核验 `security_id` 锚点。

        :param company: 经总表核验携带冻结目录名的公司身份索引。
        :param security: 目标上市证券身份索引。
        :returns: 股本变动表聚合根实体；`share_capital.json` 不存在时返回 None。
        :raises ScenarioDataIntegrityError: JSON 损坏、`security_id` 与目录不匹配、日期乱序或数值非法。
        """
        ...
