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
            channel = data / "test_author" / "bilibili"
            other_channel = data / "other_author" / "bilibili"
            folder = channel / "video_subtitle" / "materials"
            records = {1: {}, 2: {}}
            for item_id, author in [(1, 1), (2, 1), (3, 2), (4, 1), (5, 1), (6, 1), (1, 2)]:
                home = channel if author == 1 else other_channel
                key = f"BV{item_id}"
                target = home / "video_subtitle" / "materials" / key / "processed.json"
                row = records[author][str(item_id)] = {
                    "author_id": author, "platform": "bilibili", "source_key": key,
                    "title": key, "source_url": None, "published_at": None,
                    "created_at": "2026-11-01T00:00:00Z", "updated_at": "2026-11-01T00:00:00Z",
                    "raw_file": "unavailable.srt",
                    "processed_file": target.relative_to(home).as_posix() if item_id != 2 else None,
                }
                if author == 1 and item_id in (1, 4):
                    bv = "BV1bJy7zbE4H"
                    page, cid = (1, 43835000450) if item_id == 4 else (2, 43835000854)
                    target = folder / bv / str(cid) / "processed.json"
                    target.parent.mkdir(parents=True)
                    row.update(source_key=bv, page=page, cid=cid, part_title=f"P{page}",
                                                 duration_seconds=90, published_at="2026-11-22T12:00:00Z",
                                                 processed_file=target.relative_to(home).as_posix())
                    target.write_text(json.dumps({
                        "bvid": bv, "cid": cid, "sections": [{"start_time": 1, "end_time": 2, "text": key}],
                        "global_keywords": ["test"],
                        "review_issues": [{"start_ms": 1000, "end_ms": 2000, "types": ["numeric"], "note": "单位待核"}],
                    }), encoding="utf-8")
                elif author == 2:
                    # 另一位博主的旧稿仅登记 BV，且渠道内可以复用相同数字 ID。
                    target.parent.mkdir(parents=True)
                    target.write_text(json.dumps({"bvid": key, "sections": []}), encoding="utf-8")
                elif item_id == 6:
                    row["content_type"] = "image_text"
            for author, home in ((1, channel), (2, other_channel)):
                (home / "material.json").write_text(json.dumps({"records": records[author], "next_id": 7}), encoding="utf-8")
            (data / "avatar.json").write_text(json.dumps({"records": {
                "1": {"slug": "test_author"}, "2": {"slug": "other_author"},
            }}), encoding="utf-8")
            custom = channel / "video_subtitle" / "custom_collections"
            custom.mkdir()
            (custom / "custom-example.json").write_text(json.dumps({"id": "custom-example", "videos": ["BV1bJy7zbE4H"]}))
            params = StdioServerParameters(
                command=sys.executable, args=["-m", "ingestion.interaction.mcp.server", "--workspace", directory],
            )
            async with Client(params) as client:
                tools = await client.list_tools()
                self.assertEqual({t.name for t in tools.tools}, {
                    "list_processed_materials", "list_series_processed_materials", "get_processed_material",
                    "list_materials", "list_series_materials", "get_material",
                })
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
                subtitle = {"avatar_id": 1, "platform": "bilibili", "content_type": "subtitle"}
                typed = await client.call_tool("get_material", {**subtitle, "material_id": 1})
                self.assertFalse(typed.is_error)
                self.assertEqual(typed.structured_content["result"]["bilibili_part"]["cid"], 43835000854)
                self.assertEqual(typed.structured_content["result"]["segments"], detail["processed_subtitle"]["segments"])
                self.assertEqual(typed.structured_content["result"]["review_issues"], [
                    {"start_ms": 1000, "end_ms": 2000, "types": ["numeric"], "note": "单位待核"},
                ])
                self.assertEqual(typed.structured_content["result"]["review_issues"], detail["processed_subtitle"]["review_issues"])
                first = await client.call_tool("get_processed_material", {"avatar_id": 1, "material_id": 4})
                self.assertEqual(first.structured_content["result"]["cid"], 43835000450)
                self.assertEqual(first.structured_content["result"]["processed_subtitle"]["segments"][0]["text"], "BV4")
                swapped = folder / "BV1bJy7zbE4H" / "43835000854" / "processed.json"
                payload = json.loads(swapped.read_text())
                swapped.write_text(json.dumps(dict(payload, cid=43835000450)))
                wrong_part = await client.call_tool("get_processed_material", {"avatar_id": 1, "material_id": 1})
                self.assertTrue(wrong_part.is_error)
                for item_id in (2, 3, 6, 999):
                    missing = await client.call_tool("get_processed_material", {"avatar_id": 1, "material_id": item_id})
                    self.assertFalse(missing.is_error)
                    self.assertEqual(missing.structured_content, {"result": None})
                legacy = await client.call_tool("get_processed_material", {"avatar_id": 2, "material_id": 3})
                self.assertFalse(legacy.is_error)
                self.assertEqual(legacy.structured_content["result"]["bvid"], "BV3")
                for field in ("cid", "page", "part_title", "duration_seconds"):
                    self.assertIsNone(legacy.structured_content["result"][field])
                same_id = await client.call_tool("get_processed_material", {"avatar_id": 2, "material_id": 1})
                self.assertEqual(same_id.structured_content["result"]["bvid"], "BV1")
                # 已知索引指向另一博主的真实文件时，仍须拒绝读取。
                records[1]["5"]["processed_file"] = str(other_channel / records[2]["1"]["processed_file"])
                (channel / "material.json").write_text(json.dumps({"records": records[1], "next_id": 7}), encoding="utf-8")
                broken = await client.call_tool("get_processed_material", {"avatar_id": 1, "material_id": 5})
                self.assertTrue(broken.is_error)
            scoped = StdioServerParameters(command=sys.executable, args=[
                "-m", "ingestion.interaction.mcp.server", "--workspace", directory, "--avatar-id", "1",
            ])
            async with Client(scoped) as client:
                for tool, extras in (("list_processed_materials", {}),
                                     ("list_series_processed_materials", {"series_id": "custom-example"}),
                                     ("get_processed_material", {"material_id": 1})):
                    denied = await client.call_tool(tool, {"avatar_id": 2, **extras})
                    self.assertTrue(denied.is_error)
                    self.assertIn("读取范围", denied.content[0].text)
            app_logs = list((workspace / "logs" / "ingestion").glob("app-*.log"))
            logged = "".join(path.read_text(encoding="utf-8") for path in app_logs)
            for layer in ("ingestion.interaction", "ingestion.service", "ingestion.storage"):
                self.assertIn(layer, logged)

    async def test_articles(self) -> None:
        """验证文章排序、系列翻页、同 ID 的博主隔离和 Markdown 读回。"""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            data = workspace / "data"
            records = {1: {}, 2: {}}
            article = "# Test\n\n![Diagram](assets/diagram.png)\n"

            def write_json(path: Path, payload: dict) -> None:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(payload), encoding="utf-8")

            write_json(data / "avatar.json", {"records": {"1": {"slug": "other_author"}, "2": {"slug": "test_author"}}})
            for avatar_id, slug, material_id, source_id, published in [
                (1, "other_author", 1, "101", "2020-01-01"),
                (2, "test_author", 1, "103", "2021-04-08"),
                (2, "test_author", 2, "102", "2023-01-02"),
            ]:
                channel = data / slug / "youzhiyouxing"
                target = channel / "materials" / source_id / "article.md"
                (target.parent / "assets").mkdir(parents=True)
                target.write_text(article if avatar_id == 2 else "# Private to other author\n", encoding="utf-8")
                records[avatar_id][str(material_id)] = {
                    "author_id": avatar_id, "platform": "youzhiyouxing", "content_type": "article",
                    "source_key": source_id, "title": source_id, "source_url": f"https://example.com/{source_id}",
                    "published_at": published, "raw_file": target.relative_to(channel).as_posix(),
                }
                write_json(channel / "material.json", {"records": records[avatar_id], "next_id": 3})
            channel = data / "test_author" / "youzhiyouxing"
            series_path = channel / "collections" / "ezone.json"
            series = {"schema_version": 1, "id": "ezone", "root": {
                "node_id": "root", "children_order": "ordered", "children": [
                    {"node_id": "chapter", "children_order": "ordered", "children": [
                        {"node_id": "leaf-1", "material_id": 1},
                    ]},
                    {"node_id": "leaf-2", "material_id": 2},
                ],
            }}
            write_json(series_path, series)
            command = ["-B", "-m", "ingestion.interaction.mcp.server", "--workspace", directory]
            scope = {"avatar_id": 2, "platform": "youzhiyouxing", "content_type": "article"}
            async with Client(StdioServerParameters(command=sys.executable, args=command)) as client:
                listing = await client.call_tool("list_materials", scope)
                self.assertFalse(listing.is_error)
                self.assertEqual([item["material_id"] for item in listing.structured_content["items"]], [2, 1])
                request = {**scope, "series_id": "ezone", "limit": 1}
                first = await client.call_tool("list_series_materials", request)
                self.assertFalse(first.is_error)
                self.assertEqual(first.structured_content["items"][0]["material_id"], 1)
                cursor = first.structured_content["next_cursor"]
                last = await client.call_tool("list_series_materials", {**request, "cursor": cursor})
                self.assertFalse(last.is_error)
                self.assertEqual(last.structured_content["items"][0]["material_id"], 2)
                self.assertIsNone(last.structured_content["next_cursor"])
                for wrong_query in ({"avatar_id": 1}, {"series_id": "other"}):
                    denied = await client.call_tool("list_series_materials", {**request, "cursor": cursor, **wrong_query})
                    self.assertTrue(denied.is_error)
                    self.assertIn("游标", denied.content[0].text)
                series["root"]["children"].reverse()
                write_json(series_path, series)
                stale = await client.call_tool("list_series_materials", {**request, "cursor": cursor})
                self.assertTrue(stale.is_error)
                self.assertIn("目录已变化", stale.content[0].text)
                detail = await client.call_tool("get_material", {**scope, "material_id": 1})
                self.assertFalse(detail.is_error)
                self.assertEqual(detail.structured_content["result"], {
                    "avatar_id": 2, "platform": "youzhiyouxing", "content_type": "article", "material_id": 1,
                    "source_key": "103", "title": "103", "source_url": "https://example.com/103",
                    "published_at": "2021-04-08", "markdown": article,
                    "asset_base": "data/test_author/youzhiyouxing/materials/103",
                })
                other = await client.call_tool("get_material", {**scope, "avatar_id": 1, "material_id": 1})
                self.assertEqual(other.structured_content["result"]["markdown"], "# Private to other author\n")
                wrong_platform = await client.call_tool("get_material", {**scope, "platform": "bilibili", "material_id": 1})
                self.assertTrue(wrong_platform.is_error)
                records[2]["1"]["raw_file"] = str(data / "other_author" / "youzhiyouxing" / "materials" / "101" / "article.md")
                write_json(channel / "material.json", {"records": records[2], "next_id": 3})
                redirected = await client.call_tool("get_material", {**scope, "material_id": 1})
                self.assertTrue(redirected.is_error)
                self.assertNotIn("Private to other author", redirected.content[0].text)
            async with Client(StdioServerParameters(command=sys.executable, args=[*command, "--avatar-id", "2"])) as client:
                for tool, extras in (("list_materials", {}),
                                     ("list_series_materials", {"series_id": "ezone"}),
                                     ("get_material", {"material_id": 1})):
                    denied = await client.call_tool(tool, {**scope, **extras, "avatar_id": 1})
                    self.assertTrue(denied.is_error)
                    self.assertIn("读取范围", denied.content[0].text)
