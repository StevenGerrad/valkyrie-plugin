"""定义面向 `0.1.x` 主代理编排器的异步训练管控服务协议。"""

from typing import Protocol

from agent.common.index import (
    AvatarIndex,
    DatasetIndex,
    DispatchTokenIndex,
    ExperimentIndex,
)
from agent.training.service.state_machine.v0_1_x.dto.training_control_service_dto import (
    DefaultExperimentConfigDetail,
    EvaluateStepGateParam,
    ExperimentStatusDetail,
    InitExperimentParam,
    PrepareStepParam,
    QuotaFallbackRebindDetail,
    RebindQuotaFallbackParam,
    ReportViolationParam,
    StepGateDecisionDetail,
    ViolationResolutionDetail,
)


class TrainingControlService(Protocol):
    """`0.1.x` 主代理训练管控协议：默认配置查询、实验初始化、双轨与多候选派工、越界处置、回补/整理编排与门禁裁决。"""

    async def get_default_experiment_config(self) -> DefaultExperimentConfigDetail:
        """只读读取外置 `default_experiment_config.jsonc` 默认业务配置、模型全称快照与全部策略可选项。"""
        ...

    async def init_experiment(
        self,
        avatar: AvatarIndex,
        dataset: DatasetIndex,
        param: InitExperimentParam,
    ) -> ExperimentStatusDetail:
        """在指定数字人与显式绑定的冻结数据集上创建新的 `0.1.x` 滚动训练实验。"""
        ...

    async def get_experiment_status(
        self, avatar: AvatarIndex, experiment: ExperimentIndex,
    ) -> ExperimentStatusDetail | None:
        """只读查询实验全局状态及当前步活跃令牌进度。"""
        ...

    async def prepare_step(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        param: PrepareStepParam,
    ) -> ExperimentStatusDetail:
        """幂等准备当前训练步沙箱并签发轨道 A 盲测分片令牌与轨道 B 训练令牌。"""
        ...

    async def report_subagent_violation(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        token: DispatchTokenIndex,
        param: ReportViolationParam,
    ) -> ViolationResolutionDetail:
        """吊销越界违规子代理令牌并清理污染产物，首次越界重签、二次越界熔断实验。"""
        ...

    async def rebind_quota_fallback_token(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        token: DispatchTokenIndex,
        param: RebindQuotaFallbackParam,
    ) -> QuotaFallbackRebindDetail:
        """在确认命中真额度/限流错误后，熔断原模型档案并按兜底策略为该分片无缝签发替补令牌。"""
        ...

    async def evaluate_step_gate(
        self,
        avatar: AvatarIndex,
        experiment: ExperimentIndex,
        param: EvaluateStepGateParam,
    ) -> StepGateDecisionDetail:
        """执行 `0.1.x` 单步门禁裁决（含 `2+1` 仲裁、R1 双路回补择优、正式晋升与 S1 周期整理验收）。"""
        ...
