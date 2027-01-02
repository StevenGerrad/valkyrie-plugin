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
from agent.training.entity.experiment_entity import skill_version_dir_parts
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

    def __init__(
        self,
        training_root: Path,
        skill_root: Path,
        *,
        avatars_root: Path | None = None,
        skeleton_dir_override: Path | None = None,
    ) -> None:
        """绑定本地训练目录、通用驱动 Skill 根目录与博主专属蓝图根目录。

        :param training_root: 一级 `training/` 目录路径。
        :param skill_root: 存放通用驱动 Skill 包的 `agent/training/skill/` 根目录路径。
        :param avatars_root: 可选存放博主专属教授蓝图的 `agent/training/avatars/` 根目录路径（默认与 `skill_root` 同级）。
        :param skeleton_dir_override: 可选的空白骨架目录覆盖路径（供显式命令行参数或测试夹具使用）。
        """
        #: 已解析的 `training/` 根目录。
        self._training_root = training_root.resolve()
        #: 已解析的 `agent/training/skill/` 根目录。
        self._skill_root = skill_root.resolve()
        #: 已解析的 `agent/training/avatars/` 根目录。
        self._avatars_root = (
            avatars_root.resolve()
            if avatars_root is not None
            else (self._skill_root.parent / "avatars").resolve()
        )
        #: 可选的显式空白骨架覆盖目录。
        self._skeleton_dir_override = (
            skeleton_dir_override.resolve() if skeleton_dir_override is not None else None
        )
        #: 共享排他写锁。
        self._lock = shared_training_lock(self._training_root)

    def _resolve_avatar_blueprint_root(
        self,
        avatar: ResolvedAvatarIndex,
        avatar_blueprint_version: str,
    ) -> Path:
        """按博主 `slug` 与三段式蓝图版本号解析 `agent/training/avatars/<slug>/vX/vX_Y/vX_Y_Z` 目录。"""
        p_maj, p_min, p_pat = skill_version_dir_parts(avatar_blueprint_version)
        return contained_path(
            self._avatars_root, avatar.get_avatar_slug(), p_maj, p_min, p_pat,
        )

    def avatar_blueprint_dir(
        self,
        avatar: ResolvedAvatarIndex,
        avatar_blueprint_version: str,
    ) -> str:
        """返回博主专属版本化教授蓝图根目录规范路径字符串。"""
        return self._resolve_avatar_blueprint_root(avatar, avatar_blueprint_version).as_posix()

    def professor_catalog_path(
        self,
        avatar: ResolvedAvatarIndex,
        avatar_blueprint_version: str,
    ) -> str:
        """返回博主专属教授参考目录菜单文件（`professor-catalog.md`）规范路径字符串。"""
        return contained_path(
            self._resolve_avatar_blueprint_root(avatar, avatar_blueprint_version),
            "professor-catalog.md",
        ).as_posix()

    def _resolve_skeleton_path(
        self,
        skill_version: str,
        *,
        avatar: ResolvedAvatarIndex | None = None,
        avatar_blueprint_version: str | None = None,
    ) -> Path:
        """解析冷启动空白数字人骨架目录路径（`v0.2.x` 优先走博主专属蓝图，旧版兼容 `skill/` 内置骨架）。"""
        if self._skeleton_dir_override is not None:
            return self._skeleton_dir_override
        if avatar is not None and avatar_blueprint_version:
            return contained_path(
                self._resolve_avatar_blueprint_root(avatar, avatar_blueprint_version),
                "avatar-skeleton",
            )
        p_maj, p_min, p_pat = skill_version_dir_parts(skill_version)
        return contained_path(
            self._skill_root, p_maj, p_min, p_pat, "distill-avatar", "assets", "avatar-skeleton",
        )

    def skeleton_skill_dir(
        self,
        skill_version: str,
        *,
        avatar: ResolvedAvatarIndex | None = None,
        avatar_blueprint_version: str | None = None,
    ) -> str:
        """返回指定实验版本对应的冷启动空白数字人骨架规范路径字符串。"""
        return self._resolve_skeleton_path(
            skill_version,
            avatar=avatar,
            avatar_blueprint_version=avatar_blueprint_version,
        ).as_posix()

    @staticmethod
    def _is_default_candidate(candidate_id: str | None) -> bool:
        """判断是否沿用默认单路 `workspace/` 与 `candidate/<gen_id>` 目录布局。"""
        return candidate_id is None or candidate_id in ("", "main")

    def _workspace_path(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        candidate_id: str | None = None,
    ) -> Path:
        """计算指定步草稿沙箱绝对路径。"""
        sdir = step_dir(self._training_root, avatar, experiment, step)
        if self._is_default_candidate(candidate_id):
            return contained_path(sdir, "workspace")
        return contained_path(sdir, "workspaces", str(candidate_id))

    def _candidate_gen_path(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        generation: GenerationIndex,
        candidate_id: str | None = None,
    ) -> Path:
        """计算指定步候选版本根目录绝对路径。"""
        gen_id = require_generation_id(generation)
        folder = gen_id if self._is_default_candidate(candidate_id) else f"{gen_id}__{candidate_id}"
        return contained_path(
            step_dir(self._training_root, avatar, experiment, step),
            "candidate",
            folder,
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
        *,
        candidate_id: str | None = None,
    ) -> str:
        """实时计算指定步草稿沙箱规范路径字符串。"""
        return self._workspace_path(avatar, experiment, step, candidate_id).as_posix()

    def candidate_skill_dir(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        generation: GenerationIndex,
        *,
        candidate_id: str | None = None,
    ) -> str:
        """实时计算指定步只读候选 `skill/` 规范路径字符串。"""
        return contained_path(
            self._candidate_gen_path(avatar, experiment, step, generation, candidate_id),
            "skill",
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
        *,
        skill_version: str,
        avatar_blueprint_version: str | None = None,
        candidate_id: str | None = None,
        source_skill_dir: str | None = None,
    ) -> str:
        """初始化或重置指定训练步的草稿沙箱。"""
        with self._lock.acquire():
            sdir = step_dir(self._training_root, avatar, experiment, step)
            workspace_dir = self._workspace_path(avatar, experiment, step, candidate_id)
            if workspace_dir.exists():
                shutil.rmtree(workspace_dir)

            if self._is_default_candidate(candidate_id) and source_skill_dir is None:
                candidate_root = contained_path(sdir, "candidate")
                if candidate_root.exists():
                    shutil.rmtree(candidate_root)

            if source_skill_dir is not None:
                source_dir = Path(source_skill_dir).resolve()
            elif parent_generation is not None:
                source_dir = contained_path(
                    self._generation_path(avatar, experiment, parent_generation),
                    "skill",
                )
            elif self._skeleton_dir_override is None and avatar_blueprint_version:
                # v0.2.x+ 零空模板冷启动：不拷贝任何预置业务 .md，仅初始化空工作区与空溯源元文件
                refs_dir = workspace_dir / "references"
                refs_dir.mkdir(parents=True, exist_ok=True)
                save(
                    refs_dir / "provenance.json",
                    {"schema_version": 1, "generation_id": "v0000", "nodes": {}},
                )
                save(
                    refs_dir / "provenance_archive.json",
                    {"schema_version": 1, "archived_nodes": {}},
                )
                return workspace_dir.as_posix()
            else:
                source_dir = self._resolve_skeleton_path(
                    skill_version,
                    avatar=avatar,
                    avatar_blueprint_version=avatar_blueprint_version,
                )

            if not source_dir.exists():
                raise OSError(f"数字人基线或骨架目录不存在：{source_dir}")
            workspace_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source_dir, workspace_dir)
            return workspace_dir.as_posix()

    def seal_candidate(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        version: GenerationVersionEntity,
        *,
        candidate_id: str | None = None,
        remove_workspace: bool = True,
    ) -> str:
        """校验 `SKILL.md` 后写入版本实体元数据与哈希清单，并同盘原子封存为只读候选。"""
        with self._lock.acquire():
            workspace_dir = self._workspace_path(
                avatar, experiment, version.trained_step, candidate_id,
            )
            skill_md = workspace_dir / "SKILL.md"
            if not skill_md.exists() or not skill_md.read_text(encoding="utf-8").strip():
                raise SubmissionValidationError(
                    f"训练工作区缺少有效非空的 SKILL.md：{workspace_dir}",
                )

            cand_gen_dir = self._candidate_gen_path(
                avatar, experiment, version.trained_step, version, candidate_id,
            )
            if cand_gen_dir.exists():
                shutil.rmtree(cand_gen_dir)
            cand_gen_dir.mkdir(parents=True, exist_ok=True)
            cand_skill_dir = cand_gen_dir / "skill"

            # 先完整复制到只读候选目录，再按调用方要求决定是否立即清理草稿目录；
            # 兼容 Windows 下 Codex 子进程以 -C 占用草稿目录 CWD 句柄，同时允许状态机先提交乐观锁再清理。
            shutil.copytree(workspace_dir, cand_skill_dir)
            if remove_workspace:
                shutil.rmtree(workspace_dir, ignore_errors=True)

            save(
                cand_gen_dir / "version.json",
                {
                    "generation_id": version.generation_id,
                    "candidate_id": candidate_id or "main",
                    "parent_ids": list(version.parent_ids),
                    "trained_step": version.trained_step,
                    "change_summary": version.change_summary,
                    "created_at": version.created_at.isoformat(),
                },
            )
            save(cand_gen_dir / "manifest.json", _compute_dir_manifest(cand_skill_dir))
            return cand_skill_dir.as_posix()

    def cleanup_workspace(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        *,
        candidate_id: str | None = None,
    ) -> None:
        """在状态机乐观锁持久化成功后尽力清理草稿工作区目录。"""
        with self._lock.acquire():
            wpath = self._workspace_path(avatar, experiment, step, candidate_id)
            if wpath.exists():
                shutil.rmtree(wpath, ignore_errors=True)

    def cleanup_sealed_candidate_only(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        generation: GenerationIndex,
        *,
        candidate_id: str | None = None,
    ) -> None:
        """在乐观锁冲突回滚时仅清理未生效的只读候选拷贝，完整保留原始草稿工作区。"""
        with self._lock.acquire():
            cpath = self._candidate_gen_path(avatar, experiment, step, generation, candidate_id)
            if cpath.exists():
                shutil.rmtree(cpath, ignore_errors=True)

    def promote_candidate(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        generation: GenerationIndex,
        *,
        candidate_id: str | None = None,
        replace_existing: bool = False,
    ) -> str:
        """将指定步的候选快照同盘原子移入正式 `generations/` 库。"""
        with self._lock.acquire():
            src_gen_dir = self._candidate_gen_path(
                avatar, experiment, step, generation, candidate_id,
            )
            if not src_gen_dir.exists():
                raise OSError(f"待晋升的候选版本目录不存在：{src_gen_dir}")
            dst_gen_dir = self._generation_path(avatar, experiment, generation)
            if dst_gen_dir.exists():
                if not replace_existing:
                    raise FileExistsError(f"正式版本目录已存在，禁止覆盖：{dst_gen_dir}")
                shutil.rmtree(dst_gen_dir)
            dst_gen_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src_gen_dir), str(dst_gen_dir))
            return (dst_gen_dir / "skill").as_posix()

    def cleanup_candidate(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        generation: GenerationIndex,
        *,
        candidate_id: str | None = None,
    ) -> None:
        """清理落选或已作废的候选草稿沙箱与只读候选目录。"""
        with self._lock.acquire():
            wpath = self._workspace_path(avatar, experiment, step, candidate_id)
            if wpath.exists():
                shutil.rmtree(wpath)
            cpath = self._candidate_gen_path(avatar, experiment, step, generation, candidate_id)
            if cpath.exists():
                shutil.rmtree(cpath)
