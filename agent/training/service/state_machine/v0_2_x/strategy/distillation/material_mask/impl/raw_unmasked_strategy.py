"""实现 `raw_unmasked` 原稿直通基线策略（供与脱敏策略执行单变量 A/B 对照）。"""

from __future__ import annotations

from agent.common.time_lock import format_cst_iso
from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.dto.material_mask_strategy_dto import (
    ApplyMaterialMaskParam,
    ApplyMaterialMaskResult,
    MaskedSectionResult,
    MaskedUnitResult,
    TrainingMaterialMaskStrategyCode,
)


class RawUnmaskedStrategy:
    """不对训练语料做任何脱敏改写的兼容基线策略。"""

    def get_code(self) -> TrainingMaterialMaskStrategyCode:
        """返回策略唯一编码 `raw_unmasked`。"""
        return TrainingMaterialMaskStrategyCode.RAW_UNMASKED

    def apply_mask(self, param: ApplyMaterialMaskParam) -> ApplyMaterialMaskResult:
        """原样透传全部训练资料与东八区发布时间。

        :param param: 待处理单元入参。
        :returns: 未脱敏结果对象。
        """
        raw_units = tuple(
            MaskedUnitResult(
                seq=u.seq,
                source_ref=u.source_ref,
                title=u.title,
                published_display=format_cst_iso(u.published_at),
                sections=tuple(
                    MaskedSectionResult(
                        topic_key=s.topic_key,
                        locator=s.locator,
                        content=s.content,
                    )
                    for s in u.sections
                ),
            )
            for u in param.units
        )
        return ApplyMaterialMaskResult(
            strategy_code=self.get_code(),
            units=raw_units,
            masked_entity_count=0,
            suppress_background_tools=False,
        )
