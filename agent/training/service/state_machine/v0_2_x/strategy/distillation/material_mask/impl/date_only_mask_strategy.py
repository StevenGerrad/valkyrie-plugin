"""实现 `date_only_masked` 提炼期脱敏策略：仅相对化日历年份与日期，保留实体与行业语义。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.dto.material_mask_strategy_dto import (
    ApplyMaterialMaskParam,
    ApplyMaterialMaskResult,
    MaskedSectionResult,
    MaskedUnitResult,
    TrainingMaterialMaskStrategyCode,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.impl.entity_and_date_mask_strategy import (
    format_relative_day,
    mask_calendar_dates,
)


class DateOnlyMaskStrategy:
    """仅抹除日历年份与具体日期的折中对照脱敏策略。"""

    def get_code(self) -> TrainingMaterialMaskStrategyCode:
        """返回策略唯一编码 `date_only_masked`。"""
        return TrainingMaterialMaskStrategyCode.DATE_ONLY_MASKED

    def apply_mask(self, param: ApplyMaterialMaskParam) -> ApplyMaterialMaskResult:
        """保留公司与行业名称，将全部年份与日期替换为相对时间锚。

        :param param: 待脱敏单元与词表入参。
        :returns: 仅日期脱敏后的结果对象。
        """
        anchor_dt = param.anchor_datetime
        if anchor_dt is None and param.units:
            anchor_dt = max(u.published_at for u in param.units)
        anchor_year = anchor_dt.year if anchor_dt is not None else None

        masked_units = tuple(
            MaskedUnitResult(
                seq=u.seq,
                source_ref=u.source_ref,
                title=mask_calendar_dates(u.title, anchor_year),
                published_display=format_relative_day(u.published_at, anchor_dt),
                sections=tuple(
                    MaskedSectionResult(
                        topic_key=s.topic_key,
                        locator=s.locator,
                        content=mask_calendar_dates(s.content, anchor_year),
                    )
                    for s in u.sections
                ),
            )
            for u in param.units
        )
        return ApplyMaterialMaskResult(
            strategy_code=self.get_code(),
            units=masked_units,
            masked_entity_count=0,
            suppress_background_tools=False,
        )
