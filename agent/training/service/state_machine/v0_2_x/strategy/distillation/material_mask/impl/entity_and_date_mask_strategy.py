"""实现 `entity_and_date_masked` 提炼期全脱敏策略：统一掩码具名公司、股票代码与日历年份日期。"""

from __future__ import annotations

from datetime import datetime
import re

from agent.common.constants import GENERIC_TOPIC_KEYS
from agent.training.service.state_machine.v0_2_x.strategy.distillation.material_mask.dto.material_mask_strategy_dto import (
    ApplyMaterialMaskParam,
    ApplyMaterialMaskResult,
    MaskedSectionResult,
    MaskedUnitResult,
    TrainingMaterialMaskStrategyCode,
)

#: 匹配显式日历日期（如 `2021-06-30`、`2021/6/30`、`2021年6月30日`，双位数优先防截断）。
_ISO_DATE_RE = re.compile(
    r"(?<!\d)20[12]\d[-/.年]\s*(?:1[0-2]|0?[1-9])(?:[-/.月]\s*(?:[12]\d|3[01]|0?[1-9])[日号]?)?"
)
#: 匹配独立年份（如 `2021年`、`2022`）。
_YEAR_RE = re.compile(r"(?<!\d)(20[12]\d)(年?)")
#: 匹配月日表达（如 `6月30日`、`7月1号`）。
_MONTH_DAY_RE = re.compile(r"(?<!\d)(?:1[0-2]|0?[1-9])月(?:[12]\d|3[01]|0?[1-9])[日号]")
#: 匹配 A 股/北交所 6 位及港股 5 位证券代码（含可选交易所前缀或后缀）。
_TICKER_CODE_RE = re.compile(
    r"\b(?:(?:SSE|SZSE|BSE|HKEX|SH|SZ|BJ|HK)\.)?(?:000|002|003|300|301|600|601|603|605|688|689|430|83\d|87\d|920)\d{3}(?:\.(?:SH|SZ|BJ))?\b"
    r"|\b(?:HKEX\.|HK\.)0\d{4}\b"
    r"|\b0\d{4}\.(?:HK|HKEX)\b",
    re.IGNORECASE,
)


def mask_calendar_dates(text: str, anchor_year: int | None) -> str:
    """将文本中的具体年份与日历日期替换为相对时间锚（消除时期触发反射）。

    :param text: 待脱敏文本。
    :param anchor_year: 当前宏观步锚定年份（用于计算 `T-1年` 等相对偏移）。
    :returns: 去日历年份后的文本。
    """
    out = _ISO_DATE_RE.sub("[历史日期]", text)
    out = _MONTH_DAY_RE.sub("[某月某日]", out)

    def _replace_year(match: re.Match[str]) -> str:
        yr = int(match.group(1))
        suffix = match.group(2)
        if anchor_year is None:
            return f"[T年]" if suffix else "[T]"
        diff = yr - anchor_year
        if diff == 0:
            tag = "T"
        elif diff < 0:
            tag = f"T{diff}"
        else:
            tag = f"T+{diff}"
        return f"[{tag}年]" if suffix else f"[{tag}]"

    return _YEAR_RE.sub(_replace_year, out)


def format_relative_day(pub_dt: datetime, anchor_dt: datetime | None) -> str:
    """将发布时间戳格式化为相对锚点的无日历天数标签（如 `[T-3d]` 或 `[当期T]`）。

    :param pub_dt: 资料发布时间戳。
    :param anchor_dt: 宏观步末条锚定时间戳。
    :returns: 相对时间标签字符串。
    """
    if anchor_dt is None:
        return "[当期T]"
    delta_days = (pub_dt.date() - anchor_dt.date()).days
    if delta_days == 0:
        return "[当期T]"
    if delta_days < 0:
        return f"[T{delta_days}d]"
    return f"[T+{delta_days}d]"


class EntityAndDateMaskStrategy:
    """将具名公司、股票代码及全部日历年份/日期统一脱敏的提炼期防泄露策略。"""

    def get_code(self) -> TrainingMaterialMaskStrategyCode:
        """返回策略唯一编码 `entity_and_date_masked`。"""
        return TrainingMaterialMaskStrategyCode.ENTITY_AND_DATE_MASKED

    def apply_mask(self, param: ApplyMaterialMaskParam) -> ApplyMaterialMaskResult:
        """对当步全部训练单元执行步内一致的实体编号映射与日期相对化。

        :param param: 待脱敏单元与已知具名实体词表。
        :returns: 全脱敏结果对象（`suppress_background_tools=True`）。
        """
        anchor_dt = param.anchor_datetime
        if anchor_dt is None and param.units:
            anchor_dt = max(u.published_at for u in param.units)
        anchor_year = anchor_dt.year if anchor_dt is not None else None

        # 收集本步及历史词表中需要掩码的具名实体，按长度降序匹配防短词截断长词
        entity_pool: set[str] = {
            e.strip()
            for e in param.known_entities
            if e and len(e.strip()) >= 2 and e.strip() not in GENERIC_TOPIC_KEYS
        }
        for unit in param.units:
            for sec in unit.sections:
                tk = sec.topic_key.strip()
                if tk and len(tk) >= 2 and tk not in GENERIC_TOPIC_KEYS:
                    entity_pool.add(tk)

        # 仅对在本步文本或 topic_key 中实际出现的实体分配连续步内代号 [标的_01], [标的_02], ...
        combined_text = "\n".join(
            f"{u.title}\n" + "\n".join(f"{s.topic_key} {s.content}" for s in u.sections)
            for u in param.units
        )
        present_entities = [
            e for e in sorted(entity_pool, key=lambda x: (-len(x), x)) if e in combined_text
        ]
        alias_map: dict[str, str] = {
            ent: f"[标的_{idx:02d}]" for idx, ent in enumerate(present_entities, 1)
        }
        entity_re = (
            re.compile("|".join(re.escape(e) for e in present_entities))
            if present_entities
            else None
        )

        def _mask_text(raw: str) -> str:
            text = raw
            if entity_re is not None:
                text = entity_re.sub(lambda m: alias_map[m.group(0)], text)
            text = _TICKER_CODE_RE.sub("[代码_XX]", text)
            text = mask_calendar_dates(text, anchor_year)
            return text

        masked_units: list[MaskedUnitResult] = []
        for u in param.units:
            m_secs = tuple(
                MaskedSectionResult(
                    topic_key=(
                        alias_map.get(s.topic_key.strip(), _mask_text(s.topic_key))
                        if s.topic_key.strip() not in GENERIC_TOPIC_KEYS
                        else s.topic_key
                    ),
                    locator=s.locator,
                    content=_mask_text(s.content),
                )
                for s in u.sections
            )
            masked_units.append(
                MaskedUnitResult(
                    seq=u.seq,
                    source_ref=u.source_ref,
                    title=_mask_text(u.title),
                    published_display=format_relative_day(u.published_at, anchor_dt),
                    sections=m_secs,
                ),
            )

        return ApplyMaterialMaskResult(
            strategy_code=self.get_code(),
            units=tuple(masked_units),
            masked_entity_count=len(alias_map),
            suppress_background_tools=True,
        )
