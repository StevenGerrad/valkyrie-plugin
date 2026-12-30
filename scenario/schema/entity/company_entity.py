"""定义场景知识库中的公司与上市证券不可变领域实体。"""

from __future__ import annotations

from dataclasses import dataclass

from scenario.common.enums import Currency
from scenario.common.index import SecurityCoord, SecurityIndex


@dataclass(frozen=True)
class SecurityEntity:
    """单家公司在特定交易所挂牌的上市证券领域实体，实现 `SecurityIndex`。"""

    #: 交易所与保留前导零证券代码的唯一坐标（唯一标识由 `coord.get_security_id()` 实时给出）。
    coord: SecurityCoord
    #: 交易所官方披露的发行人法定全称（如“中国长江电力股份有限公司”）。
    issuer_name: str
    #: 该上市市场的交易、派息与财报计价币种枚举。
    currency: Currency
    #: A 股巨潮资讯网官方内部机构编号，非 A 股或未登记时为空。
    cninfo_org_id: str | None = None
    #: 港交所披露易官方内部证券编号，非港股或未登记时为空。
    hkex_stock_id: str | None = None

    def get_security_coord(self) -> SecurityCoord:
        """读取上市证券全局唯一坐标。

        :returns: 证券坐标值对象。
        """
        return self.coord


@dataclass(frozen=True)
class CompanyEntity:
    """场景知识库中单家公司的聚合根实体，实现 `ResolvedCompanyIndex`。"""

    #: 场景知识库全局唯一的正整数公司 ID。
    company_id: int
    #: 落盘即冻结的本地物理目录名（格式 `<4位零填充编号>_<slug>`，如 `0003_wan_ke_a`）。
    dir_name: str
    #: 标准中文简称（如“万科A”）。
    canonical_name: str
    #: 常见别名、繁体名与英文名元组（如 `("万科企业", "萬科企業")`）。
    aliases: tuple[str, ...]
    #: 旗下按证券坐标去重登记的全部上市证券实体元组。
    securities: tuple[SecurityEntity, ...]

    def get_company_index(self) -> int:
        """读取公司全局唯一整数标识。

        :returns: 正整数公司 ID。
        """
        return self.company_id

    def get_company_dir_name(self) -> str:
        """读取公司已冻结的本地物理目录名。

        :returns: 物理目录名。
        """
        return self.dir_name

    def get_security(self, security: SecurityIndex) -> SecurityEntity | None:
        """按证券坐标定位该公司旗下的指定上市证券实体。

        :param security: 目标上市证券身份索引。
        :returns: 匹配的上市证券实体；该公司未挂牌该证券时返回 None。
        """
        target = security.get_security_coord()
        return next((item for item in self.securities if item.coord == target), None)
