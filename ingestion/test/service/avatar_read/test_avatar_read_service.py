"""验证采集模块 AvatarReadService 与 LocalAvatarRepository 的登记读取、排序及损坏保护语义。"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
import unittest

from ingestion.service.avatar_read.impl.avatar_read_service_impl import (
    AvatarReadServiceImpl,
)
from ingestion.storage.impl.local_file.avatar_repository_impl import (
    LocalAvatarRepository,
)


@dataclass(frozen=True)
class _AvatarRef:
    """测试用数字人索引。"""

    #: 数字人整数 ID。
    avatar_id: int

    def get_avatar_index(self) -> int:
        """读取数字人 ID。

        :returns: 整数 ID。
        """
        return self.avatar_id


class AvatarReadServiceTest(unittest.IsolatedAsyncioTestCase):
    """覆盖正常读取、空工作区、未知 ID 及非法目录名 slug 报错边界。"""

    async def test_list_and_get_avatars(self) -> None:
        """验证已登记数字人的升序列表、详情读取及索引协议满足情况。"""
        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp) / "data"
            data_root.mkdir(parents=True)
            svc = AvatarReadServiceImpl(LocalAvatarRepository(data_root))

            # 尚未创建 avatar.json 时分别返回空列表与 None
            self.assertEqual(await svc.list_avatars(), [])
            self.assertIsNone(await svc.get_avatar(_AvatarRef(1)))

            (data_root / "avatar.json").write_text(
                json.dumps(
                    {
                        "next_id": 3,
                        "records": {
                            "2": {
                                "name": "ETF拯救世界",
                                "slug": "etf_zheng_jiu_shi_jie",
                                "source_urls": ["https://www.youzhiyouxing.cn/n/materials/topics/ezone"],
                            },
                            "1": {
                                "name": "史诗级韭菜",
                                "slug": "shi_shi_jiu_cai",
                                "source_urls": ["https://space.bilibili.com/322005137"],
                            },
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            items = await svc.list_avatars()
            self.assertEqual([it.avatar_id for it in items], [1, 2])
            self.assertEqual(items[0].get_avatar_slug(), "shi_shi_jiu_cai")

            detail = await svc.get_avatar(_AvatarRef(1))
            self.assertIsNotNone(detail)
            assert detail is not None
            self.assertEqual(detail.get_avatar_index(), 1)
            self.assertEqual(detail.get_avatar_slug(), "shi_shi_jiu_cai")
            self.assertEqual(detail.name, "史诗级韭菜")
            self.assertEqual(detail.source_urls, ["https://space.bilibili.com/322005137"])

            self.assertIsNone(await svc.get_avatar(_AvatarRef(99)))

    async def test_reject_invalid_slug_or_corrupted_registry(self) -> None:
        """验证目录名含路径逃逸或非法字符时立即抛出 OSError。"""
        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp) / "data"
            data_root.mkdir(parents=True)
            (data_root / "avatar.json").write_text(
                json.dumps({"records": {"1": {"slug": "../escape", "name": "非法"}}}),
                encoding="utf-8",
            )
            svc = AvatarReadServiceImpl(LocalAvatarRepository(data_root))
            with self.assertRaisesRegex(OSError, "无效作者目录"):
                await svc.get_avatar(_AvatarRef(1))


if __name__ == "__main__":
    unittest.main()
