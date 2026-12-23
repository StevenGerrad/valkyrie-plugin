"""供 `training/` 本地文件仓储实现共享的受控目录寻址与写锁注册表。"""

from __future__ import annotations

from pathlib import Path
import re
import threading

from agent.common.index import (
    ExperimentIndex,
    GenerationIndex,
    ResolvedAvatarIndex,
)
from core.file import ReentrantFileLock, contained_path

IDENTIFIER_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$")
_LOCK_REGISTRY_MUTEX = threading.Lock()
_LOCK_REGISTRY: dict[Path, ReentrantFileLock] = {}


def shared_training_lock(training_root: Path) -> ReentrantFileLock:
    """按规范化 `training_root` 返回同一进程内多仓储共享的可重入排他文件锁。

    :param training_root: 已解析的 `training/` 根目录绝对路径。
    :returns: 绑定在 `training/.training-write.lock` 上的可重入锁实例。
    """
    resolved = training_root.resolve()
    with _LOCK_REGISTRY_MUTEX:
        lock = _LOCK_REGISTRY.get(resolved)
        if lock is None:
            lock = ReentrantFileLock(resolved / ".training-write.lock")
            _LOCK_REGISTRY[resolved] = lock
        return lock


def experiment_dir(
    training_root: Path,
    avatar: ResolvedAvatarIndex,
    experiment: ExperimentIndex,
) -> Path:
    """在 `training_root` 下定位受控的单次实验目录。

    :param training_root: 已解析的 `training/` 根目录。
    :param avatar: 已核验携带 `slug` 的数字人身份索引。
    :param experiment: 实验身份索引。
    :returns: `training/<slug>/<experiment_id>` 绝对路径。
    :raises LookupError: 实验标识格式非法。
    """
    exp_id = experiment.get_experiment_index()
    if not IDENTIFIER_PATTERN.fullmatch(exp_id):
        raise LookupError(f"非法的实验标识格式：{exp_id}")
    return contained_path(training_root, avatar.get_avatar_slug(), exp_id)


def step_dir(
    training_root: Path,
    avatar: ResolvedAvatarIndex,
    experiment: ExperimentIndex,
    step: int,
) -> Path:
    """在实验目录下定位指定训练步的过程目录。

    :param training_root: 已解析的 `training/` 根目录。
    :param avatar: 已核验携带 `slug` 的数字人身份索引。
    :param experiment: 实验身份索引。
    :param step: 1 基训练步号。
    :returns: `steps/step_XXXX` 绝对路径。
    """
    return contained_path(
        experiment_dir(training_root, avatar, experiment),
        "steps",
        f"step_{step:04d}",
    )


def require_generation_id(generation: GenerationIndex) -> str:
    """校验并提取数字人代际版本号字符串。

    :param generation: 代际版本身份索引。
    :returns: 校验通过的版本号。
    :raises ValueError: 版本号格式非法。
    """
    gen_id = generation.get_generation_index()
    if not IDENTIFIER_PATTERN.fullmatch(gen_id):
        raise ValueError(f"非法的数字人版本号格式：{gen_id}")
    return gen_id
