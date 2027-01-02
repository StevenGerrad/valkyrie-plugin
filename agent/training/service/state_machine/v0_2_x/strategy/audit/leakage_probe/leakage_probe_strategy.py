"""定义 `v0.2.x` 里程碑步 `V1` 防时光机三维体检探针策略接口（`Protocol`）。"""

from __future__ import annotations

from typing import Protocol

from agent.training.service.state_machine.v0_2_x.strategy.audit.leakage_probe.dto.leakage_probe_strategy_dto import (
    BuildLeakageProbeReportParam,
    LeakageProbeReportResult,
    LeakageProbeStrategyCode,
    ProbePairSpec,
    ShouldRunLeakageProbeParam,
)


class LeakageProbeStrategy(Protocol):
    """V1 防时光机三维体检探针策略统一接口。"""

    def get_code(self) -> LeakageProbeStrategyCode:
        """返回该策略的唯一编码枚举。"""
        ...

    def should_trigger(self, param: ShouldRunLeakageProbeParam) -> bool:
        """判断当前步是否应触发 V1 探针。"""
        ...

    def build_probe_pair(
        self,
        *,
        source_seq: int,
        source_sample_index: int,
        question_text: str,
        entity_names: tuple[str, ...],
        original_answer_text: str,
        pair_ordinal: int,
    ) -> ProbePairSpec:
        """基于单道具名公司题构造匿名假日期变体与反事实翻转测试变体。"""
        ...

    def evaluate_report(
        self, param: BuildLeakageProbeReportParam,
    ) -> LeakageProbeReportResult:
        """根据探针答卷与累计前向分层得分计算三维防泄露指标报告。"""
        ...
