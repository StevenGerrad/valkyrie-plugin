"""基于本地 `training/` 文件系统的盲测答卷分片、判分分片与历史回归题池仓储实现。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from agent.common.enums import ScoringPointType
from agent.common.index import ExperimentIndex, QuestionCoord, ResolvedAvatarIndex
from agent.training.entity.evaluation_entity import (
    PointScoreEntity,
    PointVerdict,
    PredictionShardEntity,
    QuestionAnswerEntity,
    QuestionScoreEntity,
    ScoreShardEntity,
)
from agent.training.entity.experiment_entity import EvalTrack
from agent.training.entity.regression_pool_entity import (
    PoolQuestionRefEntity,
    RegressionPoolEntity,
    RegressionSampleEntity,
)
from agent.training.storage.impl.local_file.training_paths import (
    experiment_dir,
    shared_training_lock,
    step_dir,
)
from core.file import contained_path, read_json, save


class LocalEvaluationShardRepository:
    """按强类型 `EvalTrack` 管理前向/回归答卷分片、判分分片与持久化回归题池。"""

    def __init__(self, training_root: Path) -> None:
        """绑定本地训练状态根目录（`workspace / "training"`）。

        :param training_root: 一级 `training/` 目录路径。
        """
        #: 已解析的 `training/` 根目录。
        self._training_root = training_root.resolve()
        #: 共享排他写锁。
        self._lock = shared_training_lock(self._training_root)

    def _track_subdir(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        track: EvalTrack,
        sub_folder: str,
    ) -> Path:
        """在步骤目录下定位对应评测轨道的分片子目录。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param track: 评测轨道枚举。
        :param sub_folder: `predictions` 或 `scores` 子目录名。
        :returns: 目标目录绝对路径。
        """
        track_folder_map = {
            EvalTrack.FORWARD: "forward_eval",
            EvalTrack.REGRESSION: "regression_eval",
            EvalTrack.REPAIR_VERIFY: "repair_verify_eval",
            EvalTrack.CONSOLIDATION_VERIFY: "consolidation_verify_eval",
            EvalTrack.LEAKAGE_PROBE: "leakage_probe_eval",
        }
        track_folder = track_folder_map[track]
        return contained_path(
            step_dir(self._training_root, avatar, experiment, step),
            track_folder,
            sub_folder,
        )

    def save_prediction_shard(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        track: EvalTrack,
        shard: PredictionShardEntity,
    ) -> None:
        """原子保存单个作答分片封存文件。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param track: 评测轨道枚举。
        :param shard: 作答分片实体。
        """
        with self._lock.acquire():
            target = contained_path(
                self._track_subdir(avatar, experiment, step, track, "predictions"),
                f"{shard.shard_id}.json",
            )
            save(
                target,
                {
                    "shard_id": shard.shard_id,
                    "target_generation_id": shard.target_generation_id,
                    "candidate_id": shard.candidate_id,
                    "pass_index": shard.pass_index,
                    "model_profile": shard.model_profile,
                    "actual_model_profile": shard.model_profile,
                    "requested_model_profile": shard.requested_model_profile or shard.model_profile,
                    "fallback_reason": shard.fallback_reason,
                    "submitted_at": shard.submitted_at.isoformat(),
                    "answers": [
                        {
                            "key": {"seq": a.key.seq, "sample_index": a.key.sample_index},
                            "answer": a.answer,
                            "reasoning": a.reasoning,
                            "cited_refs": list(a.cited_refs),
                        }
                        for a in shard.answers
                    ],
                },
            )

    def load_predictions_map(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        track: EvalTrack,
        *,
        candidate_id: str | None = None,
        pass_index: int | None = None,
        model_profile: str | None = None,
    ) -> dict[QuestionCoord, QuestionAnswerEntity]:
        """汇总指定步与轨道（及可选候选/遍次/模型档案）下所有已封存分片中的单题回答。"""
        pred_dir = self._track_subdir(avatar, experiment, step, track, "predictions")
        if not pred_dir.exists():
            return {}
        out: dict[QuestionCoord, QuestionAnswerEntity] = {}
        for file_path in sorted(pred_dir.glob("*.json")):
            raw = read_json(file_path)
            if candidate_id is not None and str(raw.get("candidate_id", "main")) != candidate_id:
                continue
            if pass_index is not None and int(raw.get("pass_index", 1)) != pass_index:
                continue
            if model_profile is not None and str(raw.get("model_profile", "")) != model_profile:
                continue
            for item in raw.get("answers", []):
                coord = QuestionCoord(
                    seq=int(item["key"]["seq"]),
                    sample_index=int(item["key"]["sample_index"]),
                )
                out[coord] = QuestionAnswerEntity(
                    key=coord,
                    answer=str(item["answer"]),
                    reasoning=str(item["reasoning"]),
                    cited_refs=tuple(str(r) for r in item.get("cited_refs", [])),
                )
        return out

    def delete_prediction_shard(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        track: EvalTrack,
        shard_id: str,
    ) -> None:
        """删除越界作废的单个作答分片文件。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param track: 评测轨道枚举。
        :param shard_id: 作答分片标识。
        """
        with self._lock.acquire():
            target = contained_path(
                self._track_subdir(avatar, experiment, step, track, "predictions"),
                f"{shard_id}.json",
            )
            target.unlink(missing_ok=True)

    def save_score_shard(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        track: EvalTrack,
        shard: ScoreShardEntity,
    ) -> None:
        """原子保存单个裁判分片判分文件。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param track: 评测轨道枚举。
        :param shard: 判分分片实体。
        """
        with self._lock.acquire():
            target = contained_path(
                self._track_subdir(avatar, experiment, step, track, "scores"),
                f"{shard.shard_id}.json",
            )
            save(
                target,
                {
                    "shard_id": shard.shard_id,
                    "evaluated_generation_id": shard.evaluated_generation_id,
                    "candidate_id": shard.candidate_id,
                    "pass_index": shard.pass_index,
                    "model_profile": shard.model_profile,
                    "actual_model_profile": shard.model_profile,
                    "requested_model_profile": shard.requested_model_profile or shard.model_profile,
                    "fallback_reason": shard.fallback_reason,
                    "submitted_at": shard.submitted_at.isoformat(),
                    "scores": [
                        {
                            "key": {"seq": sc.key.seq, "sample_index": sc.key.sample_index},
                            "noise_flag": sc.noise_flag,
                            "point_scores": [
                                {
                                    "point_index": pt.point_index,
                                    "type": pt.point_type.value,
                                    "verdict": pt.verdict.value,
                                    "rationale": pt.rationale,
                                }
                                for pt in sc.point_scores
                            ],
                        }
                        for sc in shard.scores
                    ],
                },
            )

    def list_score_shards(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        track: EvalTrack,
        shard_ids: list[str],
    ) -> list[ScoreShardEntity]:
        """按分片 ID 顺序读取已落盘的裁判判分实体列表。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param track: 评测轨道枚举。
        :param shard_ids: 目标裁判分片 ID 列表。
        :returns: 已存在的判分分片实体列表。
        """
        score_dir = self._track_subdir(avatar, experiment, step, track, "scores")
        if not score_dir.exists():
            return []
        out: list[ScoreShardEntity] = []
        for sid in shard_ids:
            fpath = contained_path(score_dir, f"{sid}.json")
            if not fpath.exists():
                continue
            raw = read_json(fpath)
            q_scores = tuple(
                QuestionScoreEntity(
                    key=QuestionCoord(
                        seq=int(sc["key"]["seq"]),
                        sample_index=int(sc["key"]["sample_index"]),
                    ),
                    noise_flag=bool(sc.get("noise_flag", False)),
                    point_scores=tuple(
                        PointScoreEntity(
                            point_index=int(pt["point_index"]),
                            point_type=ScoringPointType(str(pt["type"])),
                            verdict=PointVerdict(str(pt["verdict"])),
                            rationale=str(pt["rationale"]),
                        )
                        for pt in sc.get("point_scores", [])
                    ),
                )
                for sc in raw.get("scores", [])
            )
            out.append(
                ScoreShardEntity(
                    shard_id=str(raw["shard_id"]),
                    evaluated_generation_id=str(raw["evaluated_generation_id"]),
                    submitted_at=datetime.fromisoformat(str(raw["submitted_at"])),
                    scores=q_scores,
                    candidate_id=str(raw.get("candidate_id", "main")),
                    pass_index=int(raw.get("pass_index", 1)),
                    model_profile=str(raw.get("actual_model_profile") or raw.get("model_profile", "")),
                    requested_model_profile=str(
                        raw.get("requested_model_profile") or raw.get("model_profile", ""),
                    ),
                    fallback_reason=(
                        str(raw["fallback_reason"])
                        if raw.get("fallback_reason") is not None
                        else None
                    ),
                ),
            )
        return out

    def delete_score_shard(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        track: EvalTrack,
        shard_id: str,
    ) -> None:
        """删除越界或重跑作废的单个裁判分片文件。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param track: 评测轨道枚举。
        :param shard_id: 裁判分片标识。
        """
        with self._lock.acquire():
            target = contained_path(
                self._track_subdir(avatar, experiment, step, track, "scores"),
                f"{shard_id}.json",
            )
            target.unlink(missing_ok=True)

    @staticmethod
    def _dump_pool_ref(ref: PoolQuestionRefEntity) -> dict[str, Any]:
        """序列化回归题池中的单条题目引用。

        :param ref: 回归题池条目实体。
        :returns: JSON 字典。
        """
        payload: dict[str, Any] = {
            "seq": ref.coord.seq,
            "sample_index": ref.coord.sample_index,
            "step": ref.step,
            "topic_key": ref.topic_key,
            "published_at": ref.published_at.isoformat(),
        }
        if ref.related_topics:
            payload["related_topics"] = list(ref.related_topics)
        if ref.last_cited_refs:
            payload["last_cited_refs"] = list(ref.last_cited_refs)
        if ref.last_score is not None:
            payload["last_score"] = ref.last_score
        if ref.last_score_source is not None:
            payload["last_score_source"] = ref.last_score_source
        return payload

    @staticmethod
    def _parse_pool_ref(item: dict[str, Any]) -> PoolQuestionRefEntity:
        """反序列化回归题池中的单条题目引用。

        :param item: JSON 字典。
        :returns: 回归题池条目实体。
        """
        return PoolQuestionRefEntity(
            coord=QuestionCoord(
                seq=int(item["seq"]),
                sample_index=int(item["sample_index"]),
            ),
            step=int(item["step"]),
            topic_key=str(item["topic_key"]),
            published_at=datetime.fromisoformat(str(item["published_at"])),
            related_topics=tuple(str(x) for x in item.get("related_topics", [])),
            last_cited_refs=tuple(str(x) for x in item.get("last_cited_refs", [])),
            last_score=(
                float(item["last_score"])
                if item.get("last_score") is not None
                else None
            ),
            last_score_source=(
                str(item["last_score_source"])
                if item.get("last_score_source") is not None
                else None
            ),
        )

    def get_regression_pool(
        self, avatar: ResolvedAvatarIndex, experiment: ExperimentIndex,
    ) -> RegressionPoolEntity:
        """读取实验持久化的累积历史回归题池（尚未落盘时返回初始空池）。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :returns: 回归题池实体。
        """
        pool_path = (
            experiment_dir(self._training_root, avatar, experiment)
            / "regression_pool.json"
        )
        if not pool_path.exists():
            return RegressionPoolEntity(company_slots={}, general_slots=(), updated_step=0)
        raw = read_json(pool_path)
        c_slots = {
            str(comp): tuple(self._parse_pool_ref(x) for x in rows)
            for comp, rows in raw.get("company_slots", {}).items()
        }
        g_slots = tuple(self._parse_pool_ref(x) for x in raw.get("general_slots", []))
        return RegressionPoolEntity(
            company_slots=c_slots,
            general_slots=g_slots,
            updated_step=int(raw.get("updated_step", 0)),
        )

    def save_regression_pool(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        pool: RegressionPoolEntity,
    ) -> None:
        """原子保存更新后的累积历史回归题池。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param pool: 回归题池实体。
        """
        with self._lock.acquire():
            pool_path = (
                experiment_dir(self._training_root, avatar, experiment)
                / "regression_pool.json"
            )
            save(
                pool_path,
                {
                    "company_slots": {
                        comp: [self._dump_pool_ref(r) for r in rows]
                        for comp, rows in sorted(pool.company_slots.items())
                    },
                    "general_slots": [self._dump_pool_ref(r) for r in pool.general_slots],
                    "updated_step": pool.updated_step,
                },
            )

    def save_regression_sample(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        sample: RegressionSampleEntity,
    ) -> None:
        """原子保存单步抽取的历史回归题样本清单。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param sample: 回归抽样清单实体。
        """
        with self._lock.acquire():
            target = (
                step_dir(self._training_root, avatar, experiment, step)
                / "regression_eval"
                / "sample.json"
            )
            save(
                target,
                {
                    "step": sample.step,
                    "excluded_topics": list(sample.excluded_topics),
                    "sampled": [self._dump_pool_ref(r) for r in sample.sampled],
                },
            )
