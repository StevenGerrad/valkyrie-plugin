"""基于本地文件系统的单市场交易所一手官方财报原件目录与 PDF 校验只读仓储实现。"""

from __future__ import annotations

from datetime import date
import logging
from pathlib import Path
from typing import Any

from core.file import contained_path, read_json
from scenario.common.enums import ReportType
from scenario.common.errors import ScenarioDataIntegrityError
from scenario.common.index import ResolvedCompanyIndex, SecurityIndex
from scenario.knowledge.storage.impl.local_file.scenario_paths import (
    market_dir_path,
    parse_date_field,
    parse_datetime_field,
)
from scenario.schema.entity.financial_report_entity import (
    FinancialReportCatalogEntity,
    FinancialReportFilingEntity,
)

logger = logging.getLogger("scenario.knowledge.storage.financial_report")

_MIN_PDF_BYTES = 1024
_PDF_MAGIC = b"%PDF"


class LocalFinancialReportRepository:
    """从 `markets/<EXCHANGE>.<CODE>/financial_reports/` 同步只读加载官方财报目录并校验 PDF 原件。"""

    def __init__(self, scenario_root: Path) -> None:
        """绑定本地场景知识库根目录（`workspace / "data" / "scenario"`）。

        :param scenario_root: 场景知识库根目录路径。
        """
        #: 已解析的场景知识库根目录绝对路径。
        self._scenario_root = scenario_root.resolve()

    @staticmethod
    def _parse_filing(raw: Any, *, idx: int, path: Path) -> FinancialReportFilingEntity:
        """校验单条财报原件登记记录并强制检查 `published_at >= period_end` 因果约束。

        :param raw: `reports[]` 中的单条原始对象。
        :param idx: 0 基记录索引。
        :param path: 当前 `index.json` 路径。
        :returns: 校验通过的财报原件条目实体。
        :raises ScenarioDataIntegrityError: 字段缺失、枚举非法或发布日早于报告期截止日时抛出。
        """
        if not isinstance(raw, dict):
            raise ScenarioDataIntegrityError(
                f"财报索引 {path} 第 {idx} 条记录必须为 JSON 对象",
            )
        published_at = parse_date_field(raw.get("published_at"), field_name="published_at")
        period_end = parse_date_field(raw.get("period_end"), field_name="period_end")
        assert published_at is not None and period_end is not None

        if published_at < period_end:
            raise ScenarioDataIntegrityError(
                f"财报索引 {path} 第 {idx} 条因果时间锁违规："
                f"published_at ({published_at}) < period_end ({period_end})",
            )

        published_datetime = raw.get("published_datetime")
        if published_datetime is not None and not isinstance(published_datetime, str):
            raise ScenarioDataIntegrityError(
                f"财报索引 {path} 第 {idx} 条 published_datetime 必须为字符串或空",
            )

        raw_type = raw.get("report_type")
        try:
            report_type = ReportType(raw_type)
        except ValueError as exc:
            raise ScenarioDataIntegrityError(
                f"财报索引 {path} 第 {idx} 条 report_type 非法：{raw_type!r}",
            ) from exc

        for key in ("title", "source", "source_url", "local_pdf"):
            val = raw.get(key)
            if not isinstance(val, str) or not val.strip():
                raise ScenarioDataIntegrityError(
                    f"财报索引 {path} 第 {idx} 条缺少有效字符串字段 {key}",
                )

        return FinancialReportFilingEntity(
            published_at=published_at,
            published_datetime=published_datetime,
            period_end=period_end,
            report_type=report_type,
            title=raw["title"].strip(),
            source=raw["source"].strip(),
            source_url=raw["source_url"].strip(),
            local_pdf=raw["local_pdf"].strip(),
        )

    def get_report_catalog(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
    ) -> FinancialReportCatalogEntity | None:
        """读取并核验 `financial_reports/index.json` 的身份锚点、倒序约定与因果时间锁。

        :param company: 经总表核验携带冻结目录名的公司身份索引。
        :param security: 目标上市证券身份索引。
        :returns: 官方财报目录聚合根；索引文件不存在时返回 None。
        :raises ScenarioDataIntegrityError: JSON 损坏、锚点错位、排序违规或存在未来报告期异常时抛出。
        """
        market_dir = market_dir_path(self._scenario_root, company, security)
        try:
            index_path = contained_path(market_dir, "financial_reports", "index.json")
        except ValueError as exc:
            raise ScenarioDataIntegrityError(f"财报索引路径非法：{exc}") from exc
        if not index_path.exists():
            return None

        try:
            payload = read_json(index_path)
        except (ValueError, OSError) as exc:
            logger.error("读取财报索引失败 path=%s err=%s", index_path, exc)
            raise ScenarioDataIntegrityError(f"无法解析财报索引 {index_path}：{exc}") from exc

        expected_company_id = company.get_company_index()
        expected_coord = security.get_security_coord()
        if not isinstance(payload, dict) or payload.get("schema_version") != 1:
            raise ScenarioDataIntegrityError(f"财报索引 {index_path} schema_version 不支持")
        if payload.get("company_id") != expected_company_id:
            raise ScenarioDataIntegrityError(
                f"财报索引 {index_path} company_id 锚点错位："
                f"文件内 {payload.get('company_id')!r} vs 期望 {expected_company_id}",
            )
        if payload.get("security_id") != expected_coord.get_security_id():
            raise ScenarioDataIntegrityError(
                f"财报索引 {index_path} security_id 锚点错位："
                f"文件内 {payload.get('security_id')!r} vs 目录 {expected_coord.get_security_id()!r}",
            )

        canonical_name = payload.get("canonical_name")
        if not isinstance(canonical_name, str) or not canonical_name.strip():
            raise ScenarioDataIntegrityError(f"财报索引 {index_path} 缺少有效 canonical_name")
        updated_at = parse_datetime_field(payload.get("updated_at"), field_name="updated_at")
        raw_reports = payload.get("reports")
        if not isinstance(raw_reports, list):
            raise ScenarioDataIntegrityError(f"财报索引 {index_path} reports 必须为列表")

        filings: list[FinancialReportFilingEntity] = []
        prev_sort_key: tuple[date, date] | None = None
        for idx, item in enumerate(raw_reports):
            filing = self._parse_filing(item, idx=idx, path=index_path)
            sort_key = (filing.published_at, filing.period_end)
            if prev_sort_key is not None and sort_key > prev_sort_key:
                raise ScenarioDataIntegrityError(
                    f"财报索引 {index_path} 第 {idx} 条未按 (published_at, period_end) 倒序排列："
                    f"{sort_key} > {prev_sort_key}",
                )
            prev_sort_key = sort_key
            filings.append(filing)

        return FinancialReportCatalogEntity(
            company_id=expected_company_id,
            coord=expected_coord,
            canonical_name=canonical_name.strip(),
            updated_at=updated_at,
            reports=tuple(filings),
        )

    def resolve_report_pdf_path(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
        local_pdf: str,
    ) -> Path:
        """经受控路径校验解析财报原件 PDF 绝对路径，并核验文件体积与 `%PDF` 文件头。

        :param company: 经总表核验携带冻结目录名的公司身份索引。
        :param security: 目标上市证券身份索引。
        :param local_pdf: 相对当前 `financial_reports/` 目录的本地 PDF 相对路径。
        :returns: 校验通过的本地 PDF 文件绝对路径。
        :raises ScenarioDataIntegrityError: 路径越界、文件缺失、体积不足 1 KB 或缺少 `%PDF` 头时抛出。
        """
        if not isinstance(local_pdf, str) or not local_pdf.strip():
            raise ScenarioDataIntegrityError("local_pdf 必须为非空相对路径字符串")
        if "\\" in local_pdf or local_pdf.startswith("/"):
            raise ScenarioDataIntegrityError(f"local_pdf 必须使用相对正斜杠路径：{local_pdf!r}")
        parts = [seg for seg in local_pdf.split("/") if seg]
        if not parts or any(seg in (".", "..") for seg in parts):
            raise ScenarioDataIntegrityError(f"local_pdf 包含非法路径片段：{local_pdf!r}")

        market_dir = market_dir_path(self._scenario_root, company, security)
        try:
            reports_dir = contained_path(market_dir, "financial_reports")
            pdf_path = contained_path(reports_dir, *parts)
        except ValueError as exc:
            raise ScenarioDataIntegrityError(f"财报 PDF 路径越界：{exc}") from exc

        if not pdf_path.is_file():
            raise ScenarioDataIntegrityError(f"财报原件 PDF 文件不存在：{pdf_path}")
        try:
            size = pdf_path.stat().st_size
            if size < _MIN_PDF_BYTES:
                raise ScenarioDataIntegrityError(
                    f"财报原件 PDF 体积异常（仅 {size} 字节，低于 {_MIN_PDF_BYTES} 字节）：{pdf_path}",
                )
            with pdf_path.open("rb") as stream:
                header = stream.read(len(_PDF_MAGIC))
        except OSError as exc:
            if isinstance(exc, ScenarioDataIntegrityError):
                raise
            raise ScenarioDataIntegrityError(f"读取财报 PDF 失败 {pdf_path}：{exc}") from exc

        if header != _PDF_MAGIC:
            raise ScenarioDataIntegrityError(
                f"财报原件缺少合法 %PDF 文件头（实际 {header!r}）：{pdf_path}",
            )
        return pdf_path
