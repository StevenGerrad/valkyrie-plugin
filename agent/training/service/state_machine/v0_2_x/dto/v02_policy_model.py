"""定义 `0.2.x` 状态机专属策略配置实体（零代码默认值，严格来自外置 JSONC 与实验配置）。"""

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
from agent.training.service.state_machine.v0_1_x.strategy.evolution.candidate_branching.dto.candidate_evolution_strategy_dto import (
    CandidateEvolutionStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.fallback.quota_fallback.dto.quota_fallback_strategy_dto import (
    QuotaFallbackStrategyCode,
)
from agent.training.service.state_machine.v0_1_x.strategy.repair.repair_planning.dto.repair_feedback_strategy_dto import (
    RepairFeedbackStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.audit.leakage_probe.dto.leakage_probe_strategy_dto import (
    LeakageProbeStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.dto.anti_leak_linter_strategy_dto import (
    AntiLeakLinterStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.dto.material_mask_strategy_dto import (
    TrainingMaterialMaskStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.evaluation.forward_sampler.dto.forward_sampler_strategy_dto import (
    ForwardEvalSamplerStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.regression.cluster_selector.dto.cluster_selector_strategy_dto import (
    ClusteredRegressionSelectorStrategyCode,
)

#: `V02StrategyPolicyEntity` 全部必需字段名集合（用于严格缺项检查，禁止代码兜底）。
REQUIRED_V02_POLICY_KEYS: tuple[str, ...] = (
    "training_material_mask_strategy",
    "anti_leak_linter_strategy",
    "extractor_chunk_max_chars",
    "extractor_passes_per_chunk",
    "forward_eval_sampler_strategy",
    "forward_eval_sample_size",
    "clustered_regression_selector_strategy",
    "leakage_probe_strategy",
    "leakage_probe_interval_steps",
    "leakage_probe_sample_size",
    "leakage_probe_model_profile",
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
    "repair_trigger_step_mean_threshold",
    "repair_min_failed_questions_to_trigger",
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
class V02StrategyPolicyEntity:
    """`0.2.x` 状态机专属全量多态策略编码、宏观步与防泄露调优参数值对象（零代码默认兜底）。"""

    #: 提炼期语料脱敏策略编码。
    training_material_mask_strategy: TrainingMaterialMaskStrategyCode
    #: 提交门准标识符指纹与日期戳防泄露 Linter 策略编码。
    anti_leak_linter_strategy: AntiLeakLinterStrategyCode
    #: 宏观步 B1_EXTRACTOR Map-Reduce 单分片最大场景稿字数上限。
    extractor_chunk_max_chars: int
    #: 每个提炼分片的提炼遍数（1 或 2）。
    extractor_passes_per_chunk: int
    #: 宏观步前向盲测抽样策略编码。
    forward_eval_sampler_strategy: ForwardEvalSamplerStrategyCode
    #: 单宏观步前向盲测抽样题数上限。
    forward_eval_sample_size: int
    #: 同 seq 聚簇回归选体策略编码。
    clustered_regression_selector_strategy: ClusteredRegressionSelectorStrategyCode
    #: 里程碑步 V1 防时光机三维体检探针策略编码。
    leakage_probe_strategy: LeakageProbeStrategyCode
    #: V1 探针触发步数间隔。
    leakage_probe_interval_steps: int
    #: V1 探针抽取原题对数。
    leakage_probe_sample_size: int
    #: V1 探针执行模型档案编码。
    leakage_probe_model_profile: str
    #: 盲测作答并发与仲裁策略编码。
    eval_execution_strategy: EvalExecutionStrategyCode
    #: 独立裁判执行策略编码。
    judge_execution_strategy: JudgeExecutionStrategyCode
    #: R1 错题回补策略编码。
    repair_feedback_strategy: RepairFeedbackStrategyCode
    #: 候选知识分支演化策略编码。
    candidate_evolution_strategy: CandidateEvolutionStrategyCode
    #: S1 周期整理触发策略编码。
    consolidation_trigger_strategy: ConsolidationTriggerStrategyCode
    #: S1 周期整理等价验收门禁策略编码。
    consolidation_gate_strategy: ConsolidationGateStrategyCode
    #: 跨厂商额度熔断与自动兜底策略编码。
    quota_fallback_strategy: QuotaFallbackStrategyCode
    #: 单模型固定重复遍次。
    eval_repeat_k: int
    #: 自适应 2+1 触发第 3 遍仲裁的单题分差阈值。
    eval_disagreement_threshold: float
    #: 作答多模型档案编码元组。
    eval_model_profiles: tuple[str, ...]
    #: 独立裁判模型档案编码元组。
    judge_model_profiles: tuple[str, ...]
    #: B1_EXTRACTOR 提炼员模型档案编码元组。
    extractor_model_profiles: tuple[str, ...]
    #: B1_TRAINER 单架构师模型档案编码。
    trainer_model_profile: str
    #: R1 回补模型档案编码元组。
    repairer_model_profiles: tuple[str, ...]
    #: S1 整理模型档案编码。
    consolidator_model_profile: str
    #: 跨厂商通用额度兜底模型池编码元组。
    fallback_model_profiles: tuple[str, ...]
    #: 额度耗尽熔断冷却分钟数。
    quota_cooldown_minutes: int
    #: 主代理编排器规范模型全称。
    orchestrator_model_name: str
    #: 克制 R1 触发的回归步均分阈值（低于此线才允许触发 R1）。
    repair_trigger_step_mean_threshold: float
    #: 克制 R1 触发的最少低分错题数门槛。
    repair_min_failed_questions_to_trigger: int
    #: 单题纳入 R1 错题池的得分阈值。
    repair_trigger_score: float
    #: 单轮 R1 回补错题数上限。
    repair_max_failed_questions: int
    #: 单轮 R1 守门好题数量。
    repair_anchor_count: int
    #: 多候选并发演化路数 K。
    candidate_parallel_k: int
    #: S1 周期睡眠整理步数间隔。
    sleep_interval_steps: int
    #: 字数阈值触发整理上限。
    consolidation_size_chars_threshold: int
    #: 整理验收允许的最大新增失分题数。
    consolidation_max_new_misses: int
    #: S1 整理验收抽样题数上限。
    consolidation_verify_sample_size: int
    #: L3 胖规则软预警字数阈值。
    fat_rule_chars_warning: int
    #: L3 胖规则局部例外软预警条数。
    fat_rule_subclauses_warning: int
    #: L2 子流程规则条数软预警阈值。
    workflow_max_rules_warning: int
    #: L2 子流程字数软预警阈值。
    workflow_max_chars_warning: int
    #: 时间窗单条软预警字数阈值。
    timeline_window_chars_warning: int
    #: 仲裁同家族时是否双家族对称判分。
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
            self.leakage_probe_model_profile,
            *self.fallback_model_profiles,
        ]
        return tuple(dict.fromkeys(code for code in ordered if code))

    def to_config_dict(self) -> dict[str, Any]:
        """序列化为可持久化至 `experiment_config.json` 与 `strategy_config` 的纯 JSON 字典。"""
        return {
            "training_material_mask_strategy": self.training_material_mask_strategy.value,
            "anti_leak_linter_strategy": self.anti_leak_linter_strategy.value,
            "extractor_chunk_max_chars": self.extractor_chunk_max_chars,
            "extractor_passes_per_chunk": self.extractor_passes_per_chunk,
            "forward_eval_sampler_strategy": self.forward_eval_sampler_strategy.value,
            "forward_eval_sample_size": self.forward_eval_sample_size,
            "clustered_regression_selector_strategy": self.clustered_regression_selector_strategy.value,
            "leakage_probe_strategy": self.leakage_probe_strategy.value,
            "leakage_probe_interval_steps": self.leakage_probe_interval_steps,
            "leakage_probe_sample_size": self.leakage_probe_sample_size,
            "leakage_probe_model_profile": self.leakage_probe_model_profile,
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
            "repair_trigger_step_mean_threshold": self.repair_trigger_step_mean_threshold,
            "repair_min_failed_questions_to_trigger": self.repair_min_failed_questions_to_trigger,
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
    def from_config_dict(cls, raw: dict[str, Any]) -> V02StrategyPolicyEntity:
        """从完整配置字典强校验还原 `V02StrategyPolicyEntity`（缺少任一字段立即报 `ConfigurationError`）。"""
        missing = [k for k in REQUIRED_V02_POLICY_KEYS if k not in raw or raw[k] is None]
        if missing:
            raise ConfigurationError(
                f"v0.2.x 策略配置缺少必需字段：{', '.join(missing)}（禁止代码默认值兜底）",
            )
        return cls(
            training_material_mask_strategy=TrainingMaterialMaskStrategyCode(
                str(raw["training_material_mask_strategy"]),
            ),
            anti_leak_linter_strategy=AntiLeakLinterStrategyCode(
                str(raw["anti_leak_linter_strategy"]),
            ),
            extractor_chunk_max_chars=int(raw["extractor_chunk_max_chars"]),
            extractor_passes_per_chunk=int(raw["extractor_passes_per_chunk"]),
            forward_eval_sampler_strategy=ForwardEvalSamplerStrategyCode(
                str(raw["forward_eval_sampler_strategy"]),
            ),
            forward_eval_sample_size=int(raw["forward_eval_sample_size"]),
            clustered_regression_selector_strategy=ClusteredRegressionSelectorStrategyCode(
                str(raw["clustered_regression_selector_strategy"]),
            ),
            leakage_probe_strategy=LeakageProbeStrategyCode(
                str(raw["leakage_probe_strategy"]),
            ),
            leakage_probe_interval_steps=int(raw["leakage_probe_interval_steps"]),
            leakage_probe_sample_size=int(raw["leakage_probe_sample_size"]),
            leakage_probe_model_profile=str(raw["leakage_probe_model_profile"]),
            eval_execution_strategy=EvalExecutionStrategyCode(str(raw["eval_execution_strategy"])),
            judge_execution_strategy=JudgeExecutionStrategyCode(str(raw["judge_execution_strategy"])),
            repair_feedback_strategy=RepairFeedbackStrategyCode(str(raw["repair_feedback_strategy"])),
            candidate_evolution_strategy=CandidateEvolutionStrategyCode(
                str(raw["candidate_evolution_strategy"]),
            ),
            consolidation_trigger_strategy=ConsolidationTriggerStrategyCode(
                str(raw["consolidation_trigger_strategy"]),
            ),
            consolidation_gate_strategy=ConsolidationGateStrategyCode(
                str(raw["consolidation_gate_strategy"]),
            ),
            quota_fallback_strategy=QuotaFallbackStrategyCode(str(raw["quota_fallback_strategy"])),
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
            repair_trigger_step_mean_threshold=float(raw["repair_trigger_step_mean_threshold"]),
            repair_min_failed_questions_to_trigger=int(raw["repair_min_failed_questions_to_trigger"]),
            repair_trigger_score=float(raw["repair_trigger_score"]),
            repair_max_failed_questions=int(raw["repair_max_failed_questions"]),
            repair_anchor_count=int(raw["repair_anchor_count"]),
            candidate_parallel_k=int(raw["candidate_parallel_k"]),
            sleep_interval_steps=int(raw["sleep_interval_steps"]),
            consolidation_size_chars_threshold=int(raw["consolidation_size_chars_threshold"]),
            consolidation_max_new_misses=int(raw["consolidation_max_new_misses"]),
            consolidation_verify_sample_size=int(raw["consolidation_verify_sample_size"]),
            fat_rule_chars_warning=int(raw["fat_rule_chars_warning"]),
            fat_rule_subclauses_warning=int(raw["fat_rule_subclauses_warning"]),
            workflow_max_rules_warning=int(raw["workflow_max_rules_warning"]),
            workflow_max_chars_warning=int(raw["workflow_max_chars_warning"]),
            timeline_window_chars_warning=int(raw["timeline_window_chars_warning"]),
            symmetric_arb_judge_on_same_family=bool(raw["symmetric_arb_judge_on_same_family"]),
        )
