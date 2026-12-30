"""测试物理文件系统沙箱、动态单文件放行与按需分页 PDF 读取工具。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import pymupdf

from integration.subagent.models import FsPolicySpec
from integration.subagent.sandbox import (
    MAX_PDF_PAGES_PER_READ,
    SandboxPermissionError,
    WorkspaceSandbox,
)


def _create_sample_pdf(path: Path, page_count: int = 14) -> None:
    """用 pymupdf 生成带书签目录与中英文内容的多页测试 PDF。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for page_no in range(1, page_count + 1):
        page = doc.new_page()
        marker = f"Page {page_no} / Revenue 2020: 4191.1B" if page_no == 7 else f"Page {page_no} normal text"
        page.insert_text((72, 72), marker)
    toc = [
        row for row in (
            [1, "Chapter 1 Overview", 1],
            [1, "Chapter 2 Financials", 7],
            [1, "Chapter 3 Appendix", 12],
        )
        if row[2] <= page_count
    ]
    doc.set_toc(toc)
    doc.save(str(path))
    doc.close()


class TestWorkspaceSandbox(unittest.TestCase):
    """验证目录隔离、黑名单拦截、动态单文件授权与 PDF 硬分页。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name).resolve()
        (self.ws / "skill" / "references").mkdir(parents=True)
        (self.ws / "skill" / "SKILL.md").write_text("# 技能主文件\n规则A\n规则B\n", encoding="utf-8")
        (self.ws / "skill" / "references" / "provenance.json").write_text('{"secret": 1}', encoding="utf-8")
        (self.ws / "secret").mkdir(parents=True)
        (self.ws / "secret" / "answers.json").write_text('{"answer": "42"}', encoding="utf-8")
        (self.ws / "draft").mkdir(parents=True)
        (self.ws / "draft" / "note.md").write_text("初始草稿\n待修改行\n", encoding="utf-8")

        self.pdf_allowed = self.ws / "data" / "scenario" / "2020_fy.pdf"
        self.pdf_sibling = self.ws / "data" / "scenario" / "2022_future.pdf"
        _create_sample_pdf(self.pdf_allowed, page_count=14)
        _create_sample_pdf(self.pdf_sibling, page_count=4)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_readonly_policy_hides_write_tools_and_enforces_boundaries(self) -> None:
        """只读沙箱不暴露写工具，拦截越界目录、路径穿越与黑名单文件。"""
        sandbox = WorkspaceSandbox(
            self.ws,
            FsPolicySpec(
                read_roots=["skill"],
                write_roots=[],
                deny_globs=["**/provenance*.json"],
            ),
        )
        tool_names = [item["function"]["name"] for item in sandbox.openai_tool_schemas()]
        self.assertIn("sandbox_list_dir", tool_names)
        self.assertIn("sandbox_read_text_file", tool_names)
        self.assertNotIn("sandbox_write_text_file", tool_names)
        self.assertNotIn("sandbox_edit_text_file", tool_names)

        # list_dir 自动过滤黑名单文件。
        listed = json.loads(sandbox.execute_tool("sandbox_list_dir", {"path": "skill", "recursive": True}))
        paths = [entry["path"] for entry in listed["entries"]]
        self.assertIn("skill/SKILL.md", paths)
        self.assertNotIn("skill/references/provenance.json", paths)

        # 直接读取与检索允许文件成功（且自动跳过黑名单文件）。
        content = json.loads(sandbox.execute_tool("sandbox_read_text_file", {"path": "skill/SKILL.md"}))
        self.assertIn("规则A", content["content"])
        search_res = json.loads(sandbox.execute_tool("sandbox_search_text", {"path": "skill", "query": "规则B"}))
        self.assertEqual(search_res["hit_count"], 1)
        self.assertEqual(search_res["hits"][0]["line"], 3)
        search_denied = json.loads(sandbox.execute_tool("sandbox_search_text", {"path": "skill", "query": "secret"}))
        self.assertEqual(search_denied["hit_count"], 0)
        # 文本文件调用 PDF 工具报错引导改用文本检索工具。
        with self.assertRaises(ValueError):
            sandbox.execute_tool("sandbox_search_pdf", {"path": "skill/SKILL.md", "query": "规则"})

        # 黑名单、越界目录、路径穿越与写操作全部硬拦截。
        with self.assertRaises(SandboxPermissionError):
            sandbox.execute_tool("sandbox_read_text_file", {"path": "skill/references/provenance.json"})
        with self.assertRaises(SandboxPermissionError):
            sandbox.execute_tool("sandbox_read_text_file", {"path": "secret/answers.json"})
        with self.assertRaises(SandboxPermissionError):
            sandbox.execute_tool("sandbox_read_text_file", {"path": "../outside.txt"})
        with self.assertRaises(SandboxPermissionError):
            sandbox.execute_tool("sandbox_write_text_file", {"path": "skill/new.md", "content": "x"})

    def test_write_and_edit_isolated_to_write_roots(self) -> None:
        """写入与编辑仅限于 write_roots，不可污染 read_roots。"""
        sandbox = WorkspaceSandbox(
            self.ws,
            FsPolicySpec(read_roots=["skill"], write_roots=["draft"]),
        )
        edit_res = json.loads(
            sandbox.execute_tool(
                "sandbox_edit_text_file",
                {"path": "draft/note.md", "target": "待修改行", "replacement": "已更新行"},
            ),
        )
        self.assertEqual(edit_res["status"], "edited")
        self.assertIn("已更新行", (self.ws / "draft" / "note.md").read_text(encoding="utf-8"))

        write_res = json.loads(
            sandbox.execute_tool(
                "sandbox_write_text_file",
                {"path": "draft/sub/new.md", "content": "新内容"},
            ),
        )
        self.assertEqual(write_res["status"], "written")
        self.assertEqual((self.ws / "draft" / "sub" / "new.md").read_text(encoding="utf-8"), "新内容")

        with self.assertRaises(SandboxPermissionError):
            sandbox.execute_tool("sandbox_write_text_file", {"path": "skill/SKILL.md", "content": "hack"})

    def test_dynamic_single_file_grant_and_on_demand_pdf_reading(self) -> None:
        """动态单文件授权仅放行被返回的 PDF，同目录未来年份 PDF 仍硬拦截，且单次读页上限 10 页。"""
        sandbox = WorkspaceSandbox(
            self.ws,
            FsPolicySpec(
                read_roots=[],
                write_roots=[],
                allow_mcp_returned_files=True,
                mcp_returned_file_roots=["data/scenario"],
            ),
        )
        # 未授权前读取被拒。
        with self.assertRaises(SandboxPermissionError):
            sandbox.execute_tool("sandbox_get_pdf_info", {"path": "data/scenario/2020_fy.pdf"})

        # 越出 mcp_returned_file_roots 的文件不会获得动态授权。
        self.assertIsNone(sandbox.grant_dynamic_read_file("secret/answers.json"))

        # 动态授予单个财报 PDF。
        granted = sandbox.grant_dynamic_read_file("data/scenario/2020_fy.pdf")
        self.assertEqual(granted, "data/scenario/2020_fy.pdf")

        # 同目录未放行的未来年份财报依然被硬拦截。
        with self.assertRaises(SandboxPermissionError):
            sandbox.execute_tool("sandbox_get_pdf_info", {"path": "data/scenario/2022_future.pdf"})

        # 已授权 PDF 的目录、检索与分页读取全部正常。
        info = json.loads(sandbox.execute_tool("sandbox_get_pdf_info", {"path": "data/scenario/2020_fy.pdf"}))
        self.assertEqual(info["total_pages"], 14)
        self.assertEqual(info["toc_count"], 3)

        hits = json.loads(
            sandbox.execute_tool(
                "sandbox_search_pdf",
                {"path": "data/scenario/2020_fy.pdf", "query": "4191.1B"},
            ),
        )
        self.assertEqual(hits["hit_count"], 1)
        self.assertEqual(hits["hits"][0]["page"], 7)

        pages = json.loads(
            sandbox.execute_tool(
                "sandbox_read_pdf_pages",
                {"path": "data/scenario/2020_fy.pdf", "start_page": 7, "end_page": 8},
            ),
        )
        self.assertEqual(len(pages["pages"]), 2)
        self.assertIn("4191.1B", pages["pages"][0]["text"])

        # 试图一次读取超过 10 页被直接拒绝。
        over = json.loads(
            sandbox.execute_tool(
                "sandbox_read_pdf_pages",
                {"path": "data/scenario/2020_fy.pdf", "start_page": 1, "end_page": MAX_PDF_PAGES_PER_READ + 2},
            ),
        )
        self.assertIn("error", over)
        self.assertIn("最多读取", over["error"])


if __name__ == "__main__":
    unittest.main()
