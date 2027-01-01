"""定义滚动训练实验主状态、单步令牌状态与门禁历史账本的持久化仓储接口。"""

from typing import Any, Protocol

from agent.common.index import (
    DispatchTokenIndex,
    ExperimentIndex,
    ResolvedAvatarIndex,
)
from agent.training.entity.evaluation_entity import (
    ExperimentLedgerEntity,
    StepGateDecisionEntity,
)
from agent.training.entity.experiment_entity import (
    ExperimentEntity,
    StepStateEntity,
    TokenExecutionContext,
)


class ExperimentStateRepository(Protocol):
    """管理训练实验生命周期状态、单步派工令牌表与门禁裁决账本的持久化仓储（内部封装并发互斥）。"""

    def get_experiment(
        self, avatar: ResolvedAvatarIndex, experiment: ExperimentIndex,
    ) -> ExperimentEntity | None:
        """读取实验主状态实体；实验不存在时返回 None。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :returns: 实验主实体或 None。
        :raises OSError: 状态文件损坏。
        """
        ...

    def create_experiment(
        self,
        avatar: ResolvedAvatarIndex,
        entity: ExperimentEntity,
    ) -> ExperimentEntity:
        """原子创建新实验主状态（初始 `revision=1`）。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param entity: 待创建的实验主实体。
        :returns: 持久化后的实验主实体。
        :raises FileExistsError: 同一数字人下该实验已存在。
        """
        ...

    def save_experiment(
        self,
        avatar: ResolvedAvatarIndex,
        entity: ExperimentEntity,
        *,
        expected_revision: int,
    ) -> ExperimentEntity:
        """在乐观锁前置版本匹配时递增 `revision` 并原子保存实验主实体。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param entity: 待更新的实验主实体。
        :param expected_revision: 乐观锁前置版本号。
        :returns: `revision` 已递增的新实验主实体。
        :raises LookupError: 实验不存在。
        :raises RevisionConflictError: 磁盘版本与 `expected_revision` 不一致。
        """
        ...

    def get_step_state(
        self, avatar: ResolvedAvatarIndex, experiment: ExperimentIndex, step: int,
    ) -> StepStateEntity | None:
        """读取指定训练步的单步双轨与令牌状态实体；尚未初始化时返回 None。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param step: 1 基训练步号。
        :returns: 单步状态实体或 None。
        :raises OSError: 单步状态文件损坏。
        """
        ...

    def commit_step_state(
        self,
        avatar: ResolvedAvatarIndex,
        entity: ExperimentEntity,
        step_state: StepStateEntity,
        *,
        expected_revision: int,
    ) -> ExperimentEntity:
        """先校验实验乐观锁版本，通过后在同一临界区内原子落盘单步状态与递增版本后的实验主状态。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param entity: 待同步更新的实验主实体。
        :param step_state: 待保存的单步状态实体。
        :param expected_revision: 乐观锁前置版本号。
        :returns: `revision` 已递增的新实验主实体。
        :raises LookupError: 实验不存在。
        :raises RevisionConflictError: 乐观锁版本冲突（此时单步状态亦不会被覆写）。
        """
        ...

    def find_token_context(
        self, avatar: ResolvedAvatarIndex, token: DispatchTokenIndex,
    ) -> TokenExecutionContext | None:
        """在指定数字人的实验中反查一次性派工令牌对应的实验、单步状态与令牌三元组。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param token: 派工令牌身份索引。
        :returns: 令牌执行上下文；令牌未知时返回 None。
        """
        ...

    def get_ledger(
        self, avatar: ResolvedAvatarIndex, experiment: ExperimentIndex,
    ) -> ExperimentLedgerEntity:
        """读取实验已完结各步的门禁裁决历史账本实体。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :returns: 历史账本实体（尚无完结步时包含空条目元组）。
        :raises OSError: 账本文件损坏。
        """
        ...

    def record_gate_decision(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        decision: StepGateDecisionEntity,
    ) -> None:
        """持久化当步门禁裁决凭证；若裁决属于正式晋升或熔断终态（`decision.decision.is_ledger_event()`），同步追加至实验账本。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param decision: 单步门禁裁决凭证实体。
        """
        ...

    def save_experiment_config(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
        config_payload: dict[str, Any],
    ) -> str:
        """原子持久化单次实验工作区内的全量生效业务配置（`experiment_config.json`）。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :param config_payload: 完整解析后的实验配置字典。
        :returns: 持久化后的配置文件 POSIX 路径。
        """
        ...

    def get_experiment_config(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
    ) -> dict[str, Any] | None:
        """读取单次实验工作区内的 `experiment_config.json`（兼容带注释 JSONC）；不存在时返回 None。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param experiment: 实验身份索引。
        :returns: 解析后的配置字典或 None。
        """
        ...

    def experiment_config_path(
        self,
        avatar: ResolvedAvatarIndex,
        experiment: ExperimentIndex,
    ) -> str:
        """返回单次实验 `experiment_config.json` 的规范 POSIX 路径字符串。"""
        ...
