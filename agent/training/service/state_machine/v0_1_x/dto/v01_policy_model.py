"""定义 `0.1.x` 状态机专属策略配置实体（零代码默认值，严格来自外置 JSONC 与实验配置）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agent.common.errors import ConfigurationError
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
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.dto.quota_fallback_strategy_dto import (
    QuotaFallbackStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.dto.repair_feedback_strategy_dto import (
    RepairFeedbackStrategyCode,
)

#: `V01StrategyPolicyEntity` 全部必需字段名集合（用于严格缺项检查，禁止代码兜底）。
REQUIRED_V01_POLICY_KEYS: tuple[str, ...] = (
    "regression_selector_strategy",
    "eval_execution_strategy",
    "judge_execution_strategy",
    "repair_feedback_strategy",
    "candidate_evolution_strategy",
    "consolidation_trigger_strategy",
    "consolidation_gate_strategy",
    "quota_fallback_strategy",
    "eval_repeat_k",
    "eval_disagreement_threshold",
    "eval_model_profiles",
    "judge_model_profiles",
    "extractor_model_profiles",
    "trainer_model_profile",
    "repairer_model_profiles",
    "consolidator_model_profile",
    "fallback_model_profiles",
    "quota_cooldown_minutes",
    "orchestrator_model_name",
    "repair_trigger_score",
    "repair_max_failed_questions",
    "repair_anchor_count",
    "candidate_parallel_k",
    "sleep_interval_steps",
    "consolidation_size_chars_threshold",
    "consolidation_max_new_misses",
    "consolidation_verify_sample_size",
    "fat_rule_chars_warning",
    "fat_rule_subclauses_warning",
    "workflow_max_rules_warning",
    "workflow_max_chars_warning",
    "timeline_window_chars_warning",
    "symmetric_arb_judge_on_same_family",
)


@dataclass(frozen=True)
class V01StrategyPolicyEntity:
    """`0.1.x` 状态机专属 7 族策略编码、调优参数与全节点模型绑定值对象（零代码默认兜底）。"""

    #: 盲测评测节点群：回归抽题策略编码。
    regression_selector_strategy: RegressionSelectorStrategyCode
    #: 盲测评测节点群：盲测作答并发与仲裁执行策略编码。
    eval_execution_strategy: EvalExecutionStrategyCode
    #: 盲测评测节点群：独立裁判执行策略编码。
    judge_execution_strategy: JudgeExecutionStrategyCode
    #: R1 回补节点：回归错题回补策略编码。
    repair_feedback_strategy: RepairFeedbackStrategyCode
    #: B1/R1 演化节点：候选知识分支并行演化策略编码。
    candidate_evolution_strategy: CandidateEvolutionStrategyCode
    #: S1 周期整理节点：整理触发策略编码。
    consolidation_trigger_strategy: ConsolidationTriggerStrategyCode
    #: S1 周期整理节点：等价验收门禁策略编码。
    consolidation_gate_strategy: ConsolidationGateStrategyCode
    #: 全链路通用：跨厂商额度耗尽熔断与自动兜底策略编码。
    quota_fallback_strategy: QuotaFallbackStrategyCode
    #: 单模型固定重复遍次（供 `single_model_fixed_k` 使用）。
    eval_repeat_k: int
    #: `same_tier_adaptive_2_plus_1` 触发第 3 遍仲裁的单题分差阈值。
    eval_disagreement_threshold: float
    #: 多模型/混跑盲测模型档案编码元组（A1/B2）。
    eval_model_profiles: tuple[str, ...]
    #: 独立裁判模型档案编码元组（A2/B3）。
    judge_model_profiles: tuple[str, ...]
    #: B1_EXTRACTOR 多路异构只读提炼员模型档案编码元组。
    extractor_model_profiles: tuple[str, ...]
    #: B1 增量知识蒸馏单架构师模型档案编码。
    trainer_model_profile: str
    #: R1 错题回补模型档案编码元组。
    repairer_model_profiles: tuple[str, ...]
    #: S1 周期睡眠整理模型档案编码。
    consolidator_model_profile: str
    #: 跨厂商通用额度兜底优先级模型池编码元组。
    fallback_model_profiles: tuple[str, ...]
    #: 触及额度上限后该模型档案的熔断冷却分钟数（0 表示本实验永久跳过）。
    quota_cooldown_minutes: int
    #: 主代理编排器规范模型全称（留痕用）。
    orchestrator_model_name: str
    #: 单题回归得分低于该阈值时纳入 R1 回补错题。
    repair_trigger_score: float
    #: 单轮 R1 回补最多选取的错题条数上限。
    repair_max_failed_questions: int
    #: 单轮 R1 回补从同轨好题抽取的守门锚定题数量。
    repair_anchor_count: int
    #: 多候选并发演化时的候选路数 K。
    candidate_parallel_k: int
    #: 周期睡眠整理的触发步数间隔。
    sleep_interval_steps: int
    #: 字数阈值触发整理时的知识库正文总字符上限。
    consolidation_size_chars_threshold: int
    #: 整理验收允许的最大新增失分题数。
    consolidation_max_new_misses: int
    #: S1 整理等价验收从已回归老题池抽取的验证题数上限。
    consolidation_verify_sample_size: int
    #: L3 单条胖规则软预警字数阈值（仅提示，不硬报错）。
    fat_rule_chars_warning: int
    #: L3 单条胖规则内含 `【局部...】` 子段软预警条数阈值。
    fat_rule_subclauses_warning: int
    #: L2 中文子流程文件规则条数软预警阈值。
    workflow_max_rules_warning: int
    #: L2 中文子流程文件正文字数软预警阈值。
    workflow_max_chars_warning: int
    #: 时间窗文件单条 `R-MKT-*` 软预警字数阈值（仅提示闭合归档，不硬报错）。
    timeline_window_chars_warning: int
    #: 额度兜底致 Pass 3 与前两遍同家族时，是否对该仲裁分片启用双家族对称判分防 2:1 倾斜。
    symmetric_arb_judge_on_same_family: bool

    def referenced_model_profiles(self) -> tuple[str, ...]:
        """收集本策略下所有节点与兜底池引用的模型档案编码（去重保序）。"""
        ordered = [
            *self.eval_model_profiles,
            *self.judge_model_profiles,
            *self.extractor_model_profiles,
            self.trainer_model_profile,
            *self.repairer_model_profiles,
            self.consolidator_model_profile,
            *self.fallback_model_profiles,
        ]
        return tuple(dict.fromkeys(code for code in ordered if code))

    def to_config_dict(self) -> dict[str, Any]:
        """序列化为可持久化至 `experiment_config.json` 与 `strategy_config` 的纯 JSON 字典。"""
        return {
            "regression_selector_strategy": self.regression_selector_strategy.value,
            "eval_execution_strategy": self.eval_execution_strategy.value,
            "judge_execution_strategy": self.judge_execution_strategy.value,
            "repair_feedback_strategy": self.repair_feedback_strategy.value,
            "candidate_evolution_strategy": self.candidate_evolution_strategy.value,
            "consolidation_trigger_strategy": self.consolidation_trigger_strategy.value,
            "consolidation_gate_strategy": self.consolidation_gate_strategy.value,
            "quota_fallback_strategy": self.quota_fallback_strategy.value,
            "eval_repeat_k": self.eval_repeat_k,
            "eval_disagreement_threshold": self.eval_disagreement_threshold,
            "eval_model_profiles": list(self.eval_model_profiles),
            "judge_model_profiles": list(self.judge_model_profiles),
            "extractor_model_profiles": list(self.extractor_model_profiles),
            "trainer_model_profile": self.trainer_model_profile,
            "repairer_model_profiles": list(self.repairer_model_profiles),
            "consolidator_model_profile": self.consolidator_model_profile,
            "fallback_model_profiles": list(self.fallback_model_profiles),
            "quota_cooldown_minutes": self.quota_cooldown_minutes,
            "orchestrator_model_name": self.orchestrator_model_name,
            "repair_trigger_score": self.repair_trigger_score,
            "repair_max_failed_questions": self.repair_max_failed_questions,
            "repair_anchor_count": self.repair_anchor_count,
            "candidate_parallel_k": self.candidate_parallel_k,
            "sleep_interval_steps": self.sleep_interval_steps,
            "consolidation_size_chars_threshold": self.consolidation_size_chars_threshold,
            "consolidation_max_new_misses": self.consolidation_max_new_misses,
            "consolidation_verify_sample_size": self.consolidation_verify_sample_size,
            "fat_rule_chars_warning": self.fat_rule_chars_warning,
            "fat_rule_subclauses_warning": self.fat_rule_subclauses_warning,
            "workflow_max_rules_warning": self.workflow_max_rules_warning,
            "workflow_max_chars_warning": self.workflow_max_chars_warning,
            "timeline_window_chars_warning": self.timeline_window_chars_warning,
            "symmetric_arb_judge_on_same_family": self.symmetric_arb_judge_on_same_family,
        }

    @classmethod
    def from_config_dict(cls, raw: dict[str, Any] | None) -> V01StrategyPolicyEntity:
        """从完整配置字典严格还原 `0.1.x` 策略配置实体（缺任意必需字段立即报错，绝不代码兜底）。

        :param raw: 已合并完实验配置与默认配置文件的 `v01_policy` 字典。
        :returns: 强类型 `V01StrategyPolicyEntity`。
        :raises ConfigurationError: 缺少任意必需字段或枚举值非法。
        """
        if not isinstance(raw, dict):
            raise ConfigurationError("v01_policy 配置缺失或不是 JSON 对象（禁止代码兜底）")
        missing = [key for key in REQUIRED_V01_POLICY_KEYS if key not in raw or raw[key] is None]
        if missing:
            raise ConfigurationError(
                f"v01_policy 缺少必需配置项（禁止代码兜底）：{', '.join(missing)}",
            )
        try:
            return cls(
                regression_selector_strategy=RegressionSelectorStrategyCode(
                    raw["regression_selector_strategy"],
                ),
                eval_execution_strategy=EvalExecutionStrategyCode(
                    raw["eval_execution_strategy"],
                ),
                judge_execution_strategy=JudgeExecutionStrategyCode(
                    raw["judge_execution_strategy"],
                ),
                repair_feedback_strategy=RepairFeedbackStrategyCode(
                    raw["repair_feedback_strategy"],
                ),
                candidate_evolution_strategy=CandidateEvolutionStrategyCode(
                    raw["candidate_evolution_strategy"],
                ),
                consolidation_trigger_strategy=ConsolidationTriggerStrategyCode(
                    raw["consolidation_trigger_strategy"],
                ),
                consolidation_gate_strategy=ConsolidationGateStrategyCode(
                    raw["consolidation_gate_strategy"],
                ),
                quota_fallback_strategy=QuotaFallbackStrategyCode(
                    raw["quota_fallback_strategy"],
                ),
                eval_repeat_k=int(raw["eval_repeat_k"]),
                eval_disagreement_threshold=float(raw["eval_disagreement_threshold"]),
                eval_model_profiles=tuple(str(x) for x in raw["eval_model_profiles"]),
                judge_model_profiles=tuple(str(x) for x in raw["judge_model_profiles"]),
                extractor_model_profiles=tuple(str(x) for x in raw["extractor_model_profiles"]),
                trainer_model_profile=str(raw["trainer_model_profile"]),
                repairer_model_profiles=tuple(str(x) for x in raw["repairer_model_profiles"]),
                consolidator_model_profile=str(raw["consolidator_model_profile"]),
                fallback_model_profiles=tuple(str(x) for x in raw["fallback_model_profiles"]),
                quota_cooldown_minutes=int(raw["quota_cooldown_minutes"]),
                orchestrator_model_name=str(raw["orchestrator_model_name"]),
                repair_trigger_score=float(raw["repair_trigger_score"]),
                repair_max_failed_questions=int(raw["repair_max_failed_questions"]),
                repair_anchor_count=int(raw["repair_anchor_count"]),
                candidate_parallel_k=int(raw["candidate_parallel_k"]),
                sleep_interval_steps=int(raw["sleep_interval_steps"]),
                consolidation_size_chars_threshold=int(
                    raw["consolidation_size_chars_threshold"],
                ),
                consolidation_max_new_misses=int(raw["consolidation_max_new_misses"]),
                consolidation_verify_sample_size=int(raw["consolidation_verify_sample_size"]),
                fat_rule_chars_warning=int(raw["fat_rule_chars_warning"]),
                fat_rule_subclauses_warning=int(raw["fat_rule_subclauses_warning"]),
                workflow_max_rules_warning=int(raw["workflow_max_rules_warning"]),
                workflow_max_chars_warning=int(raw["workflow_max_chars_warning"]),
                timeline_window_chars_warning=int(raw["timeline_window_chars_warning"]),
                symmetric_arb_judge_on_same_family=bool(
                    raw["symmetric_arb_judge_on_same_family"],
                ),
            )
        except (ValueError, TypeError) as exc:
            raise ConfigurationError(f"v01_policy 配置项格式或枚举值非法：{exc}") from exc
