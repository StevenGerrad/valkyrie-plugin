"""装配数字人滚动训练管控服务与子代理工作者服务，通过官方 SDK 的 stdio 传输提供零泄漏训练 MCP 接口。"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from agent.common.errors import AgentError
from agent.dataset.service.background_read.dto.background_read_service_dto import (
    BackgroundMarketPricesDetail,
    BackgroundOverviewDetail,
    BackgroundPdfInfoDetail,
    BackgroundPdfPagesDetail,
    BackgroundPdfSearchDetail,
    CompanyBackgroundDetail,
    GetBackgroundMarketPricesParam,
)
from agent.dataset.service.background_read.impl.background_read_service_impl import (
    BackgroundReadServiceImpl,
)
from agent.dataset.storage.impl.local_file.frozen_dataset_repository_impl import (
    LocalFrozenDatasetRepository,
)
from agent.dataset.storage.impl.local_file.scenario_background_repository_impl import (
    LocalScenarioBackgroundRepository,
)
from agent.training.entity.experiment_entity import (
    RegressionGateStrategyCode,
    RegressionSampleSizeStrategyCode,
)
from agent.training.service.background.impl.training_background_service_impl import (
    TrainingBackgroundServiceImpl,
)
from agent.training.service.background.training_background_service import (
    TrainingBackgroundService,
)
from agent.training.service.state_machine.dto.training_control_service_dto import (
    EvaluateStepGateParam,
    ExperimentStatusDetail,
    GatePolicySpec,
    InitExperimentParam,
    NonNegativeInt,
    PositiveInt,
    PrepareStepParam,
    ReportViolationParam,
    SkillVersionText,
    SlugIdentifier,
    StepGateDecisionDetail,
    UnitIntervalFloat,
    ViolationResolutionDetail,
)
from agent.training.service.state_machine.dto.training_worker_service_dto import (
    CandidateCommitResult,
    CommitCandidateParam,
    ExamShardDetail,
    GetTrainingInfoParam,
    PredictionSubmitResult,
    ProvenancePatchInput,
    QuestionPredictionInput,
    QuestionScoreInput,
    ScoreSubmitResult,
    ScoringShardDetail,
    SubmitPredictionsParam,
    SubmitScoresParam,
    TrainingInfoDetail,
)
from agent.training.service.state_machine.impl.v0_0_x import (
    STATE_MACHINE_VERSION,
    TrainingControlServiceImpl,
    TrainingWorkerServiceImpl,
)
from agent.training.service.state_machine.training_control_service import (
    TrainingControlService,
)
from agent.training.service.state_machine.training_worker_service import (
    TrainingWorkerService,
)
from agent.training.storage.impl.local_file.evaluation_shard_repository_impl import (
    LocalEvaluationShardRepository,
)
from agent.training.storage.impl.local_file.experiment_state_repository_impl import (
    LocalExperimentStateRepository,
)
from agent.training.storage.impl.local_file.generation_snapshot_repository_impl import (
    LocalGenerationSnapshotRepository,
)
from core import configure_logging, log_run
from ingestion.service.avatar_read.impl.avatar_read_service_impl import (
    AvatarReadServiceImpl,
)
from ingestion.storage.impl.local_file.avatar_repository_impl import (
    LocalAvatarRepository,
)
from scenario.common.enums import BarPeriod, PriceAdjustmentMode
from scenario.knowledge.service.scenario_read.impl.scenario_read_service_impl import (
    ScenarioReadServiceImpl,
)
from scenario.knowledge.storage.impl.local_file.announcement_repository_impl import (
    LocalAnnouncementRepository,
)
from scenario.knowledge.storage.impl.local_file.company_repository_impl import (
    LocalCompanyRepository,
)
from scenario.knowledge.storage.impl.local_file.financial_report_repository_impl import (
    LocalFinancialReportRepository,
)
from scenario.knowledge.storage.impl.local_file.market_data_repository_impl import (
    LocalMarketDataRepository,
)

logger = logging.getLogger("agent.training.interaction.mcp")
type LocalId = Annotated[int, Field(strict=True, gt=0)]
type TokenText = Annotated[str, Field(min_length=1, max_length=256)]


@dataclass(frozen=True)
class _AvatarId:
    """将工具入参中的数字人整数 ID 适配为服务层身份索引协议。"""

    #: 本地数字人整数标识。
    value: int

    def get_avatar_index(self) -> int:
        """读取数字人整数标识。

        :returns: 数字人 ID。
        """
        return self.value


@dataclass(frozen=True)
class _DatasetId:
    """将工具入参中的冻结数据集标识适配为服务层身份索引协议。"""

    #: 冻结数据集标识。
    value: str

    def get_dataset_index(self) -> str:
        """读取数据集唯一标识。

        :returns: 数据集 ID。
        """
        return self.value


@dataclass(frozen=True)
class _ExperimentId:
    """将工具入参中的实验标识字符串适配为服务层身份索引协议。"""

    #: 实验唯一标识。
    value: str

    def get_experiment_index(self) -> str:
        """读取实验唯一标识。

        :returns: 实验 ID。
        """
        return self.value


@dataclass(frozen=True)
class _TokenId:
    """将工具入参中的一次性派工令牌字符串适配为服务层身份索引协议。"""

    #: 派工令牌字符串。
    value: str

    def get_dispatch_token_index(self) -> str:
        """读取派工令牌字符串。

        :returns: 令牌 ID。
        """
        return self.value


@contextmanager
def _training_tool_errors() -> Iterator[None]:
    """将训练服务层的可预期领域异常与校验错误统一转换为 MCP ToolError。"""
    try:
        yield
    except (LookupError, AgentError, ValueError, FileExistsError, OSError) as exc:
        raise ToolError(str(exc)) from exc


def create_server(
    control_service: TrainingControlService,
    worker_service: TrainingWorkerService,
    avatar_scope: int | None = None,
    background_service: TrainingBackgroundService | None = None,
) -> MCPServer:
    """注册 5 个主代理编排管控工具、6 个上下文隔离子代理工具与 6 个令牌门控客观背景工具。

    :param control_service: 主代理训练管控服务。
    :param worker_service: 子代理工作者服务。
    :param avatar_scope: 可选的单数字人隔离绑定 ID；未指定时按每次工具入参隔离访问。
    :param background_service: 可选的令牌门控客观背景只读服务；传入时注册 6 个背景与 PDF 分页工具。
    :returns: 待启动的 MCP 服务端实例。
    """
    server = MCPServer("valkyrie-training")

    def require_avatar(avatar_id: int) -> _AvatarId:
        """校验调用的数字人 ID 是否在当前 MCP 实例的授权范围内。

        :param avatar_id: 工具入参中的数字人整数 ID。
        :returns: 适配后的身份索引。
        :raises ToolError: 数字人超出当前 MCP 实例限定的范围。
        """
        if avatar_scope is not None and avatar_id != avatar_scope:
            raise ToolError("数字人超出此训练 MCP 实例的授权范围")
        return _AvatarId(avatar_id)

    # ---------------- 主代理（Orchestrator）5 个零业务正文管控工具 ----------------

    @server.tool(
        description=(
            "【主代理专用】在显式指定的冻结数据集与驱动 Skill 版本上创建新的持久化滚动训练实验与空回归题池。"
            "dataset_id 与 skill_version（如 v0.0.2）必填；返回初始实验状态与乐观锁 revision，不含任何业务题面或资料正文。"
        ),
    )
    async def init_experiment(
        avatar_id: LocalId,
        dataset_id: SlugIdentifier,
        experiment_id: SlugIdentifier,
        skill_version: SkillVersionText,
        warmup_end_step: NonNegativeInt = 1,
        max_step: PositiveInt | None = None,
        actor_shard_size: Annotated[int, Field(strict=True, ge=1, le=30)] = 8,
        judge_shard_size: Annotated[int, Field(strict=True, ge=1, le=20)] = 5,
        regression_sample_size: Annotated[int, Field(strict=True, ge=1, le=50)] = 8,
        min_effective_questions: Annotated[int, Field(strict=True, ge=1, le=50)] = 3,
        min_regression_questions: Annotated[int, Field(strict=True, ge=1, le=50)] = 3,
        regression_drop_warmup_steps: Annotated[int, Field(strict=True, ge=0, le=50)] = 3,
        forward_pass_score: UnitIntervalFloat = 0.10,
        max_forward_fail_streak: Annotated[int, Field(strict=True, ge=1, le=50)] = 3,
        regression_min_score: UnitIntervalFloat = 0.20,
        regression_max_drop: UnitIntervalFloat = 0.15,
        general_window_cap: Annotated[int, Field(strict=True, ge=1, le=500)] = 60,
        regression_gate_strategy: RegressionGateStrategyCode = (
            RegressionGateStrategyCode.GAUSSIAN_LCB_PATIENCE
        ),
        regression_patience: Annotated[int, Field(strict=True, ge=1, le=20)] = 3,
        regression_ema_alpha: Annotated[float, Field(gt=0.0, le=1.0)] = 0.30,
        regression_z_multiplier: Annotated[float, Field(gt=0.0, le=5.0)] = 1.80,
        regression_sigma_floor: Annotated[float, Field(ge=0.005, le=0.50)] = 0.05,
        regression_sigma_ceil: Annotated[float, Field(ge=0.005, le=1.00)] = 0.10,
        regression_sample_size_strategy: RegressionSampleSizeStrategyCode = (
            RegressionSampleSizeStrategyCode.LOGARITHMIC_GROWTH
        ),
        regression_base_sample_size: Annotated[int, Field(strict=True, ge=1, le=100)] = 12,
        regression_log_growth_factor: Annotated[float, Field(ge=0.0, le=50.0)] = 6.0,
        regression_cochran_target_size: Annotated[int, Field(strict=True, ge=1, le=200)] = 36,
    ) -> ExperimentStatusDetail:
        """初始化滚动训练实验。

        :param avatar_id: 数字人整数 ID。
        :param dataset_id: 显式绑定的冻结数据集标识（必填，不设默认值）。
        :param experiment_id: 新实验唯一标识。
        :param skill_version: 显式绑定的实验驱动 Skill 三段式版本号（如 `v0.0.4`）。
        :param warmup_end_step: 冷启动热身截止步号。
        :param max_step: 规划推进的最大步号，为空时默认取数据集总步数。
        :param actor_shard_size: 作答子代理单分片最大题数。
        :param judge_shard_size: 裁判子代理单分片最大题数。
        :param regression_sample_size: 旧版 `fixed_cap` 策略下的每步固定回归抽样上限。
        :param min_effective_questions: 计入前向失利连击的最少有效题数。
        :param min_regression_questions: 启用回归判定的最少有效回归题数。
        :param regression_drop_warmup_steps: 启用回归相对退化控制界的热身回归步数。
        :param forward_pass_score: 前向盲测合格分数线。
        :param max_forward_fail_streak: 允许连续前向未达标的最大步数。
        :param regression_min_score: 历史回归绝对最低合格分数线。
        :param regression_max_drop: 历史回归允许的最大回撤幅度（供 ema_frozen_patience 与旧策略使用）。
        :param general_window_cap: 回归题池非特定公司通用题的滑动窗口容量上限。
        :param regression_gate_strategy: 训后历史回归门禁策略唯一编码（默认 `gaussian_lcb_patience`）。
        :param regression_patience: 允许连续跌破动态回归下界的最大耐心步数。
        :param regression_ema_alpha: EWMA 稳态均值与方差的指数平滑系数。
        :param regression_z_multiplier: 动态正态下控制界标准差倍数 z。
        :param regression_sigma_floor: 动态正态标准差保底下限 sigma_floor。
        :param regression_sigma_ceil: 动态正态标准差封顶上限 sigma_ceil。
        :param regression_sample_size_strategy: 训后历史回归抽样题数动态策略唯一编码（默认 `logarithmic_growth`）。
        :param regression_base_sample_size: 对数增长抽样策略起步样本基数。
        :param regression_log_growth_factor: 对数增长抽样策略自然对数斜率系数。
        :param regression_cochran_target_size: Cochran 有限总体抽样策略的目标样本量。
        :returns: 新建实验的初始状态详情。
        """
        with log_run(), _training_tool_errors():
            param = InitExperimentParam(
                experiment_id=experiment_id,
                skill_version=skill_version,
                warmup_end_step=warmup_end_step,
                max_step=max_step,
                gate_policy=GatePolicySpec(
                    actor_shard_size=actor_shard_size,
                    judge_shard_size=judge_shard_size,
                    regression_sample_size=regression_sample_size,
                    min_effective_questions=min_effective_questions,
                    min_regression_questions=min_regression_questions,
                    regression_drop_warmup_steps=regression_drop_warmup_steps,
                    forward_pass_score=forward_pass_score,
                    max_forward_fail_streak=max_forward_fail_streak,
                    regression_min_score=regression_min_score,
                    regression_max_drop=regression_max_drop,
                    general_window_cap=general_window_cap,
                    regression_gate_strategy=regression_gate_strategy,
                    regression_patience=regression_patience,
                    regression_ema_alpha=regression_ema_alpha,
                    regression_z_multiplier=regression_z_multiplier,
                    regression_sigma_floor=regression_sigma_floor,
                    regression_sigma_ceil=regression_sigma_ceil,
                    regression_sample_size_strategy=regression_sample_size_strategy,
                    regression_base_sample_size=regression_base_sample_size,
                    regression_log_growth_factor=regression_log_growth_factor,
                    regression_cochran_target_size=regression_cochran_target_size,
                ),
            )
            logger.info(
                "MCP init_experiment avatar_id=%d dataset=%s exp=%s skill=%s gate_strat=%s sample_strat=%s warmup=%d max_step=%s",
                avatar_id,
                dataset_id,
                experiment_id,
                skill_version,
                regression_gate_strategy.value,
                regression_sample_size_strategy.value,
                warmup_end_step,
                max_step,
            )
            return await control_service.init_experiment(
                require_avatar(avatar_id), _DatasetId(dataset_id), param,
            )

    @server.tool(
        description=(
            "【主代理专用】只读查询实验全局生命周期状态、账本实时指标、当前步双轨子状态及待派发的活跃令牌列表。"
        ),
    )
    async def get_experiment_status(
        avatar_id: LocalId, experiment_id: SlugIdentifier,
    ) -> ExperimentStatusDetail | None:
        """读取实验状态与当前步活跃令牌。

        :param avatar_id: 数字人整数 ID。
        :param experiment_id: 实验唯一标识。
        :returns: 实验状态详情，实验不存在时返回空。
        """
        with log_run(), _training_tool_errors():
            return await control_service.get_experiment_status(
                require_avatar(avatar_id), _ExperimentId(experiment_id),
            )

    @server.tool(
        description=(
            "【主代理专用】幂等初始化当前训练步的 workspace 草稿沙箱，"
            "同时签发轨道 A 前向盲测作答分片令牌（A1）与轨道 B 增量训练令牌（B1）。"
        ),
    )
    async def prepare_step(
        avatar_id: LocalId,
        experiment_id: SlugIdentifier,
        expected_revision: PositiveInt,
    ) -> ExperimentStatusDetail:
        """准备当前步沙箱并签发初始双轨令牌。

        :param avatar_id: 数字人整数 ID。
        :param experiment_id: 实验唯一标识。
        :param expected_revision: 乐观锁前置版本号。
        :returns: 更新后的实验状态及待派发活跃令牌。
        """
        with log_run(), _training_tool_errors():
            logger.info(
                "MCP prepare_step avatar_id=%d exp=%s rev=%d",
                avatar_id, experiment_id, expected_revision,
            )
            return await control_service.prepare_step(
                require_avatar(avatar_id),
                _ExperimentId(experiment_id),
                PrepareStepParam(expected_revision=expected_revision),
            )

    @server.tool(
        description=(
            "【主代理专用】核对乐观锁 revision 后吊销越界违规子代理令牌并清理其污染产物。"
            "首次越界仅重签该分片替换令牌（RETRY_SHARD）；同一分片二次越界立即熔断停批（ABORTED_EXPERIMENT）。"
        ),
    )
    async def report_subagent_violation(
        avatar_id: LocalId,
        experiment_id: SlugIdentifier,
        dispatch_token: TokenText,
        expected_revision: PositiveInt,
        violation_reason: Annotated[str, Field(min_length=1, max_length=2000)],
    ) -> ViolationResolutionDetail:
        """上报并处置越界违规子代理。

        :param avatar_id: 数字人整数 ID。
        :param experiment_id: 实验唯一标识。
        :param dispatch_token: 违规子代理所持令牌。
        :param expected_revision: 乐观锁前置版本号。
        :param violation_reason: 审计脚本报告的违规详情。
        :returns: 单分片重签令牌或实验熔断结果。
        """
        with log_run(), _training_tool_errors():
            logger.warning(
                "MCP report_subagent_violation avatar_id=%d exp=%s token=%s rev=%d reason=%s",
                avatar_id, experiment_id, dispatch_token, expected_revision, violation_reason,
            )
            return await control_service.report_subagent_violation(
                require_avatar(avatar_id),
                _ExperimentId(experiment_id),
                _TokenId(dispatch_token),
                ReportViolationParam(
                    expected_revision=expected_revision,
                    violation_reason=violation_reason,
                ),
            )

    @server.tool(
        description=(
            "【主代理专用】基于磁盘落盘的判分分片与账本执行独立门禁裁决。"
            "支持任一轨率先完结时的短路熔断预检，以及双轨达标后的候选版本晋升与回归题池更新。"
        ),
    )
    async def evaluate_step_gate(
        avatar_id: LocalId,
        experiment_id: SlugIdentifier,
        expected_revision: PositiveInt,
    ) -> StepGateDecisionDetail:
        """执行当前步独立门禁裁决。

        :param avatar_id: 数字人整数 ID。
        :param experiment_id: 实验唯一标识。
        :param expected_revision: 乐观锁前置版本号。
        :returns: 门禁裁决详情。
        """
        with log_run(), _training_tool_errors():
            logger.info(
                "MCP evaluate_step_gate avatar_id=%d exp=%s rev=%d",
                avatar_id, experiment_id, expected_revision,
            )
            return await control_service.evaluate_step_gate(
                require_avatar(avatar_id),
                _ExperimentId(experiment_id),
                EvaluateStepGateParam(expected_revision=expected_revision),
            )

    # ---------------- 子代理（Worker）6 个一次性令牌隔离工具 ----------------

    @server.tool(
        description=(
            "【盲测作答子代理 A1/B2 专用】凭一次性作答令牌读取本分片脱敏考题列表（仅含坐标、提问时点与题面）。"
        ),
    )
    async def get_exam_questions(
        avatar_id: LocalId, dispatch_token: TokenText,
    ) -> ExamShardDetail:
        """读取盲测分片脱敏考题。

        :param avatar_id: 数字人整数 ID。
        :param dispatch_token: A1 或 B2 槽位一次性令牌。
        :returns: 脱敏考卷与唯一允许读取的数字人目录。
        """
        with log_run(), _training_tool_errors():
            return await worker_service.get_exam_questions(
                require_avatar(avatar_id), _TokenId(dispatch_token),
            )

    @server.tool(
        description=(
            "【盲测作答子代理 A1/B2 专用】提交并封存本分片完整答卷，自动核销作答令牌。"
        ),
    )
    async def submit_exam_predictions(
        avatar_id: LocalId,
        dispatch_token: TokenText,
        answers: Annotated[list[QuestionPredictionInput], Field(min_length=1)],
    ) -> PredictionSubmitResult:
        """提交封存盲测答卷分片。

        :param avatar_id: 数字人整数 ID。
        :param dispatch_token: A1 或 B2 槽位一次性令牌。
        :param answers: 覆盖本分片全部题目的答卷列表。
        :returns: 极简答卷封存回执。
        """
        with log_run(), _training_tool_errors():
            return await worker_service.submit_exam_predictions(
                require_avatar(avatar_id),
                _TokenId(dispatch_token),
                SubmitPredictionsParam(answers=answers),
            )

    @server.tool(
        description=(
            "【独立裁判子代理 A2/B3 专用】凭一次性裁判令牌读取本分片题面、封存考生答卷及官方结构化采分点标准。"
        ),
    )
    async def get_scoring_packet(
        avatar_id: LocalId, dispatch_token: TokenText,
    ) -> ScoringShardDetail:
        """读取独立裁判分片判分包。

        :param avatar_id: 数字人整数 ID。
        :param dispatch_token: A2 或 B3 槽位一次性令牌。
        :returns: 分片判分数据包详情。
        """
        with log_run(), _training_tool_errors():
            return await worker_service.get_scoring_packet(
                require_avatar(avatar_id), _TokenId(dispatch_token),
            )

    @server.tool(
        description=(
            "【独立裁判子代理 A2/B3 专用】提交本分片逐题逐采分点裁决结果并核销裁判令牌。"
        ),
    )
    async def submit_exam_scores(
        avatar_id: LocalId,
        dispatch_token: TokenText,
        scores: Annotated[list[QuestionScoreInput], Field(min_length=1)],
    ) -> ScoreSubmitResult:
        """提交独立裁判分片评分结果。

        :param avatar_id: 数字人整数 ID。
        :param dispatch_token: A2 或 B3 槽位一次性令牌。
        :param scores: 覆盖本分片全部题目与采分点的裁决列表。
        :returns: 极简判分提交回执。
        """
        with log_run(), _training_tool_errors():
            return await worker_service.submit_exam_scores(
                require_avatar(avatar_id),
                _TokenId(dispatch_token),
                SubmitScoresParam(scores=scores),
            )

    @server.tool(
        description=(
            "【训练子代理 B1 专用】凭一次性训练令牌读取当前步（及可选不超过当前步的历史步）的通用训练段落资料。"
        ),
    )
    async def get_training_info(
        avatar_id: LocalId,
        dispatch_token: TokenText,
        lookback_steps: list[PositiveInt] | None = None,
    ) -> TrainingInfoDetail:
        """读取已解锁的训练步资料包。

        :param avatar_id: 数字人整数 ID。
        :param dispatch_token: B1 训练槽位一次性令牌。
        :param lookback_steps: 可选的历史回看步号列表（不得超过当前步）。
        :returns: 训练资料详情。
        """
        with log_run(), _training_tool_errors():
            return await worker_service.get_training_info(
                require_avatar(avatar_id),
                _TokenId(dispatch_token),
                GetTrainingInfoParam(lookback_steps=lookback_steps),
            )

    @server.tool(
        description=(
            "【训练子代理 B1 专用】将可选的本步溯源增量变更包（provenance_patch，支持 upserts / splits / merges / deleted_node_ids）"
            "自动合入 references/provenance.json（近期活跃热引用）与 references/provenance_archive.json（历史冷归档），"
            "自动同步 Markdown 最新节点标题并校验多层知识血缘零断链，原子封存 workspace 草稿沙箱至只读 candidate 目录并核销训练令牌。"
        ),
    )
    async def commit_candidate_generation(
        avatar_id: LocalId,
        dispatch_token: TokenText,
        change_summary: Annotated[str, Field(min_length=1, max_length=4000)],
        provenance_patch: ProvenancePatchInput | None = None,
    ) -> CandidateCommitResult:
        """封存当步候选数字人快照。

        :param avatar_id: 数字人整数 ID。
        :param dispatch_token: B1 训练槽位一次性令牌。
        :param change_summary: 本步全局自我回归重构、新增与淘汰摘要。
        :param provenance_patch: 可选的免全量读取多层溯源图增量变更包。
        :returns: 极简候选版本封存回执。
        """
        with log_run(), _training_tool_errors():
            return await worker_service.commit_candidate_generation(
                require_avatar(avatar_id),
                _TokenId(dispatch_token),
                CommitCandidateParam(
                    change_summary=change_summary,
                    provenance_patch=provenance_patch,
                ),
            )

    # ---------------- 子代理（Worker）6 个令牌门控客观背景与 PDF 按需分页工具 ----------------

    if background_service is not None:
        @server.tool(
            description=(
                "【作答/训练子代理 A1/B2/B1 专用】凭一次性派工令牌与授权 seq 查询该资料对应的客观背景轻概览"
                "（含观测截止日 as_of、本期涉及公司目录与可用 PDF 数量；不含视频标题与硬盘路径）。"
            ),
        )
        async def get_background_overview(
            avatar_id: LocalId,
            dispatch_token: TokenText,
            seq: PositiveInt,
        ) -> BackgroundOverviewDetail:
            """读取授权 seq 的客观背景轻概览。"""
            with log_run(), _training_tool_errors():
                return await background_service.get_background_overview(
                    require_avatar(avatar_id), _TokenId(dispatch_token), seq,
                )

        @server.tool(
            description=(
                "【作答/训练子代理 A1/B2/B1 专用】凭令牌与授权 seq 查询单家公司在观测日 as_of 下的客观背景："
                "实时计算的技术行情摘要（不复权现价、近 5/20/60/120/250 日涨跌幅与均线、高低点回撤、量比）、"
                "近一年除权除息、财报目录与近 90 天公告目录（PDF 以 doc_id 代理）。"
            ),
        )
        async def get_company_background(
            avatar_id: LocalId,
            dispatch_token: TokenText,
            seq: PositiveInt,
            company_query: Annotated[str, Field(min_length=1, max_length=128)],
            include_price_summary: bool = True,
        ) -> CompanyBackgroundDetail:
            """查询单家公司背景索引与实时行情技术摘要。"""
            with log_run(), _training_tool_errors():
                return await background_service.get_company_background(
                    require_avatar(avatar_id),
                    _TokenId(dispatch_token),
                    seq,
                    company_query,
                    include_price_summary=include_price_summary,
                )

        @server.tool(
            description=(
                "【作答/训练子代理 A1/B2/B1 专用】在服务端硬锁该 seq 历史观测日 as_of 下，"
                "按需实时查询当期白名单证券的 K 线明细（支持 daily/weekly/monthly 及 forward_as_of/none/backward，"
                "单次最多 120 根）。"
            ),
        )
        async def get_background_market_prices(
            avatar_id: LocalId,
            dispatch_token: TokenText,
            seq: PositiveInt,
            security_id: Annotated[str, Field(min_length=3, max_length=48)],
            period: BarPeriod = BarPeriod.DAILY,
            adjustment: PriceAdjustmentMode = PriceAdjustmentMode.FORWARD_AS_OF,
            lookback_bars: Annotated[int, Field(strict=True, ge=1, le=120)] = 60,
        ) -> BackgroundMarketPricesDetail:
            """按需实时查询当期白名单证券历史 K 线序列。"""
            with log_run(), _training_tool_errors():
                return await background_service.get_background_market_prices(
                    require_avatar(avatar_id),
                    _TokenId(dispatch_token),
                    seq,
                    GetBackgroundMarketPricesParam(
                        security_id=security_id,
                        period=period,
                        adjustment=adjustment,
                        lookback_bars=lookback_bars,
                    ),
                )

        @server.tool(
            description=(
                "【作答/训练子代理 A1/B2/B1 专用】凭令牌、授权 seq 与 doc_id 获取白名单财报/公告 PDF 的总页数与书签目录。"
            ),
        )
        async def get_background_pdf_info(
            avatar_id: LocalId,
            dispatch_token: TokenText,
            seq: PositiveInt,
            doc_id: Annotated[str, Field(min_length=1, max_length=256)],
        ) -> BackgroundPdfInfoDetail:
            """读取白名单 PDF 总页数与目录大纲。"""
            with log_run(), _training_tool_errors():
                return await background_service.get_background_pdf_info(
                    require_avatar(avatar_id), _TokenId(dispatch_token), seq, doc_id,
                )

        @server.tool(
            description=(
                "【作答/训练子代理 A1/B2/B1 专用】在白名单财报/公告 PDF 内按关键词检索命中页码与局部上下文摘录（不吐全文）。"
            ),
        )
        async def search_background_pdf(
            avatar_id: LocalId,
            dispatch_token: TokenText,
            seq: PositiveInt,
            doc_id: Annotated[str, Field(min_length=1, max_length=256)],
            query: Annotated[str, Field(min_length=1, max_length=128)],
            max_hits: Annotated[int, Field(strict=True, ge=1, le=30)] = 15,
        ) -> BackgroundPdfSearchDetail:
            """在白名单 PDF 内按关键词检索命中页码与摘录。"""
            with log_run(), _training_tool_errors():
                return await background_service.search_background_pdf(
                    require_avatar(avatar_id),
                    _TokenId(dispatch_token),
                    seq,
                    doc_id,
                    query,
                    max_hits=max_hits,
                )

        @server.tool(
            description=(
                "【作答/训练子代理 A1/B2/B1 专用】按页码区间分页读取白名单财报/公告 PDF 正文（单次硬上限最多 10 页）。"
            ),
        )
        async def read_background_pdf_pages(
            avatar_id: LocalId,
            dispatch_token: TokenText,
            seq: PositiveInt,
            doc_id: Annotated[str, Field(min_length=1, max_length=256)],
            start_page: PositiveInt,
            end_page: PositiveInt,
        ) -> BackgroundPdfPagesDetail:
            """分页读取白名单 PDF 正文（硬上限 10 页）。"""
            with log_run(), _training_tool_errors():
                return await background_service.read_background_pdf_pages(
                    require_avatar(avatar_id),
                    _TokenId(dispatch_token),
                    seq,
                    doc_id,
                    start_page=start_page,
                    end_page=end_page,
                )

    return server


def main() -> None:
    """解析命令行工作区配置，装配高内聚仓储与服务层并通过 stdio 启动训练 MCP 服务。"""
    parser = argparse.ArgumentParser(description="Valkyrie 数字人滚动训练与盲测隔离 MCP")
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path.cwd(),
        help="包含 data/avatar.json、dataset/ 与 training/ 的工作区根目录",
    )
    parser.add_argument(
        "--avatar-id",
        type=int,
        help="可选：将此 MCP 实例绑定到单一数字人整数 ID",
    )
    parser.add_argument(
        "--skeleton-dir",
        type=Path,
        default=None,
        help="可选：显式覆盖冷启动首步复制的空白数字人骨架目录（默认按实验 skill_version 从 agent/training/skill/ 动态寻址）",
    )
    args = parser.parse_args()
    if args.avatar_id is not None and args.avatar_id <= 0:
        parser.error("--avatar-id 必须是正整数")

    workspace = args.workspace.resolve()
    skill_root = (workspace / "agent" / "training" / "skill").resolve()
    skeleton_override = args.skeleton_dir.resolve() if args.skeleton_dir is not None else None
    training_root = workspace / "training"
    avatar_repo = LocalAvatarRepository(workspace / "data")
    avatar_service = AvatarReadServiceImpl(avatar_repo)
    dataset_repo = LocalFrozenDatasetRepository(workspace / "dataset")
    state_repo = LocalExperimentStateRepository(training_root)
    eval_repo = LocalEvaluationShardRepository(training_root)
    snapshot_repo = LocalGenerationSnapshotRepository(
        training_root, skill_root, skeleton_dir_override=skeleton_override,
    )

    scenario_root = workspace / "data" / "scenario"
    scenario_service = ScenarioReadServiceImpl(
        LocalCompanyRepository(scenario_root),
        LocalMarketDataRepository(scenario_root),
        LocalFinancialReportRepository(scenario_root),
        LocalAnnouncementRepository(scenario_root),
        workspace_root=workspace,
    )
    bg_repo = LocalScenarioBackgroundRepository(workspace)
    bg_read_service = BackgroundReadServiceImpl(bg_repo, scenario_service)
    training_bg_service = TrainingBackgroundServiceImpl(
        avatar_service, dataset_repo, state_repo, bg_read_service,
    )

    control_service = TrainingControlServiceImpl(
        avatar_service, dataset_repo, state_repo, eval_repo, snapshot_repo,
    )
    worker_service = TrainingWorkerServiceImpl(
        avatar_service,
        dataset_repo,
        state_repo,
        eval_repo,
        snapshot_repo,
        background_service=bg_read_service,
    )

    with configure_logging(workspace / "logs" / "training", logger_name="agent"):
        logger.info(
            "启动 valkyrie-training stdio MCP 服务 state_machine=%s workspace=%s",
            STATE_MACHINE_VERSION,
            workspace,
        )
        create_server(
            control_service,
            worker_service,
            args.avatar_id,
            background_service=training_bg_service,
        ).run(transport="stdio")


if __name__ == "__main__":
    main()
