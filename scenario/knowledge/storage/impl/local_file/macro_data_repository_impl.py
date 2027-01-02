"""基于本地文件系统的宏观金融基准（核心利率与官方参考汇率/美元指数）只读仓储实现。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
import json
import logging
from pathlib import Path
from typing import Any, TypeVar

from scenario.common.errors import ScenarioDataIntegrityError
from scenario.knowledge.storage.impl.local_file.scenario_paths import (
    macro_file_path,
    parse_date_field,
    parse_decimal_field,
)
from scenario.schema.entity.macro_data_entity import (
    CnGovBondYieldEntity,
    CnLprRecordEntity,
    DxyBarEntity,
    FxRateRecordEntity,
    UsFedEffrEntity,
    UsTreasuryYieldEntity,
)

logger = logging.getLogger("scenario.knowledge.storage.macro_data")

_T = TypeVar("_T")


class LocalMacroDataRepository:
    """从 `data/scenario/macro/` 同步只读加载基准利率与官方汇率/美元指数 JSONL 文件。"""

    def __init__(self, scenario_root: Path) -> None:
        """绑定本地场景知识库根目录（`workspace / "data" / "scenario"`）。

        :param scenario_root: 场景知识库根目录路径。
        """
        #: 已解析的场景知识库根目录绝对路径。
        self._scenario_root = scenario_root.resolve()

    def _read_dated_jsonl(
        self,
        *,
        subdir: str,
        filename: str,
        date_field: str,
        start_date: date | None,
        end_date: date | None,
        builder: Callable[[dict[str, Any], date, Path, int], _T],
    ) -> list[_T]:
        """流式读取并校验按单日期严格升序排列的宏观 JSONL 文件。

        :param subdir: `macro/` 下子目录名（`rates` 或 `fx`）。
        :param filename: JSONL 文件名。
        :param date_field: 日期主键字段名（`trade_date` 或 `effective_date`）。
        :param start_date: 可选起始日期（含当天）。
        :param end_date: 可选截止日期（含当天）。
        :param builder: 单行实体构造回调。
        :returns: 按日期升序排列的实体列表；文件不存在时返回空列表。
        :raises ScenarioDataIntegrityError: 文件损坏、日期乱序或字段非法时抛出。
        """
        path = macro_file_path(self._scenario_root, subdir, filename)
        if not path.exists():
            return []

        result: list[_T] = []
        prev_date: date | None = None
        try:
            with path.open("r", encoding="utf-8-sig") as stream:
                for line_no, raw_line in enumerate(stream, 1):
                    text = raw_line.strip()
                    if not text:
                        continue
                    try:
                        row = json.loads(text)
                    except json.JSONDecodeError as exc:
                        raise ScenarioDataIntegrityError(
                            f"宏观文件 {path} 第 {line_no} 行 JSON 损坏：{exc}",
                        ) from exc
                    if not isinstance(row, dict):
                        raise ScenarioDataIntegrityError(
                            f"宏观文件 {path} 第 {line_no} 行必须为 JSON 对象",
                        )
                    rec_date = parse_date_field(row.get(date_field), field_name=date_field)
                    assert rec_date is not None
                    if prev_date is not None and rec_date <= prev_date:
                        raise ScenarioDataIntegrityError(
                            f"宏观文件 {path} 第 {line_no} 行 {date_field} 非严格递增：{rec_date} <= {prev_date}",
                        )
                    prev_date = rec_date
                    if start_date is not None and rec_date < start_date:
                        continue
                    if end_date is not None and rec_date > end_date:
                        continue
                    result.append(builder(row, rec_date, path, line_no))
        except OSError as exc:
            if isinstance(exc, ScenarioDataIntegrityError):
                raise
            logger.error("读取宏观文件失败 path=%s err=%s", path, exc)
            raise ScenarioDataIntegrityError(f"无法读取宏观文件 {path}：{exc}") from exc
        return result

    def list_cn_lpr(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[CnLprRecordEntity]:
        """读取中国 LPR（1Y / 5Y）记录列表。

        :param start_date: 可选起始生效日（含当天）。
        :param end_date: 可选截止生效日（含当天）。
        :returns: 中国 LPR 实体列表。
        """
        return self._read_dated_jsonl(
            subdir="rates",
            filename="cn_lpr.jsonl",
            date_field="effective_date",
            start_date=start_date,
            end_date=end_date,
            builder=lambda row, dt, _p, _ln: CnLprRecordEntity(
                effective_date=dt,
                lpr_1y=parse_decimal_field(row.get("lpr_1y"), field_name="lpr_1y", allow_none=True),
                lpr_5y=parse_decimal_field(row.get("lpr_5y"), field_name="lpr_5y", allow_none=True),
            ),
        )

    def list_cn_gov_bond_yields(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[CnGovBondYieldEntity]:
        """读取中债国债收益率曲线（2Y / 5Y / 10Y / 30Y）列表。

        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: 中债收益率实体列表。
        """
        return self._read_dated_jsonl(
            subdir="rates",
            filename="cn_gov_bond_yield.jsonl",
            date_field="trade_date",
            start_date=start_date,
            end_date=end_date,
            builder=lambda row, dt, _p, _ln: CnGovBondYieldEntity(
                trade_date=dt,
                y2=parse_decimal_field(row.get("y2"), field_name="y2", allow_none=True),
                y5=parse_decimal_field(row.get("y5"), field_name="y5", allow_none=True),
                y10=parse_decimal_field(row.get("y10"), field_name="y10", allow_none=True),
                y30=parse_decimal_field(row.get("y30"), field_name="y30", allow_none=True),
            ),
        )

    def list_us_fed_effr(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[UsFedEffrEntity]:
        """读取纽约联储官方 EFFR 与联邦基金目标利率区间列表。

        :param start_date: 可选起始生效日（含当天）。
        :param end_date: 可选截止生效日（含当天）。
        :returns: 美联储 EFFR 实体列表。
        """
        return self._read_dated_jsonl(
            subdir="rates",
            filename="us_fed_effr.jsonl",
            date_field="effective_date",
            start_date=start_date,
            end_date=end_date,
            builder=lambda row, dt, _p, _ln: UsFedEffrEntity(
                effective_date=dt,
                effr=parse_decimal_field(row.get("effr"), field_name="effr", allow_none=True),
                target_rate_lower=parse_decimal_field(row.get("target_rate_lower"), field_name="target_rate_lower", allow_none=True),
                target_rate_upper=parse_decimal_field(row.get("target_rate_upper"), field_name="target_rate_upper", allow_none=True),
            ),
        )

    def list_us_treasury_yields(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[UsTreasuryYieldEntity]:
        """读取美国财政部官方每日国债收益率曲线（3M / 2Y / 5Y / 10Y / 30Y）列表。

        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: 美债收益率实体列表。
        """
        return self._read_dated_jsonl(
            subdir="rates",
            filename="us_treasury_yield.jsonl",
            date_field="trade_date",
            start_date=start_date,
            end_date=end_date,
            builder=lambda row, dt, _p, _ln: UsTreasuryYieldEntity(
                trade_date=dt,
                m3=parse_decimal_field(row.get("m3"), field_name="m3", allow_none=True),
                y2=parse_decimal_field(row.get("y2"), field_name="y2", allow_none=True),
                y5=parse_decimal_field(row.get("y5"), field_name="y5", allow_none=True),
                y10=parse_decimal_field(row.get("y10"), field_name="y10", allow_none=True),
                y30=parse_decimal_field(row.get("y30"), field_name="y30", allow_none=True),
            ),
        )

    def list_fx_rates(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[FxRateRecordEntity]:
        """读取欧洲央行（ECB）官方参考汇率列表。

        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: 官方汇率实体列表。
        """

        def _build_fx(row: dict[str, Any], dt: date, path: Path, line_no: int) -> FxRateRecordEntity:
            """构造单日官方参考汇率实体并校验来源标识。

            :param row: 原始 JSON 字典。
            :param dt: 已解析交易日。
            :param path: 当前文件路径。
            :param line_no: 1 基行号。
            :returns: 汇率实体。
            """
            source = row.get("source")
            if not isinstance(source, str) or not source.strip():
                raise ScenarioDataIntegrityError(f"宏观文件 {path} 第 {line_no} 行缺少有效 source")
            return FxRateRecordEntity(
                trade_date=dt,
                usd_cny=parse_decimal_field(row.get("usd_cny"), field_name="usd_cny", allow_none=True),
                usd_hkd=parse_decimal_field(row.get("usd_hkd"), field_name="usd_hkd", allow_none=True),
                eur_usd=parse_decimal_field(row.get("eur_usd"), field_name="eur_usd", allow_none=True),
                usd_jpy=parse_decimal_field(row.get("usd_jpy"), field_name="usd_jpy", allow_none=True),
                source=source.strip(),
            )

        return self._read_dated_jsonl(
            subdir="fx",
            filename="fx_rates_daily.jsonl",
            date_field="trade_date",
            start_date=start_date,
            end_date=end_date,
            builder=_build_fx,
        )

    def list_dxy_bars(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[DxyBarEntity]:
        """读取美元指数（DXY）日线 OHLC 列表。

        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: 美元指数日线实体列表。
        """

        def _build_dxy(row: dict[str, Any], dt: date, _p: Path, _ln: int) -> DxyBarEntity:
            """构造单日美元指数 OHLC 实体。

            :param row: 原始 JSON 字典。
            :param dt: 已解析交易日。
            :param _p: 当前文件路径。
            :param _ln: 1 基行号。
            :returns: DXY 日线实体。
            """
            open_p = parse_decimal_field(row.get("open"), field_name="open")
            high_p = parse_decimal_field(row.get("high"), field_name="high")
            low_p = parse_decimal_field(row.get("low"), field_name="low")
            close_p = parse_decimal_field(row.get("close"), field_name="close")
            assert open_p is not None and high_p is not None and low_p is not None and close_p is not None
            return DxyBarEntity(trade_date=dt, open=open_p, high=high_p, low=low_p, close=close_p)

        return self._read_dated_jsonl(
            subdir="fx",
            filename="dxy_daily.jsonl",
            date_field="trade_date",
            start_date=start_date,
            end_date=end_date,
            builder=_build_dxy,
        )
