"""实现 `date_only` 防泄露 Linter 策略：拦截日历年份/日期、证券代码与公司名，放行一般比喻描述。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.dto.anti_leak_linter_strategy_dto import (
    AntiLeakLinterStrategyCode,
    RunAntiLeakLintParam,
    RunAntiLeakLintResult,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.impl.strict_date_and_fingerprint_linter_strategy import (
    scan_workspace_findings,
)


class DateOnlyLinterStrategy:
    """仅硬拦截日历年份/日期、证券代码与具名实体的防泄露 Linter。"""

    def get_code(self) -> AntiLeakLinterStrategyCode:
        """返回策略唯一编码 `date_only`。"""
        return AntiLeakLinterStrategyCode.DATE_ONLY

    def lint_workspace(self, param: RunAntiLeakLintParam) -> RunAntiLeakLintResult:
        """执行去日期与去实体扫描。"""
        findings = scan_workspace_findings(param, check_fingerprints=False)
        return RunAntiLeakLintResult(
            strategy_code=self.get_code(),
            passed=len(findings) == 0,
            violations=tuple(findings),
            warnings=(),
        )
