"""定义 `v0.2.x` 提交门防泄露体检（AntiLeakLinter）策略接口（`Protocol`）。"""

from __future__ import annotations

from typing import Protocol

from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.dto.anti_leak_linter_strategy_dto import (
    AntiLeakLinterStrategyCode,
    RunAntiLeakLintParam,
    RunAntiLeakLintResult,
)


class AntiLeakLinterStrategy(Protocol):
    """提交门防泄露 Linter 策略统一接口。"""

    def get_code(self) -> AntiLeakLinterStrategyCode:
        """返回该体检策略的唯一编码枚举。

        :returns: 策略编码。
        """
        ...

    def lint_workspace(self, param: RunAntiLeakLintParam) -> RunAntiLeakLintResult:
        """扫描工作区全部 Markdown 文件并检验是否存在日期戳、具名实体或个股指纹泄露。

        :param param: 待体检工作区路径与禁词集合。
        :returns: 体检放行结论与命中明细。
        """
        ...
