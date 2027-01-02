"""定义 `0.2.x` 系列数字人滚动训练主代理管控服务接口（`Protocol`）。"""

from __future__ import annotations

from typing import Protocol

from agent.common.index import (
    AvatarIndex,
    DatasetIndex,
    DispatchTokenIndex,
    ExperimentIndex,
)
from agent.training.service.state_machine.v0_2_x.dto.training_control_service_dto import (
    DefaultV02ExperimentConfigDetail,
    EvaluateStepGateParam,
    InitV02ExperimentParam,
    PrepareStepParam,
    RebindQuotaFallbackParam,
    ReportViolationParam,
    V02ExperimentStatusDetail,
    V02QuotaFallbackRebindDetail,
    V02StepGateDecisionDetail,
    V02ViolationResolutionDetail,
)


class TrainingControlService(Protocol):
    """`0.2.x` 主代理调度管控服务协议。"""

    def get_default_experiment_config(self) -> DefaultV02ExperimentConfigDetail:
        """读取并返回 `v0.2.x` 默认业务配置与全部策略可选项。"""
        ...

    async def init_experiment(
        self,
        avatar: AvatarIndex,
        dataset: DatasetIndex,
        param: InitV02ExperimentParam,
    ) -> V02ExperimentStatusDetail:
        """初始化并冻结一场全新 `v0.2.x` 数字人滚动训练实验。"""
        ...

    async def get_experiment_status(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
    ) -> V02ExperimentStatusDetail | None:
        """读取实验全局状态、当前步活跃派工令牌及最新 V1 防泄露探针报告。"""
        ...

    async def prepare_step(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        param: PrepareStepParam,
    ) -> V02ExperimentStatusDetail:
        """初始化当前宏观步沙箱并同回合签发 A1 分层聚簇盲测与 B1 分片提炼令牌。"""
        ...

    async def report_subagent_violation(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        token: DispatchTokenIndex,
        param: ReportViolationParam,
    ) -> V02ViolationResolutionDetail:
        """上报子代理越界违规：首犯清污染重签，二次越界立即熔断。"""
        ...

    async def rebind_quota_fallback_token(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        token: DispatchTokenIndex,
        param: RebindQuotaFallbackParam,
    ) -> V02QuotaFallbackRebindDetail:
        """确认厂商额度耗尽后熔断原档案并无缝重签兜底替补令牌。"""
        ...

    async def evaluate_step_gate(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        param: EvaluateStepGateParam,
    ) -> V02StepGateDecisionDetail:
        """执行单步双轨门禁、克制 R1 回补、周期 S1 整理及里程碑 V1 防泄露探针流转。"""
        ...
