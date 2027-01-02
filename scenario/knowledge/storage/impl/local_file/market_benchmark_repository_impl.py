"""基于本地文件系统的非公司市场基准（宽基指数、官方估值、两融汇总与沪深港通）只读仓储实现。"""

from __future__ import annotations

from collections.abc import Set
from datetime import date
import json
import logging
from pathlib import Path
from typing import Any

from core.file import contained_path, read_json
from scenario.common.enums import Currency, HsgtChannel, MarketRegion
from scenario.common.errors import MarketIndexNotFoundError, ScenarioDataIntegrityError
from scenario.common.index import MarketIndexId, MarketIndexIndex
from scenario.knowledge.storage.impl.local_file.scenario_paths import (
    index_dir_path,
    indices_registry_path,
    market_flow_file_path,
    parse_date_field,
    parse_decimal_field,
)
from scenario.schema.entity.market_benchmark_entity import (
    CnMarginRecordEntity,
    HsgtFlowRecordEntity,
    MarketIndexBarEntity,
    MarketIndexMetaEntity,
    MarketIndexValuationEntity,
)

logger = logging.getLogger("scenario.knowledge.storage.market_benchmark")


class LocalMarketBenchmarkRepository:
    """从 `data/scenario/market/` 同步只读加载宽基指数与全市场官方资金面文件。"""

    def __init__(self, scenario_root: Path) -> None:
        """绑定本地场景知识库根目录（`workspace / "data" / "scenario"`）。

        :param scenario_root: 场景知识库根目录路径。
        """
        #: 已解析的场景知识库根目录绝对路径。
        self._scenario_root = scenario_root.resolve()

    @staticmethod
    def _parse_index_meta(key: str, raw: Any, *, path: Path) -> MarketIndexMetaEntity:
        """校验单条 `indices.json` 注册记录并构造元数据实体。

        :param key: 映射表主键（须与条目内 `index_id` 一致）。
        :param raw: 条目原始字典。
        :param path: 注册表文件路径。
        :returns: 校验通过的指数元数据实体。
        :raises ScenarioDataIntegrityError: 字段缺失、类型错误或主键锚点错位时抛出。
        """
        if not isinstance(raw, dict):
            raise ScenarioDataIntegrityError(f"指数总表 {path} 条目 {key!r} 必须为 JSON 对象")
        raw_id = raw.get("index_id")
        if raw_id != key:
            raise ScenarioDataIntegrityError(
                f"指数总表 {path} 键 {key!r} 与内部 index_id {raw_id!r} 不一致",
            )
        try:
            index_id = MarketIndexId.parse(raw_id)
        except MarketIndexNotFoundError as exc:
            raise ScenarioDataIntegrityError(f"指数总表 {path} index_id 非法：{exc}") from exc

        code = raw.get("code")
        name = raw.get("name")
        provider = raw.get("provider")
        has_val = raw.get("has_official_valuation")
        if not isinstance(code, str) or not code.strip():
            raise ScenarioDataIntegrityError(f"指数总表 {path} {key} 缺少有效 code")
        if not isinstance(name, str) or not name.strip():
            raise ScenarioDataIntegrityError(f"指数总表 {path} {key} 缺少有效 name")
        if not isinstance(provider, str) or not provider.strip():
            raise ScenarioDataIntegrityError(f"指数总表 {path} {key} 缺少有效 provider")
        if not isinstance(has_val, bool):
            raise ScenarioDataIntegrityError(f"指数总表 {path} {key} has_official_valuation 必须为布尔值")

        try:
            market = MarketRegion(raw.get("market"))
        except ValueError as exc:
            raise ScenarioDataIntegrityError(f"指数总表 {path} {key} market 非法：{raw.get('market')!r}") from exc
        try:
            currency = Currency(raw.get("currency"))
        except ValueError as exc:
            raise ScenarioDataIntegrityError(f"指数总表 {path} {key} currency 非法：{raw.get('currency')!r}") from exc

        return MarketIndexMetaEntity(
            index_id=index_id,
            code=code.strip(),
            name=name.strip(),
            market=market,
            currency=currency,
            provider=provider.strip(),
            has_official_valuation=has_val,
        )

    def _load_indices_map(self) -> dict[str, MarketIndexMetaEntity]:
        """读取并校验 `market/indices.json` 映射表。

        :returns: 以规范 `index_id` 为键的元数据字典；文件不存在时返回空字典。
        :raises ScenarioDataIntegrityError: 文件损坏或 Schema 非法时抛出。
        """
        reg_path = indices_registry_path(self._scenario_root)
        if not reg_path.exists():
            return {}
        try:
            payload = read_json(reg_path)
        except (ValueError, OSError) as exc:
            logger.error("读取指数总表失败 path=%s err=%s", reg_path, exc)
            raise ScenarioDataIntegrityError(f"无法解析指数总表 {reg_path}：{exc}") from exc

        if not isinstance(payload, dict) or payload.get("schema_version") != 1:
            raise ScenarioDataIntegrityError(f"指数总表 {reg_path} schema_version 不支持")
        raw_indices = payload.get("indices")
        if not isinstance(raw_indices, dict):
            raise ScenarioDataIntegrityError(f"指数总表 {reg_path} indices 必须为对象映射")

        return {
            key: self._parse_index_meta(key, value, path=reg_path)
            for key, value in raw_indices.items()
        }

    def list_indices(self) -> list[MarketIndexMetaEntity]:
        """读取全部已登记核心宽基指数元数据列表。

        :returns: 宽基指数元数据实体列表。
        """
        return list(self._load_indices_map().values())

    def get_index_meta(self, index: MarketIndexIndex) -> MarketIndexMetaEntity | None:
        """按指数身份索引定位单条宽基指数元数据。

        :param index: 宽基指数身份索引。
        :returns: 匹配的元数据实体；未登记时返回 None。
        """
        return self._load_indices_map().get(index.get_index_id())

    def list_index_daily_bars(
        self,
        index: MarketIndexIndex,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[MarketIndexBarEntity]:
        """流式读取单条宽基指数的 `daily_bars.jsonl` 并校验日期严格递增。

        :param index: 目标宽基指数身份索引。
        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: 升序排列的指数日线实体列表；文件不存在时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、数值非法或日期乱序时抛出。
        """
        idx_dir = index_dir_path(self._scenario_root, index)
        try:
            bars_path = contained_path(idx_dir, "daily_bars.jsonl")
        except ValueError as exc:
            raise ScenarioDataIntegrityError(f"指数日线路径非法：{exc}") from exc
        if not bars_path.exists():
            return []

        result: list[MarketIndexBarEntity] = []
        prev_date: date | None = None
        try:
            with bars_path.open("r", encoding="utf-8-sig") as stream:
                for line_no, raw_line in enumerate(stream, 1):
                    text = raw_line.strip()
                    if not text:
                        continue
                    try:
                        row = json.loads(text)
                    except json.JSONDecodeError as exc:
                        raise ScenarioDataIntegrityError(
                            f"指数日线 {bars_path} 第 {line_no} 行 JSON 损坏：{exc}",
                        ) from exc
                    if not isinstance(row, dict):
                        raise ScenarioDataIntegrityError(
                            f"指数日线 {bars_path} 第 {line_no} 行必须为 JSON 对象",
                        )
                    td = parse_date_field(row.get("trade_date"), field_name="trade_date")
                    open_p = parse_decimal_field(row.get("open"), field_name="open")
                    high_p = parse_decimal_field(row.get("high"), field_name="high")
                    low_p = parse_decimal_field(row.get("low"), field_name="low")
                    close_p = parse_decimal_field(row.get("close"), field_name="close")
                    vol = parse_decimal_field(row.get("volume"), field_name="volume", allow_none=True)
                    amt = parse_decimal_field(row.get("amount"), field_name="amount", allow_none=True)
                    assert td is not None and open_p is not None and high_p is not None
                    assert low_p is not None and close_p is not None

                    if prev_date is not None and td <= prev_date:
                        raise ScenarioDataIntegrityError(
                            f"指数日线 {bars_path} 第 {line_no} 行日期非严格递增：{td} <= {prev_date}",
                        )
                    prev_date = td
                    if start_date is not None and td < start_date:
                        continue
                    if end_date is not None and td > end_date:
                        continue
                    result.append(
                        MarketIndexBarEntity(
                            trade_date=td,
                            open=open_p,
                            high=high_p,
                            low=low_p,
                            close=close_p,
                            volume=vol,
                            amount=amt,
                        ),
                    )
        except OSError as exc:
            if isinstance(exc, ScenarioDataIntegrityError):
                raise
            raise ScenarioDataIntegrityError(f"无法读取指数日线 {bars_path}：{exc}") from exc
        return result

    def list_index_valuations(
        self,
        index: MarketIndexIndex,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[MarketIndexValuationEntity]:
        """流式读取单条宽基指数的 `daily_valuation.jsonl` 并校验日期严格递增。

        :param index: 目标宽基指数身份索引。
        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: 升序排列的官方估值实体列表；无估值文件时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、数值非法或日期乱序时抛出。
        """
        idx_dir = index_dir_path(self._scenario_root, index)
        try:
            val_path = contained_path(idx_dir, "daily_valuation.jsonl")
        except ValueError as exc:
            raise ScenarioDataIntegrityError(f"指数估值路径非法：{exc}") from exc
        if not val_path.exists():
            return []

        result: list[MarketIndexValuationEntity] = []
        prev_date: date | None = None
        try:
            with val_path.open("r", encoding="utf-8-sig") as stream:
                for line_no, raw_line in enumerate(stream, 1):
                    text = raw_line.strip()
                    if not text:
                        continue
                    try:
                        row = json.loads(text)
                    except json.JSONDecodeError as exc:
                        raise ScenarioDataIntegrityError(
                            f"指数估值 {val_path} 第 {line_no} 行 JSON 损坏：{exc}",
                        ) from exc
                    if not isinstance(row, dict):
                        raise ScenarioDataIntegrityError(
                            f"指数估值 {val_path} 第 {line_no} 行必须为 JSON 对象",
                        )
                    td = parse_date_field(row.get("trade_date"), field_name="trade_date")
                    assert td is not None
                    pe_ttm = parse_decimal_field(row.get("pe_ttm"), field_name="pe_ttm", allow_none=True)
                    pb = parse_decimal_field(row.get("pb"), field_name="pb", allow_none=True)
                    div_y = parse_decimal_field(
                        row.get("dividend_yield"),
                        field_name="dividend_yield",
                        allow_none=True,
                    )
                    source = row.get("source")
                    if not isinstance(source, str) or not source.strip():
                        raise ScenarioDataIntegrityError(
                            f"指数估值 {val_path} 第 {line_no} 行缺少有效 source",
                        )
                    if prev_date is not None and td <= prev_date:
                        raise ScenarioDataIntegrityError(
                            f"指数估值 {val_path} 第 {line_no} 行日期非严格递增：{td} <= {prev_date}",
                        )
                    prev_date = td
                    if start_date is not None and td < start_date:
                        continue
                    if end_date is not None and td > end_date:
                        continue
                    result.append(
                        MarketIndexValuationEntity(
                            trade_date=td,
                            pe_ttm=pe_ttm,
                            pb=pb,
                            dividend_yield=div_y,
                            source=source.strip(),
                        ),
                    )
        except OSError as exc:
            if isinstance(exc, ScenarioDataIntegrityError):
                raise
            raise ScenarioDataIntegrityError(f"无法读取指数估值 {val_path}：{exc}") from exc
        return result

    def list_cn_margin_records(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[CnMarginRecordEntity]:
        """读取 `market/flows/cn_margin_daily.jsonl` 并校验日期严格递增。

        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: A 股两融官方汇总实体列表；文件不存在时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏或日期乱序时抛出。
        """
        path = market_flow_file_path(self._scenario_root, "cn_margin_daily.jsonl")
        if not path.exists():
            return []

        result: list[CnMarginRecordEntity] = []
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
                            f"两融文件 {path} 第 {line_no} 行 JSON 损坏：{exc}",
                        ) from exc
                    if not isinstance(row, dict):
                        raise ScenarioDataIntegrityError(f"两融文件 {path} 第 {line_no} 行必须为 JSON 对象")
                    td = parse_date_field(row.get("trade_date"), field_name="trade_date")
                    assert td is not None
                    try:
                        currency = Currency(row.get("currency"))
                    except ValueError as exc:
                        raise ScenarioDataIntegrityError(
                            f"两融文件 {path} 第 {line_no} 行 currency 非法：{row.get('currency')!r}",
                        ) from exc
                    if prev_date is not None and td <= prev_date:
                        raise ScenarioDataIntegrityError(
                            f"两融文件 {path} 第 {line_no} 行日期非严格递增：{td} <= {prev_date}",
                        )
                    prev_date = td
                    if start_date is not None and td < start_date:
                        continue
                    if end_date is not None and td > end_date:
                        continue
                    result.append(
                        CnMarginRecordEntity(
                            trade_date=td,
                            margin_balance=parse_decimal_field(row.get("margin_balance"), field_name="margin_balance", allow_none=True),
                            short_balance=parse_decimal_field(row.get("short_balance"), field_name="short_balance", allow_none=True),
                            total_balance=parse_decimal_field(row.get("total_balance"), field_name="total_balance", allow_none=True),
                            float_market_cap=parse_decimal_field(row.get("float_market_cap"), field_name="float_market_cap", allow_none=True),
                            currency=currency,
                        ),
                    )
        except OSError as exc:
            if isinstance(exc, ScenarioDataIntegrityError):
                raise
            raise ScenarioDataIntegrityError(f"无法读取两融文件 {path}：{exc}") from exc
        return result

    def list_hsgt_flow_records(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
        channels: Set[HsgtChannel] | None = None,
    ) -> list[HsgtFlowRecordEntity]:
        """读取 `market/flows/hsgt_daily.jsonl` 并校验 `(trade_date, channel)` 严格递增。

        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :param channels: 可选通道白名单，为空时返回全部 4 通道。
        :returns: 沪深港通每日官方流水实体列表；文件不存在时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、枚举非法或键序乱序时抛出。
        """
        path = market_flow_file_path(self._scenario_root, "hsgt_daily.jsonl")
        if not path.exists():
            return []

        result: list[HsgtFlowRecordEntity] = []
        prev_key: tuple[date, str] | None = None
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
                            f"沪深港通文件 {path} 第 {line_no} 行 JSON 损坏：{exc}",
                        ) from exc
                    if not isinstance(row, dict):
                        raise ScenarioDataIntegrityError(f"沪深港通文件 {path} 第 {line_no} 行必须为 JSON 对象")
                    td = parse_date_field(row.get("trade_date"), field_name="trade_date")
                    assert td is not None
                    try:
                        channel = HsgtChannel(row.get("channel"))
                    except ValueError as exc:
                        raise ScenarioDataIntegrityError(
                            f"沪深港通文件 {path} 第 {line_no} 行 channel 非法：{row.get('channel')!r}",
                        ) from exc
                    try:
                        currency = Currency(row.get("currency"))
                    except ValueError as exc:
                        raise ScenarioDataIntegrityError(
                            f"沪深港通文件 {path} 第 {line_no} 行 currency 非法：{row.get('currency')!r}",
                        ) from exc

                    curr_key = (td, channel.value)
                    if prev_key is not None and curr_key <= prev_key:
                        raise ScenarioDataIntegrityError(
                            f"沪深港通文件 {path} 第 {line_no} 行键序非严格递增：{curr_key} <= {prev_key}",
                        )
                    prev_key = curr_key
                    if start_date is not None and td < start_date:
                        continue
                    if end_date is not None and td > end_date:
                        continue
                    if channels is not None and channel not in channels:
                        continue
                    result.append(
                        HsgtFlowRecordEntity(
                            trade_date=td,
                            channel=channel,
                            currency=currency,
                            buy_amount=parse_decimal_field(row.get("buy_amount"), field_name="buy_amount", allow_none=True),
                            sell_amount=parse_decimal_field(row.get("sell_amount"), field_name="sell_amount", allow_none=True),
                            total_turnover=parse_decimal_field(row.get("total_turnover"), field_name="total_turnover", allow_none=True),
                            net_buy_amount=parse_decimal_field(row.get("net_buy_amount"), field_name="net_buy_amount", allow_none=True),
                        ),
                    )
        except OSError as exc:
            if isinstance(exc, ScenarioDataIntegrityError):
                raise
            raise ScenarioDataIntegrityError(f"无法读取沪深港通文件 {path}：{exc}") from exc
        return result
