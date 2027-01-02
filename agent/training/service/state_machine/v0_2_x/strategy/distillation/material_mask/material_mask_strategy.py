"""定义 `v0.2.x` 提炼期语料脱敏策略接口（`Protocol`）。"""

from __future__ import annotations

from typing import Protocol

from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.dto.material_mask_strategy_dto import (
    ApplyMaterialMaskParam,
    ApplyMaterialMaskResult,
    TrainingMaterialMaskStrategyCode,
)


class TrainingMaterialMaskStrategy(Protocol):
    """提炼期语料脱敏策略统一接口。"""

    def get_code(self) -> TrainingMaterialMaskStrategyCode:
        """返回该脱敏策略的唯一编码枚举。

        :returns: 策略编码。
        """
        ...

    def apply_mask(self, param: ApplyMaterialMaskParam) -> ApplyMaterialMaskResult:
        """按策略对喂给 `B1_EXTRACTOR / B1_TRAINER` 的当步资料执行确定性脱敏转换。

        :param param: 待脱敏单元与词表入参。
        :returns: 脱敏后的资料单元与统计摘要。
        """
        ...
