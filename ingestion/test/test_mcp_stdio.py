"""通过独立 stdio 进程检验目录、单期正文和损坏文件的行为。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import Client, StdioServerParameters


class ProcessedMaterialMcpTest(unittest.IsolatedAsyncioTestCase):
    """用隔离工作区覆盖正常查询和故障边界。"""

    async def test_workspace(self) -> None:
        """验证分页、字段限制、作者隔离和损坏稿件的错误语义。"""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            data = workspace / "data"
            folder = data / "test_author" / "bilibili" / "processed"
            folder.mkdir(parents=True)
            records = {}
            for item_id, author in [(1, 1), (2, 1), (3, 2), (4, 1), (5, 1)]:
                key = f"BV{item_id}"
                target = folder / f"{key}.json"
                records[str(item_id)] = {
                    "author_id": author, "platform": "bilibili", "source_key": key,
                    "title": key, "source_url": None, "published_at": None,
                    "created_at": "2026-11-01T00:00:00Z", "updated_at": "2026-11-01T00:00:00Z",
                    "raw_file": "unavailable.srt",
                    "processed_file": target.relative_to(data).as_posix() if item_id != 2 else None,
                }
                if item_id in (1, 4):
                    target.write_text(json.dumps({
                        "bvid": key, "sections": [{"start_time": 1, "end_time": 2, "text": key}],
                        "global_keywords": ["test"],
                    }), encoding="utf-8")
            (data / "material.json").write_text(json.dumps({"records": records, "next_id": 6}), encoding="utf-8")
            params = StdioServerParameters(
                command=sys.executable, args=["-m", "ingestion.interaction.mcp.server", "--workspace", directory],
            )
            async with Client(params) as client:
                tools = await client.list_tools()
                self.assertEqual({t.name for t in tools.tools}, {"list_processed_materials", "get_processed_material"})
                page = await client.call_tool("list_processed_materials", {"avatar_id": 1, "limit": 2})
                self.assertEqual(page.structured_content, {
                    "items": [{"material_id": 1, "title": "BV1"}, {"material_id": 4, "title": "BV4"}],
                    "next_after_id": 4,
                })
                last = await client.call_tool("list_processed_materials", {"avatar_id": 1, "after_id": 4})
                self.assertEqual(last.structured_content, {"items": [{"material_id": 5, "title": "BV5"}], "next_after_id": None})
                good = await client.call_tool("get_processed_material", {"avatar_id": 1, "material_id": 1})
                self.assertFalse(good.is_error)
                self.assertEqual(good.structured_content["result"]["processed_subtitle"]["segments"], [
                    {"start_seconds": 1.0, "end_seconds": 2.0, "text": "BV1"},
                ])
                for item_id in (2, 3, 999):
                    missing = await client.call_tool("get_processed_material", {"avatar_id": 1, "material_id": item_id})
                    self.assertFalse(missing.is_error)
                    self.assertEqual(missing.structured_content, {"result": None})
                broken = await client.call_tool("get_processed_material", {"avatar_id": 1, "material_id": 5})
                self.assertTrue(broken.is_error)
            app_logs = list((workspace / "logs" / "ingestion").glob("app-*.log"))
            logged = "".join(path.read_text(encoding="utf-8") for path in app_logs)
            for layer in ("ingestion.interaction", "ingestion.service", "ingestion.storage"):
                self.assertIn(layer, logged)
