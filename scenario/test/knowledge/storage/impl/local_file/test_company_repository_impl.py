"""验证 LocalCompanyRepository 的正常读回、缺失文件处理与完整性异常拦截。"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
import unittest

from scenario.common.enums import Currency, Exchange
from scenario.common.errors import ScenarioDataIntegrityError
from scenario.common.index import SecurityCoord
from scenario.knowledge.storage.impl.local_file.company_repository_impl import (
    LocalCompanyRepository,
)


@dataclass(frozen=True)
class _CompanyRef:
    """测试用公司整数索引轻量实现。"""

    #: 公司 ID。
    company_id: int

    def get_company_index(self) -> int:
        """读取公司整数标识。

        :returns: 公司 ID。
        """
        return self.company_id


class TestLocalCompanyRepository(unittest.TestCase):
    """覆盖 `companies.json` 的读取、按证券反查与损坏/重复归属拦截。"""

    def test_empty_and_normal_read(self) -> None:
        """验证无登记表时返回空结果，正常登记表可按 ID 与证券坐标准确读回。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = LocalCompanyRepository(root)
            self.assertEqual(repo.list_companies(), [])
            self.assertIsNone(repo.get_company(_CompanyRef(1)))

            payload = {
                "schema_version": 1,
                "next_company_id": 4,
                "updated_at": "2026-12-29T15:00:00+00:00",
                "records": {
                    "3": {
                        "company_id": 3,
                        "dir_name": "0003_wan_ke_a",
                        "canonical_name": "万科A",
                        "aliases": ["万科企业"],
                        "securities": [
                            {
                                "security_id": "SZSE.000002",
                                "exchange": "SZSE",
                                "code": "000002",
                                "issuer_name": "万科企业股份有限公司",
                                "currency": "CNY",
                                "cninfo_org_id": "gssz0000002",
                            },
                            {
                                "security_id": "HKEX.02202",
                                "exchange": "HKEX",
                                "code": "02202",
                                "issuer_name": "萬科企業股份有限公司",
                                "currency": "HKD",
                                "hkex_stock_id": "107641",
                            },
                        ],
                    },
                    "1": {
                        "company_id": 1,
                        "dir_name": "0001_chang_jiang_dian_li",
                        "canonical_name": "长江电力",
                        "aliases": [],
                        "securities": [
                            {
                                "security_id": "SSE.600900",
                                "exchange": "SSE",
                                "code": "600900",
                                "issuer_name": "中国长江电力股份有限公司",
                                "currency": "CNY",
                                "cninfo_org_id": "gssh0600900",
                            },
                        ],
                    },
                },
            }
            (root / "companies.json").write_text(
                json.dumps(payload, ensure_ascii=False),
                encoding="utf-8",
            )

            companies = repo.list_companies()
            self.assertEqual([c.company_id for c in companies], [1, 3])
            vanke = repo.get_company_by_security(SecurityCoord(Exchange.HKEX, "02202"))
            self.assertIsNotNone(vanke)
            assert vanke is not None
            self.assertEqual(vanke.company_id, 3)
            self.assertEqual(vanke.securities[1].currency, Currency.HKD)

    def test_duplicate_security_across_companies_raises(self) -> None:
        """验证同一证券重复归属两家公司时抛出 `ScenarioDataIntegrityError`。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sec = {
                "security_id": "SSE.600900",
                "exchange": "SSE",
                "code": "600900",
                "issuer_name": "中国长江电力股份有限公司",
                "currency": "CNY",
            }
            payload = {
                "schema_version": 1,
                "records": {
                    "1": {
                        "company_id": 1,
                        "dir_name": "0001_a",
                        "canonical_name": "A",
                        "aliases": [],
                        "securities": [sec],
                    },
                    "2": {
                        "company_id": 2,
                        "dir_name": "0002_b",
                        "canonical_name": "B",
                        "aliases": [],
                        "securities": [sec],
                    },
                },
            }
            (root / "companies.json").write_text(json.dumps(payload), encoding="utf-8")
            repo = LocalCompanyRepository(root)
            with self.assertRaises(ScenarioDataIntegrityError):
                repo.list_companies()

    def test_invalid_dir_name_raises(self) -> None:
        """验证目录名不符合 `<4位编号>_<slug>` 受控命名时拒绝加载。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = {
                "schema_version": 1,
                "records": {
                    "1": {
                        "company_id": 1,
                        "dir_name": "../escape",
                        "canonical_name": "A",
                        "aliases": [],
                        "securities": [],
                    },
                },
            }
            (root / "companies.json").write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ScenarioDataIntegrityError):
                LocalCompanyRepository(root).list_companies()


if __name__ == "__main__":
    unittest.main()
