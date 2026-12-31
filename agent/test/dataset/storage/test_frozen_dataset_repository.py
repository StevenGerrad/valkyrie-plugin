"""验证静态冻结数据集只读仓储的物理目录隔离（不依赖 data/）、身份锚点交叉校验与 SHA-256 防篡改行为。"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from agent.dataset.storage.impl.local_file.frozen_dataset_repository_impl import (
    LocalFrozenDatasetRepository,
)
from agent.test.fixture_builder import build_synthetic_workspace


@dataclass(frozen=True)
class _ResolvedAvatarRef:
    """测试用已核验数字人身份索引实现（携带 avatar_id 与 slug）。"""

    #: 数字人整数 ID。
    avatar_id: int
    #: 稳定目录名 slug。
    slug: str

    def get_avatar_index(self) -> int:
        """读取数字人 ID。

        :returns: 整数 ID。
        """
        return self.avatar_id

    def get_avatar_slug(self) -> str:
        """读取数字人稳定目录标识。

        :returns: 目录名 slug。
        """
        return self.slug


@dataclass(frozen=True)
class _DatasetRef:
    """测试用数据集身份索引实现。"""

    #: 数据集标识。
    dataset_id: str

    def get_dataset_index(self) -> str:
        """读取数据集 ID。

        :returns: 数据集 ID。
        """
        return self.dataset_id


class FrozenDatasetRepositoryTest(unittest.TestCase):
    """覆盖纯 dataset/ 目录隔离读取、锚点防漂移、文件防篡改及段落/题目解析。"""

    def test_load_catalog_units_and_eval_samples_without_data_dir(self) -> None:
        """验证即使物理删除 data/ 目录，冻结数据集仓储仅凭 dataset/ 与 ResolvedAvatarIndex 仍可完整运行。"""
        with tempfile.TemporaryDirectory() as tmp:
            ws = build_synthetic_workspace(Path(tmp))
            # 显式删除 data/ 目录，证明仓储层零跨目录耦合
            shutil.rmtree(ws / "data")
            repo = LocalFrozenDatasetRepository(ws / "dataset")
            avatar = _ResolvedAvatarRef(1, "test_blogger")
            ds_idx = _DatasetRef("common_dataset")

            catalog = repo.get_dataset(avatar, ds_idx)
            self.assertIsNotNone(catalog)
            assert catalog is not None
            self.assertEqual(catalog.unit_count(), 3)
            self.assertEqual(catalog.step_count(), 3)

            units = repo.list_units_by_step(avatar, ds_idx, 1)
            self.assertEqual(len(units), 1)
            self.assertEqual(units[0].source_id, "bilibili:BV100001:1001")
            self.assertEqual(len(units[0].sections), 3)
            self.assertEqual(units[0].sections[0].topic_key, "腾讯控股")
            self.assertEqual(units[0].sections[0].locator, "t=0.0-30.0")

            samples_map = repo.get_eval_samples_by_seqs(avatar, ds_idx, [1, 2])
            self.assertEqual(len(samples_map[1]), 5)
            self.assertEqual(samples_map[1][0].topic_key, "腾讯控股")
            self.assertEqual(samples_map[1][2].topic_key, "美团")
            self.assertEqual(samples_map[1][4].topic_key, "其他")
            self.assertEqual(samples_map[2][3].topic_key, "贵州茅台")

    def test_reject_step_video_anchor_mismatch(self) -> None:
        """验证当 steps 内的 (bvid, cid) 与对应 seq 的 items 不一致时立即抛出 OSError。"""
        with tempfile.TemporaryDirectory() as tmp:
            ws = build_synthetic_workspace(Path(tmp))
            cat_path = ws / "dataset" / "test_blogger" / "common_dataset.json"
            payload = json.loads(cat_path.read_text(encoding="utf-8"))
            payload["steps"][1]["videos"][0]["bvid"] = "BV_TAMPERED"
            cat_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

            repo = LocalFrozenDatasetRepository(ws / "dataset")
            with self.assertRaisesRegex(OSError, "身份锚点错位"):
                repo.get_dataset(_ResolvedAvatarRef(1, "test_blogger"), _DatasetRef("common_dataset"))

    def test_reject_sha256_tampered_files(self) -> None:
        """验证底层训练稿或评测集被篡改字节后读取时立即触发 SHA-256 校验失败。"""
        with tempfile.TemporaryDirectory() as tmp:
            ws = build_synthetic_workspace(Path(tmp))
            repo = LocalFrozenDatasetRepository(ws / "dataset")
            avatar = _ResolvedAvatarRef(1, "test_blogger")
            ds_idx = _DatasetRef("common_dataset")

            ds_file = (
                ws / "dataset" / "test_blogger" / "common_dataset"
                / "BV100001" / "1001" / "dataset.json"
            )
            ds_file.write_text(
                ds_file.read_text(encoding="utf-8") + "\n", encoding="utf-8",
            )
            with self.assertRaisesRegex(OSError, "哈希被篡改或不匹配"):
                repo.get_eval_samples_by_seqs(avatar, ds_idx, [1])

            sc_file = (
                ws / "dataset" / "test_blogger" / "common_dataset"
                / "BV100002" / "1002" / "chunk_by_scenario.json"
            )
            sc_file.write_text(
                sc_file.read_text(encoding="utf-8") + "\n", encoding="utf-8",
            )
            with self.assertRaisesRegex(OSError, "哈希被篡改或不匹配"):
                repo.list_units_by_step(avatar, ds_idx, 2)

    def test_real_workspace_common_dataset_if_present(self) -> None:
        """若当前工作区存在正式导出的 shi_shi_jiu_cai 冻结数据集，验证全量索引与首步读取通过。"""
        real_root = Path(__file__).resolve().parents[4]
        if not (real_root / "dataset" / "shi_shi_jiu_cai" / "common_dataset.json").is_file():
            self.skipTest("当前环境未挂载真实冻结数据集")
        repo = LocalFrozenDatasetRepository(real_root / "dataset")
        avatar = _ResolvedAvatarRef(1, "shi_shi_jiu_cai")
        catalog = repo.get_dataset(avatar, _DatasetRef("common_dataset"))
        self.assertIsNotNone(catalog)
        assert catalog is not None
        self.assertEqual(catalog.unit_count(), 848)
        self.assertEqual(catalog.step_count(), 357)
        step1_units = repo.list_units_by_step(avatar, _DatasetRef("common_dataset"), 1)
        self.assertGreater(len(step1_units), 0)
        step1_samples = repo.get_eval_samples_by_seqs(avatar, _DatasetRef("common_dataset"), [1, 2])
        self.assertGreater(sum(len(v) for v in step1_samples.values()), 0)

    def test_real_workspace_dataset_v2_if_present(self) -> None:
        """若当前工作区存在正式导出的 dataset_v2，验证 848 期 / 456 步兼容读取通过。"""
        real_root = Path(__file__).resolve().parents[4]
        if not (real_root / "dataset" / "shi_shi_jiu_cai" / "dataset_v2.json").is_file():
            self.skipTest("当前环境未挂载 dataset_v2")
        repo = LocalFrozenDatasetRepository(real_root / "dataset")
        avatar = _ResolvedAvatarRef(1, "shi_shi_jiu_cai")
        catalog = repo.get_dataset(avatar, _DatasetRef("dataset_v2"))
        self.assertIsNotNone(catalog)
        assert catalog is not None
        self.assertEqual(catalog.unit_count(), 848)
        self.assertEqual(catalog.step_count(), 456)
        step1_units = repo.list_units_by_step(avatar, _DatasetRef("dataset_v2"), 1)
        self.assertGreater(len(step1_units), 0)
        step1_samples = repo.get_eval_samples_by_seqs(avatar, _DatasetRef("dataset_v2"), [1, 2])
        self.assertGreater(sum(len(v) for v in step1_samples.values()), 0)


if __name__ == "__main__":
    unittest.main()
