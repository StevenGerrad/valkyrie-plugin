"""定义 agent 模块各层定位已保存实体与领域值对象的身份索引协议。"""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from typing import Protocol

from ingestion.entity.index import AvatarIndex

__all__ = [
    "AvatarIndex",
    "DatasetIndex",
    "DispatchTokenIndex",
    "ExperimentIndex",
    "GenerationIndex",
    "QuestionCoord",
    "QuestionIndex",
    "ResolvedAvatarIndex",
]


class ResolvedAvatarIndex(AvatarIndex, Protocol):
    """经采集模块 `AvatarReadService` 核验后携带稳定目录名 `slug` 的数字人身份索引协议。"""

    @abstractmethod
    def get_avatar_slug(self) -> str:
        """读取已核验的数字人稳定目录标识。

        :returns: 小写下划线目录名 `slug`。
        """
        ...


class DatasetIndex(Protocol):
    """提供冻结数据集的标识，供服务与仓储定位特定数据集快照。"""

    @abstractmethod
    def get_dataset_index(self) -> str:
        """读取冻结数据集标识字符串。

        :returns: 数据集唯一标识。
        """
        ...


class ExperimentIndex(Protocol):
    """提供训练实验实例的标识，供服务与仓储定位实验目录。"""

    @abstractmethod
    def get_experiment_index(self) -> str:
        """读取训练实验运行标识。

        :returns: 实验唯一 ID。
        """
        ...


class DispatchTokenIndex(Protocol):
    """提供子代理一次性派工令牌标识，供工作者服务定位授权上下文。"""

    @abstractmethod
    def get_dispatch_token_index(self) -> str:
        """读取一次性派工令牌字符串。

        :returns: 派工令牌 ID。
        """
        ...


class GenerationIndex(Protocol):
    """提供数字人演化版本快照的标识，供服务与快照仓储定位指定代际。"""

    @abstractmethod
    def get_generation_index(self) -> str:
        """读取数字人代际版本号（如 `v0001`）。

        :returns: 版本唯一标识。
        """
        ...


@dataclass(frozen=True, order=True)
class QuestionCoord:
    """跨冻结数据集、回归题池、发卷、答卷与判分唯一定位一道评测题的坐标值对象。"""

    #: 冻结数据集中的 1 基连续资料序号。
    seq: int
    #: 该份资料评测集内的 1 基样本题号。
    sample_index: int

    def get_question_coord(self) -> QuestionCoord:
        """返回自身题目坐标以直接满足 `QuestionIndex` 协议。

        :returns: 题目唯一坐标。
        """
        return self


class QuestionIndex(Protocol):
    """提供单道评测题全局唯一坐标的身份协议。"""

    @abstractmethod
    def get_question_coord(self) -> QuestionCoord:
        """读取评测题全局唯一坐标。

        :returns: `(seq, sample_index)` 坐标值对象。
        """
        ...
