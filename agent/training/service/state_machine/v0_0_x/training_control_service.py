"""定义面向主代理编排器的异步训练管控服务协议。"""

from typing import Protocol

from agent.common.index import (
    AvatarIndex,
    DatasetIndex,
    DispatchTokenIndex,
    ExperimentIndex,
)
from agent.training.service.state_machine.v0_0_x.dto.training_control_service_dto import (
    EvaluateStepGateParam,
    ExperimentStatusDetail,
    InitExperimentParam,
    PrepareStepParam,
    ReportViolationParam,
    StepGateDecisionDetail,
    ViolationResolutionDetail,
)


class TrainingControlService(Protocol):
    """负责实验初始化、开步双轨派工令牌签发、越界分片核销与单步持久化门禁裁决。"""

    async def init_experiment(
        self,
        avatar: AvatarIndex,
        dataset: DatasetIndex,
        param: InitExperimentParam,
    ) -> ExperimentStatusDetail:
        """在指定数字人与显式绑定的冻结数据集上创建新的持久化滚动训练实验。

        :param avatar: 数字人身份索引。
        :param dataset: 显式绑定的冻结数据集身份索引。
        :param param: 实验标识、步数区间与门禁超参配置。
        :returns: 新建实验的初始状态详情（`revision=1`）。
        :raises LookupError: 数字人或绑定的冻结数据集不存在。
        :raises ValueError: `warmup_end_step` 或 `max_step` 超出冻结数据集合法步数范围。
        :raises FileExistsError: 同名实验已存在。
        """
        ...

    async def get_experiment_status(
        self, avatar: AvatarIndex, experiment: ExperimentIndex,
    ) -> ExperimentStatusDetail | None:
        """只读查询实验全局状态及当前步双轨活跃令牌进度。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :returns: 实验状态详情；实验不存在时返回 None。
        :raises LookupError: 数字人未登记。
        """
        ...

    async def prepare_step(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        param: PrepareStepParam,
    ) -> ExperimentStatusDetail:
        """幂等准备当前训练步的草稿沙箱并签发轨道 A 前向盲测分片令牌与轨道 B 训练令牌。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param param: 含乐观锁前置版本号的开步参数。
        :returns: 更新后的实验状态及待派发活跃令牌详情。
        :raises LookupError: 数字人、实验或冻结数据集不存在。
        :raises RevisionConflictError: 乐观锁版本号与磁盘不一致。
        :raises InvalidStateTransitionError: 实验已处于终态。
        """
        ...

    async def report_subagent_violation(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        token: DispatchTokenIndex,
        param: ReportViolationParam,
    ) -> ViolationResolutionDetail:
        """吊销越界违规子代理所持令牌并清理污染产物，首次越界重签该分片令牌，二次越界熔断实验。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param token: 违规子代理所持的一次性派工令牌索引。
        :param param: 乐观锁前置版本号与违规审计原因参数。
        :returns: 重签替换令牌或实验熔断处置结果。
        :raises LookupError: 数字人或实验不存在。
        :raises RevisionConflictError: 乐观锁版本号冲突。
        :raises TokenPermissionError: 令牌未知或已被吊销。
        :raises InvalidStateTransitionError: 实验已处于终态或当前步尚未初始化。
        """
        ...

    async def evaluate_step_gate(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        param: EvaluateStepGateParam,
    ) -> StepGateDecisionDetail:
        """基于磁盘落盘的判分分片与历史账本执行独立门禁裁决，支持单轨率先完结短路熔断与双轨达标晋升。

        :param avatar: 数字人身份索引。
        :param experiment: 实验身份索引。
        :param param: 含乐观锁前置版本号的裁决参数。
        :returns: 门禁裁决详情（晋升、等待另一轨或熔断终止）。
        :raises LookupError: 数字人或实验不存在。
        :raises RevisionConflictError: 乐观锁版本号冲突。
        :raises InvalidStateTransitionError: 当前步尚未调用 `prepare_step` 初始化。
        """
        ...
