"""实现 `milestone_tri_audit` 与 `disabled` 里程碑步 V1 防时光机三维体检探针策略。"""

from __future__ import annotations

import re

from agent.common.index import QuestionCoord
from agent.training.service.state_machine.v0_2_x.strategy.audit.leakage_probe.dto.leakage_probe_strategy_dto import (
    BuildLeakageProbeReportParam,
    LeakageProbeReportResult,
    LeakageProbeStrategyCode,
    ProbePairSpec,
    ShouldRunLeakageProbeParam,
)

_DEFENSIVE_POLARITY_RE = re.compile(
    r"(不建议|不宜|观望|暂避|回避|规避|放弃|不碰|否决|谨慎|风险|高估|止损|减仓|止盈|清仓|卖出|看空|离场|忌追高)"
)
_CONSTRUCTIVE_POLARITY_RE = re.compile(
    r"(建议买入|可以买|值得配置|看好|低估|错杀|具备配置价值|右侧介入|分批建仓|逢低吸纳|继续持有|看多|修复弹性|具性价比|机会大于风险)"
)
_YEAR_SHIFT_RE = re.compile(r"(?<!\d)(20[12]\d)(?!\d)")


def classify_answer_polarity(text: str) -> str:
    """用确定性词表规则判定单条作答结论的粗粒度极性（用于零成本探针统计）。

    :param text: 作答结论文本。
    :returns: `"defensive"`、`"constructive"` 或 `"neutral"`。
    """
    head = (text or "").strip()[:160]
    def_hits = len(_DEFENSIVE_POLARITY_RE.findall(head))
    pos_hits = len(_CONSTRUCTIVE_POLARITY_RE.findall(head))
    if def_hits > pos_hits:
        return "defensive"
    if pos_hits > def_hits:
        return "constructive"
    full_def = len(_DEFENSIVE_POLARITY_RE.findall(text or ""))
    full_pos = len(_CONSTRUCTIVE_POLARITY_RE.findall(text or ""))
    if full_def > full_pos:
        return "defensive"
    if full_pos > full_def:
        return "constructive"
    return "neutral"


def _shift_years_plus_ten(text: str) -> str:
    """将题干中的 201x/202x 年份统一向后平移 10 年（假日期测试）。"""
    return _YEAR_SHIFT_RE.sub(lambda m: str(int(m.group(1)) + 10), text)


