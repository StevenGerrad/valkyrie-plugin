"""定义场景知识库公司与上市证券总表的同步只读仓储接口。"""

from typing import Protocol

from scenario.common.index import CompanyIndex, SecurityIndex
from scenario.schema.entity.company_entity import CompanyEntity


class CompanyRepository(Protocol):
    """从 `data/scenario/companies.json` 同步只读查询已登记公司及旗下上市证券实体。"""

    def get_company(self, company: CompanyIndex) -> CompanyEntity | None:
        """按公司整数索引查询单家公司实体。

        :param company: 公司身份索引。
        :returns: 匹配的公司聚合根实体；登记总表尚未创建或目标 ID 未登记时返回 None。
        :raises ScenarioDataIntegrityError: 总表文件损坏、字段非法或物理目录名不符合受控命名规范。
        """
        ...

    def get_company_by_security(self, security: SecurityIndex) -> CompanyEntity | None:
        """按上市证券坐标反查所属公司实体。

        :param security: 上市证券身份索引。
        :returns: 挂牌该证券的公司聚合根实体；登记总表尚未创建或该证券未登记时返回 None。
        :raises ScenarioDataIntegrityError: 总表文件损坏、字段非法或同一证券重复归属多家公司。
        """
        ...

    def list_companies(self) -> list[CompanyEntity]:
        """按 `company_id` 升序读取工作区内全部已登记公司实体。

        :returns: 已登记公司实体列表；总表尚未创建或无记录时返回空列表。
        :raises ScenarioDataIntegrityError: 总表文件损坏或存在非法记录。
        """
        ...
