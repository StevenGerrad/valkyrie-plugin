"""针对 `validate_dataset_v2.py` 与 `build_dataset_v2_index.py` 的端到端单元测试。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

#: 将 `agent/dataset/skill/organize-dataset/scripts` 加入模块搜索路径，以便直接导入测试脚本。
_SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from agent.dataset.storage.impl.local_file.frozen_dataset_repository_impl import (  # noqa: E402
    LocalFrozenDatasetRepository,
)
from build_dataset_v2_index import build_dataset_v2_index  # noqa: E402
from validate_dataset_v2 import publish_dataset_v2, validate_dataset_v2  # noqa: E402


class _SimpleAvatarIndex:
    """测试用的最小已解析数字人索引实现。"""

    def __init__(self, avatar_id: int, slug: str) -> None:
        """初始化数字人身份标识。

        :param avatar_id: 数字人全局 ID。
        :param slug: 数字人目录标识。
        """
        #: 数字人全局 ID。
        self._avatar_id = avatar_id
        #: 数字人目录标识。
        self._slug = slug

    def get_avatar_index(self) -> int:
        """返回数字人全局 ID。

        :returns: 数字人 ID。
        """
        return self._avatar_id

    def get_avatar_slug(self) -> str:
        """返回数字人稳定目录标识。

        :returns: 目录标识 `slug`。
        """
        return self._slug


class _SimpleDatasetIndex:
    """测试用的最小冻结数据集索引实现。"""

    def __init__(self, dataset_id: str) -> None:
        """初始化冻结数据集身份标识。

        :param dataset_id: 数据集标识。
        """
        #: 数据集标识。
        self._dataset_id = dataset_id

    def get_dataset_index(self) -> str:
        """返回冻结数据集唯一标识。

        :returns: 数据集 ID。
        """
        return self._dataset_id


class TestDatasetV2Pipeline(unittest.TestCase):
    """校验 `dataset_v2` 质量门禁、直写发布、局部/全量索引装配及仓储兼容加载。"""

    def _make_workspace(self, tmp: Path) -> tuple[Path, Path, bytes]:
        """在临时目录搭建最小化 `data/` 与 `dataset/` 工作区。

        :param tmp: 临时目录路径。
        :returns: `(工作区根目录, 分P1场景稿路径, 分P1场景稿字节)`。
        """
        root = tmp.resolve()
        slug = "test_avatar"
        base = root / f"data/{slug}/bilibili/video_subtitle"
        (base / "custom_collections").mkdir(parents=True, exist_ok=True)
        (root / "data/avatar.json").write_text(
            json.dumps({"records": {"1": {"slug": slug}}}, ensure_ascii=False),
            encoding="utf-8",
        )
        (root / f"data/{slug}/bilibili/material.json").write_text(
            json.dumps(
                {
                    "records": {
                        "101": {"content_type": "subtitle", "source_key": "BV1TEST0001", "cid": "1001"},
                        "102": {"content_type": "subtitle", "source_key": "BV1TEST0002", "cid": "1002"},
                    }
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (base / "custom_collections/custom-training.json").write_text(
            json.dumps({"videos": ["BV1TEST0001", "BV1TEST0002"]}, ensure_ascii=False),
            encoding="utf-8",
        )
        (base / "submissions.json").write_text(
            json.dumps(
                {
                    "submissions": [
                        {
                            "bvid": "BV1TEST0002",
                            "title": "第二期测试视频",
                            "published_at": "2021-06-10T10:00:00+00:00",
                            "pages": [{"page": 1, "cid": 1002}],
                        },
                        {
                            "bvid": "BV1TEST0001",
                            "title": "第一期测试视频",
                            "published_at": "2021-06-09T10:00:00+00:00",
                            "pages": [{"page": 1, "cid": 1001}],
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # 分 P 1 的加工稿与场景稿
        m1 = base / "materials/BV1TEST0001/1001"
        m1.mkdir(parents=True, exist_ok=True)
        sc1_text = "彤程新材估值四十多倍不算高估，可以先小仓观察两天，同时留足后手现金防继续下探。"
        (m1 / "processed.json").write_text(
            json.dumps(
                {
                    "review_issues": [],
                    "sections": [{"start_time": 10.0, "end_time": 42.5, "text": sc1_text}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        sc1_bytes = json.dumps(
            [{"key": "彤程新材", "start_time": 10.0, "end_time": 42.5, "text": sc1_text}],
            ensure_ascii=False,
            indent=2,
        ).encode("utf-8")
        sc1_path = m1 / "chunk_by_scenario.json"
        sc1_path.write_bytes(sc1_bytes)
        return root, sc1_path, sc1_bytes

    def _valid_candidate(self, sc_sha: str) -> bytes:
        """构造一份通过全部 v2 门禁的合规实战问诊候选稿。

        :param sc_sha: 对应场景稿的 SHA-256。
        :returns: UTF-8 JSON 字节。
        """
        doc = {
            "schema_version": 1,
            "scenario_sha256": sc_sha,
            "samples": [
                {
                    "question": "2021年6月上旬，若空仓投资者关注光刻胶标的彤程新材，当前价位是否合适？如果准备建仓应如何控制首仓并预留后手？",
                    "judgment": {
                        "conclusion": "现价估值合理未高估，建议小仓观察两天确认企稳，并留足后手现金防继续下探。",
                        "text": "四十多倍市盈率与其行业地位匹配，但不宜一把满仓，宜先小仓观察两日并保留充足后手资金。",
                        "original_text": [
                            {
                                "text": "可以先小仓观察两天，同时留足后手现金防继续下探",
                                "start_time": 10.0,
                                "end_time": 42.5,
                            }
                        ],
                    },
                    "scoring_points": [
                        {
                            "type": "conclusion",
                            "text": "估值合理不高估，宜小仓观察两天确认支撑并留足后手现金。",
                            "evidence": [{"start_time": 10.0, "end_time": 42.5}],
                        },
                        {
                            "type": "reason",
                            "text": "当前约四十多倍动态估值未出现明显泡沫。",
                            "evidence": [{"start_time": 10.0, "end_time": 42.5}],
                        },
                        {
                            "type": "reason",
                            "text": "预留后手资金可防范横盘后继续向下破位的风险。",
                            "evidence": [{"start_time": 10.0, "end_time": 42.5}],
                        },
                    ],
                }
            ],
        }
        return (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    def test_v2_gates_reject_defects_and_accept_cohesive_dual_question(self) -> None:
        """验证 v2 门禁放行内聚双问，并精准拦截私账、剧透、越界权限、喂饭与长文空卷。"""
        with tempfile.TemporaryDirectory() as td:
            _, _, sc_bytes = self._make_workspace(Path(td))
            sc_sha = hashlib.sha256(sc_bytes).hexdigest()

            # 合规内聚双问应通过
            self.assertEqual(validate_dataset_v2(sc_bytes, self._valid_candidate(sc_sha)), 1)

            # 1) 立场剧透拦截
            bad_spoiler = json.loads(self._valid_candidate(sc_sha).decode("utf-8"))
            bad_spoiler["samples"][0]["question"] = "2021年6月，但博主认为彤程新材不高估，应如何建仓？"
            with self.assertRaisesRegex(ValueError, "剧透博主立场"):
                validate_dataset_v2(sc_bytes, json.dumps(bad_spoiler).encode("utf-8"))

            # 2) 私账盲猜拦截
            bad_wallet = json.loads(self._valid_candidate(sc_sha).decode("utf-8"))
            bad_wallet["samples"][0]["question"] = "2021年6月，为什么他没有买彤程新材？"
            with self.assertRaisesRegex(ValueError, "私人账户底账"):
                validate_dataset_v2(sc_bytes, json.dumps(bad_wallet).encode("utf-8"))

            # 3) 越界个人权限花絮拦截
            bad_perm = json.loads(self._valid_candidate(sc_sha).decode("utf-8"))
            bad_perm["samples"][0]["scoring_points"][1]["text"] = "因创业板未满两年、交易权限不足未买入。"
            with self.assertRaisesRegex(ValueError, "个人交易权限花絮"):
                validate_dataset_v2(sc_bytes, json.dumps(bad_perm).encode("utf-8"))

            # 4) 极端字面喂饭拦截
            bad_spoon = json.loads(self._valid_candidate(sc_sha).decode("utf-8"))
            bad_spoon["samples"][0]["question"] = "2021年6月，当前约四十多倍动态估值未出现明显泡沫，彤程新材能否买？"
            with self.assertRaisesRegex(ValueError, "重合率过高"):
                validate_dataset_v2(sc_bytes, json.dumps(bad_spoon).encode("utf-8"))

            # 5) 长文空卷拦截（>=3500字）
            long_sc = json.dumps(
                [{"key": "其他内容", "start_time": 0.0, "end_time": 600.0, "text": "宏观分析" * 1000}],
                ensure_ascii=False,
            ).encode("utf-8")
            long_sha = hashlib.sha256(long_sc).hexdigest()
            empty_ds = json.dumps(
                {"schema_version": 1, "scenario_sha256": long_sha, "samples": []},
                ensure_ascii=False,
            ).encode("utf-8")
            with self.assertRaisesRegex(ValueError, "samples 为空"):
                validate_dataset_v2(long_sc, empty_ds)
            self.assertEqual(
                validate_dataset_v2(long_sc, empty_ds, allow_empty_samples=True), 0
            )

    def test_publish_to_dataset_dir_without_touching_data_and_load_via_repo(self) -> None:
        """验证直写 `dataset/<slug>/dataset_v2/` 零污染 `data/`，且索引可被仓储直连加载。"""
        with tempfile.TemporaryDirectory() as td:
            root, sc1_path, sc1_bytes = self._make_workspace(Path(td))
            sc1_sha = hashlib.sha256(sc1_bytes).hexdigest()
            cand_bytes = self._valid_candidate(sc1_sha)

            published_ds, count = publish_dataset_v2(
                sc1_path,
                cand_bytes,
                previous_sha256=None,
                dataset_id="dataset_v2",
                workspace_root=root,
            )
            self.assertEqual(count, 1)
            self.assertEqual(
                published_ds,
                root / "dataset/test_avatar/dataset_v2/BV1TEST0001/1001/dataset.json",
            )
            # 核心不变量：data/ 目录下绝对不生成 dataset.json
            self.assertFalse((sc1_path.parent / "dataset.json").exists())
            # dataset/ 下同步存在冻结场景稿
            self.assertTrue((published_ds.parent / "chunk_by_scenario.json").exists())

            # 全量模式因缺少分 P 2 应报错；局部试点模式应成功装配
            with self.assertRaisesRegex(ValueError, "全量装配失败"):
                build_dataset_v2_index(
                    root, 1, "custom-training", "dataset_v2", allow_partial=False
                )

            index_path, summary = build_dataset_v2_index(
                root, 1, "custom-training", "dataset_v2", allow_partial=True, force=True
            )
            self.assertEqual(index_path, root / "dataset/test_avatar/dataset_v2.json")
            self.assertEqual(summary["items"], 1)
            self.assertEqual(summary["total_series_active"], 2)
            self.assertEqual(summary["defensive_questions"], 1)

            # 端到端验证：agent/dataset 仓储无需改代码即可直接加载 dataset_v2.json
            repo = LocalFrozenDatasetRepository(root / "dataset")
            entity = repo.get_dataset(
                _SimpleAvatarIndex(1, "test_avatar"),
                _SimpleDatasetIndex("dataset_v2"),
            )
            self.assertEqual(entity.dataset_id, "dataset_v2")
            self.assertEqual(len(entity.items), 1)
            self.assertEqual(len(entity.steps), 1)
            units = repo.list_units_by_step(
                _SimpleAvatarIndex(1, "test_avatar"),
                _SimpleDatasetIndex("dataset_v2"),
                step=1,
            )
            self.assertEqual(len(units), 1)
            self.assertEqual(units[0].sections[0].topic_key, "彤程新材")


if __name__ == "__main__":
    unittest.main()
