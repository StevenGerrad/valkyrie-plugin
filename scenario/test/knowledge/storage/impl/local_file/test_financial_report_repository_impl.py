"""验证 LocalFinancialReportRepository 的锚点交叉核验、因果时间锁与受控 PDF 文件头校验。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

from scenario.common.enums import Exchange, ReportType
from scenario.common.errors import ScenarioDataIntegrityError
from scenario.common.index import SecurityCoord
from scenario.knowledge.storage.impl.local_file.financial_report_repository_impl import (
    LocalFinancialReportRepository,
)


@dataclass(frozen=True)
class _ResolvedCompanyRef:
    """测试用已核验公司身份索引。"""

    #: 公司 ID。
    company_id: int
    #: 冻结目录名。
    dir_name: str

    def get_company_index(self) -> int:
        """读取公司整数 ID。

        :returns: 公司 ID。
        """
        return self.company_id

    def get_company_dir_name(self) -> str:
        """读取物理目录名。

        :returns: 目录名。
        """
        return self.dir_name


class TestLocalFinancialReportRepository(unittest.TestCase):
    """覆盖官方财报目录读取、倒序与因果校验，以及 PDF 越界/伪造拦截。"""

    def test_valid_catalog_and_pdf_resolution(self) -> None:
        """验证合法 `index.json` 与大于 1 KB 的真实 `%PDF` 头原件可正确解析。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            company = _ResolvedCompanyRef(1, "0001_chang_jiang_dian_li")
            sec = SecurityCoord(Exchange.SSE, "600900")
            reports_dir = (
                root
                / "companies"
                / company.dir_name
                / "markets"
                / sec.get_security_id()
                / "financial_reports"
            )
            pdf_file = reports_dir / "2021-04-30" / "2021-03-31_Q1.pdf"
            pdf_file.parent.mkdir(parents=True)
            pdf_file.write_bytes(b"%PDF-1.4\n" + b"0" * 1200)

            (reports_dir / "index.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "company_id": 1,
                        "security_id": "SSE.600900",
                        "canonical_name": "长江电力",
                        "updated_at": "2026-12-29T15:00:00+00:00",
                        "reports": [
                            {
                                "published_at": "2021-04-30",
                                "period_end": "2021-03-31",
                                "report_type": "Q1",
                                "title": "长江电力2021年第一季度报告",
                                "source": "cninfo",
                                "source_url": "https://example.com/q1.pdf",
                                "local_pdf": "2021-04-30/2021-03-31_Q1.pdf",
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            repo = LocalFinancialReportRepository(root)
            catalog = repo.get_report_catalog(company, sec)
            self.assertIsNotNone(catalog)
            assert catalog is not None
            self.assertEqual(catalog.reports[0].report_type, ReportType.Q1)
            self.assertEqual(catalog.reports[0].published_at, date(2021, 4, 30))

            resolved_pdf = repo.resolve_report_pdf_path(
                company,
                sec,
                catalog.reports[0].local_pdf,
            )
            self.assertEqual(resolved_pdf, pdf_file.resolve())

    def test_causal_violation_and_fake_pdf_rejected(self) -> None:
        """验证 `published_at < period_end`、路径穿越及伪造非 PDF 文件均被拦截。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            company = _ResolvedCompanyRef(1, "0001_chang_jiang_dian_li")
            sec = SecurityCoord(Exchange.SSE, "600900")
            reports_dir = (
                root
                / "companies"
                / company.dir_name
                / "markets"
                / sec.get_security_id()
                / "financial_reports"
            )
            fake_pdf = reports_dir / "2021-04-30" / "fake.pdf"
            fake_pdf.parent.mkdir(parents=True)
            fake_pdf.write_bytes(b"<html>not a pdf</html>" + b"x" * 1200)

            (reports_dir / "index.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "company_id": 1,
                        "security_id": "SSE.600900",
                        "canonical_name": "长江电力",
                        "updated_at": "2026-12-29T15:00:00+00:00",
                        "reports": [
                            {
                                "published_at": "2021-03-30",
                                "period_end": "2021-03-31",
                                "report_type": "Q1",
                                "title": "时间倒置异常",
                                "source": "cninfo",
                                "source_url": "https://example.com/bad.pdf",
                                "local_pdf": "2021-04-30/fake.pdf",
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            repo = LocalFinancialReportRepository(root)
            with self.assertRaises(ScenarioDataIntegrityError):
                repo.get_report_catalog(company, sec)
            with self.assertRaises(ScenarioDataIntegrityError):
                repo.resolve_report_pdf_path(company, sec, "../daily_bars.jsonl")
            with self.assertRaises(ScenarioDataIntegrityError):
                repo.resolve_report_pdf_path(company, sec, "2021-04-30/fake.pdf")


if __name__ == "__main__":
    unittest.main()
