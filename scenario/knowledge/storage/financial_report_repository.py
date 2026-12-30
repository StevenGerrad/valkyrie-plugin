"""定义单市场交易所一手官方财报原件目录及本地 PDF 路径解析的同步只读仓储接口。"""

from pathlib import Path
from typing import Protocol

from scenario.common.index import ResolvedCompanyIndex, SecurityIndex
from scenario.schema.entity.financial_report_entity import FinancialReportCatalogEntity


class FinancialReportRepository(Protocol):
    """同步只读访问单个上市市场目录 `markets/<EXCHANGE>.<CODE>/financial_reports/` 下的财报目录与原件 PDF。"""

    def get_report_catalog(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
    ) -> FinancialReportCatalogEntity | None:
        """读取官方财报目录 `index.json`，并执行 `company_id`/`security_id` 锚点、倒序与因果时间锁校验。

        :param company: 经总表核验携带冻结目录名的公司身份索引。
        :param security: 目标上市证券身份索引。
        :returns: 官方财报原件目录聚合根；`index.json` 文件不存在时返回 None。
        :raises ScenarioDataIntegrityError: JSON 损坏、身份锚点错位、排序违规或存在 `published_at < period_end` 异常。
        """
        ...

    def resolve_report_pdf_path(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
        local_pdf: str,
    ) -> Path:
        """经受控路径边界校验解析单份财报原件 PDF 的绝对路径，并核验文件物理存在且具备 `%PDF` 文件头。

        :param company: 经总表核验携带冻结目录名的公司身份索引。
        :param security: 目标上市证券身份索引。
        :param local_pdf: 相对当前 `financial_reports/` 目录的本地 PDF 路径（如 `2022-04-30/2022-03-31_Q1.pdf`）。
        :returns: 校验通过的本地 PDF 文件绝对路径。
        :raises ScenarioDataIntegrityError: 路径越出受控目录、文件缺失、体积异常或缺少 `%PDF` 文件头。
        """
        ...
