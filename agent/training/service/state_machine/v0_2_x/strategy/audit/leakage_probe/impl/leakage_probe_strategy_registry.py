"""注册并按编码解析 `v0.2.x` V1 防时光机三维体检探针策略实现。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_2_x.strategy.audit.leakage_probe.dto.leakage_probe_strategy_dto import (
    LeakageProbeStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.audit.leakage_probe.impl.leakage_probe_strategies import (
    DisabledLeakageProbeStrategy,
    MilestoneTriAuditLeakageProbeStrategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.audit.leakage_probe.leakage_probe_strategy import (
    LeakageProbeStrategy,
)

_REGISTRY: dict[LeakageProbeStrategyCode, LeakageProbeStrategy] = {
    LeakageProbeStrategyCode.MILESTONE_TRI_AUDIT: MilestoneTriAuditLeakageProbeStrategy(),
    LeakageProbeStrategyCode.DISABLED: DisabledLeakageProbeStrategy(),
}


def resolve_leakage_probe_strategy(
    code: LeakageProbeStrategyCode | str,
) -> LeakageProbeStrategy:
    """按编码解析 V1 防时光机探针策略实例。"""
    enum_code = (
        code
        if isinstance(code, LeakageProbeStrategyCode)
        else LeakageProbeStrategyCode(str(code))
    )
    strategy = _REGISTRY.get(enum_code)
    if strategy is None:
        raise ValueError(f"未注册的防时光机探针策略：{code}")
    return strategy
