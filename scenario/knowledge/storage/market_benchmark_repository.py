"""定义非公司市场基准（宽基指数日线/官方估值、两融汇总与沪深港通流水）的同步只读仓储接口。"""

from __future__ import annotations

from collections.abc import Set
from datetime import date
from typing import Protocol

from scenario.common.enums import HsgtChannel
from scenario.common.index import MarketIndexIndex
from scenario.schema.entity.market_benchmark_entity import (
    CnMarginRecordEntity,
    HsgtFlowRecordEntity,
    MarketIndexBarEntity,
    MarketIndexMetaEntity,
    MarketIndexValuationEntity,
)


class MarketBenchmarkRepository(Protocol):
    """同步只读访问 `data/scenario/market/` 下的宽基指数与全市场官方资金面数据。"""

    def list_indices(self) -> list[MarketIndexMetaEntity]:
        """读取 `market/indices.json` 中登记的全部核心宽基指数元数据列表。

        :returns: 宽基指数元数据实体列表；注册表不存在时返回空列表。
        :raises ScenarioDataIntegrityError: 注册表 JSON 损坏或字段非法。
        """
        ...

    def get_index_meta(self, index: MarketIndexIndex) -> MarketIndexMetaEntity | None:
        """按宽基指数身份索引定位单条指数元数据。

        :param index: 宽基指数身份索引。
        :returns: 匹配的指数元数据实体；未登记时返回 None。
        :raises ScenarioDataIntegrityError: 注册表 JSON 损坏或字段非法。
        """
        ...

    def list_index_daily_bars(
        self,
        index: MarketIndexIndex,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[MarketIndexBarEntity]:
        """按 `trade_date` 严格升序读取单条宽基指数的纯原始日线实体列表（起止边界均包含）。

        :param index: 目标宽基指数身份索引。
        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: 指数日线实体列表；文件不存在或区间无记录时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、数值非法或日期非严格递增。
        """
        ...

    def list_index_valuations(
        self,
        index: MarketIndexIndex,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[MarketIndexValuationEntity]:
        """按 `trade_date` 严格升序读取单条宽基指数的官方原始估值序列（起止边界均包含）。

        :param index: 目标宽基指数身份索引。
        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: 指数官方估值实体列表；无官方估值文件或区间无记录时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、数值非法或日期非严格递增。
        """
        ...

    def list_cn_margin_records(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[CnMarginRecordEntity]:
        """按 `trade_date` 严格升序读取 A 股全市场融资融券官方汇总序列。

        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: 两融汇总实体列表；文件不存在时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、数值非法或日期非严格递增。
        """
        ...

    def list_hsgt_flow_records(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
        channels: Set[HsgtChannel] | None = None,
    ) -> list[HsgtFlowRecordEntity]:
        """按 `(trade_date, channel)` 升序读取沪深港通官方每日跨境资金流水。

        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :param channels: 可选通道白名单，为空时返回全部 4 通道。
        :returns: 沪深港通流水实体列表；文件不存在时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、通道/币种枚举非法或键序乱序。
        """
        ...
