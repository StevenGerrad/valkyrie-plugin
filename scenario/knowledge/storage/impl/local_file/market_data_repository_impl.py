"""基于本地文件系统的单市场不复权日线股价与标准除权除息事件只读仓储实现。"""

from __future__ import annotations

from datetime import date
import json
import logging
from pathlib import Path
from typing import Any

from core.file import contained_path, read_json
from scenario.common.enums import CorporateActionType, Currency
from scenario.common.errors import ScenarioDataIntegrityError
from scenario.common.index import ResolvedCompanyIndex, SecurityIndex
from scenario.knowledge.storage.impl.local_file.scenario_paths import (
    market_dir_path,
    parse_date_field,
    parse_datetime_field,
    parse_decimal_field,
)
from scenario.schema.entity.corporate_action_entity import (
    CorporateActionEntity,
    CorporateActionScheduleEntity,
)
from scenario.schema.entity.market_price_entity import MarketPriceBarEntity
from scenario.schema.entity.share_capital_entity import (
    ShareCapitalRecordEntity,
    ShareCapitalScheduleEntity,
)

logger = logging.getLogger("scenario.knowledge.storage.market_data")


class LocalMarketDataRepository:
    """从 `markets/<EXCHANGE>.<CODE>/` 同步只读加载日线 JSONL 与 ISO 20022 除权事件 JSON。"""

    def __init__(self, scenario_root: Path) -> None:
        """绑定本地场景知识库根目录（`workspace / "data" / "scenario"`）。

        :param scenario_root: 场景知识库根目录路径。
        """
        #: 已解析的场景知识库根目录绝对路径。
        self._scenario_root = scenario_root.resolve()

    @staticmethod
    def _parse_daily_bar_line(raw_line: str, *, line_no: int, path: Path) -> MarketPriceBarEntity:
        """解析并校验单行 `daily_bars.jsonl` 记录。

        :param raw_line: 非空 JSON 行文本。
        :param line_no: 1 基行号（用于精确定位损坏行）。
        :param path: 当前日线文件路径。
        :returns: 校验通过的单日不复权行情实体。
        :raises ScenarioDataIntegrityError: JSON 解析失败或必填字段缺失/非法时抛出。
        """
        try:
            row = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            raise ScenarioDataIntegrityError(
                f"日线文件 {path} 第 {line_no} 行 JSON 损坏：{exc}",
            ) from exc
        if not isinstance(row, dict):
            raise ScenarioDataIntegrityError(
                f"日线文件 {path} 第 {line_no} 行必须为 JSON 对象",
            )

        trade_date = parse_date_field(row.get("trade_date"), field_name="trade_date")
        open_p = parse_decimal_field(row.get("open"), field_name="open")
        high_p = parse_decimal_field(row.get("high"), field_name="high")
        low_p = parse_decimal_field(row.get("low"), field_name="low")
        close_p = parse_decimal_field(row.get("close"), field_name="close")
        volume = parse_decimal_field(row.get("volume"), field_name="volume")
        amount = parse_decimal_field(row.get("amount"), field_name="amount", allow_none=True)
        assert trade_date is not None
        assert open_p is not None and high_p is not None and low_p is not None and close_p is not None
        assert volume is not None

        return MarketPriceBarEntity(
            trade_date=trade_date,
            open=open_p,
            high=high_p,
            low=low_p,
            close=close_p,
            volume=volume,
            amount=amount,
        )

    def list_daily_bars(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[MarketPriceBarEntity]:
        """流式读取并全量校验不复权日线 JSONL，按起止日期区间返回升序实体列表。

        :param company: 经总表核验携带冻结目录名的公司身份索引。
        :param security: 目标上市证券身份索引。
        :param start_date: 可选起始交易日（含当天）。
        :param end_date: 可选截止交易日（含当天）。
        :returns: 按 `trade_date` 严格递增排列的日线实体列表；日线文件不存在时返回空列表。
        :raises ScenarioDataIntegrityError: JSONL 损坏、数值非法或 `trade_date` 非严格递增时抛出。
        """
        market_dir = market_dir_path(self._scenario_root, company, security)
        try:
            bars_path = contained_path(market_dir, "daily_bars.jsonl")
        except ValueError as exc:
            raise ScenarioDataIntegrityError(f"日线文件路径非法：{exc}") from exc
        if not bars_path.exists():
            return []

        result: list[MarketPriceBarEntity] = []
        prev_date: date | None = None
        try:
            with bars_path.open("r", encoding="utf-8-sig") as stream:
                for line_no, raw_line in enumerate(stream, 1):
                    text = raw_line.strip()
                    if not text:
                        continue
                    bar = self._parse_daily_bar_line(text, line_no=line_no, path=bars_path)
                    if prev_date is not None and bar.trade_date <= prev_date:
                        raise ScenarioDataIntegrityError(
                            f"日线文件 {bars_path} 第 {line_no} 行日期非严格递增："
                            f"{bar.trade_date} <= {prev_date}",
                        )
                    prev_date = bar.trade_date
                    if start_date is not None and bar.trade_date < start_date:
                        continue
                    if end_date is not None and bar.trade_date > end_date:
                        continue
                    result.append(bar)
        except OSError as exc:
            if isinstance(exc, ScenarioDataIntegrityError):
                raise
            logger.error("读取日线文件失败 path=%s err=%s", bars_path, exc)
            raise ScenarioDataIntegrityError(f"无法读取日线文件 {bars_path}：{exc}") from exc

        logger.debug(
            "list_daily_bars security_id=%s matched=%d",
            security.get_security_coord().get_security_id(),
            len(result),
        )
        return result

    @staticmethod
    def _parse_corporate_action(raw: Any, *, idx: int, path: Path) -> CorporateActionEntity:
        """校验单条 ISO 20022 除权除息事件记录并构造领域实体。

        :param raw: `events[]` 单条原始字典。
        :param idx: 0 基事件索引。
        :param path: 当前除权文件路径。
        :returns: 校验通过的除权除息事件实体。
        :raises ScenarioDataIntegrityError: 事件枚举非法或缺少对应类型必填数值字段时抛出。
        """
        if not isinstance(raw, dict):
            raise ScenarioDataIntegrityError(
                f"除权文件 {path} 第 {idx} 条事件必须为 JSON 对象",
            )
        raw_type = raw.get("event_type")
        try:
            event_type = CorporateActionType(raw_type)
        except ValueError as exc:
            raise ScenarioDataIntegrityError(
                f"除权文件 {path} 第 {idx} 条事件类型非法：{raw_type!r}",
            ) from exc

        ex_date = parse_date_field(raw.get("ex_date"), field_name="ex_date")
        assert ex_date is not None
        record_date = parse_date_field(raw.get("record_date"), field_name="record_date", allow_none=True)
        pay_date = parse_date_field(raw.get("pay_date"), field_name="pay_date", allow_none=True)
        announced_at = parse_date_field(raw.get("announced_at"), field_name="announced_at", allow_none=True)
        cash_amount = parse_decimal_field(raw.get("cash_amount"), field_name="cash_amount", allow_none=True)
        split_from = parse_decimal_field(raw.get("split_from"), field_name="split_from", allow_none=True)
        split_to = parse_decimal_field(raw.get("split_to"), field_name="split_to", allow_none=True)
        rights_price = parse_decimal_field(raw.get("rights_price"), field_name="rights_price", allow_none=True)

        # 按 ISO 20022 事件类别执行条件必填字段校验
        if event_type in (CorporateActionType.CASH_DIVIDEND, CorporateActionType.SPIN_OFF):
            if cash_amount is None:
                raise ScenarioDataIntegrityError(
                    f"除权文件 {path} 第 {idx} 条 {event_type.value} 事件缺少 cash_amount",
                )
        elif event_type in (CorporateActionType.STOCK_DIVIDEND, CorporateActionType.SPLIT):
            if split_from is None or split_to is None:
                raise ScenarioDataIntegrityError(
                    f"除权文件 {path} 第 {idx} 条 {event_type.value} 事件缺少 split_from/split_to",
                )
        elif event_type is CorporateActionType.RIGHTS_ISSUE:
            if split_from is None or split_to is None or rights_price is None:
                raise ScenarioDataIntegrityError(
                    f"除权文件 {path} 第 {idx} 条配股事件缺少 split_from/split_to/rights_price",
                )

        description = raw.get("description")
        if description is not None and not isinstance(description, str):
            raise ScenarioDataIntegrityError(
                f"除权文件 {path} 第 {idx} 条 description 必须为字符串或空",
            )
        source = raw.get("source")
        if not isinstance(source, str) or not source.strip():
            raise ScenarioDataIntegrityError(
                f"除权文件 {path} 第 {idx} 条缺少有效 source 溯源字段",
            )

        return CorporateActionEntity(
            event_type=event_type,
            ex_date=ex_date,
            record_date=record_date,
            pay_date=pay_date,
            announced_at=announced_at,
            cash_amount=cash_amount,
            split_from=split_from,
            split_to=split_to,
            rights_price=rights_price,
            description=description,
            source=source.strip(),
        )

    def get_corporate_actions(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
    ) -> CorporateActionScheduleEntity | None:
        """读取并核验单只上市证券的全历史标准除权除息事件集合。

        :param company: 经总表核验携带冻结目录名的公司身份索引。
        :param security: 目标上市证券身份索引。
        :returns: 除权事件集合聚合根；`corporate_actions.json` 不存在时返回 None。
        :raises ScenarioDataIntegrityError: JSON 损坏、`security_id` 锚点错位或事件乱序/非法时抛出。
        """
        market_dir = market_dir_path(self._scenario_root, company, security)
        try:
            ca_path = contained_path(market_dir, "corporate_actions.json")
        except ValueError as exc:
            raise ScenarioDataIntegrityError(f"除权文件路径非法：{exc}") from exc
        if not ca_path.exists():
            return None

        try:
            payload = read_json(ca_path)
        except (ValueError, OSError) as exc:
            logger.error("读取除权文件失败 path=%s err=%s", ca_path, exc)
            raise ScenarioDataIntegrityError(f"无法解析除权文件 {ca_path}：{exc}") from exc

        expected_coord = security.get_security_coord()
        if not isinstance(payload, dict) or payload.get("schema_version") != 1:
            raise ScenarioDataIntegrityError(f"除权文件 {ca_path} schema_version 不支持")
        if payload.get("security_id") != expected_coord.get_security_id():
            raise ScenarioDataIntegrityError(
                f"除权文件 {ca_path} security_id 锚点错位："
                f"文件内 {payload.get('security_id')!r} vs 目录 {expected_coord.get_security_id()!r}",
            )

        try:
            currency = Currency(payload.get("currency"))
        except ValueError as exc:
            raise ScenarioDataIntegrityError(
                f"除权文件 {ca_path} currency 非法：{payload.get('currency')!r}",
            ) from exc
        updated_at = parse_datetime_field(payload.get("updated_at"), field_name="updated_at")
        raw_events = payload.get("events")
        if not isinstance(raw_events, list):
            raise ScenarioDataIntegrityError(f"除权文件 {ca_path} events 必须为列表")

        events: list[CorporateActionEntity] = []
        prev_ex_date: date | None = None
        for idx, item in enumerate(raw_events):
            event = self._parse_corporate_action(item, idx=idx, path=ca_path)
            if prev_ex_date is not None and event.ex_date < prev_ex_date:
                raise ScenarioDataIntegrityError(
                    f"除权文件 {ca_path} 第 {idx} 条事件 ex_date 逆序："
                    f"{event.ex_date} < {prev_ex_date}",
                )
            prev_ex_date = event.ex_date
            events.append(event)

        return CorporateActionScheduleEntity(
            coord=expected_coord,
            currency=currency,
            updated_at=updated_at,
            events=tuple(events),
        )

    @staticmethod
    def _parse_share_capital_record(raw: Any, *, idx: int, path: Path) -> ShareCapitalRecordEntity:
        """校验单条股本结构变动记录并构造领域实体。

        :param raw: `records[]` 单条原始字典。
        :param idx: 0 基记录索引。
        :param path: 当前股本变动表文件路径。
        :returns: 校验通过的股本变动记录实体。
        :raises ScenarioDataIntegrityError: 必填字段缺失、数值非法或类型错误时抛出。
        """
        if not isinstance(raw, dict):
            raise ScenarioDataIntegrityError(
                f"股本文件 {path} 第 {idx} 条记录必须为 JSON 对象",
            )
        effective_date = parse_date_field(raw.get("effective_date"), field_name="effective_date")
        assert effective_date is not None
        announced_at = parse_date_field(raw.get("announced_at"), field_name="announced_at", allow_none=True)
        total_shares = parse_decimal_field(raw.get("total_shares"), field_name="total_shares")
        float_shares = parse_decimal_field(raw.get("float_shares"), field_name="float_shares")
        restricted_shares = parse_decimal_field(
            raw.get("restricted_shares"),
            field_name="restricted_shares",
            allow_none=True,
        )
        assert total_shares is not None and float_shares is not None

        change_reason = raw.get("change_reason")
        if change_reason is not None and not isinstance(change_reason, str):
            raise ScenarioDataIntegrityError(
                f"股本文件 {path} 第 {idx} 条 change_reason 必须为字符串或空",
            )
        source = raw.get("source")
        if not isinstance(source, str) or not source.strip():
            raise ScenarioDataIntegrityError(
                f"股本文件 {path} 第 {idx} 条缺少有效 source 溯源字段",
            )

        return ShareCapitalRecordEntity(
            effective_date=effective_date,
            announced_at=announced_at,
            total_shares=total_shares,
            float_shares=float_shares,
            restricted_shares=restricted_shares,
            change_reason=change_reason,
            source=source.strip(),
        )

    def get_share_capital(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
    ) -> ShareCapitalScheduleEntity | None:
        """读取并核验单只上市证券的全历史股本结构变动表。

        :param company: 经总表核验携带冻结目录名的公司身份索引。
        :param security: 目标上市证券身份索引。
        :returns: 股本变动表聚合根实体；`share_capital.json` 不存在时返回 None。
        :raises ScenarioDataIntegrityError: JSON 损坏、`security_id` 锚点错位、日期非严格递增或字段非法时抛出。
        """
        market_dir = market_dir_path(self._scenario_root, company, security)
        try:
            cap_path = contained_path(market_dir, "share_capital.json")
        except ValueError as exc:
            raise ScenarioDataIntegrityError(f"股本文件路径非法：{exc}") from exc
        if not cap_path.exists():
            return None

        try:
            payload = read_json(cap_path)
        except (ValueError, OSError) as exc:
            logger.error("读取股本文件失败 path=%s err=%s", cap_path, exc)
            raise ScenarioDataIntegrityError(f"无法解析股本文件 {cap_path}：{exc}") from exc

        expected_coord = security.get_security_coord()
        if not isinstance(payload, dict) or payload.get("schema_version") != 1:
            raise ScenarioDataIntegrityError(f"股本文件 {cap_path} schema_version 不支持")
        if payload.get("security_id") != expected_coord.get_security_id():
            raise ScenarioDataIntegrityError(
                f"股本文件 {cap_path} security_id 锚点错位："
                f"文件内 {payload.get('security_id')!r} vs 目录 {expected_coord.get_security_id()!r}",
            )
        updated_at = parse_datetime_field(payload.get("updated_at"), field_name="updated_at")
        raw_records = payload.get("records")
        if not isinstance(raw_records, list):
            raise ScenarioDataIntegrityError(f"股本文件 {cap_path} records 必须为列表")

        records: list[ShareCapitalRecordEntity] = []
        prev_date: date | None = None
        for idx, item in enumerate(raw_records):
            rec = self._parse_share_capital_record(item, idx=idx, path=cap_path)
            if prev_date is not None and rec.effective_date <= prev_date:
                raise ScenarioDataIntegrityError(
                    f"股本文件 {cap_path} 第 {idx} 条记录 effective_date 非严格递增："
                    f"{rec.effective_date} <= {prev_date}",
                )
            prev_date = rec.effective_date
            records.append(rec)

        return ShareCapitalScheduleEntity(
            coord=expected_coord,
            updated_at=updated_at,
            records=tuple(records),
        )
