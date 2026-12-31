"""基于本地工作区 `dataset/` 文件系统的冻结数据集只读仓储实现（严格物理隔离于 `data/` 与 `training/`）。"""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
import logging
from pathlib import Path
import re
from typing import Any

from agent.common.constants import GENERIC_TOPIC_KEYS
from agent.common.enums import ScoringPointType
from agent.common.index import DatasetIndex, QuestionCoord, ResolvedAvatarIndex
from agent.dataset.entity.dataset_entity import (
    DatasetItemMetaEntity,
    DatasetStepEntity,
    DatasetUnitEntity,
    EvalSampleEntity,
    FrozenDatasetEntity,
    OriginalQuoteEntity,
    ScoringPointEntity,
    SourceVideoAnchor,
    TrainingSectionEntity,
)
from core.file import contained_path, read_json
from ingestion.entity.platform import Platform

logger = logging.getLogger(__name__)

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")


class LocalFrozenDatasetRepository:
    """从受控的 `dataset/<slug>/` 根目录只读加载冻结数据集并执行完整性校验。"""

    def __init__(self, dataset_root: Path) -> None:
        """绑定本地冻结数据集根目录（`workspace / "dataset"`）。

        :param dataset_root: 存放各数字人冻结数据集的一级 `dataset/` 目录路径。
        """
        #: 已解析的 `dataset/` 根目录绝对路径。
        self._dataset_root = dataset_root.resolve()
        #: 按 `(avatar_id, dataset_id)` 缓存已扫描至某序号的规范命名主体集合，避免重复读盘且绝不触碰未来序号。
        self._known_topics_by_seq: dict[tuple[int, str], tuple[int, set[str]]] = {}

    @staticmethod
    def _validate_and_build_entity(
        avatar_id: int,
        expected_slug: str,
        expected_dataset_id: str,
        raw: dict[str, Any],
    ) -> FrozenDatasetEntity:
        """将索引 JSON 转换为聚合根实体，并强制执行连续性与身份锚点交叉校验。

        :param avatar_id: 请求的数字人 ID。
        :param expected_slug: 已由采集模块核验的数字人 slug。
        :param expected_dataset_id: 请求的数据集 ID。
        :param raw: 解析后的索引字典。
        :returns: 校验通过的冻结数据集实体。
        :raises ValueError: 版本、归属、连续序号或身份锚点对不一致。
        """
        if raw.get("schema_version") != 1:
            raise ValueError(f"不支持的数据集 schema_version：{raw.get('schema_version')}")
        if raw.get("dataset_id") != expected_dataset_id:
            raise ValueError("数据集索引内的 dataset_id 与文件名不一致")
        if raw.get("avatar_id") != avatar_id or raw.get("slug") != expected_slug:
            raise ValueError("数据集索引归属的数字人 ID 或 slug 不匹配")

        items_raw = raw.get("items")
        steps_raw = raw.get("steps")
        if not isinstance(items_raw, list) or not items_raw:
            raise ValueError("数据集 items 列表为空或结构无效")
        if not isinstance(steps_raw, list) or not steps_raw:
            raise ValueError("数据集 steps 列表为空或结构无效")

        items: list[DatasetItemMetaEntity] = []
        prev_published_at: datetime | None = None
        for expected_seq, row in enumerate(items_raw, 1):
            if row["seq"] != expected_seq:
                raise ValueError(f"items 序号断号：期望 {expected_seq}，实际 {row['seq']}")
            pub_dt = datetime.fromisoformat(str(row["published_at"]))
            if prev_published_at is not None and pub_dt < prev_published_at:
                raise ValueError(
                    f"items 发布时间倒挂：seq={expected_seq} ({pub_dt.isoformat()}) "
                    f"早于 seq={expected_seq - 1} ({prev_published_at.isoformat()})",
                )
            prev_published_at = pub_dt
            items.append(
                DatasetItemMetaEntity(
                    seq=int(row["seq"]),
                    ep=int(row["ep"]),
                    bvid=str(row["bvid"]),
                    cid=str(row["cid"]),
                    material_id=(
                        int(row["material_id"])
                        if row.get("material_id") is not None
                        else None
                    ),
                    title=str(row["title"]),
                    published_at=pub_dt,
                    scenario_file=str(row["scenario_file"]),
                    scenario_sha256=str(row["scenario_sha256"]),
                    dataset_file=str(row["dataset_file"]),
                    dataset_sha256=str(row["dataset_sha256"]),
                ),
            )

        # 交叉校验 steps 的位置区间与物理 (bvid, cid) 身份锚点列表完全一致
        steps: list[DatasetStepEntity] = []
        flattened_seqs: list[int] = []
        for expected_step, st in enumerate(steps_raw, 1):
            if st["step"] != expected_step:
                raise ValueError(f"steps 步号断号：期望 {expected_step}，实际 {st['step']}")
            seqs = tuple(int(s) for s in st["seqs"])
            videos = tuple(
                SourceVideoAnchor(bvid=str(v["bvid"]), cid=str(v["cid"]))
                for v in st["videos"]
            )
            if not seqs or len(seqs) != len(videos):
                raise ValueError(f"step={expected_step} 的 seqs 与 videos 数量不一致")
            if st["start_seq"] != seqs[0] or st["end_seq"] != seqs[-1]:
                raise ValueError(f"step={expected_step} 的 start_seq/end_seq 与 seqs 首尾不一致")
            for seq_no, anchor in zip(seqs, videos):
                if seq_no < 1 or seq_no > len(items):
                    raise ValueError(f"step={expected_step} 引用了越界的 seq={seq_no}")
                target_item = items[seq_no - 1]
                if anchor.bvid != target_item.bvid or anchor.cid != target_item.cid:
                    raise ValueError(
                        f"step={expected_step} seq={seq_no} 身份锚点错位："
                        f"({anchor.bvid}, {anchor.cid}) != ({target_item.bvid}, {target_item.cid})",
                    )
            first_pub = items[seqs[0] - 1].published_at
            last_pub = items[seqs[-1] - 1].published_at
            pub_from = datetime.fromisoformat(str(st["published_from"]))
            pub_to = datetime.fromisoformat(str(st["published_to"]))
            if pub_from != first_pub or pub_to != last_pub:
                raise ValueError(f"step={expected_step} 的起止发布时间与首末条目不一致")
            if steps and pub_from < steps[-1].published_to:
                raise ValueError(
                    f"steps 发布时间倒挂：step={expected_step} ({pub_from.isoformat()}) "
                    f"早于 step={expected_step - 1} ({steps[-1].published_to.isoformat()})",
                )
            steps.append(
                DatasetStepEntity(
                    step=expected_step,
                    start_seq=int(st["start_seq"]),
                    end_seq=int(st["end_seq"]),
                    seqs=seqs,
                    videos=videos,
                    published_from=pub_from,
                    published_to=pub_to,
                ),
            )
            flattened_seqs.extend(seqs)

        if flattened_seqs != list(range(1, len(items) + 1)):
            raise ValueError("steps 展开后未严格连续覆盖 1..N 全部资料条目")

        return FrozenDatasetEntity(
            dataset_id=expected_dataset_id,
            title=str(raw["title"]),
            avatar_id=avatar_id,
            slug=expected_slug,
            source_channel=Platform(str(raw["source_channel"])),
            source_series=str(raw["source_series"]),
            created_at=datetime.fromisoformat(str(raw["created_at"])),
            items=tuple(items),
            steps=tuple(steps),
        )

    @staticmethod
    def _read_verified_json(
        avatar_dataset_dir: Path, rel_path: str, expected_sha256: str,
    ) -> Any:
        """读取冻结子文件并强制核验其字节级 SHA-256 与索引摘要一致。

        :param avatar_dataset_dir: `dataset/<slug>` 目录。
        :param rel_path: 索引中记录的相对路径。
        :param expected_sha256: 索引中记录的预期 SHA-256。
        :returns: 反序列化后的 JSON 对象。
        :raises OSError: 文件缺失、路径逃逸、哈希不符或 JSON 损坏。
        """
        try:
            file_path = contained_path(avatar_dataset_dir, *Path(rel_path).parts)
        except ValueError as exc:
            raise OSError(f"冻结数据集子文件路径非法：{rel_path}") from exc
        if not file_path.exists():
            raise OSError(f"冻结数据集子文件缺失：{rel_path}")
        raw_bytes = file_path.read_bytes()
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if actual_sha != expected_sha256:
            raise OSError(f"冻结数据集文件哈希被篡改或不匹配：{rel_path}")
        try:
            return json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OSError(f"冻结数据集子文件 JSON 损坏：{rel_path}") from exc

    @staticmethod
    def _infer_sample_topics(
        raw_chunks: list[dict[str, Any]],
        raw_sample: dict[str, Any],
        known_named_topics: set[str],
    ) -> tuple[str, tuple[str, ...]]:
        """根据采分点证据区间与题干已登记主体词表，联合提取首要主题与全部关联命名主体。

        当考题出自“其他内容/账户复盘”等综合段落或同时对比多家公司时，自动从题面补齐
        截止当前序号已出现过的规范主体名称，确保后续任一关联主体观点更新时能精准覆盖旧题。

        :param raw_chunks: 该期冻结的四字段场景块列表。
        :param raw_sample: 单道评测样本字典。
        :param known_named_topics: 截止当前资料序号已登记的规范命名主体集合。
        :returns: `(首要主题标签, 去重有序的全部关联命名主体元组)`。
        """
        span_to_key = {
            (float(c["start_time"]), float(c["end_time"])): str(c["key"])
            for c in raw_chunks
        }
        matched_keys: set[str] = set()
        for pt in raw_sample.get("scoring_points", []):
            for ev in pt.get("evidence", []):
                es, ee = float(ev["start_time"]), float(ev["end_time"])
                key = span_to_key.get((es, ee))
                if key:
                    matched_keys.add(key)
                else:
                    for chunk in raw_chunks:
                        cs, ce = float(chunk["start_time"]), float(chunk["end_time"])
                        if min(ee, ce) - max(es, cs) > 0.05:
                            matched_keys.add(str(chunk["key"]))

        named_set = {k for k in matched_keys if k not in GENERIC_TOPIC_KEYS}
        question_text = str(raw_sample.get("question", ""))
        for candidate in known_named_topics:
            if len(candidate) >= 2 and candidate in question_text:
                named_set.add(candidate)

        related_named = tuple(sorted(named_set))
        if related_named:
            return related_named[0], related_named
        if matched_keys:
            return sorted(matched_keys)[0], ()
        return "其他", ()

    def _collect_known_topics_up_to(
        self,
        catalog: FrozenDatasetEntity,
        avatar_dir: Path,
        up_to_seq: int,
    ) -> set[str]:
        """增量收集 `1..up_to_seq` 范围内已出现过的全部规范命名主体（严格不读取 `> up_to_seq` 的未来资料）。

        :param catalog: 冻结数据集实体。
        :param avatar_dir: 数字人数据集根目录。
        :param up_to_seq: 允许扫描的最大连续资料序号（含）。
        :returns: 规范命名主体字符串集合。
        """
        cache_key = (catalog.avatar_id, catalog.dataset_id)
        cached_seq, cached_topics = self._known_topics_by_seq.get(cache_key, (0, set()))
        topics = set(cached_topics)
        if up_to_seq > cached_seq:
            upper = min(up_to_seq, len(catalog.items))
            for s_no in range(cached_seq + 1, upper + 1):
                item_meta = catalog.get_item_by_seq(s_no)
                if item_meta is None:
                    continue
                chunks = self._read_verified_json(
                    avatar_dir, item_meta.scenario_file, item_meta.scenario_sha256,
                )
                for ch in chunks:
                    k = str(ch["key"])
                    if k not in GENERIC_TOPIC_KEYS:
                        topics.add(k)
            self._known_topics_by_seq[cache_key] = (upper, set(topics))
        return topics

    def get_dataset(
        self, avatar: ResolvedAvatarIndex, dataset: DatasetIndex,
    ) -> FrozenDatasetEntity | None:
        """读取指定数字人下某份冻结数据集的索引与步骤划分，并执行身份锚点交叉校验。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param dataset: 数据集身份索引。
        :returns: 冻结数据集实体；目标数据集索引不存在时返回 None。
        :raises LookupError: 数据集标识格式非法。
        :raises OSError: 索引损坏或校验失败。
        """
        avatar_id = avatar.get_avatar_index()
        slug = avatar.get_avatar_slug()
        dataset_id = dataset.get_dataset_index()
        if not _ID_RE.fullmatch(dataset_id):
            raise LookupError(f"非法的数据集标识格式：{dataset_id}")
        try:
            avatar_dir = contained_path(self._dataset_root, slug)
            index_path = contained_path(avatar_dir, f"{dataset_id}.json")
        except ValueError as exc:
            raise OSError(f"数据集目录路径非法：{exc}") from exc
        if not index_path.exists():
            return None
        try:
            raw = read_json(index_path)
            return self._validate_and_build_entity(avatar_id, slug, dataset_id, raw)
        except (KeyError, TypeError, ValueError, OSError) as exc:
            logger.error("加载冻结数据集索引失败 dataset_id=%s err=%s", dataset_id, exc)
            raise OSError(f"冻结数据集索引无效：{exc}") from exc

    def list_units_by_step(
        self, avatar: ResolvedAvatarIndex, dataset: DatasetIndex, step: int,
    ) -> list[DatasetUnitEntity]:
        """按发布时间正序加载指定 step 内全部资料单元的通用训练段落。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param dataset: 数据集身份索引。
        :param step: 1 基训练步号。
        :returns: 训练资料单元列表；数据集或步号不存在时返回空列表。
        :raises OSError: 底层文件缺失、损坏或哈希校验失败。
        """
        catalog = self.get_dataset(avatar, dataset)
        if catalog is None:
            return []
        step_entity = catalog.get_step(step)
        if step_entity is None:
            return []

        avatar_dir = contained_path(self._dataset_root, catalog.slug)
        units: list[DatasetUnitEntity] = []
        for seq_no in step_entity.seqs:
            meta = catalog.get_item_by_seq(seq_no)
            if meta is None:
                raise OSError(f"索引内部缺失 seq={seq_no}")
            raw_chunks = self._read_verified_json(
                avatar_dir, meta.scenario_file, meta.scenario_sha256,
            )
            sections = tuple(
                TrainingSectionEntity(
                    section_index=idx,
                    topic_key=str(chunk["key"]),
                    locator=f"t={chunk['start_time']}-{chunk['end_time']}",
                    content=str(chunk["text"]),
                )
                for idx, chunk in enumerate(raw_chunks, 1)
            )
            source_id = f"{catalog.source_channel.value}:{meta.bvid}:{meta.cid}"
            units.append(
                DatasetUnitEntity(
                    step=step,
                    seq=meta.seq,
                    source_id=source_id,
                    published_at=meta.published_at,
                    title=meta.title,
                    sections=sections,
                ),
            )
        return units

    def get_eval_samples_by_seqs(
        self, avatar: ResolvedAvatarIndex, dataset: DatasetIndex, seqs: list[int],
    ) -> dict[int, list[EvalSampleEntity]]:
        """按资料序号批量读取冻结评测样本与采分点。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param dataset: 数据集身份索引。
        :param seqs: 待读取的 1 基资料序号列表。
        :returns: `seq -> list[EvalSampleEntity]` 映射字典。
        :raises LookupError: 数据集不存在。
        :raises OSError: 文件缺失、损坏或哈希不符。
        """
        catalog = self.get_dataset(avatar, dataset)
        if catalog is None:
            raise LookupError(f"冻结数据集不存在：{dataset.get_dataset_index()}")

        if not seqs:
            return {}
        avatar_dir = contained_path(self._dataset_root, catalog.slug)
        known_topics = self._collect_known_topics_up_to(catalog, avatar_dir, max(seqs))
        result: dict[int, list[EvalSampleEntity]] = {}
        for seq_no in dict.fromkeys(seqs):
            meta = catalog.get_item_by_seq(seq_no)
            if meta is None:
                continue
            raw_chunks = self._read_verified_json(
                avatar_dir, meta.scenario_file, meta.scenario_sha256,
            )
            raw_eval = self._read_verified_json(
                avatar_dir, meta.dataset_file, meta.dataset_sha256,
            )
            samples: list[EvalSampleEntity] = []
            for s_idx, sample in enumerate(raw_eval.get("samples", []), 1):
                topic_key, related_topics = self._infer_sample_topics(
                    raw_chunks, sample, known_topics,
                )
                judgment = sample["judgment"]
                quotes = tuple(
                    OriginalQuoteEntity(
                        locator=f"t={q['start_time']}-{q['end_time']}",
                        text=str(q["text"]),
                    )
                    for q in judgment.get("original_text", [])
                )
                points = tuple(
                    ScoringPointEntity(
                        point_index=p_idx,
                        point_type=ScoringPointType(str(pt["type"])),
                        text=str(pt["text"]),
                        locators=tuple(
                            f"t={ev['start_time']}-{ev['end_time']}"
                            for ev in pt.get("evidence", [])
                        ),
                    )
                    for p_idx, pt in enumerate(sample.get("scoring_points", []), 1)
                )
                samples.append(
                    EvalSampleEntity(
                        coord=QuestionCoord(seq=meta.seq, sample_index=s_idx),
                        published_at=meta.published_at,
                        topic_key=topic_key,
                        question=str(sample["question"]),
                        conclusion=str(judgment["conclusion"]),
                        judgment_text=str(judgment["text"]),
                        quotes=quotes,
                        scoring_points=points,
                        related_topics=related_topics,
                    ),
                )
            result[seq_no] = samples
        return result
