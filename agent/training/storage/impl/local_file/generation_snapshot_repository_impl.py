"""基于本地 `training/` 文件系统的数字人演化版本快照（workspace -> candidate -> generations）仓储实现。"""

from __future__ import annotations

import hashlib
from pathlib import Path
import shutil

from agent.common.errors import SubmissionValidationError
from agent.common.index import (
    ExperimentIndex,
    GenerationIndex,
    ResolvedAvatarIndex,
)
from agent.training.entity.generation_entity import GenerationVersionEntity
from agent.training.storage.impl.local_file.training_paths import (
    experiment_dir,
    require_generation_id,
    shared_training_lock,
    step_dir,
)
from core.file import contained_path, save


def _compute_dir_manifest(root_dir: Path) -> dict[str, str]:
    """扫描快照目录下全部文件的相对路径与字节 SHA-256。

    :param root_dir: 快照根目录。
    :returns: `相对路径 -> sha256` 有序字典。
    """
    manifest: dict[str, str] = {}
    for item in sorted(root_dir.rglob("*")):
        if item.is_file():
            rel = item.relative_to(root_dir).as_posix()
            manifest[rel] = hashlib.sha256(item.read_bytes()).hexdigest()
    return manifest


class LocalGenerationSnapshotRepository:
    """在 `training/<slug>/<experiment_id>/` 内同盘原子管理数字人草稿沙箱、只读候选与正式代际库。"""

    def __init__(self, training_root: Path, skeleton_dir: Path) -> None:
        """绑定本地训练目录与首步冷启动使用的标准空白骨架目录。

        :param training_root: 一级 `training/` 目录路径。
        :param skeleton_dir: 标准空白数字人骨架目录路径。
        """
        #: 已解析的 `training/` 根目录。
        self._training_root = training_root.resolve()
        #: 已解析的标准空白数字人骨架目录。
        self._skeleton_dir = skeleton_dir.resolve()
        #: 共享排他写锁。
        self._lock = shared_training_lock(self._training_root)

    def skeleton_skill_dir(self) -> str:
        """返回无父代基线（冷启动首步）所用的标准空白数字人骨架规范路径字符串。

        :returns: 规范化的骨架目录路径。
        """
        return self._skeleton_dir.as_posix()

    def _workspace_path(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
    ) -> Path:
        """计算指定步 `workspace` 绝对路径。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基步号。
        :returns: `workspace` 绝对路径。
        """
        return contained_path(
            step_dir(self._training_root, avatar, experiment, step), "workspace",
        )

    def _candidate_gen_path(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        generation: GenerationIndex,
    ) -> Path:
        """计算指定步候选版本根目录绝对路径。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基步号。
        :param generation: 候选版本身份索引。
        :returns: `candidate/<gen_id>` 绝对路径。
        """
        gen_id = require_generation_id(generation)
        return contained_path(
            step_dir(self._training_root, avatar, experiment, step),
            "candidate",
            gen_id,
        )

    def _generation_path(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        generation: GenerationIndex,
    ) -> Path:
        """计算正式代际版本根目录绝对路径。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param generation: 正式代际版本身份索引。
        :returns: `generations/<gen_id>` 绝对路径。
        """
        gen_id = require_generation_id(generation)
        return contained_path(
            experiment_dir(self._training_root, avatar, experiment),
            "generations",
            gen_id,
        )

    def step_workspace_dir(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
    ) -> str:
        """实时计算指定步 `workspace` 规范路径字符串。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基步号。
        :returns: 规范路径字符串。
        """
        return self._workspace_path(avatar, experiment, step).as_posix()

    def candidate_skill_dir(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        generation: GenerationIndex,
    ) -> str:
        """实时计算指定步只读候选 `skill/` 规范路径字符串。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基步号。
        :param generation: 候选版本身份索引。
        :returns: 规范路径字符串。
        """
        return contained_path(
            self._candidate_gen_path(avatar, experiment, step, generation), "skill",
        ).as_posix()

    def generation_skill_dir(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        generation: GenerationIndex,
    ) -> str:
        """实时计算正式代际只读 `skill/` 规范路径字符串。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param generation: 正式版本身份索引。
        :returns: 规范路径字符串。
        """
        return contained_path(
            self._generation_path(avatar, experiment, generation), "skill",
        ).as_posix()

    def prepare_workspace(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        parent_generation: GenerationIndex | None,
    ) -> str:
        """初始化或重置指定训练步的 `workspace/` 草稿沙箱并清理残留 `candidate/`。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基步号。
        :param parent_generation: 父代正式版本索引，首步为空。
        :returns: 初始化完成的 `workspace` 规范路径字符串。
        """
        with self._lock.acquire():
            sdir = step_dir(self._training_root, avatar, experiment, step)
            workspace_dir = contained_path(sdir, "workspace")
            candidate_root = contained_path(sdir, "candidate")
            if workspace_dir.exists():
                shutil.rmtree(workspace_dir)
            if candidate_root.exists():
                shutil.rmtree(candidate_root)

            source_dir = (
                contained_path(
                    self._generation_path(avatar, experiment, parent_generation),
                    "skill",
                )
                if parent_generation is not None
                else self._skeleton_dir
            )
            if not source_dir.exists():
                raise OSError(f"数字人基线或骨架目录不存在：{source_dir}")
            shutil.copytree(source_dir, workspace_dir)
            return workspace_dir.as_posix()

    def seal_candidate(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        version: GenerationVersionEntity,
    ) -> str:
        """校验 `workspace/SKILL.md` 后写入版本实体元数据与哈希清单，并同盘原子封存为只读候选。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param version: 待封存的数字人代际版本实体。
        :returns: 封存后的只读候选 `skill/` 规范路径字符串。
        """
        with self._lock.acquire():
            workspace_dir = self._workspace_path(avatar, experiment, version.trained_step)
            skill_md = workspace_dir / "SKILL.md"
            if not skill_md.exists() or not skill_md.read_text(encoding="utf-8").strip():
                raise SubmissionValidationError(
                    f"训练工作区缺少有效非空的 SKILL.md：{workspace_dir}",
                )

            cand_gen_dir = self._candidate_gen_path(
                avatar, experiment, version.trained_step, version,
            )
            if cand_gen_dir.exists():
                shutil.rmtree(cand_gen_dir)
            cand_gen_dir.mkdir(parents=True, exist_ok=True)
            cand_skill_dir = cand_gen_dir / "skill"

            shutil.move(str(workspace_dir), str(cand_skill_dir))

            save(
                cand_gen_dir / "version.json",
                {
                    "generation_id": version.generation_id,
                    "parent_ids": list(version.parent_ids),
                    "trained_step": version.trained_step,
                    "change_summary": version.change_summary,
                    "created_at": version.created_at.isoformat(),
                },
            )
            save(cand_gen_dir / "manifest.json", _compute_dir_manifest(cand_skill_dir))
            return cand_skill_dir.as_posix()

    def promote_candidate(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        generation: GenerationIndex,
    ) -> str:
        """将指定步的候选快照同盘原子移入正式 `generations/` 库。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基步号。
        :param generation: 待晋升的候选版本身份索引。
        :returns: 正式晋升后的 `generations/<gen_id>/skill` 规范路径字符串。
        """
        with self._lock.acquire():
            src_gen_dir = self._candidate_gen_path(avatar, experiment, step, generation)
            if not src_gen_dir.exists():
                raise OSError(f"待晋升的候选版本目录不存在：{src_gen_dir}")
            dst_gen_dir = self._generation_path(avatar, experiment, generation)
            if dst_gen_dir.exists():
                raise FileExistsError(f"正式版本目录已存在，禁止覆盖：{dst_gen_dir}")
            dst_gen_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src_gen_dir), str(dst_gen_dir))
            return (dst_gen_dir / "skill").as_posix()
