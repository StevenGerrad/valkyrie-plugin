"""验证 LocalAnnouncementRepository 的锚点核验、倒序与去重校验、双形态条目及 PDF 文件头检查。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

from scenario.common.enums import AnnouncementCategory, Exchange
from scenario.common.errors import ScenarioDataIntegrityError
from scenario.common.index import SecurityCoord
from scenario.knowledge.storage.impl.local_file.announcement_repository_impl import (
    LocalAnnouncementRepository,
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


class TestLocalAnnouncementRepository(unittest.TestCase):
    """覆盖公告目录加载、有 PDF 与无 PDF 双形态条目以及损坏/越界拦截。"""

    def test_valid_catalog_with_pdf_and_metadata_only(self) -> None:
        """验证同时含本地 PDF 核心公告与 `local_pdf=None` 仅元数据公告的目录可正确读回。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            company = _ResolvedCompanyRef(3, "0003_wan_ke_a")
            sec = SecurityCoord(Exchange.SZSE, "000002")
            ann_dir = (
                root
                / "companies"
                / company.dir_name
                / "markets"
                / sec.get_security_id()
                / "announcements"
            )
            pdf_file = ann_dir / "2022-04-29" / "1213245678_share_repurchase.pdf"
            pdf_file.parent.mkdir(parents=True)
            pdf_file.write_bytes(b"%PDF-1.5\n" + b"0" * 1500)

            (ann_dir / "index.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "company_id": 3,
                        "security_id": "SZSE.000002",
                        "canonical_name": "万科A",
                        "updated_at": "2026-12-30T15:00:00+00:00",
                        "announcements": [
                            {
                                "announcement_id": "1213245678",
                                "published_at": "2022-04-29",
                                "published_datetime": "2022-04-29 00:00",
                                "category": "share_repurchase",
                                "title": "关于首次回购公司A股股份的公告",
                                "exchange_tags": [],
                                "source": "cninfo",
                                "source_urls": [
                                    "https://static.cninfo.com.cn/finalpage/2022-04-29/1213245678.PDF",
                                ],
                                "local_pdf": "2022-04-29/1213245678_share_repurchase.pdf",
                            },
                            {
                                "announcement_id": "1212000001",
                                "published_at": "2022-03-01",
                                "published_datetime": "2022-03-01 00:00",
                                "category": "debt_financing",
                                "title": "2022年公司债券募集说明书",
                                "exchange_tags": [],
                                "source": "cninfo",
                                "source_urls": [
                                    "https://static.cninfo.com.cn/finalpage/2022-03-01/1212000001.PDF",
                                ],
                                "local_pdf": None,
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            repo = LocalAnnouncementRepository(root)
            catalog = repo.get_announcement_catalog(company, sec)
            self.assertIsNotNone(catalog)
            assert catalog is not None
            self.assertEqual(len(catalog.announcements), 2)
            self.assertEqual(catalog.announcements[0].category, AnnouncementCategory.SHARE_REPURCHASE)
            self.assertEqual(catalog.announcements[1].category, AnnouncementCategory.DEBT_FINANCING)
            self.assertIsNone(catalog.announcements[1].local_pdf)

            # 过滤条件验证：仅返回带本地原件 PDF 的条目
            pdf_only = catalog.announcements_up_to(
                date(2022, 5, 1),
                only_with_local_pdf=True,
            )
            self.assertEqual([a.announcement_id for a in pdf_only], ["1213245678"])

            resolved = repo.resolve_announcement_pdf_path(
                company,
                sec,
                catalog.announcements[0].local_pdf or "",
            )
            self.assertEqual(resolved, pdf_file.resolve())

    def test_duplicate_id_and_escape_rejected(self) -> None:
        """验证重复 `announcement_id`、路径穿越及非法文件头均抛出 `ScenarioDataIntegrityError`。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            company = _ResolvedCompanyRef(3, "0003_wan_ke_a")
            sec = SecurityCoord(Exchange.SZSE, "000002")
            ann_dir = (
                root
                / "companies"
                / company.dir_name
                / "markets"
                / sec.get_security_id()
                / "announcements"
            )
            fake_pdf = ann_dir / "2022-04-29" / "bad.pdf"
            fake_pdf.parent.mkdir(parents=True)
            fake_pdf.write_bytes(b"NOTPDF" + b"x" * 1500)

            dup_item = {
                "announcement_id": "dup_1",
                "published_at": "2022-04-29",
                "published_datetime": "2022-04-29 00:00",
                "category": "share_repurchase",
                "title": "重复公告",
                "exchange_tags": [],
                "source": "cninfo",
                "source_urls": ["https://example.com/a.pdf"],
                "local_pdf": None,
            }
            (ann_dir / "index.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "company_id": 3,
                        "security_id": "SZSE.000002",
                        "canonical_name": "万科A",
                        "updated_at": "2026-12-30T15:00:00+00:00",
                        "announcements": [dup_item, dup_item],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            repo = LocalAnnouncementRepository(root)
            with self.assertRaises(ScenarioDataIntegrityError):
                repo.get_announcement_catalog(company, sec)
            with self.assertRaises(ScenarioDataIntegrityError):
                repo.resolve_announcement_pdf_path(company, sec, "../daily_bars.jsonl")
            with self.assertRaises(ScenarioDataIntegrityError):
                repo.resolve_announcement_pdf_path(company, sec, "2022-04-29/bad.pdf")


if __name__ == "__main__":
    unittest.main()
