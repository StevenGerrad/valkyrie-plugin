"""定义 `v0.2.x` 提交门准标识符指纹与日期戳防泄露体检（AntiLeakLinter）策略 DTO。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path


class AntiLeakLinterStrategyCode(StrEnum):
    """提交门防泄露 Linter 策略唯一编码枚举。"""

    #: 默认严格拦截：禁止任何日历年份/日期戳、证券代码、已知具名公司全称与个股准标识符指纹。
    STRICT_DATE_AND_FINGERPRINT = "strict_date_and_fingerprint"
    #: 仅拦截日历年份/日期戳与证券代码/公司名。
    DATE_ONLY = "date_only"
    #: 仅输出告警列表而不阻断提交（用于灰度观察）。
    WARN_ONLY = "warn_only"


@dataclass(frozen=True)
class LintFinding:
    """单条防泄露体检命中记录。"""

    #: 命中的工作区相对文件路径。
    rel_path: str
    #: 违规分类编码（`calendar_date` / `ticker_code` / `entity_name` / `quasi_fingerprint`）。
    category: str
    #: 命中的原始文本片段。
    matched_text: str
    #: 中文整改提示。
    message: str


@dataclass(frozen=True)
class RunAntiLeakLintParam:
    """防泄露 Linter 策略统一入参。"""

    #: 待体检的工作区根目录（递归扫描全部 `.md` 文件）。
    workspace_dir: Path
    #: 截止当前步已出现过的具名实体/公司名称集合。
    forbidden_entity_names: frozenset[str] = field(default_factory=frozenset)
    #: 可选追加的准标识符指纹正则列表。
    extra_fingerprint_patterns: tuple[str, ...] = ()


@dataclass(frozen=True)
class RunAntiLeakLintResult:
    """防泄露 Linter 体检输出结果。"""

    #: 生效策略编码。
    strategy_code: AntiLeakLinterStrategyCode
    #: 是否放行提交（False 时由调用方抛出 `SubmissionValidationError`）。
    passed: bool
    #: 阻断级违规记录元组。
    violations: tuple[LintFinding, ...]
    #: 仅提示级告警记录元组。
    warnings: tuple[LintFinding, ...]
