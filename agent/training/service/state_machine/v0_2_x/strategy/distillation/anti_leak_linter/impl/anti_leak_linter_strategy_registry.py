"""注册并按编码解析 `v0.2.x` 提交门防泄露 Linter 策略实现。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.anti_leak_linter_strategy import (
    AntiLeakLinterStrategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.dto.anti_leak_linter_strategy_dto import (
    AntiLeakLinterStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.impl.date_only_linter_strategy import (
    DateOnlyLinterStrategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.impl.strict_date_and_fingerprint_linter_strategy import (
    StrictDateAndFingerprintLinterStrategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.impl.warn_only_linter_strategy import (
    WarnOnlyLinterStrategy,
)

_REGISTRY: dict[AntiLeakLinterStrategyCode, AntiLeakLinterStrategy] = {
    AntiLeakLinterStrategyCode.STRICT_DATE_AND_FINGERPRINT: StrictDateAndFingerprintLinterStrategy(),
    AntiLeakLinterStrategyCode.DATE_ONLY: DateOnlyLinterStrategy(),
    AntiLeakLinterStrategyCode.WARN_ONLY: WarnOnlyLinterStrategy(),
}


def resolve_anti_leak_linter_strategy(
    code: AntiLeakLinterStrategyCode | str,
) -> AntiLeakLinterStrategy:
    """按策略编码解析防泄露 Linter 策略实例。

    :param code: 策略编码枚举或字符串。
    :returns: 策略实例。
    :raises ValueError: 未知的策略编码。
    """
    enum_code = (
        code
        if isinstance(code, AntiLeakLinterStrategyCode)
        else AntiLeakLinterStrategyCode(str(code))
    )
    strategy = _REGISTRY.get(enum_code)
    if strategy is None:
        raise ValueError(f"未注册的防泄露 Linter 策略：{code}")
    return strategy
