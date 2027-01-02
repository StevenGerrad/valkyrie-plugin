"""定义 scenario 模块各层定位已保存公司与上市证券的身份索引协议与坐标值对象。"""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
import re
from typing import Protocol

from scenario.common.enums import Exchange
from scenario.common.errors import MarketIndexNotFoundError, SecurityNotFoundError

__all__ = [
    "CompanyIndex",
    "MarketIndexId",
    "MarketIndexIndex",
    "ResolvedCompanyIndex",
    "SecurityCoord",
    "SecurityIndex",
]

_SECURITY_CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
_MARKET_INDEX_ID_PATTERN = re.compile(r"^[A-Z][A-Z0-9]{1,7}\.[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")


class CompanyIndex(Protocol):
    """提供已登记公司的稳定整数标识，供服务与仓储定位公司。"""

    @abstractmethod
    def get_company_index(self) -> int:
        """读取公司全局唯一整数标识。

        :returns: 正整数公司 ID。
        """
        ...


class ResolvedCompanyIndex(CompanyIndex, Protocol):
    """经公司总表核验后携带冻结物理目录名 `dir_name` 的公司身份索引协议。"""

    @abstractmethod
    def get_company_dir_name(self) -> str:
        """读取公司已冻结的本地物理目录名。

        :returns: 格式为 `<4位零填充编号>_<slug>` 的目录名（如 `0003_wan_ke_a`）。
        """
        ...


@dataclass(frozen=True, order=True)
class SecurityCoord:
    """跨行情、除权除息事件与官方财报目录唯一定位一只上市证券的坐标值对象。"""

    #: 标准交易所代码枚举。
    exchange: Exchange
    #: 保留交易所原始前导零的证券代码（如 `600900`、`000002`、`00700`）。
    code: str

    def __post_init__(self) -> None:
        """校验证券代码符合受控命名规范，防止空值或路径越界字符。

        :raises SecurityNotFoundError: 证券代码格式非法时抛出。
        """
        if not _SECURITY_CODE_PATTERN.fullmatch(self.code):
            raise SecurityNotFoundError(
                f"证券代码格式非法：{self.code!r}",
            )

    def get_security_coord(self) -> SecurityCoord:
        """返回自身证券坐标以直接满足 `SecurityIndex` 协议。

        :returns: 当前证券坐标值对象。
        """
        return self

    def get_security_id(self) -> str:
        """格式化为标准证券唯一标识字符串。

        :returns: `<EXCHANGE>.<CODE>` 格式字符串（如 `SSE.600900`）。
        """
        return f"{self.exchange.value}.{self.code}"

    @classmethod
    def parse(cls, security_id: str) -> SecurityCoord:
        """将标准证券唯一标识字符串解析为强类型坐标值对象。

        :param security_id: 标准证券标识（如 `SSE.600900` 或 `HKEX.00700`）。
        :returns: 解析校验后的证券坐标值对象。
        :raises SecurityNotFoundError: 字符串缺少分隔符、交易所枚举未知或代码格式非法时抛出。
        """
        raw = security_id.strip()
        parts = raw.split(".")
        if len(parts) != 2:
            raise SecurityNotFoundError(
                f"证券标识必须为 '<EXCHANGE>.<CODE>' 格式：{security_id!r}",
            )
        exchange_raw, code = parts
        try:
            exchange = Exchange(exchange_raw.upper())
        except ValueError as exc:
            raise SecurityNotFoundError(
                f"不支持的交易所枚举：{exchange_raw!r}（原始输入：{security_id!r}）",
            ) from exc
        return cls(exchange=exchange, code=code)


class SecurityIndex(Protocol):
    """提供单只上市证券全局唯一坐标的身份协议。"""

    @abstractmethod
    def get_security_coord(self) -> SecurityCoord:
        """读取上市证券全局唯一坐标。

        :returns: `(exchange, code)` 坐标值对象。
        """
        ...


@dataclass(frozen=True, order=True)
class MarketIndexId:
    """唯一定位一条宽基大盘指数的受控值对象（格式 `<PREFIX>.<CODE>`，如 `CSI.000300`、`HKEX.HSI`）。"""

    #: 规范宽基指数唯一标识字符串。
    value: str

    def __post_init__(self) -> None:
        """校验指数标识符合受控命名规范，防止空值或路径穿越字符。

        :raises MarketIndexNotFoundError: 指数标识格式非法时抛出。
        """
        if not isinstance(self.value, str) or not _MARKET_INDEX_ID_PATTERN.fullmatch(self.value):
            raise MarketIndexNotFoundError(
                f"宽基指数标识格式非法（须为 '<PREFIX>.<CODE>'）：{self.value!r}",
            )

    def get_index_id(self) -> str:
        """返回自身宽基指数唯一标识字符串以直接满足 `MarketIndexIndex` 协议。

        :returns: 规范宽基指数唯一标识字符串。
        """
        return self.value

    @classmethod
    def parse(cls, index_id: str) -> MarketIndexId:
        """将原始宽基指数标识字符串规范化并解析为值对象。

        :param index_id: 原始指数标识（如 `CSI.000300`、`US.SPX`）。
        :returns: 解析校验后的 `MarketIndexId` 值对象。
        :raises MarketIndexNotFoundError: 标识为空或格式非法时抛出。
        """
        if not isinstance(index_id, str):
            raise MarketIndexNotFoundError(f"宽基指数标识必须为字符串：{index_id!r}")
        cleaned = index_id.strip()
        parts = cleaned.split(".")
        if len(parts) != 2:
            raise MarketIndexNotFoundError(
                f"宽基指数标识必须为 '<PREFIX>.<CODE>' 格式：{index_id!r}",
            )
        normalized = f"{parts[0].upper()}.{parts[1]}"
        return cls(value=normalized)


class MarketIndexIndex(Protocol):
    """提供单条宽基大盘指数全局唯一标识的身份协议。"""

    @abstractmethod
    def get_index_id(self) -> str:
        """读取宽基大盘指数全局唯一标识（如 `CSI.000300`）。

        :returns: 规范宽基指数唯一标识字符串。
        """
        ...
