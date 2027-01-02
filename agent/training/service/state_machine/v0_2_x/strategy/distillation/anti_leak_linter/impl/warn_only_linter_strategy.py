"""实现 `warn_only` 防泄露 Linter 策略：仅输出告警而不阻断提交。"""

from __future__ import annotations

from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.dto.anti_leak_linter_strategy_dto import (
    AntiLeakLinterStrategyCode,
    RunAntiLeakLintParam,
    RunAntiLeakLintResult,
)
from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.impl.strict_date_and_fingerprint_linter_strategy import (
    scan_workspace_findings,
)


class WarnOnlyLinterStrategy:
    """仅记录防泄露告警、始终放行提交的观察型 Linter。"""

    def get_code(self) -> AntiLeakLinterStrategyCode:
        """返回策略唯一编码 `warn_only`。"""
        return AntiLeakLinterStrategyCode.WARN_ONLY

    def lint_workspace(self, param: RunAntiLeakLintParam) -> RunAntiLeakLintResult:
        """扫描工作区并将全部命中归入 `warnings` 放行。"""
        findings = scan_workspace_findings(param, check_fingerprints=True)
        return RunAntiLeakLintResult(
            strategy_code=self.get_code(),
            passed=True,
            violations=(),
            warnings=tuple(findings),
        )
