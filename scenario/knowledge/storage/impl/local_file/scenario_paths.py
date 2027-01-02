"""封装场景知识库本地文件受控路径解析与公共字段反序列化校验辅助函数。"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
from typing import Any

from core.file import contained_path
from scenario.common.errors import ScenarioDataIntegrityError
from scenario.common.index import MarketIndexIndex, ResolvedCompanyIndex, SecurityIndex

#: 受控公司物理目录名格式（`<4位零填充编号>_<slug>`，如 `0003_wan_ke_a`）。
COMPANY_DIR_PATTERN = re.compile(r"^\d{4}_[a-z0-9][a-z0-9_-]{0,127}$")


def validate_company_dir_name(dir_name: str) -> str:
    """校验公司物理目录名符合受控命名规范，拒绝非法字符或路径穿越。

    :param dir_name: 待校验的公司物理目录名。
    :returns: 校验通过的原目录名。
    :raises ScenarioDataIntegrityError: 目录名格式不合法时抛出。
    """
    if not isinstance(dir_name, str) or not COMPANY_DIR_PATTERN.fullmatch(dir_name):
        raise ScenarioDataIntegrityError(f"非法的公司物理目录名：{dir_name!r}")
    return dir_name


def companies_registry_path(scenario_root: Path) -> Path:
    """在受控场景根目录下解析 `companies.json` 路径。

    :param scenario_root: 已解析的 `data/scenario/` 根目录绝对路径。
    :returns: `companies.json` 受控绝对路径。
    :raises ScenarioDataIntegrityError: 路径越界或存在软链接重定向时抛出。
    """
    try:
        return contained_path(scenario_root, "companies.json")
    except ValueError as exc:
        raise ScenarioDataIntegrityError(f"公司总表路径非法：{exc}") from exc


def market_dir_path(
    scenario_root: Path,
    company: ResolvedCompanyIndex,
    security: SecurityIndex,
) -> Path:
    """解析单家公司下指定上市市场的受控目录路径 `companies/<dir_name>/markets/<EXCHANGE>.<CODE>`。

    :param scenario_root: 已解析的 `data/scenario/` 根目录绝对路径。
    :param company: 经总表核验携带冻结目录名的公司身份索引。
    :param security: 目标上市证券身份索引。
    :returns: 目标市场目录受控绝对路径。
    :raises ScenarioDataIntegrityError: 目录名非法、路径越界或存在软链接重定向时抛出。
    """
    dir_name = validate_company_dir_name(company.get_company_dir_name())
    security_id = security.get_security_coord().get_security_id()
    try:
        return contained_path(scenario_root, "companies", dir_name, "markets", security_id)
    except ValueError as exc:
        raise ScenarioDataIntegrityError(f"市场目录路径非法：{exc}") from exc


def indices_registry_path(scenario_root: Path) -> Path:
    """在受控场景根目录下解析 `market/indices.json` 路径。

    :param scenario_root: 已解析的 `data/scenario/` 根目录绝对路径。
    :returns: `market/indices.json` 受控绝对路径。
    :raises ScenarioDataIntegrityError: 路径越界或存在软链接重定向时抛出。
    """
    try:
        return contained_path(scenario_root, "market", "indices.json")
    except ValueError as exc:
        raise ScenarioDataIntegrityError(f"指数总表路径非法：{exc}") from exc


def index_dir_path(scenario_root: Path, index: MarketIndexIndex) -> Path:
    """解析单条宽基指数的受控目录路径 `market/indices/<INDEX_ID>`。

    :param scenario_root: 已解析的 `data/scenario/` 根目录绝对路径。
    :param index: 目标宽基指数身份索引。
    :returns: 指数目录受控绝对路径。
    :raises ScenarioDataIntegrityError: 路径越界或存在软链接重定向时抛出。
    """
    index_id = index.get_index_id()
    try:
        return contained_path(scenario_root, "market", "indices", index_id)
    except ValueError as exc:
        raise ScenarioDataIntegrityError(f"指数目录路径非法：{exc}") from exc


def market_flow_file_path(scenario_root: Path, filename: str) -> Path:
    """解析 `market/flows/<filename>` 受控文件路径。

    :param scenario_root: 已解析的 `data/scenario/` 根目录绝对路径。
    :param filename: 资金面文件名（如 `cn_margin_daily.jsonl`）。
    :returns: 资金面文件受控绝对路径。
    :raises ScenarioDataIntegrityError: 路径越界或存在软链接重定向时抛出。
    """
    try:
        return contained_path(scenario_root, "market", "flows", filename)
    except ValueError as exc:
        raise ScenarioDataIntegrityError(f"资金面文件路径非法：{exc}") from exc


def macro_file_path(scenario_root: Path, subdir: str, filename: str) -> Path:
    """解析 `macro/<subdir>/<filename>` 受控文件路径。

    :param scenario_root: 已解析的 `data/scenario/` 根目录绝对路径。
    :param subdir: 宏观子目录名（如 `rates` 或 `fx`）。
    :param filename: 宏观数据文件名。
    :returns: 宏观数据文件受控绝对路径。
    :raises ScenarioDataIntegrityError: 路径越界或存在软链接重定向时抛出。
    """
    try:
        return contained_path(scenario_root, "macro", subdir, filename)
    except ValueError as exc:
        raise ScenarioDataIntegrityError(f"宏观文件路径非法：{exc}") from exc


def parse_decimal_field(
    raw: Any,
    *,
    field_name: str,
    allow_none: bool = False,
) -> Decimal | None:
    """将持久化 JSON 中的十进制字符串严格解析为有限 `Decimal` 数值。

    :param raw: 原始字段值（须为规范十进制字符串）。
    :param field_name: 用于报错定位的字段名。
    :param allow_none: 为 True 且 `raw is None` 时返回 None。
    :returns: 有限 `Decimal` 数值或 None。
    :raises ScenarioDataIntegrityError: 字段缺失、类型非字符串或数值为 `NaN`/`Infinity` 时抛出。
    """
    if raw is None:
        if allow_none:
            return None
        raise ScenarioDataIntegrityError(f"必填数值字段 {field_name} 为空")
    if not isinstance(raw, str) or not raw.strip():
        raise ScenarioDataIntegrityError(
            f"数值字段 {field_name} 必须为非空十进制字符串，实际为：{raw!r}",
        )
    try:
        value = Decimal(raw.strip())
    except InvalidOperation as exc:
        raise ScenarioDataIntegrityError(
            f"数值字段 {field_name} 无法解析为 Decimal：{raw!r}",
        ) from exc
    if not value.is_finite():
        raise ScenarioDataIntegrityError(
            f"数值字段 {field_name} 不允许为 NaN 或 Infinity：{raw!r}",
        )
    return value


def parse_date_field(
    raw: Any,
    *,
    field_name: str,
    allow_none: bool = False,
) -> date | None:
    """将持久化 JSON 中的 `YYYY-MM-DD` 字符串严格解析为 `datetime.date`。

    :param raw: 原始字段值。
    :param field_name: 用于报错定位的字段名。
    :param allow_none: 为 True 且 `raw is None` 时返回 None。
    :returns: `date` 对象或 None。
    :raises ScenarioDataIntegrityError: 字段缺失或不符合 ISO 日期格式时抛出。
    """
    if raw is None:
        if allow_none:
            return None
        raise ScenarioDataIntegrityError(f"必填日期字段 {field_name} 为空")
    if not isinstance(raw, str):
        raise ScenarioDataIntegrityError(
            f"日期字段 {field_name} 必须为字符串，实际为：{raw!r}",
        )
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise ScenarioDataIntegrityError(
            f"日期字段 {field_name} 格式非法：{raw!r}",
        ) from exc


def parse_datetime_field(raw: Any, *, field_name: str) -> datetime:
    """将持久化 JSON 中的 ISO-8601 时间戳字符串解析为 `datetime`。

    :param raw: 原始时间戳字符串。
    :param field_name: 用于报错定位的字段名。
    :returns: 解析后的 `datetime` 对象。
    :raises ScenarioDataIntegrityError: 字段缺失或格式非法时抛出。
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ScenarioDataIntegrityError(
            f"时间戳字段 {field_name} 必须为非空字符串，实际为：{raw!r}",
        )
    try:
        return datetime.fromisoformat(raw.strip())
    except ValueError as exc:
        raise ScenarioDataIntegrityError(
            f"时间戳字段 {field_name} 格式非法：{raw!r}",
        ) from exc
