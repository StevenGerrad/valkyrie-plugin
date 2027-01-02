"""注册并按编码解析 `v0.2.x` 提炼期语料脱敏策略实现。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.dto.material_mask_strategy_dto import (
    TrainingMaterialMaskStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.impl.date_only_mask_strategy import (
    DateOnlyMaskStrategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.impl.entity_and_date_mask_strategy import (
    EntityAndDateMaskStrategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.impl.raw_unmasked_strategy import (
    RawUnmaskedStrategy,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.material_mask_strategy import (
    TrainingMaterialMaskStrategy,
)

_REGISTRY: dict[TrainingMaterialMaskStrategyCode, TrainingMaterialMaskStrategy] = {
    TrainingMaterialMaskStrategyCode.ENTITY_AND_DATE_MASKED: EntityAndDateMaskStrategy(),
    TrainingMaterialMaskStrategyCode.DATE_ONLY_MASKED: DateOnlyMaskStrategy(),
    TrainingMaterialMaskStrategyCode.RAW_UNMASKED: RawUnmaskedStrategy(),
}


def resolve_material_mask_strategy(
    code: TrainingMaterialMaskStrategyCode | str,
) -> TrainingMaterialMaskStrategy:
    """按策略编码解析对应的提炼期语料脱敏策略实例。

    :param code: 策略编码枚举或字符串。
    :returns: 策略实例。
    :raises ValueError: 未知的策略编码。
    """
    enum_code = (
        code
        if isinstance(code, TrainingMaterialMaskStrategyCode)
        else TrainingMaterialMaskStrategyCode(str(code))
    )
    strategy = _REGISTRY.get(enum_code)
    if strategy is None:
        raise ValueError(f"未注册的提炼期语料脱敏策略：{code}")
    return strategy
