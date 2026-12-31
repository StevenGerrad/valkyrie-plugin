"""实现 `periodic_sleep` 周期整理触发策略：按固定步数间隔触发 S1 睡眠整理。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_1_x.strategy.consolidation.trigger.dto.consolidation_trigger_strategy_dto import (
    CheckConsolidationTriggerParam,
    ConsolidationTriggerDecision,
    ConsolidationTriggerStrategyCode,
)


class PeriodicSleepConsolidationTriggerStrategy:
    """推荐默认：每隔 `sleep_interval_steps` 步触发一次周期睡眠整理。"""

    def get_code(self) -> ConsolidationTriggerStrategyCode:
        """返回策略编码 `periodic_sleep`。"""
        return ConsolidationTriggerStrategyCode.PERIODIC_SLEEP

    def should_trigger(
        self, param: CheckConsolidationTriggerParam,
    ) -> ConsolidationTriggerDecision:
        """检查 `step % sleep_interval_steps == 0` 决定是否触发整理。"""
        interval = max(1, param.sleep_interval_steps)
        hit = param.step > 0 and (param.step % interval == 0)
        return ConsolidationTriggerDecision(
            strategy_code=self.get_code(),
            should_consolidate=hit,
            reason=(
                f"步号 Step {param.step} 命中周期睡眠间隔（每 {interval} 步），触发 S1 整理"
                if hit
                else f"步号 Step {param.step} 未到周期睡眠间隔（每 {interval} 步）"
            ),
        )
