"""定义 `0.1.x` 状态机专属策略配置实体及其与持久化 `strategy_config` 字典的双向映射。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agent.training.service.state_machine.v0_1_x.strategy.consolidation.acceptance_gate.dto.consolidation_gate_strategy_dto import (
    ConsolidationGateStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.dto.consolidation_trigger_strategy_dto import (
    ConsolidationTriggerStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.actor_execution.dto.eval_execution_strategy_dto import (
    EvalExecutionStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.judge_execution.dto.judge_execution_strategy_dto import (
    JudgeExecutionStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.evaluation.regression_selector.dto.regression_selector_strategy_dto import (
    RegressionSelectorStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateEvolutionStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.dto.repair_feedback_strategy_dto import (
    RepairFeedbackStrategyCode,
)


@dataclass(frozen=True)
class V01StrategyPolicyEntity:
    """`0.1.x` 状态机专属 7 族策略编码与调优参数值对象（存储在 `ExperimentEntity.strategy_config` 中）。"""

    #: 盲测评测节点群：回归抽题策略编码。
    regression_selector_strategy: RegressionSelectorStrategyCode = (
        RegressionSelectorStrategyCode.CURRENT_PLUS_IMPACTED_PLUS_RANDOM
    )
    #: 盲测评测节点群：盲测作答并发与仲裁执行策略编码。
    eval_execution_strategy: EvalExecutionStrategyCode = (
        EvalExecutionStrategyCode.SAME_TIER_ADAPTIVE_2_PLUS_1
    )
    #: 盲测评测节点群：独立裁判执行策略编码。
    judge_execution_strategy: JudgeExecutionStrategyCode = (
        JudgeExecutionStrategyCode.SUBAGENT_API_T0_SINGLE
    )
    #: R1 回补节点：回归错题回补策略编码。
    repair_feedback_strategy: RepairFeedbackStrategyCode = (
        RepairFeedbackStrategyCode.MINIBATCH_ANCHORED_PATCH
    )
    #: B1/R1 演化节点：候选知识分支并行演化策略编码。
    candidate_evolution_strategy: CandidateEvolutionStrategyCode = (
        CandidateEvolutionStrategyCode.CONDITIONAL_LOCAL_PARETO_K2
    )
    #: S1 周期整理节点：整理触发策略编码。
    consolidation_trigger_strategy: ConsolidationTriggerStrategyCode = (
        ConsolidationTriggerStrategyCode.PERIODIC_SLEEP
    )
    #: S1 周期整理节点：等价验收门禁策略编码。
    consolidation_gate_strategy: ConsolidationGateStrategyCode = (
        ConsolidationGateStrategyCode.MEAN_NON_DEGRADING_ZERO_NEW_MISS
    )
    #: 单模型固定重复遍次（供 `single_model_fixed_k` 使用）。
    eval_repeat_k: int = 2
    #: `same_tier_adaptive_2_plus_1` 触发第 3 遍仲裁的单题分差阈值。
    eval_disagreement_threshold: float = 0.25
    #: 多模型/混跑盲测模型档案编码元组。
    eval_model_profiles: tuple[str, ...] = ()
    #: 独立裁判默认使用的模型档案编码元组。
    judge_model_profiles: tuple[str, ...] = ("deepseek_chat_judge_t0",)
    #: 单题回归得分低于该阈值时纳入 R1 回补错题。
    repair_trigger_score: float = 0.50
    #: 单轮 R1 回补最多选取的错题条数上限。
    repair_max_failed_questions: int = 5
    #: 单轮 R1 回补从同轨好题抽取的守门锚定题数量。
    repair_anchor_count: int = 3
    #: 多候选并发演化时的候选路数 K。
    candidate_parallel_k: int = 2
    #: 周期睡眠整理的触发步数间隔。
    sleep_interval_steps: int = 6
    #: 字数阈值触发整理时的知识库正文总字符上限。
    consolidation_size_chars_threshold: int = 45_000
    #: 整理验收允许的最大新增失分题数。
    consolidation_max_new_misses: int = 0

    def to_config_dict(self) -> dict[str, Any]:
        """序列化为可持久化至 `ExperimentEntity.strategy_config` 的纯 JSON 字典。"""
        return {
            "regression_selector_strategy": self.regression_selector_strategy.value,
            "eval_execution_strategy": self.eval_execution_strategy.value,
            "judge_execution_strategy": self.judge_execution_strategy.value,
            "repair_feedback_strategy": self.repair_feedback_strategy.value,
            "candidate_evolution_strategy": self.candidate_evolution_strategy.value,
            "consolidation_trigger_strategy": self.consolidation_trigger_strategy.value,
            "consolidation_gate_strategy": self.consolidation_gate_strategy.value,
            "eval_repeat_k": self.eval_repeat_k,
            "eval_disagreement_threshold": self.eval_disagreement_threshold,
            "eval_model_profiles": list(self.eval_model_profiles),
            "judge_model_profiles": list(self.judge_model_profiles),
            "repair_trigger_score": self.repair_trigger_score,
            "repair_max_failed_questions": self.repair_max_failed_questions,
            "repair_anchor_count": self.repair_anchor_count,
            "candidate_parallel_k": self.candidate_parallel_k,
            "sleep_interval_steps": self.sleep_interval_steps,
            "consolidation_size_chars_threshold": self.consolidation_size_chars_threshold,
            "consolidation_max_new_misses": self.consolidation_max_new_misses,
        }

    @classmethod
    def from_config_dict(cls, raw: dict[str, Any] | None) -> V01StrategyPolicyEntity:
        """从 `ExperimentEntity.strategy_config` 字典还原强类型 `0.1.x` 策略配置实体。"""
        data = raw or {}
        return cls(
            regression_selector_strategy=RegressionSelectorStrategyCode(
                data.get(
                    "regression_selector_strategy",
                    RegressionSelectorStrategyCode.CURRENT_PLUS_IMPACTED_PLUS_RANDOM.value,
                ),
            ),
            eval_execution_strategy=EvalExecutionStrategyCode(
                data.get(
                    "eval_execution_strategy",
                    EvalExecutionStrategyCode.SAME_TIER_ADAPTIVE_2_PLUS_1.value,
                ),
            ),
            judge_execution_strategy=JudgeExecutionStrategyCode(
                data.get(
                    "judge_execution_strategy",
                    JudgeExecutionStrategyCode.SUBAGENT_API_T0_SINGLE.value,
                ),
            ),
            repair_feedback_strategy=RepairFeedbackStrategyCode(
                data.get(
                    "repair_feedback_strategy",
                    RepairFeedbackStrategyCode.MINIBATCH_ANCHORED_PATCH.value,
                ),
            ),
            candidate_evolution_strategy=CandidateEvolutionStrategyCode(
                data.get(
                    "candidate_evolution_strategy",
                    CandidateEvolutionStrategyCode.CONDITIONAL_LOCAL_PARETO_K2.value,
                ),
            ),
            consolidation_trigger_strategy=ConsolidationTriggerStrategyCode(
                data.get(
                    "consolidation_trigger_strategy",
                    ConsolidationTriggerStrategyCode.PERIODIC_SLEEP.value,
                ),
            ),
            consolidation_gate_strategy=ConsolidationGateStrategyCode(
                data.get(
                    "consolidation_gate_strategy",
                    ConsolidationGateStrategyCode.MEAN_NON_DEGRADING_ZERO_NEW_MISS.value,
                ),
            ),
            eval_repeat_k=int(data.get("eval_repeat_k", 2)),
            eval_disagreement_threshold=float(data.get("eval_disagreement_threshold", 0.25)),
            eval_model_profiles=tuple(str(x) for x in data.get("eval_model_profiles", ())),
            judge_model_profiles=tuple(
                str(x) for x in data.get("judge_model_profiles", ("deepseek_chat_judge_t0",))
            ),
            repair_trigger_score=float(data.get("repair_trigger_score", 0.50)),
            repair_max_failed_questions=int(data.get("repair_max_failed_questions", 5)),
            repair_anchor_count=int(data.get("repair_anchor_count", 3)),
            candidate_parallel_k=int(data.get("candidate_parallel_k", 2)),
            sleep_interval_steps=int(data.get("sleep_interval_steps", 6)),
            consolidation_size_chars_threshold=int(
                data.get("consolidation_size_chars_threshold", 45_000),
            ),
            consolidation_max_new_misses=int(data.get("consolidation_max_new_misses", 0)),
        )
