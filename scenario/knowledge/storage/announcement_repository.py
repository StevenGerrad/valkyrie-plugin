"""定义单市场交易所一手其他法定公告目录及本地 PDF 路径解析的同步只读仓储接口。"""

from pathlib import Path
from typing import Protocol

from scenario.common.index import ResolvedCompanyIndex, SecurityIndex
from scenario.schema.entity.announcement_entity import AnnouncementCatalogEntity


class AnnouncementRepository(Protocol):
    """同步只读访问单个上市市场目录 `markets/<EXCHANGE>.<CODE>/announcements/` 下的法定公告目录与原件 PDF。"""

    def get_announcement_catalog(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
    ) -> AnnouncementCatalogEntity | None:
        """读取 `announcements/index.json`，并核验 `company_id`/`security_id` 锚点、`announcement_id` 唯一性与倒序约定。

        :param company: 经总表核验携带冻结目录名的公司身份索引。
        :param security: 目标上市证券身份索引。
        :returns: 法定公告目录聚合根；`index.json` 文件不存在时返回 None。
        :raises ScenarioDataIntegrityError: JSON 损坏、身份锚点错位、公告编号重复、直链为空或排序违规时抛出。
        """
        ...

    def resolve_announcement_pdf_path(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
        local_pdf: str,
    ) -> Path:
        """经受控路径校验解析单份公告原件 PDF 的绝对路径，并核验文件物理存在、`>= 1 KB` 且具备 `%PDF` 文件头。

        :param company: 经总表核验携带冻结目录名的公司身份索引。
        :param security: 目标上市证券身份索引。
        :param local_pdf: 相对当前 `announcements/` 目录的非空本地 PDF 路径。
        :returns: 校验通过的本地 PDF 文件绝对路径。
        :raises ScenarioDataIntegrityError: 路径越出受控目录、文件缺失、体积不足或非合法 `%PDF` 文件时抛出。
        """
        ...
