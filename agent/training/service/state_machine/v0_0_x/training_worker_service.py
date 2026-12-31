"""定义面向五类上下文隔离子代理槽位的异步工作者服务协议。"""

from typing import Protocol

from agent.common.index import AvatarIndex, DispatchTokenIndex
from agent.training.service.state_machine.v0_0_x.dto.training_worker_service_dto import (
    CandidateCommitResult,
    CommitCandidateParam,
    ExamShardDetail,
    GetTrainingInfoParam,
    PredictionSubmitResult,
    ScoreSubmitResult,
    ScoringShardDetail,
    SubmitPredictionsParam,
    SubmitScoresParam,
    TrainingInfoDetail,
)


class TrainingWorkerService(Protocol):
    """凭一次性 `dispatch_token` 严格按槽位边界向子代理提供脱敏考题、判分包或当步训练资料，并封存提交物。"""

    async def get_exam_questions(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> ExamShardDetail:
        """供盲测作答子代理（A1/B2）读取本分片脱敏题面（不含标题、来源号、参考答案与采分点）。

        :param avatar: 数字人身份索引。
        :param token: 作答槽位一次性令牌索引。
        :returns: 分片盲测考卷详情。
        :raises LookupError: 数字人未登记。
        :raises TokenPermissionError: 令牌未知、非 ISSUED 状态或不属于 A1/B2 作答角色。
        :raises InvalidStateTransitionError: 所属实验已处于终态。
        """
        ...

    async def submit_exam_predictions(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitPredictionsParam,
    ) -> PredictionSubmitResult:
        """供作答子代理（A1/B2）封存分片答卷、核销作答令牌并在后台按 `judge_shard_size` 派生下游独立裁判令牌。

        :param avatar: 数字人身份索引。
        :param token: 作答槽位一次性令牌索引。
        :param param: 分片答卷提交参数。
        :returns: 极简答卷封存回执。
        :raises LookupError: 数字人未登记。
        :raises TokenPermissionError: 令牌无效或角色不匹配。
        :raises SubmissionValidationError: 提交的题目坐标集合与令牌授权题集不完全一致。
        """
        ...

    async def get_scoring_packet(
        self, avatar: AvatarIndex, token: DispatchTokenIndex,
    ) -> ScoringShardDetail:
        """供独立裁判子代理（A2/B3）读取本分片题面、封存考生答卷与官方结构化采分点。

        :param avatar: 数字人身份索引。
        :param token: 裁判槽位一次性令牌索引。
        :returns: 分片判分数据包详情。
        :raises LookupError: 数字人未登记。
        :raises TokenPermissionError: 令牌无效或不属于 A2/B3 裁判角色。
        """
        ...

    async def submit_exam_scores(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: SubmitScoresParam,
    ) -> ScoreSubmitResult:
        """供独立裁判子代理（A2/B3）提交逐采分点裁决结果、核销令牌并在本轨收齐后推进轨道至 DONE。

        :param avatar: 数字人身份索引。
        :param token: 裁判槽位一次性令牌索引。
        :param param: 分片判分提交参数。
        :returns: 极简判分提交回执。
        :raises LookupError: 数字人未登记。
        :raises TokenPermissionError: 令牌无效或角色不匹配。
        :raises SubmissionValidationError: 题目坐标或采分点编号覆盖不完整。
        """
        ...

    async def get_training_info(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: GetTrainingInfoParam,
    ) -> TrainingInfoDetail:
        """供训练子代理（B1）读取当前步（及可选已解锁历史步）的通用训练段落资料。

        :param avatar: 数字人身份索引。
        :param token: B1 训练槽位一次性令牌索引。
        :param param: 可选历史回看步号参数。
        :returns: 已解锁的训练资料单元包详情。
        :raises LookupError: 数字人未登记。
        :raises TokenPermissionError: 令牌无效、不属于 B1 角色或请求读取大于 current_step 的未来步。
        """
        ...

    async def commit_candidate_generation(
        self,
        avatar: AvatarIndex,
        token: DispatchTokenIndex,
        param: CommitCandidateParam,
    ) -> CandidateCommitResult:
        """供训练子代理（B1）将 `workspace/` 原子封存为只读 `candidate/`，并在常规步触发历史回归抽样签发 B2 令牌。

        :param avatar: 数字人身份索引。
        :param token: B1 训练槽位一次性令牌索引。
        :param param: 本步知识变更摘要参数。
        :returns: 极简候选版本封存回执。
        :raises LookupError: 数字人未登记。
        :raises TokenPermissionError: 令牌无效或不属于 B1 角色。
        :raises SubmissionValidationError: `workspace/SKILL.md` 缺失或为空。
        """
        ...
