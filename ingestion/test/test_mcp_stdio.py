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
                    bv = "BV1bJy7zbE4H"
                    page, cid = (1, 43835000450) if item_id == 4 else (2, 43835000854)
                    target = folder.parent / bv / str(cid) / "processed.json"
                    target.parent.mkdir(parents=True)
                    records[str(item_id)].update(source_key=bv, page=page, cid=cid, part_title=f"P{page}",
                                                 duration_seconds=90, published_at="2026-11-22T12:00:00Z",
                                                 processed_file=target.relative_to(data).as_posix())
                    target.write_text(json.dumps({
                        "bvid": bv, "cid": cid, "sections": [{"start_time": 1, "end_time": 2, "text": key}],
                        "global_keywords": ["test"],
                    }), encoding="utf-8")
                elif item_id == 3:
                    # 另一位博主的旧加工稿仅登记 BV 号，文件沿用旧路径。
                    target.write_text(json.dumps({"bvid": key, "sections": []}), encoding="utf-8")
            (data / "material.json").write_text(json.dumps({"records": records, "next_id": 6}), encoding="utf-8")
            (data / "avatar.json").write_text(json.dumps({"records": {"1": {"slug": "test_author"}}}))
            custom = folder.parent / "custom_collections"
            custom.mkdir()
            (custom / "custom-example.json").write_text(json.dumps({"id": "custom-example", "videos": ["BV1bJy7zbE4H"]}))
            params = StdioServerParameters(
                command=sys.executable, args=["-m", "ingestion.interaction.mcp.server", "--workspace", directory],
            )
            async with Client(params) as client:
                tools = await client.list_tools()
                self.assertEqual({t.name for t in tools.tools}, {"list_processed_materials", "list_series_processed_materials", "get_processed_material"})
                args = {"avatar_id": 1, "series_id": "custom-example", "limit": 1}
                for expected in (4, 1):
                    series = await client.call_tool("list_series_processed_materials", args)
                    self.assertEqual([v["material_id"] for v in series.structured_content["items"]], [expected])
                    args["after_id"] = series.structured_content["next_after_id"]
                self.assertIsNone(args["after_id"])
                unknown = await client.call_tool("list_series_processed_materials", {"avatar_id": 1, "series_id": "custom-unknown"})
                self.assertTrue(unknown.is_error)
                self.assertIn("系列", unknown.content[0].text)
                page = await client.call_tool("list_processed_materials", {"avatar_id": 1, "limit": 2})
                self.assertEqual([item["material_id"] for item in page.structured_content["items"]], [4, 1])
                self.assertEqual(page.structured_content["next_after_id"], 1)
                entry = page.structured_content["items"][1]
                self.assertEqual(entry, {
                    "material_id": 1, "title": "BV1", "bvid": "BV1bJy7zbE4H", "page": 2,
                    "cid": 43835000854, "part_title": "P2", "duration_seconds": 90,
                })
                second = await client.call_tool("list_processed_materials", {"avatar_id": 1, "after_id": 4, "limit": 1})
                self.assertEqual(second.structured_content["items"][0]["page"], 2)
                self.assertEqual(second.structured_content["items"][0]["cid"], 43835000854)
                last = await client.call_tool("list_processed_materials", {"avatar_id": 1, "after_id": 1})
                self.assertEqual([item["material_id"] for item in last.structured_content["items"]], [5])
                self.assertIsNone(last.structured_content["next_after_id"])
                good = await client.call_tool("get_processed_material", {"avatar_id": 1, "material_id": 1})
                self.assertFalse(good.is_error)
                detail = good.structured_content["result"]
                for field in ("bvid", "cid", "page", "part_title", "duration_seconds"):
                    self.assertEqual(detail[field], entry[field])
                self.assertNotIn("part", detail)
                self.assertEqual(good.structured_content["result"]["processed_subtitle"]["segments"], [
                    {"start_seconds": 1.0, "end_seconds": 2.0, "text": "BV1"},
                ])
                first = await client.call_tool("get_processed_material", {"avatar_id": 1, "material_id": 4})
                self.assertEqual(first.structured_content["result"]["cid"], 43835000450)
                self.assertEqual(first.structured_content["result"]["processed_subtitle"]["segments"][0]["text"], "BV4")
                swapped = folder.parent / "BV1bJy7zbE4H" / "43835000854" / "processed.json"
                payload = json.loads(swapped.read_text())
                swapped.write_text(json.dumps(dict(payload, cid=43835000450)))
                wrong_part = await client.call_tool("get_processed_material", {"avatar_id": 1, "material_id": 1})
                self.assertTrue(wrong_part.is_error)
                for item_id in (2, 3, 999):
                    missing = await client.call_tool("get_processed_material", {"avatar_id": 1, "material_id": item_id})
                    self.assertFalse(missing.is_error)
                    self.assertEqual(missing.structured_content, {"result": None})
                legacy = await client.call_tool("get_processed_material", {"avatar_id": 2, "material_id": 3})
                self.assertFalse(legacy.is_error)
                self.assertEqual(legacy.structured_content["result"]["bvid"], "BV3")
                for field in ("cid", "page", "part_title", "duration_seconds"):
                    self.assertIsNone(legacy.structured_content["result"][field])
                broken = await client.call_tool("get_processed_material", {"avatar_id": 1, "material_id": 5})
                self.assertTrue(broken.is_error)
            app_logs = list((workspace / "logs" / "ingestion").glob("app-*.log"))
            logged = "".join(path.read_text(encoding="utf-8") for path in app_logs)
            for layer in ("ingestion.interaction", "ingestion.service", "ingestion.storage"):
                self.assertIn(layer, logged)
