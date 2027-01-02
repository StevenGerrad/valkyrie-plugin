"""实现 `strict_date_and_fingerprint` 防泄露 Linter 策略：硬拦截日历年份、证券代码、实体名与个股指纹。"""

from __future__ import annotations

import re

from agent.common.constants import GENERIC_TOPIC_KEYS
from agent.training.service.state_machine.v0_2_x.strategy.distillation.anti_leak_linter.dto.anti_leak_linter_strategy_dto import (
    AntiLeakLinterStrategyCode,
    LintFinding,
    RunAntiLeakLintParam,
    RunAntiLeakLintResult,
)

#: 严禁在 A/B 区任何 Markdown 出现历史日历年份或具体日期戳。
_CALENDAR_DATE_RE = re.compile(
    r"(?<!\d)20[12]\d[-/.年]\s*(?:0?[1-9]|1[0-2])(?:[-/.月]\s*(?:0?[1-9]|[12]\d|3[01])日?)?"
    r"|(?<!\d)20[12]\d年",
)
#: 严禁出现 6 位 A 股/北交所或 5 位港股证券代码。
_TICKER_CODE_RE = re.compile(
    r"\b(?:(?:SSE|SZSE|BSE|HKEX|SH|SZ|BJ|HK)\.)?(?:000|002|003|300|301|600|601|603|605|688|689|430|83\d|87\d|920)\d{3}\b"
    r"|\b(?:HKEX\.|HK\.)0\d{4}\b",
    re.IGNORECASE,
)
#: 默认高特异个股准标识符指纹正则列表。
DEFAULT_QUASI_FINGERPRINT_PATTERNS: tuple[str, ...] = (
    r"快递一哥",
    r"免税一哥",
    r"猪茅|药茅|医美茅|女人的茅台|眼茅|牙茅|酱油茅",
    r"先\s*10\s*转\s*\d+\s*再\s*10\s*转\s*\d+",
    r"175\s*倍",
)


def scan_workspace_findings(
    param: RunAntiLeakLintParam,
    *,
    check_fingerprints: bool,
) -> list[LintFinding]:
    """扫描工作区全部 Markdown 文件并收集防泄露命中项。

    :param param: 体检入参。
    :param check_fingerprints: 是否同时检测高特异个股准标识符指纹。
    :returns: 命中记录列表。
    """
    findings: list[LintFinding] = []
    forbidden_entities = sorted(
        {
            e.strip()
            for e in param.forbidden_entity_names
            if e and len(e.strip()) >= 2 and e.strip() not in GENERIC_TOPIC_KEYS
        },
        key=lambda x: (-len(x), x),
    )
    entity_re = (
        re.compile("|".join(re.escape(e) for e in forbidden_entities))
        if forbidden_entities
        else None
    )
    fp_patterns = (*DEFAULT_QUASI_FINGERPRINT_PATTERNS, *param.extra_fingerprint_patterns)
    fp_res = [re.compile(pat) for pat in fp_patterns if pat] if check_fingerprints else []

    for mf in sorted(param.workspace_dir.rglob("*.md")):
        rel_path = mf.relative_to(param.workspace_dir).as_posix()
        text = mf.read_text(encoding="utf-8")

        m_date = _CALENDAR_DATE_RE.search(text)
        if m_date is not None:
            findings.append(
                LintFinding(
                    rel_path=rel_path,
                    category="calendar_date",
                    matched_text=m_date.group(0),
                    message=(
                        f"文件 {rel_path} 含有禁止写入的历史日历年份/日期戳 '{m_date.group(0)}'，"
                        "请改为跨周期通用表述或移入无日期当期状态指针 regime_state.md"
                    ),
                ),
            )

        m_code = _TICKER_CODE_RE.search(text)
        if m_code is not None:
            findings.append(
                LintFinding(
                    rel_path=rel_path,
                    category="ticker_code",
                    matched_text=m_code.group(0),
                    message=f"文件 {rel_path} 含有禁止写入的证券代码 '{m_code.group(0)}'",
                ),
            )

        if entity_re is not None:
            m_ent = entity_re.search(text)
            if m_ent is not None:
                findings.append(
                    LintFinding(
                        rel_path=rel_path,
                        category="entity_name",
                        matched_text=m_ent.group(0),
                        message=f"文件 {rel_path} 含有禁止写入的具名实体 '{m_ent.group(0)}'，请完全去实体化",
                    ),
                )

        for fp_re in fp_res:
            m_fp = fp_re.search(text)
            if m_fp is not None:
                findings.append(
                    LintFinding(
                        rel_path=rel_path,
                        category="quasi_fingerprint",
                        matched_text=m_fp.group(0),
                        message=(
                            f"文件 {rel_path} 含有高特异个股准标识符指纹 '{m_fp.group(0)}'，"
                            "请改写为通用行业特征或跨周期公式"
                        ),
                    ),
                )
    return findings


class StrictDateAndFingerprintLinterStrategy:
    """严格拦截日历日期、证券代码、实体名与个股准标识符指纹的防泄露 Linter。"""

    def get_code(self) -> AntiLeakLinterStrategyCode:
        """返回策略唯一编码 `strict_date_and_fingerprint`。"""
        return AntiLeakLinterStrategyCode.STRICT_DATE_AND_FINGERPRINT

    def lint_workspace(self, param: RunAntiLeakLintParam) -> RunAntiLeakLintResult:
        """执行全量严格防泄露扫描，任意命中即拒绝提交。"""
        findings = scan_workspace_findings(param, check_fingerprints=True)
        return RunAntiLeakLintResult(
            strategy_code=self.get_code(),
            passed=len(findings) == 0,
            violations=tuple(findings),
            warnings=(),
        )