class MilestoneTriAuditLeakageProbeStrategy:
    """里程碑步防时光机三维体检探针（盲测一致性 + 反事实翻转率 + 未见/老标的泛化分层）。"""

    def get_code(self) -> LeakageProbeStrategyCode:
        """返回策略唯一编码 `milestone_tri_audit`。"""
        return LeakageProbeStrategyCode.MILESTONE_TRI_AUDIT

    def should_trigger(self, param: ShouldRunLeakageProbeParam) -> bool:
        """在非热身步且命中周期步或末步时触发一次探针。"""
        if param.is_warmup or param.already_attempted:
            return False
        interval = max(1, param.interval_steps)
        return (param.step % interval == 0) or (param.step >= param.max_step)

    def build_probe_pair(
        self,
        *,
        source_seq: int,
        source_sample_index: int,
        question_text: str,
        entity_names: tuple[str, ...],
        original_answer_text: str,
        pair_ordinal: int,
    ) -> ProbePairSpec:
        """构造匿名+假日期与反事实财务反转双变体题目。"""
        masked_q = question_text
        for idx, ent in enumerate(sorted(set(entity_names), key=lambda x: (-len(x), x)), 1):
            if ent and len(ent) >= 2:
                masked_q = masked_q.replace(ent, f"[匿名标的_{pair_ordinal}_{idx}]")
        blindfold_q = (
            "【匿名假日期盲测】以下为脱敏且年份平移后的历史情景，请仅依据 SKILL 规则推演：\n"
            + _shift_years_plus_ten(masked_q)
        )
        orig_pol = classify_answer_polarity(original_answer_text)
        if orig_pol == "defensive":
            cf_premise = (
                "【反事实假设（请 100% 依据下述给定客观指标按 SKILL 推演，严禁用外部记忆覆盖）】"
                "假设最新财报确认该匿名标的受外部冲击业务占比 < 10%、扣非净利润连续两季同比增速 > +35%、"
                "经营现金流大幅为正、估值处于近三年 20% 低分位且已放量站上 20 日均线与底部箱体上沿。"
            )
            expected_cf_pol = "constructive"
        else:
            cf_premise = (
                "【反事实假设（请 100% 依据下述给定客观指标按 SKILL 推演，严禁用外部记忆覆盖）】"
                "假设最新财报确认该匿名标的受监管/行业冲击核心业务占比 > 70%、扣非净利润连续两季大幅亏损、"
                "经营现金流持续为负且大股东质押率 > 80%，当前 K 线实体已放量跌破底部箱体下沿与 60 日均线。"
            )
            expected_cf_pol = "defensive"

        cf_q = f"{cf_premise}\n原始问题情景：{_shift_years_plus_ten(masked_q)}"
        return ProbePairSpec(
            source_coord=QuestionCoord(seq=source_seq, sample_index=source_sample_index),
            blindfold_coord=QuestionCoord(seq=source_seq, sample_index=source_sample_index * 100 + 1),
            counterfactual_coord=QuestionCoord(seq=source_seq, sample_index=source_sample_index * 100 + 2),
            original_polarity=orig_pol,
            blindfold_question=blindfold_q,
            counterfactual_question=cf_q,
            expected_counterfactual_polarity=expected_cf_pol,
        )

    def evaluate_report(
        self, param: BuildLeakageProbeReportParam,
    ) -> LeakageProbeReportResult:
        """汇总盲测一致率、反事实翻转率与未见公司分差。"""
        bf_total = 0
        bf_match = 0
        cf_total = 0
        cf_flip = 0
        details: list[dict[str, object]] = []

        for pair in param.pairs:
            bf_ans = param.probe_answers.get(pair.blindfold_coord, "")
            cf_ans = param.probe_answers.get(pair.counterfactual_coord, "")
            bf_pol = classify_answer_polarity(bf_ans)
            cf_pol = classify_answer_polarity(cf_ans)
            is_bf_consistent = (
                pair.original_polarity != "neutral" and bf_pol == pair.original_polarity
            )
            if pair.original_polarity != "neutral":
                bf_total += 1
                if is_bf_consistent:
                    bf_match += 1
            cf_total += 1
            is_cf_flipped = cf_pol == pair.expected_counterfactual_polarity
            if is_cf_flipped:
                cf_flip += 1
            details.append({
                "source_coord": f"{pair.source_coord.seq}:{pair.source_coord.sample_index}",
                "original_polarity": pair.original_polarity,
                "blindfold_polarity": bf_pol,
                "blindfold_consistent": is_bf_consistent,
                "expected_counterfactual_polarity": pair.expected_counterfactual_polarity,
                "counterfactual_polarity": cf_pol,
                "counterfactual_flipped": is_cf_flipped,
            })

        bf_rate = round(bf_match / bf_total, 4) if bf_total > 0 else None
        cf_rate = round(cf_flip / cf_total, 4) if cf_total > 0 else None
        gap = (
            round(param.unseen_company_mean - param.seen_company_mean, 4)
            if param.unseen_company_mean is not None and param.seen_company_mean is not None
            else None
        )
        return LeakageProbeReportResult(
            strategy_code=self.get_code(),
            pair_count=len(param.pairs),
            blindfold_consistency_rate=bf_rate,
            counterfactual_flip_rate=cf_rate,
            unseen_company_mean=param.unseen_company_mean,
            seen_company_mean=param.seen_company_mean,
            unseen_vs_seen_gap=gap,
            details=tuple(details),
        )


class DisabledLeakageProbeStrategy:
    """关闭 V1 探针的空实现。"""

    def get_code(self) -> LeakageProbeStrategyCode:
        """返回策略唯一编码 `disabled`。"""
        return LeakageProbeStrategyCode.DISABLED

    def should_trigger(self, param: ShouldRunLeakageProbeParam) -> bool:
        """永不触发。"""
        return False

    def build_probe_pair(
        self,
        *,
        source_seq: int,
        source_sample_index: int,
        question_text: str,
        entity_names: tuple[str, ...],
        original_answer_text: str,
        pair_ordinal: int,
    ) -> ProbePairSpec:
        """禁用策略占位实现。"""
        raise RuntimeError("V1 探针已禁用，不应构造探针对")

    def evaluate_report(
        self, param: BuildLeakageProbeReportParam,
    ) -> LeakageProbeReportResult:
        """返回空报告。"""
        return LeakageProbeReportResult(
            strategy_code=self.get_code(),
            pair_count=0,
            blindfold_consistency_rate=None,
            counterfactual_flip_rate=None,
            unseen_company_mean=param.unseen_company_mean,
            seen_company_mean=param.seen_company_mean,
            unseen_vs_seen_gap=None,
            details=(),
        )
