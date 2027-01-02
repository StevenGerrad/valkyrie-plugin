"""实现 `clustered_current_impacted_random` 与 `scattered_v01_compat` 回归选体策略。"""

from __future__ import annotations

import hashlib
import random

from agent.common.index import QuestionCoord
from agent.training.entity.regression_pool_entity import PoolQuestionRefEntity
from agent.training.service.state_machine.v0_2_x.strategy.regression.cluster_selector.dto.cluster_selector_strategy_dto import (
    ClusteredRegressionSelectorStrategyCode,
    SelectClusteredRegressionParam,
    SelectClusteredRegressionResult,
)


class ClusteredCurrentImpactedRandomSelectorStrategy:
    """按相同 `seq` 聚簇打包的三槽回归选体策略（0 跨日混装，分片数压降 65%~75%）。"""

    def get_code(self) -> ClusteredRegressionSelectorStrategyCode:
        """返回策略唯一编码 `clustered_current_impacted_random`。"""
        return ClusteredRegressionSelectorStrategyCode.CLUSTERED_CURRENT_IMPACTED_RANDOM

    def select_questions(
        self, param: SelectClusteredRegressionParam,
    ) -> SelectClusteredRegressionResult:
        """按“当步簇 → 受改规则影响历史簇 → 历史随机簇”顺序整簇取题。"""
        target = max(1, param.target_total_size)
        per_cluster_cap = max(3, min(5, param.actor_shard_size))
        rng = random.Random(
            int(hashlib.sha256(param.seed.encode("utf-8")).hexdigest()[:16], 16),
        )

        selected: list[PoolQuestionRefEntity] = []
        seen_coords: set[QuestionCoord] = set()
        current_cnt = 0
        impacted_cnt = 0
        random_cnt = 0

        # 槽位 1：当步新题（最多占总预算约 35%~40%，按 seq 聚簇选 1 个核心簇）
        cur_budget = min(len(param.current_step_refs), max(3, int(round(target * 0.35))))
        if cur_budget > 0:
            cur_by_seq: dict[int, list[PoolQuestionRefEntity]] = {}
            for ref in param.current_step_refs:
                cur_by_seq.setdefault(ref.coord.seq, []).append(ref)
            cur_seqs = sorted(cur_by_seq.keys(), key=lambda s: (-len(cur_by_seq[s]), rng.random()))
            for seq_no in cur_seqs:
                if current_cnt >= cur_budget:
                    break
                rows = list(cur_by_seq[seq_no])
                rng.shuffle(rows)
                take = min(per_cluster_cap, cur_budget - current_cnt, len(rows))
                for r in rows[:take]:
                    if r.coord not in seen_coords:
                        selected.append(r)
                        seen_coords.add(r.coord)
                        current_cnt += 1

        # 槽位 2 & 3：历史老题按 seq 分组，优先挑含受改规则命中题的 seq 簇，整簇打包
        hist_by_seq: dict[int, list[PoolQuestionRefEntity]] = {}
        for ref in param.eligible_historical_refs:
            if ref.coord not in seen_coords:
                hist_by_seq.setdefault(ref.coord.seq, []).append(ref)

        def _impact_hits(rows: list[PoolQuestionRefEntity]) -> int:
            if not param.changed_rule_ids:
                return 0
            return sum(
                1 for r in rows if any(rid in param.changed_rule_ids for rid in r.last_cited_refs)
            )

        hist_seqs = sorted(
            hist_by_seq.keys(),
            key=lambda s: (-_impact_hits(hist_by_seq[s]), -len(hist_by_seq[s]), rng.random()),
        )
        for seq_no in hist_seqs:
            if len(selected) >= target:
                break
            rows = list(hist_by_seq[seq_no])
            # 簇内受影响老题排前，再随机补满同 seq 桶（最多 per_cluster_cap 题）
            imp_rows = [
                r for r in rows
                if param.changed_rule_ids and any(rid in param.changed_rule_ids for rid in r.last_cited_refs)
            ]
            other_rows = [r for r in rows if r not in imp_rows]
            rng.shuffle(imp_rows)
            rng.shuffle(other_rows)
            ordered = [*imp_rows, *other_rows]
            take = min(per_cluster_cap, target - len(selected), len(ordered))
            for r in ordered[:take]:
                if r.coord not in seen_coords:
                    selected.append(r)
                    seen_coords.add(r.coord)
                    if r in imp_rows:
                        impacted_cnt += 1
                    else:
                        random_cnt += 1

        # 若仍不足 target，从已选 seq 簇内继续补满（避免无谓增加新时间桶）
        if len(selected) < target:
            used_hist_seqs = [s for s in hist_seqs if any(r.coord.seq == s for r in selected)]
            for seq_no in used_hist_seqs:
                for r in hist_by_seq[seq_no]:
                    if len(selected) >= target:
                        break
                    if r.coord not in seen_coords:
                        selected.append(r)
                        seen_coords.add(r.coord)
                        random_cnt += 1
                if len(selected) >= target:
                    break

        selected.sort(key=lambda r: (r.coord.seq, r.coord.sample_index))
        return SelectClusteredRegressionResult(
            strategy_code=self.get_code(),
            selected_refs=tuple(selected),
            distinct_seq_count=len({r.coord.seq for r in selected}),
            current_count=current_cnt,
            impacted_count=impacted_cnt,
            random_count=random_cnt,
        )


class ScatteredV01CompatSelectorStrategy:
    """兼容 v0.1.x 风格的离散三槽回归选体对照策略。"""

    def get_code(self) -> ClusteredRegressionSelectorStrategyCode:
        """返回策略唯一编码 `scattered_v01_compat`。"""
        return ClusteredRegressionSelectorStrategyCode.SCATTERED_V01_COMPAT

    def select_questions(
        self, param: SelectClusteredRegressionParam,
    ) -> SelectClusteredRegressionResult:
        """按离散随机抽样选取当步、受影响老题与历史随机老题。"""
        target = max(1, param.target_total_size)
        rng = random.Random(
            int(hashlib.sha256(param.seed.encode("utf-8")).hexdigest()[:16], 16),
        )
        selected: list[PoolQuestionRefEntity] = []
        seen: set[QuestionCoord] = set()
        cur_rows = list(param.current_step_refs)
        rng.shuffle(cur_rows)
        cur_take = min(len(cur_rows), max(2, target // 3))
        for r in cur_rows[:cur_take]:
            selected.append(r)
            seen.add(r.coord)

        imp_rows = [
            r for r in param.eligible_historical_refs
            if r.coord not in seen
            and param.changed_rule_ids
            and any(rid in param.changed_rule_ids for rid in r.last_cited_refs)
        ]
        rng.shuffle(imp_rows)
        imp_take = min(len(imp_rows), max(0, (target - len(selected)) // 2))
        for r in imp_rows[:imp_take]:
            selected.append(r)
            seen.add(r.coord)

        rem_rows = [r for r in param.eligible_historical_refs if r.coord not in seen]
        rng.shuffle(rem_rows)
        rand_cnt = 0
        for r in rem_rows[: max(0, target - len(selected))]:
            selected.append(r)
            seen.add(r.coord)
            rand_cnt += 1

        selected.sort(key=lambda r: (r.coord.seq, r.coord.sample_index))
        return SelectClusteredRegressionResult(
            strategy_code=self.get_code(),
            selected_refs=tuple(selected),
            distinct_seq_count=len({r.coord.seq for r in selected}),
            current_count=cur_take,
            impacted_count=imp_take,
            random_count=rand_cnt,
        )
