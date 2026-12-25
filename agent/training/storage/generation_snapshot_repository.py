"""定义数字人演化版本快照（草稿沙箱 -> 只读候选 -> 正式代际）流转的持久化仓储接口。"""

from typing import Protocol

from agent.common.index import (
    ExperimentIndex,
    GenerationIndex,
    ResolvedAvatarIndex,
)
from agent.training.entity.generation_entity import GenerationVersionEntity


class GenerationSnapshotRepository(Protocol):
    """管理数字人 Skill 本体目录从单步草稿沙箱到只读候选快照再到正式代际库的版本化存储。"""

    def skeleton_skill_dir(self, skill_version: str) -> str:
        """返回指定实验驱动版本（如 `v0.0.2`）对应的冷启动空白数字人骨架目录路径。

        :param skill_version: 三段式驱动 Skill 版本号。
        :returns: 规范化的空白骨架目录路径字符串。
        """
        ...

    def step_workspace_dir(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
    ) -> str:
        """实时计算指定训练步供 B1 读写的草稿沙箱目录路径。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :returns: `steps/step_XXXX/workspace` 规范路径字符串。
        """
        ...

    def candidate_skill_dir(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        generation: GenerationIndex,
    ) -> str:
        """实时计算指定步已封存候选数字人的只读 `skill/` 目录路径。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param generation: 候选版本身份索引。
        :returns: `steps/step_XXXX/candidate/<gen_id>/skill` 规范路径字符串。
        """
        ...

    def generation_skill_dir(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        generation: GenerationIndex,
    ) -> str:
        """实时计算已正式晋升数字人代际的只读 `skill/` 目录路径。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param generation: 正式代际版本身份索引。
        :returns: `generations/<gen_id>/skill` 规范路径字符串。
        """
        ...

    def prepare_workspace(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        parent_generation: GenerationIndex | None,
        *,
        skill_version: str,
    ) -> str:
        """初始化或重置指定训练步的 `workspace/` 草稿沙箱并清理残留候选。

        `parent_generation` 为空时按 `skill_version` 复制对应版本的初始空白骨架；非空时复制父代正式快照。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param parent_generation: 父代正式版本索引，首步为空。
        :param skill_version: 实验绑定的三段式驱动 Skill 版本号。
        :returns: 初始化完成的 `workspace` 规范路径字符串。
        :raises OSError: 父代快照或对应版本的初始骨架目录不存在。
        """
        ...

    def seal_candidate(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        version: GenerationVersionEntity,
    ) -> str:
        """校验 `workspace/SKILL.md` 后写入版本实体元数据与文件哈希清单，并将草稿沙箱原子封存为只读候选。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param version: 待封存的数字人代际版本实体。
        :returns: 封存后的只读候选 `skill` 目录规范路径字符串。
        :raises SubmissionValidationError: `workspace/SKILL.md` 缺失或内容为空。
        """
        ...

    def promote_candidate(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        step: int,
        generation: GenerationIndex,
    ) -> str:
        """在门禁裁决通过后将指定步的候选快照原子晋升至实验正式 `generations/` 库。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :param generation: 待晋升的候选版本身份索引。
        :returns: 正式晋升后的 `generations/<gen_id>/skill` 规范路径字符串。
        :raises OSError: 待晋升的候选快照目录不存在。
        :raises FileExistsError: 目标正式版本已存在。
        """
        ...
