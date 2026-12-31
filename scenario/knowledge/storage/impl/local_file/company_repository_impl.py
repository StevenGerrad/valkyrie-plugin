"""基于本地工作区 `data/scenario/companies.json` 的公司与上市证券总表只读仓储实现。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from core.file import read_json
from scenario.common.enums import (
    Currency,
    Exchange,
    ListingChangeReason,
    MarketSegment,
)
from scenario.common.errors import ScenarioDataIntegrityError, SecurityNotFoundError
from scenario.common.index import CompanyIndex, SecurityCoord, SecurityIndex
from scenario.knowledge.storage.impl.local_file.scenario_paths import (
    companies_registry_path,
    parse_date_field,
    validate_company_dir_name,
)
from scenario.schema.entity.company_entity import (
    CompanyEntity,
    ListingHistoryEntry,
    SecurityEntity,
)

logger = logging.getLogger("scenario.knowledge.storage.company")


class LocalCompanyRepository:
    """从工作区 `data/scenario/companies.json` 同步只读加载并校验公司与上市证券总表。"""

    def __init__(self, scenario_root: Path) -> None:
        """绑定本地场景知识库根目录（`workspace / "data" / "scenario"`）。

        :param scenario_root: 包含 `companies.json` 与 `companies/` 的目录路径。
        """
        #: 已解析的场景知识库根目录绝对路径。
        self._scenario_root = scenario_root.resolve()

    @staticmethod
    def _parse_security(raw: Any, *, company_id: int) -> SecurityEntity:
        """校验单条上市证券字典并构造 `SecurityEntity`。

        :param raw: `securities[]` 中的单条原始对象。
        :param company_id: 所属公司 ID（用于错误日志定位）。
        :returns: 校验通过的上市证券实体。
        :raises ScenarioDataIntegrityError: 证券字段缺失、枚举非法或 `security_id` 与 `(exchange, code)` 不一致。
        """
        if not isinstance(raw, dict):
            raise ScenarioDataIntegrityError(
                f"公司 {company_id} 存在非字典类型的证券记录：{raw!r}",
            )
        raw_exchange = raw.get("exchange")
        raw_code = raw.get("code")
        raw_sec_id = raw.get("security_id")
        if not isinstance(raw_exchange, str) or not isinstance(raw_code, str):
            raise ScenarioDataIntegrityError(
                f"公司 {company_id} 证券记录缺少有效 exchange/code：{raw!r}",
            )
        try:
            exchange = Exchange(raw_exchange)
            coord = SecurityCoord(exchange=exchange, code=raw_code)
        except (ValueError, SecurityNotFoundError) as exc:
            raise ScenarioDataIntegrityError(
                f"公司 {company_id} 证券坐标非法：{raw!r}",
            ) from exc

        if raw_sec_id != coord.get_security_id():
            raise ScenarioDataIntegrityError(
                f"公司 {company_id} 证券锚点不一致：security_id={raw_sec_id!r} vs {coord.get_security_id()!r}",
            )

        issuer_name = raw.get("issuer_name")
        if not isinstance(issuer_name, str) or not issuer_name.strip():
            raise ScenarioDataIntegrityError(
                f"证券 {coord.get_security_id()} 缺少有效 issuer_name",
            )
        raw_currency = raw.get("currency")
        try:
            currency = Currency(raw_currency)
        except ValueError as exc:
            raise ScenarioDataIntegrityError(
                f"证券 {coord.get_security_id()} 币种枚举非法：{raw_currency!r}",
            ) from exc

        cninfo_org_id = raw.get("cninfo_org_id")
        if cninfo_org_id is not None and not isinstance(cninfo_org_id, str):
            raise ScenarioDataIntegrityError(
                f"证券 {coord.get_security_id()} cninfo_org_id 必须为字符串或空",
            )
        hkex_stock_id = raw.get("hkex_stock_id")
        if hkex_stock_id is not None and not isinstance(hkex_stock_id, str):
            raise ScenarioDataIntegrityError(
                f"证券 {coord.get_security_id()} hkex_stock_id 必须为字符串或空",
            )

        raw_segment = raw.get("market_segment")
        market_segment: MarketSegment | None = None
        if raw_segment is not None:
            if not isinstance(raw_segment, str):
                raise ScenarioDataIntegrityError(
                    f"证券 {coord.get_security_id()} market_segment 必须为字符串或空",
                )
            try:
                market_segment = MarketSegment(raw_segment)
            except ValueError as exc:
                raise ScenarioDataIntegrityError(
                    f"证券 {coord.get_security_id()} market_segment 枚举非法：{raw_segment!r}",
                ) from exc

        predecessor_id = raw.get("predecessor_security_id")
        if predecessor_id is not None:
            if not isinstance(predecessor_id, str):
                raise ScenarioDataIntegrityError(
                    f"证券 {coord.get_security_id()} predecessor_security_id 必须为字符串或空",
                )
            try:
                SecurityCoord.parse(predecessor_id)
            except SecurityNotFoundError as exc:
                raise ScenarioDataIntegrityError(
                    f"证券 {coord.get_security_id()} predecessor_security_id 格式非法：{predecessor_id!r}",
                ) from exc

        successor_id = raw.get("successor_security_id")
        if successor_id is not None:
            if not isinstance(successor_id, str):
                raise ScenarioDataIntegrityError(
                    f"证券 {coord.get_security_id()} successor_security_id 必须为字符串或空",
                )
            try:
                SecurityCoord.parse(successor_id)
            except SecurityNotFoundError as exc:
                raise ScenarioDataIntegrityError(
                    f"证券 {coord.get_security_id()} successor_security_id 格式非法：{successor_id!r}",
                ) from exc

        raw_history = raw.get("listing_history", [])
        if not isinstance(raw_history, list):
            raise ScenarioDataIntegrityError(
                f"证券 {coord.get_security_id()} listing_history 必须为列表",
            )
        history_entries: list[ListingHistoryEntry] = []
        for idx, item in enumerate(raw_history):
            if not isinstance(item, dict):
                raise ScenarioDataIntegrityError(
                    f"证券 {coord.get_security_id()} listing_history[{idx}] 必须为 JSON 对象",
                )
            h_ex_raw = item.get("exchange", coord.exchange.value)
            h_code_raw = item.get("code", coord.code)
            try:
                h_coord = SecurityCoord(exchange=Exchange(h_ex_raw), code=str(h_code_raw))
            except (ValueError, SecurityNotFoundError) as exc:
                raise ScenarioDataIntegrityError(
                    f"证券 {coord.get_security_id()} listing_history[{idx}] 证券坐标非法：{item!r}",
                ) from exc
            h_short_name = item.get("short_name")
            if not isinstance(h_short_name, str) or not h_short_name.strip():
                raise ScenarioDataIntegrityError(
                    f"证券 {coord.get_security_id()} listing_history[{idx}] 缺少有效 short_name",
                )
            h_seg_raw = item.get("segment")
            h_seg: MarketSegment | None = None
            if h_seg_raw is not None:
                try:
                    h_seg = MarketSegment(str(h_seg_raw))
                except ValueError as exc:
                    raise ScenarioDataIntegrityError(
                        f"证券 {coord.get_security_id()} listing_history[{idx}] segment 非法：{h_seg_raw!r}",
                    ) from exc
            eff_from = parse_date_field(
                item.get("effective_from"),
                field_name="effective_from",
                allow_none=True,
            )
            eff_to = parse_date_field(
                item.get("effective_to"),
                field_name="effective_to",
                allow_none=True,
            )
            if eff_from is not None and eff_to is not None and eff_from > eff_to:
                raise ScenarioDataIntegrityError(
                    f"证券 {coord.get_security_id()} listing_history[{idx}] 日期区间非法：{eff_from} > {eff_to}",
                )
            h_reason_raw = item.get("change_reason")
            h_reason: ListingChangeReason | None = None
            if h_reason_raw is not None:
                try:
                    h_reason = ListingChangeReason(str(h_reason_raw))
                except ValueError as exc:
                    raise ScenarioDataIntegrityError(
                        f"证券 {coord.get_security_id()} listing_history[{idx}] change_reason 非法：{h_reason_raw!r}",
                    ) from exc
            history_entries.append(
                ListingHistoryEntry(
                    coord=h_coord,
                    short_name=h_short_name.strip(),
                    segment=h_seg,
                    effective_from=eff_from,
                    effective_to=eff_to,
                    change_reason=h_reason,
                ),
            )

        return SecurityEntity(
            coord=coord,
            issuer_name=issuer_name.strip(),
            currency=currency,
            cninfo_org_id=cninfo_org_id,
            hkex_stock_id=hkex_stock_id,
            market_segment=market_segment,
            listing_history=tuple(history_entries),
            predecessor_security_id=predecessor_id,
            successor_security_id=successor_id,
        )

    @classmethod
    def _parse_company(cls, key_str: str, raw: Any) -> CompanyEntity:
        """校验单家公司记录并构造 `CompanyEntity`。

        :param key_str: `records` 映射中的字符串主键。
        :param raw: `records[key_str]` 原始字典。
        :returns: 校验通过的公司聚合根实体。
        :raises ScenarioDataIntegrityError: 主键错位、目录名非法或存在重复挂牌证券。
        """
        if not key_str.isdigit() or int(key_str) <= 0:
            raise ScenarioDataIntegrityError(f"非法的公司总表主键：{key_str!r}")
        company_id = int(key_str)
        if not isinstance(raw, dict):
            raise ScenarioDataIntegrityError(f"公司 {company_id} 记录必须为 JSON 对象")
        if raw.get("company_id") != company_id:
            raise ScenarioDataIntegrityError(
                f"公司总表主键 {company_id} 与记录内 company_id={raw.get('company_id')!r} 不一致",
            )
        dir_name = validate_company_dir_name(raw.get("dir_name"))
        canonical_name = raw.get("canonical_name")
        if not isinstance(canonical_name, str) or not canonical_name.strip():
            raise ScenarioDataIntegrityError(f"公司 {company_id} 缺少有效 canonical_name")

        raw_aliases = raw.get("aliases", [])
        if not isinstance(raw_aliases, list) or any(not isinstance(a, str) for a in raw_aliases):
            raise ScenarioDataIntegrityError(f"公司 {company_id} aliases 必须为字符串列表")

        raw_securities = raw.get("securities")
        if not isinstance(raw_securities, list):
            raise ScenarioDataIntegrityError(f"公司 {company_id} securities 必须为列表")
        securities: list[SecurityEntity] = []
        seen_coords: set[SecurityCoord] = set()
        for item in raw_securities:
            sec = cls._parse_security(item, company_id=company_id)
            if sec.coord in seen_coords:
                raise ScenarioDataIntegrityError(
                    f"公司 {company_id} 下重复登记证券：{sec.coord.get_security_id()}",
                )
            seen_coords.add(sec.coord)
            securities.append(sec)

        return CompanyEntity(
            company_id=company_id,
            dir_name=dir_name,
            canonical_name=canonical_name.strip(),
            aliases=tuple(raw_aliases),
            securities=tuple(securities),
        )

    def _load_all_companies(self) -> list[CompanyEntity]:
        """读取并全量校验 `companies.json`，核查跨公司证券归属唯一性。

        :returns: 按 `company_id` 升序排列的全部公司实体列表；总表文件不存在时返回空列表。
        :raises ScenarioDataIntegrityError: JSON 损坏、版本不支持或同一证券重复归属多家公司。
        """
        registry = companies_registry_path(self._scenario_root)
        if not registry.exists():
            return []
        try:
            payload = read_json(registry)
        except (ValueError, OSError) as exc:
            logger.error("读取公司总表失败 path=%s err=%s", registry, exc)
            raise ScenarioDataIntegrityError(f"无法解析公司总表 {registry}：{exc}") from exc

        if not isinstance(payload, dict) or payload.get("schema_version") != 1:
            raise ScenarioDataIntegrityError(
                f"公司总表 schema_version 不支持：{payload.get('schema_version') if isinstance(payload, dict) else type(payload)}",
            )
        records = payload.get("records")
        if not isinstance(records, dict):
            raise ScenarioDataIntegrityError("公司总表缺少有效的 records 字典")

        companies: list[CompanyEntity] = []
        global_sec_owner: dict[SecurityCoord, int] = {}
        for key_str, raw in records.items():
            company = self._parse_company(key_str, raw)
            for sec in company.securities:
                prev_owner = global_sec_owner.get(sec.coord)
                if prev_owner is not None:
                    raise ScenarioDataIntegrityError(
                        f"证券 {sec.coord.get_security_id()} 同时归属公司 {prev_owner} 与 {company.company_id}",
                    )
                global_sec_owner[sec.coord] = company.company_id
            companies.append(company)

        companies.sort(key=lambda item: item.company_id)
        return companies

    def get_company(self, company: CompanyIndex) -> CompanyEntity | None:
        """按公司整数索引查询单家公司实体。

        :param company: 公司身份索引。
        :returns: 匹配的公司实体；未登记或总表不存在时返回 None。
        :raises ScenarioDataIntegrityError: 总表文件损坏或存在非法记录。
        """
        target_id = company.get_company_index()
        if target_id <= 0:
            return None
        for entity in self._load_all_companies():
            if entity.company_id == target_id:
                return entity
        return None

    def get_company_by_security(self, security: SecurityIndex) -> CompanyEntity | None:
        """按上市证券坐标反查所属公司实体。

        :param security: 上市证券身份索引。
        :returns: 匹配的公司实体；未登记或总表不存在时返回 None。
        :raises ScenarioDataIntegrityError: 总表文件损坏或同一证券重复归属多家公司。
        """
        target_coord = security.get_security_coord()
        for entity in self._load_all_companies():
            if entity.get_security(target_coord) is not None:
                return entity
        return None

    def list_companies(self) -> list[CompanyEntity]:
        """按 `company_id` 升序返回全部已登记公司实体。

        :returns: 已登记公司实体列表。
        :raises ScenarioDataIntegrityError: 总表文件损坏或存在非法记录。
        """
        return self._load_all_companies()
