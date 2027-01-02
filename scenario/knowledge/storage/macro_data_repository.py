"""定义宏观金融基准（核心利率与官方参考汇率/美元指数）的同步只读仓储接口。"""

from __future__ import annotations

from datetime import date
from typing import Protocol

from scenario.schema.entity.macro_data_entity import (
    CnGovBondYieldEntity,
    CnLprRecordEntity,
    DxyBarEntity,
    FxRateRecordEntity,
    UsFedEffrEntity,
    UsTreasuryYieldEntity,
)


class MacroDataRepository(Protocol):
    """同步只读访问 `data/scenario/macro/` 下的基准利率与官方汇率/美元指数数据。"""

    def list_cn_lpr(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[CnLprRecordEntity]:
        """按 `effective_date` 严格升序读取中国 LPR（1Y / 5Y）记录列表。

        :param start_date: 可选起始生效日（含当天）。
        :param end_date: 可选截止生效日（含当天）。
        :returns: 中国 LPR 实体列表；文件不存在时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、数值非法或日期非严格递增。
        """
        ...

    def list_cn_gov_bond_yields(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[CnGovBondYieldEntity]:
        """按 `trade_date` 严格升序读取中债国债收益率曲线（2Y / 5Y / 10Y / 30Y）列表。

        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: 中债收益率实体列表；文件不存在时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、数值非法或日期非严格递增。
        """
        ...

    def list_us_fed_effr(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[UsFedEffrEntity]:
        """按 `effective_date` 严格升序读取纽约联储官方 EFFR 与目标利率区间列表。

        :param start_date: 可选起始生效日（含当天）。
        :param end_date: 可选截止生效日（含当天）。
        :returns: 美联储 EFFR 实体列表；文件不存在时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、数值非法或日期非严格递增。
        """
        ...

    def list_us_treasury_yields(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[UsTreasuryYieldEntity]:
        """按 `trade_date` 严格升序读取美国财政部官方每日国债收益率曲线（3M / 2Y / 5Y / 10Y / 30Y）列表。

        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: 美债收益率实体列表；文件不存在时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、数值非法或日期非严格递增。
        """
        ...

    def list_fx_rates(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[FxRateRecordEntity]:
        """按 `trade_date` 严格升序读取欧洲央行（ECB）官方参考汇率列表。

        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: 官方汇率实体列表；文件不存在时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、数值非法或日期非严格递增。
        """
        ...

    def list_dxy_bars(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[DxyBarEntity]:
        """按 `trade_date` 严格升序读取美元指数（DXY）日线 OHLC 列表。

        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: DXY 日线实体列表；文件不存在时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、数值非法或日期非严格递增。
        """
        ...
