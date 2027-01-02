"""实现 `stratified_clustered_unseen_first` 宏观步前向分层聚簇抽样策略。"""

from __future__ import annotations

import hashlib
import random

from agent.common.constants import GENERIC_TOPIC_KEYS
from agent.training.service.state_machine.v0_2_x.strategy.evaluation.forward_sampler.dto.forward_sampler_strategy_dto import (
    ForwardCandidateQuestion,
    ForwardEvalSamplerStrategyCode,
    SampleForwardQuestionsParam,
    SampleForwardQuestionsResult,
)


def _is_unseen_company(
    cand: ForwardCandidateQuestion, seen_named_topics: frozenset[str],
) -> bool:
    """判断候选题是否涉及历史从未见过的全新具名公司。"""
    named = set(cand.related_topics)
    if cand.topic_key and cand.topic_key not in GENERIC_TOPIC_KEYS:
        named.add(cand.topic_key)
    if not named:
        return False
    return any(t not in seen_named_topics for t in named)


class StratifiedClusteredUnseenFirstSamplerStrategy:
    """按 `seq` 簇优先覆盖全新未见标的并均衡多空极性，同时将分片数压至 3~4 桶的抽样策略。"""

    def get_code(self) -> ForwardEvalSamplerStrategyCode:
        """返回策略唯一编码 `stratified_clustered_unseen_first`。"""
        return ForwardEvalSamplerStrategyCode.STRATIFIED_CLUSTERED_UNSEEN_FIRST

    def sample_questions(
        self, param: SampleForwardQuestionsParam,
    ) -> SampleForwardQuestionsResult:
        """在保持精确单 `seq` 时间锁的前提下，按簇抽取目标题数的前向考题。"""
        candidates = list(param.candidates)
        target = max(1, param.target_sample_size)
        if len(candidates) <= target:
            unseen_cnt = sum(
                1 for c in candidates if _is_unseen_company(c, param.seen_named_topics)
            )
            return SampleForwardQuestionsResult(
                strategy_code=self.get_code(),
                selected_coords=tuple(c.coord for c in candidates),
                unseen_company_count=unseen_cnt,
                distinct_seq_count=len({c.coord.seq for c in candidates}),
            )

        by_seq: dict[int, list[ForwardCandidateQuestion]] = {}
        for c in candidates:
            by_seq.setdefault(c.coord.seq, []).append(c)

        rng = random.Random(
            int(hashlib.sha256(param.seed.encode("utf-8")).hexdigest()[:16], 16),
        )
        # 按“含未见新公司数量降序 + 兼具多空极性加分 + 确定性打散”对 seq 簇排序
        def _seq_priority(seq_no: int) -> tuple[int, int, float]:
            rows = by_seq[seq_no]
            unseen_n = sum(1 for r in rows if _is_unseen_company(r, param.seen_named_topics))
            has_both_pol = int(any(r.is_defensive for r in rows) and any(not r.is_defensive for r in rows))
            return (-unseen_n, -has_both_pol, rng.random())

        ordered_seqs = sorted(by_seq.keys(), key=_seq_priority)
        per_seq_cap = max(3, min(param.actor_shard_size, max(4, (target + 2) // 3)))

        picked: list[ForwardCandidateQuestion] = []
        picked_coords = set()

        for seq_no in ordered_seqs:
            if len(picked) >= target:
                break
            rows = by_seq[seq_no]
            quota = min(per_seq_cap, target - len(picked), len(rows))
            # 簇内优先未见公司，再正负极性交替选取
            unseen_rows = [r for r in rows if _is_unseen_company(r, param.seen_named_topics)]
            other_rows = [r for r in rows if not _is_unseen_company(r, param.seen_named_topics)]
            rng.shuffle(unseen_rows)
            rng.shuffle(other_rows)
            ordered_in_seq = [*unseen_rows, *other_rows]
            def_rows = [r for r in ordered_in_seq if r.is_defensive]
            pos_rows = [r for r in ordered_in_seq if not r.is_defensive]
            interleaved: list[ForwardCandidateQuestion] = []
            i_d, i_p = 0, 0
            while len(interleaved) < quota and (i_d < len(def_rows) or i_p < len(pos_rows)):
                if i_p < len(pos_rows):
                    interleaved.append(pos_rows[i_p])
                    i_p += 1
                if len(interleaved) < quota and i_d < len(def_rows):
                    interleaved.append(def_rows[i_d])
                    i_d += 1
            for item in interleaved:
                if item.coord not in picked_coords:
                    picked.append(item)
                    picked_coords.add(item.coord)

        # 若首轮按每簇上限未凑满 target，再从已入选 seq 簇中优先补齐（不增新分片桶）
        if len(picked) < target:
            used_seqs = [s for s in ordered_seqs if any(p.coord.seq == s for p in picked)]
            for seq_no in [*used_seqs, *(s for s in ordered_seqs if s not in used_seqs)]:
                for item in by_seq[seq_no]:
                    if len(picked) >= target:
                        break
                    if item.coord not in picked_coords:
                        picked.append(item)
                        picked_coords.add(item.coord)
                if len(picked) >= target:
                    break

        picked.sort(key=lambda c: (c.coord.seq, c.coord.sample_index))
        unseen_cnt = sum(1 for c in picked if _is_unseen_company(c, param.seen_named_topics))
        return SampleForwardQuestionsResult(
            strategy_code=self.get_code(),
            selected_coords=tuple(c.coord for c in picked),
            unseen_company_count=unseen_cnt,
            distinct_seq_count=len({c.coord.seq for c in picked}),
        )
