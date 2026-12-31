"""测试伴生客观背景只读仓储（`LocalScenarioBackgroundRepository`）及三道物理铁闸。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import pymupdf

from agent.dataset.storage.impl.local_file.scenario_background_repository_impl import (
    LocalScenarioBackgroundRepository,
    MAX_BACKGROUND_PDF_PAGES_PER_READ,
)


class _StubAvatar:
    """最小数字人身份索引桩。"""

    def __init__(self, avatar_id: int = 1, slug: str = "demo_avatar") -> None:
        self._id = avatar_id
        self._slug = slug

    def get_avatar_index(self) -> int:
        return self._id

    def get_avatar_slug(self) -> str:
        return self._slug


def _make_pdf(path: Path, pages: int = 12) -> str:
    """生成多页测试 PDF 并返回其 SHA-256 摘要。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for pno in range(1, pages + 1):
        page = doc.new_page()
        txt = f"Page {pno}: Revenue 2020 = 419.1B" if pno == 5 else f"Page {pno} regular content"
        page.insert_text((72, 72), txt)
    doc.set_toc([[1, "Summary", 1], [1, "Financials", 5]])
    doc.save(str(path))
    doc.close()
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ScenarioBackgroundRepositoryTests(unittest.TestCase):
    """验证 schema_version=2 加载、时间锁、白名单、SHA-256 校验与 PDF 分页硬上限。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name).resolve()
        self.avatar = _StubAvatar()
        self.bvid = "BV1test00001"
        self.cid = "10001"
        self.pdf_rel = "data/scenario/companies/0003_wan_ke_a/markets/SZSE.000002/financial_reports/2021-03-31/2020_FY.pdf"
        self.pdf_sha = _make_pdf(self.ws / self.pdf_rel, pages=12)

        self.bg_dir = self.ws / "dataset" / "demo_avatar" / "scenario_background" / self.bvid / self.cid
        (self.bg_dir / "companies").mkdir(parents=True, exist_ok=True)
        self.doc_id = "fr:SZSE.000002:2021-03-31:2020-12-31_FY"

        manifest = {
            "schema_version": 2,
            "bvid": self.bvid,
            "cid": self.cid,
            "video_title": "测试视频标题",
            "published_at": "2021-06-10T10:00:00+00:00",
            "as_of": "2021-06-10",
            "generated_at": "2026-12-31T08:00:00+00:00",
            "companies": [
                {
                    "company_id": 3,
                    "dir_name": "0003_wan_ke_a",
                    "canonical_name": "万科A",
                    "aliases": ["万科企业"],
                    "active_markets": ["SZSE.000002"],
                    "file": "companies/0003_wan_ke_a.json",
                },
            ],
            "allowed_reference_files": {
                self.doc_id: {
                    "company_id": 3,
                    "security_id": "SZSE.000002",
                    "doc_type": "financial_report",
                    "published_at": "2021-03-31",
                    "local_pdf_path": self.pdf_rel,
                    "pdf_sha256": self.pdf_sha,
                },
            },
        }
        (self.bg_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

        company = {
            "schema_version": 2,
            "bvid": self.bvid,
            "cid": self.cid,
            "as_of": "2021-06-10",
            "company_id": 3,
            "dir_name": "0003_wan_ke_a",
            "canonical_name": "万科A",
            "aliases": ["万科企业"],
            "markets": [
                {
                    "security_id": "SZSE.000002",
                    "exchange": "SZSE",
                    "code": "000002",
                    "currency": "CNY",
                    "market_data_ref": {
                        "earliest_trade_date": "2010-01-04",
                        "latest_trade_date": "2021-06-10",
                        "bars_count_up_to_as_of": 2700,
                        "corporate_actions_count_up_to_as_of": 11,
                    },
                    "financial_reports": [
                        {
                            "doc_id": self.doc_id,
                            "published_at": "2021-03-31",
                            "period_end": "2020-12-31",
                            "report_type": "FY",
                            "title": "2020年年度报告",
                            "source": "cninfo",
                            "source_url": "https://example.com/2020.pdf",
                        },
                    ],
                    "announcements": [],
                },
            ],
        }
        (self.bg_dir / "companies" / "0003_wan_ke_a.json").write_text(
            json.dumps(company, ensure_ascii=False), encoding="utf-8",
        )
        self.repo = LocalScenarioBackgroundRepository(self.ws)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_load_manifest_company_and_pdf_pagination(self) -> None:
        """正常加载总表、公司索引，并验证 PDF 信息、检索、分页与 10 页硬上限。"""
        self.assertTrue(self.repo.has_background(self.avatar, self.bvid, self.cid))
        self.assertFalse(self.repo.has_background(self.avatar, "BV_MISSING", "999"))
        self.assertIsNone(self.repo.get_manifest(self.avatar, "BV_MISSING", "999"))

        manifest = self.repo.get_manifest(self.avatar, self.bvid, self.cid)
        assert manifest is not None
        self.assertEqual(manifest.find_company("000002").company_id, 3)
        self.assertEqual(manifest.find_company("万科企业").company_id, 3)

        comp = self.repo.get_company_background(self.avatar, manifest, "companies/0003_wan_ke_a.json")
        self.assertEqual(comp.markets[0].financial_reports[0].doc_id, self.doc_id)

        info = self.repo.get_pdf_info(manifest, self.doc_id)
        self.assertEqual(info.total_pages, 12)
        self.assertEqual(len(info.toc), 2)

        hits = self.repo.search_pdf(manifest, self.doc_id, "419.1B")
        self.assertEqual(len(hits.hits), 1)
        self.assertEqual(hits.hits[0].page, 5)

        pages = self.repo.read_pdf_pages(manifest, self.doc_id, start_page=5, end_page=6)
        self.assertEqual(len(pages.pages), 2)
        self.assertIn("419.1B", pages.pages[0].text)

        with self.assertRaises(ValueError):
            self.repo.read_pdf_pages(
                manifest, self.doc_id, start_page=1, end_page=MAX_BACKGROUND_PDF_PAGES_PER_READ + 1,
            )

    def test_security_guards_reject_forged_doc_tampered_hash_and_future_date(self) -> None:
        """伪造 doc_id、篡改 PDF 哈希或总表包含未来披露日均被硬拦截。"""
        manifest = self.repo.get_manifest(self.avatar, self.bvid, self.cid)
        assert manifest is not None

        with self.assertRaises(LookupError):
            self.repo.get_pdf_info(manifest, "fr:SZSE.000002:2022-03-31:2021-12-31_FY")

        # 篡改磁盘 PDF 字节触发 SHA-256 拦截。
        pdf_path = self.ws / self.pdf_rel
        pdf_path.write_bytes(pdf_path.read_bytes() + b"tampered")
        with self.assertRaises(OSError):
            self.repo.get_pdf_info(manifest, self.doc_id)

        # 总表白名单出现 published_at > as_of 触发时间锁拦截。
        m_path = self.bg_dir / "manifest.json"
        raw = json.loads(m_path.read_text(encoding="utf-8"))
        raw["allowed_reference_files"][self.doc_id]["published_at"] = "2021-06-11"
        m_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(OSError):
            self.repo.get_manifest(self.avatar, self.bvid, self.cid)


if __name__ == "__main__":
    unittest.main()
