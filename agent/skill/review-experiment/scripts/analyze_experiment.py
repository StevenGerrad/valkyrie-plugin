"""数字人滚动训练实验只读确定性复盘统计脚本。

提供跨实验无状态的单实验全量体检与双实验同口径对照能力：
1. 前向与历史回归总分、步均分、满分率、零分率及 conclusion/reason 采分点命中分布；
2. 前向盲测按“老标的跟踪 / 全新未见标的 / 宏观通用”切分泛化检验；
3. 同题学前（前向）vs 学后（回归）吸收修复率与反向污染倒退率；
4. 逐代知识库体积、规则数、Mermaid 菱形与大收纳筐结构健康度曲线；
5. 状态机当步新知抽样率与零引用规则覆盖盲区；
6. 冷热双层血缘溯源（provenance.json + provenance_archive.json）100% 完整性核验；
7. 可选跨代同题头对头对比与子代理底层 thinking 日志留存核查。
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
from statistics import median
from typing import Any

#: 场景稿中不代表具体公司/个股的通用分类键。
GENERIC_TOPICS: frozenset[str] = frozenset(
    {"其他内容", "大盘", "市场", "宏观", "板块", "总结", "闲聊", "复盘", "综合"}
)


def _find_project_root() -> Path:
    """从当前脚本路径向上定位仓库根目录（同时包含 `pyproject.toml`、`dataset/` 与 `training/`）。

    :returns: 项目根目录绝对路径。
    """
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (
            (parent / "pyproject.toml").is_file()
            and (parent / "dataset").is_dir()
            and (parent / "training").is_dir()
        ):
            return parent
    for parent in current.parents:
        if (parent / "dataset").is_dir() and (parent / "training").is_dir():
            return parent
    return Path.cwd().resolve()


def _load_dataset_context(
    dataset_root: Path,
    avatar_slug: str,
    dataset_id: str,
    max_step: int,
) -> tuple[dict[int, dict[str, Any]], dict[tuple[int, int], dict[str, Any]], dict[int, set[str]], dict[tuple[str, str], tuple[int, int, dict[str, Any], list[dict[str, Any]]]]]:
    """只读加载冻结数据集前 `max_step` 步的元信息、考题与场景切片。

    :param dataset_root: 工作区一级 `dataset/` 根目录。
    :param avatar_slug: 数字人目录名。
    :param dataset_id: 冻结数据集标识。
    :param max_step: 本次实验覆盖的最大步号。
    :returns: `(steps_by_num, q_meta, topics_by_seq, scenarios_by_anchor)` 四元组。
    """
    avatar_ds_dir = dataset_root / avatar_slug
    ds_idx = json.loads((avatar_ds_dir / f"{dataset_id}.json").read_text(encoding="utf-8"))
    items_by_seq = {int(row["seq"]): row for row in ds_idx["items"]}
    steps_by_num = {int(st["step"]): st for st in ds_idx["steps"]}

    q_meta: dict[tuple[int, int], dict[str, Any]] = {}
    topics_by_seq: dict[int, set[str]] = defaultdict(set)
    scenarios_by_anchor: dict[tuple[str, str], tuple[int, int, dict[str, Any], list[dict[str, Any]]]] = {}

    upper_step = min(max_step, max(steps_by_num.keys()))
    for step_no in range(1, upper_step + 1):
        st = steps_by_num[step_no]
        for seq in st["seqs"]:
            it = items_by_seq[int(seq)]
            dj_path = avatar_ds_dir / it["dataset_file"]
            sc_path = avatar_ds_dir / it["scenario_file"]
            dj = json.loads(dj_path.read_text(encoding="utf-8"))
            sc_raw = json.loads(sc_path.read_text(encoding="utf-8"))
            sc_chunks = sc_raw if isinstance(sc_raw, list) else sc_raw.get("chunks", [])
            scenarios_by_anchor[(str(it["bvid"]), str(it["cid"]))] = (
                int(seq),
                step_no,
                it,
                sc_chunks,
            )
            for ch in sc_chunks:
                tp = (ch.get("key") or ch.get("topic") or "").strip()
                if tp and tp not in GENERIC_TOPICS:
                    topics_by_seq[int(seq)].add(tp)
            for idx1, smp in enumerate(dj.get("samples", []), start=1):
                si = int(smp.get("sample_index", idx1))
                q_meta[(int(seq), si)] = {
                    "seq": int(seq),
                    "sample_index": si,
                    "step": step_no,
                    "bvid": str(it["bvid"]),
                    "cid": str(it["cid"]),
                    "published_at": str(it["published_at"]),
                    "dataset_path": str(dj_path),
                    "scenario_path": str(sc_path),
                    "question": str(smp.get("question", "")),
                    "judgment": smp.get("judgment", {}),
                    "scoring_points": smp.get("scoring_points", []),
                }

    return steps_by_num, q_meta, topics_by_seq, scenarios_by_anchor


def _load_eval_records(exp_dir: Path) -> dict[str, list[dict[str, Any]]]:
    """读取实验全部步骤的前向、回归、R1回补验证与S1整理验收答卷及判分记录（原生支持 `0.1.x` 多遍与兜底留痕）。

    :param exp_dir: 单次实验持久化目录。
    :returns: 按轨道分组的题目评测记录列表。
    """
    records: dict[str, list[dict[str, Any]]] = {
        "forward": [],
        "regression": [],
        "repair_verify": [],
        "consolidation_verify": [],
    }
    steps_dir = exp_dir / "steps"
    if not steps_dir.is_dir():
        return records

    track_dirs = (
        ("forward", "forward_eval"),
        ("regression", "regression_eval"),
        ("repair_verify", "repair_verify_eval"),
        ("consolidation_verify", "consolidation_verify_eval"),
    )
    for step_dir in sorted(steps_dir.glob("step_*")):
        step_num = int(step_dir.name.split("_")[1])
        for track, sub in track_dirs:
            scores_dir = step_dir / sub / "scores"
            preds_dir = step_dir / sub / "predictions"
            if not scores_dir.is_dir():
                continue
            pred_map: dict[tuple[str, int, int, int], tuple[str, dict[str, Any], dict[str, Any]]] = {}
            pred_fallback_map: dict[tuple[int, int], tuple[str, dict[str, Any], dict[str, Any]]] = {}
            if preds_dir.is_dir():
                for pf in sorted(preds_dir.glob("*.json")):
                    pdata = json.loads(pf.read_text(encoding="utf-8"))
                    p_cand = str(pdata.get("candidate_id", "main"))
                    p_pass = int(pdata.get("pass_index", 1))
                    p_meta = {
                        "actual_model_profile": str(pdata.get("actual_model_profile") or pdata.get("model_profile", "")),
                        "requested_model_profile": str(pdata.get("requested_model_profile") or pdata.get("model_profile", "")),
                        "fallback_reason": pdata.get("fallback_reason"),
                    }
                    for ans in pdata.get("answers", []):
                        key = (int(ans["key"]["seq"]), int(ans["key"]["sample_index"]))
                        pred_map[(p_cand, p_pass, key[0], key[1])] = (str(pf), ans, p_meta)
                        pred_fallback_map[key] = (str(pf), ans, p_meta)
            for sf in sorted(scores_dir.glob("*.json")):
                sdata = json.loads(sf.read_text(encoding="utf-8"))
                s_cand = str(sdata.get("candidate_id", "main"))
                s_pass = int(sdata.get("pass_index", 1))
                j_actual = str(sdata.get("actual_model_profile") or sdata.get("model_profile", ""))
                j_req = str(sdata.get("requested_model_profile") or sdata.get("model_profile", ""))
                j_fb = sdata.get("fallback_reason")
                for q in sdata.get("scores", []):
                    key = (int(q["key"]["seq"]), int(q["key"]["sample_index"]))
                    pred_file, pred_obj, p_meta = pred_map.get(
                        (s_cand, s_pass, key[0], key[1]),
                        pred_fallback_map.get(key, ("", {}, {})),
                    )
                    records[track].append(
                        {
                            "step": step_num,
                            "score_file": str(sf),
                            "pred_file": pred_file,
                            "shard_id": sf.stem,
                            "candidate_id": s_cand,
                            "pass_index": s_pass,
                            "actor_model_profile": p_meta.get("actual_model_profile", ""),
                            "actor_requested_profile": p_meta.get("requested_model_profile", ""),
                            "actor_fallback_reason": p_meta.get("fallback_reason"),
                            "judge_model_profile": j_actual,
                            "judge_requested_profile": j_req,
                            "judge_fallback_reason": j_fb,
                            "seq": key[0],
                            "sample_index": key[1],
                            "noise_flag": bool(q.get("noise_flag", False)),
                            "points": q.get("point_scores", []),
                            "pred": pred_obj,
                        }
                    )
    return records


def _score_question(rec: dict[str, Any]) -> float | None:
    """按官方 `0.5 * conclusion + 0.5 * reason` 权重口径实时计算单题得分（与 `QuestionScoreEntity` 100% 对齐）。

    :param rec: 单题评测记录。
    :returns: 区间 `[0.0, 1.0]` 的题目得分；若为噪声题或无可判采分点则返回 `None`。
    """
    if rec.get("noise_flag"):
        return None
    concl_vals: list[float] = []
    reason_vals: list[float] = []
    for pt in rec.get("points", []):
        verdict = pt.get("verdict")
        if verdict == "unscorable":
            continue
        if verdict == "hit":
            w = 1.0
        elif verdict == "partial":
            w = 0.5
        elif verdict == "miss":
            w = 0.0
        else:
            continue
        if str(pt.get("type", "")) == "conclusion":
            concl_vals.append(w)
        else:
            reason_vals.append(w)
    if not concl_vals and not reason_vals:
        return None
    concl_mean = (sum(concl_vals) / len(concl_vals)) if concl_vals else (sum(reason_vals) / len(reason_vals))
    if reason_vals:
        return 0.5 * concl_mean + 0.5 * (sum(reason_vals) / len(reason_vals))
    return concl_mean


def _aggregate_passes(vals: list[float]) -> float:
    """按 `0.1.x` `2+1` 聚合口径：3 遍及以上取中位数，2 遍取均值，1 遍取原值。"""
    if len(vals) >= 3:
        return float(median(vals))
    return sum(vals) / len(vals)


def _summarize_experiment(
    exp_dir: Path,
    steps_by_num: dict[int, dict[str, Any]],
    q_meta: dict[tuple[int, int], dict[str, Any]],
    topics_by_seq: dict[int, set[str]],
    scenarios_by_anchor: dict[tuple[str, str], tuple[int, int, dict[str, Any], list[dict[str, Any]]]],
    check_thinking: bool,
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    """对单次实验执行全量六维体检。

    :param exp_dir: 实验目录。
    :param steps_by_num: 按步号索引的数据集步骤定义。
    :param q_meta: 按 `(seq, sample_index)` 索引的题目元信息。
    :param topics_by_seq: 每期视频涉及的命名标的集合。
    :param scenarios_by_anchor: 按 `(bvid, cid)` 索引的场景切片。
    :param check_thinking: 是否扫描宿主日志核查 `thinking` 留存率。
    :returns: `(summary_dict, raw_eval_records)` 二元组。
    """
    exp_meta = json.loads((exp_dir / "experiment.json").read_text(encoding="utf-8"))
    ledger_path = exp_dir / "ledger.jsonl"
    ledger = (
        [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if ledger_path.exists()
        else []
    )
    records = _load_eval_records(exp_dir)

    # 1. 步均分与采分点结构统计
    fwd_step_scores = [r["forward_score"] for r in ledger if r.get("forward_score") is not None]
    reg_step_scores = [r["regression_score"] for r in ledger if r.get("regression_score") is not None]

    track_stats: dict[str, Any] = {}
    for track in ("forward", "regression"):
        grouped_scores: dict[tuple[int, int, int], list[float]] = defaultdict(list)
        by_actor_model: dict[str, list[float]] = defaultdict(list)
        fallback_events = 0
        noise_cnt = 0
        unscorable_q = 0
        pt_counter: Counter[str] = Counter()
        type_counter: dict[str, Counter[str]] = defaultdict(Counter)
        for rec in records[track]:
            if rec.get("actor_fallback_reason") or rec.get("judge_fallback_reason"):
                fallback_events += 1
            if rec["noise_flag"]:
                noise_cnt += 1
                continue
            sc = _score_question(rec)
            if sc is None:
                unscorable_q += 1
                continue
            grouped_scores[(rec["step"], rec["seq"], rec["sample_index"])].append(sc)
            act_prof = rec.get("actor_model_profile") or "unknown"
            by_actor_model[act_prof].append(sc)
            for pt in rec["points"]:
                verdict = str(pt.get("verdict", "unknown"))
                pt_counter[verdict] += 1
                ptype = str(pt.get("type", "unknown"))
                type_counter[ptype][verdict] += 1

        q_scores = [_aggregate_passes(vals) for vals in grouped_scores.values()]
        pass3_triggered = sum(1 for vals in grouped_scores.values() if len(vals) >= 3)
        scorable_pts = pt_counter["hit"] + pt_counter["partial"] + pt_counter["miss"]
        lost_equiv = pt_counter["miss"] * 1.0 + pt_counter["partial"] * 0.5
        by_type = {}
        for ptype, cnt in sorted(type_counter.items()):
            ts = cnt["hit"] + cnt["partial"] + cnt["miss"]
            if ts > 0:
                by_type[ptype] = {
                    "scorable": ts,
                    "hit": cnt["hit"],
                    "partial": cnt["partial"],
                    "miss": cnt["miss"],
                    "hit_rate": round(cnt["hit"] / ts, 4),
                    "miss_rate": round(cnt["miss"] / ts, 4),
                }
        model_breakdown = {
            prof: {
                "passes": len(vals),
                "mean": round(sum(vals) / len(vals), 4),
                "zero_rate": round(sum(1 for x in vals if x == 0.0) / len(vals), 4),
            }
            for prof, vals in sorted(by_actor_model.items())
            if prof != "unknown" or len(by_actor_model) == 1
        }
        track_stats[track] = {
            "effective_questions": len(q_scores),
            "raw_pass_records": sum(len(v) for v in grouped_scores.values()),
            "pass3_arbitration_count": pass3_triggered,
            "quota_fallback_records": fallback_events,
            "noise_questions": noise_cnt,
            "unscorable_questions": unscorable_q,
            "question_mean": round(sum(q_scores) / len(q_scores), 4) if q_scores else None,
            "full_score_rate": round(sum(1 for x in q_scores if x == 1.0) / len(q_scores), 4) if q_scores else None,
            "zero_score_rate": round(sum(1 for x in q_scores if x == 0.0) / len(q_scores), 4) if q_scores else None,
            "scorable_points": scorable_pts,
            "unscorable_points": pt_counter["unscorable"],
            "lost_point_equivalents": round(lost_equiv, 1),
            "hit": pt_counter["hit"],
            "partial": pt_counter["partial"],
            "miss": pt_counter["miss"],
            "by_point_type": by_type,
            "by_actor_model": model_breakdown,
        }

    # 2. 前向新老标的泛化切分
    all_companies: set[str] = set()
    for comps in topics_by_seq.values():
        all_companies |= comps

    entity_buckets: dict[str, list[float]] = defaultdict(list)
    for rec in records["forward"]:
        sc = _score_question(rec)
        if sc is None:
            continue
        qm = q_meta.get((rec["seq"], rec["sample_index"]), {})
        qtxt = qm.get("question", "")
        matched = {c for c in all_companies if len(c) >= 2 and c in qtxt}
        prior_seqs = [int(s) for st_n in range(1, rec["step"]) if st_n in steps_by_num for s in steps_by_num[st_n]["seqs"]]
        prior_comps = set().union(*(topics_by_seq.get(s, set()) for s in prior_seqs)) if prior_seqs else set()
        if not matched:
            entity_buckets["macro_or_general"].append(sc)
        elif matched & prior_comps:
            entity_buckets["seen_company"].append(sc)
        else:
            entity_buckets["unseen_new_company"].append(sc)

    entity_novelty = {
        cat: {
            "count": len(arr),
            "mean": round(sum(arr) / len(arr), 4),
            "full_rate": round(sum(1 for x in arr if x == 1.0) / len(arr), 4),
            "zero_rate": round(sum(1 for x in arr if x == 0.0) / len(arr), 4),
        }
        for cat, arr in sorted(entity_buckets.items())
        if arr
    }

    # 3. 同题学前 vs 学后吸收对照
    fwd_by_q: dict[tuple[int, int], tuple[int, float, dict[str, Any]]] = {}
    for rec in records["forward"]:
        sc = _score_question(rec)
        if sc is not None:
            fwd_by_q[(rec["seq"], rec["sample_index"])] = (rec["step"], sc, rec)
    reg_by_q: dict[tuple[int, int], list[tuple[int, float, dict[str, Any]]]] = defaultdict(list)
    for rec in records["regression"]:
        sc = _score_question(rec)
        if sc is not None:
            reg_by_q[(rec["seq"], rec["sample_index"])].append((rec["step"], sc, rec))

    both_keys = sorted(set(fwd_by_q.keys()) & set(reg_by_q.keys()))
    absorption: dict[str, Any] = {"paired_questions": len(both_keys)}
    if both_keys:
        low_fwd = [k for k in both_keys if fwd_by_q[k][1] <= 0.5]
        fixed = [k for k in low_fwd if reg_by_q[k][-1][1] >= 0.75]
        still_low = [k for k in low_fwd if reg_by_q[k][-1][1] <= 0.5]
        high_fwd = [k for k in both_keys if fwd_by_q[k][1] >= 0.75]
        regressed = [k for k in high_fwd if fwd_by_q[k][1] - reg_by_q[k][-1][1] > 0.20]
        absorption.update(
            {
                "forward_mean": round(sum(fwd_by_q[k][1] for k in both_keys) / len(both_keys), 4),
                "first_reg_mean": round(sum(reg_by_q[k][0][1] for k in both_keys) / len(both_keys), 4),
                "last_reg_mean": round(sum(reg_by_q[k][-1][1] for k in both_keys) / len(both_keys), 4),
                "low_fwd_count": len(low_fwd),
                "fixed_count": len(fixed),
                "fixed_rate": round(len(fixed) / len(low_fwd), 4) if low_fwd else None,
                "still_low_keys": [list(k) for k in still_low],
                "regressed_count": len(regressed),
                "regressed_rate": round(len(regressed) / len(both_keys), 4),
                "regressed_keys": [list(k) for k in regressed],
            }
        )

    # 4. 逐代知识增长与最新代际 Mermaid/规则结构健康度
    gen_dirs = sorted((exp_dir / "generations").glob("v*")) if (exp_dir / "generations").is_dir() else []
    growth_curve: list[dict[str, Any]] = []
    latest_structure: dict[str, Any] = {}
    provenance_audit: dict[str, Any] = {}

    for gdir in gen_dirs:
        sdir = gdir / "skill"
        md_files = ([sdir / "SKILL.md"] if (sdir / "SKILL.md").exists() else []) + (
            sorted((sdir / "references").rglob("*.md")) if (sdir / "references").is_dir() else []
        )
        md_chars = sum(len(f.read_text(encoding="utf-8")) for f in md_files)
        prov_p = sdir / "references" / "provenance.json"
        arch_p = sdir / "references" / "provenance_archive.json"
        prov = json.loads(prov_p.read_text(encoding="utf-8")) if prov_p.exists() else {}
        arch = json.loads(arch_p.read_text(encoding="utf-8")) if arch_p.exists() else {}
        nodes = prov.get("nodes", {})
        l3_nodes = [nid for nid in nodes if nid.startswith("R-")]
        hot_ev = sum(len(v.get("sources", [])) for v in nodes.values() if isinstance(v, dict))
        cold_ev = sum(len(v) for v in arch.get("archived_node_sources", {}).values() if isinstance(v, list))
        retired_cnt = len(arch.get("retired_nodes", {}))
        growth_curve.append(
            {
                "generation": gdir.name,
                "md_files": len(md_files),
                "md_chars": md_chars,
                "total_nodes": len(nodes),
                "l3_rules": len(l3_nodes),
                "hot_sources": hot_ev,
                "cold_sources": cold_ev,
                "retired_nodes": retired_cnt,
            }
        )

    if gen_dirs:
        last_sdir = gen_dirs[-1] / "skill"
        md_files = ([last_sdir / "SKILL.md"] if (last_sdir / "SKILL.md").exists() else []) + (
            sorted((last_sdir / "references").rglob("*.md")) if (last_sdir / "references").is_dir() else []
        )
        file_details = []
        md_titles: dict[str, str] = {}
        total_diamonds = 0
        total_boxes_ge_3 = 0
        total_rules = 0
        total_with_exemption = 0

        heading_rule_re = re.compile(
            r"^\s*#{1,6}\s+(?:[0-9一二三四五六七八九十]+[\.\、]\s*)?`?\[?(R-[A-Z0-9]+(?:-[A-Z0-9]+)+)\]?`?\s*([^\r\n#]*)",
        )
        bullet_rule_re = re.compile(
            r"^\s*[-*]\s+\*\*`?\[?(R-[A-Z0-9]+(?:-[A-Z0-9]+)+)\]?`?\s*([^\*\r\n]*)\*\*[：:]?(.*)",
        )

        for md_p in md_files:
            txt = md_p.read_text(encoding="utf-8")
            m_blocks = re.findall(r"```mermaid\s*(.*?)```", txt, flags=re.S)
            rules: list[tuple[str, str, str]] = []
            cur_rid: str | None = None
            cur_rtitle = ""
            cur_rlines: list[str] = []
            for ln in txt.splitlines():
                mh = heading_rule_re.match(ln)
                mb = bullet_rule_re.match(ln) if mh is None else None
                if mh is not None or mb is not None:
                    if cur_rid is not None:
                        rules.append((cur_rid, cur_rtitle, "\n".join(cur_rlines)))
                    if mh is not None:
                        cur_rid = mh.group(1)
                        cur_rtitle = mh.group(2).strip().rstrip("：:").strip()
                        cur_rlines = [ln]
                    else:
                        assert mb is not None
                        cur_rid = mb.group(1)
                        cur_rtitle = mb.group(2).strip().rstrip("：:").strip()
                        cur_rlines = [mb.group(3)]
                elif cur_rid is not None:
                    if ln.lstrip().startswith("#") or ln.lstrip().startswith("```"):
                        rules.append((cur_rid, cur_rtitle, "\n".join(cur_rlines)))
                        cur_rid = None
                        cur_rtitle = ""
                        cur_rlines = []
                    else:
                        cur_rlines.append(ln)
            if cur_rid is not None:
                rules.append((cur_rid, cur_rtitle, "\n".join(cur_rlines)))

            for m in re.finditer(r"`?\[(F-[A-Z0-9-]+)\]`?\s*([^\n]*)", txt):
                md_titles.setdefault(m.group(1), m.group(2).strip() or m.group(1))
            for m in re.finditer(r"##\s*`?\[(W-[A-Z0-9-]+)\]`?\s*([^\n]+)", txt):
                md_titles[m.group(1)] = m.group(2).strip()
            for nid, title, _ in rules:
                md_titles[nid] = title.strip()

            diamonds = 0
            boxes_ge_3 = 0
            max_label_len = 0
            for mb in m_blocks:
                diamonds += len(re.findall(r'\{"[^"]+"\}', mb))
                for box in re.findall(r'\["([^"]+)"\]', mb):
                    max_label_len = max(max_label_len, len(box))
                    if len(re.findall(r"R-[A-Z]+-\d+", box)) >= 3:
                        boxes_ge_3 += 1

            ex_cnt = sum(1 for _, _, body in rules if ("豁免" in body or "不适用边界" in body))
            total_diamonds += diamonds
            total_boxes_ge_3 += boxes_ge_3
            total_rules += len(rules)
            total_with_exemption += ex_cnt
            file_details.append(
                {
                    "file": str(md_p.relative_to(last_sdir)),
                    "chars": len(txt),
                    "rules": len(rules),
                    "diamonds": diamonds,
                    "boxes_ge_3_rules": boxes_ge_3,
                    "max_box_label_len": max_label_len,
                    "with_exemption": ex_cnt,
                }
            )

        latest_structure = {
            "generation": gen_dirs[-1].name,
            "total_diamonds": total_diamonds,
            "total_boxes_ge_3_rules": total_boxes_ge_3,
            "total_rules": total_rules,
            "rules_with_exemption": total_with_exemption,
            "files": file_details,
        }

        # 5. 零引用规则与当步新知抽样覆盖率
        cite_fwd: Counter[str] = Counter()
        cite_reg: Counter[str] = Counter()
        for rec in records["forward"]:
            for cid in rec["pred"].get("cited_refs", []):
                cite_fwd[str(cid)] += 1
        for rec in records["regression"]:
            for cid in rec["pred"].get("cited_refs", []):
                cite_reg[str(cid)] += 1
        cite_all = cite_fwd + cite_reg

        prov_p = last_sdir / "references" / "provenance.json"
        arch_p = last_sdir / "references" / "provenance_archive.json"
        prov_last = json.loads(prov_p.read_text(encoding="utf-8")) if prov_p.exists() else {}
        arch_last = json.loads(arch_p.read_text(encoding="utf-8")) if arch_p.exists() else {}
        p_nodes = prov_last.get("nodes", {})
        all_l3 = sorted([nid for nid in p_nodes if nid.startswith("R-")])
        zero_all = [nid for nid in all_l3 if cite_all[nid] == 0]
        zero_reg = [nid for nid in all_l3 if cite_reg[nid] == 0]

        cur_step_hits = 0
        cur_step_total = 0
        for rec in records["regression"]:
            cur_step_total += 1
            cur_seqs = {int(s) for s in steps_by_num.get(rec["step"], {}).get("seqs", [])}
            if rec["seq"] in cur_seqs:
                cur_step_hits += 1

        latest_structure["citation_coverage"] = {
            "active_l3_rules": len(all_l3),
            "zero_cited_all_count": len(zero_all),
            "zero_cited_all_rate": round(len(zero_all) / len(all_l3), 4) if all_l3 else 0.0,
            "zero_cited_reg_count": len(zero_reg),
            "zero_cited_reg_rate": round(len(zero_reg) / len(all_l3), 4) if all_l3 else 0.0,
            "current_step_sampled_in_regression": f"{cur_step_hits}/{cur_step_total}",
        }

        # 6. 血缘溯源 100% 校验
        only_md = sorted(set(md_titles.keys()) - set(p_nodes.keys()))
        only_prov = sorted(set(p_nodes.keys()) - set(md_titles.keys()))
        stale_titles = [
            nid for nid in md_titles if nid in p_nodes and md_titles[nid] != p_nodes[nid].get("title")
        ]
        hot_counts = [len(v.get("sources", [])) for k, v in p_nodes.items() if k.startswith("R-")]

        bad_vid = 0
        bad_date = 0
        bad_ts = 0
        exact_single = 0
        multi_chunk = 0
        sub_chunk = 0
        long_180 = 0
        tot_src = 0

        def _verify_source(src: dict[str, Any]) -> None:
            nonlocal bad_vid, bad_date, bad_ts, exact_single, multi_chunk, sub_chunk, long_180, tot_src
            tot_src += 1
            ref = str(src.get("ref", ""))
            parts = ref.split(":")
            if len(parts) < 3:
                bad_vid += 1
                return
            anchor = (parts[1], parts[2])
            if anchor not in scenarios_by_anchor:
                bad_vid += 1
                return
            _, _, it, chunks = scenarios_by_anchor[anchor]
            raw_pub = str(it.get("published_at", "")).strip()
            try:
                cst_date = (
                    datetime.fromisoformat(raw_pub.replace("Z", "+00:00"))
                    .astimezone(timezone(timedelta(hours=8)))
                    .date()
                    .isoformat()
                )
            except ValueError:
                cst_date = raw_pub[:10]
            if src.get("date") and str(src["date"]) not in {cst_date, raw_pub[:10]}:
                bad_date += 1
            m = re.match(r"t=([0-9.]+)-([0-9.]+)", str(src.get("t", src.get("locator", ""))))
            if not m:
                bad_ts += 1
                return
            st_t, ed_t = float(m.group(1)), float(m.group(2))
            if ed_t - st_t > 180.0:
                long_180 += 1
            if any(abs(float(c["start_time"]) - st_t) < 1.0 and abs(float(c["end_time"]) - ed_t) < 1.0 for c in chunks):
                exact_single += 1
            elif any(abs(float(c["start_time"]) - st_t) < 1.0 for c in chunks) and any(
                abs(float(c["end_time"]) - ed_t) < 1.0 for c in chunks
            ):
                multi_chunk += 1
            elif chunks and 0.0 <= st_t <= ed_t <= max(float(c["end_time"]) for c in chunks) + 2.0:
                sub_chunk += 1
            else:
                bad_ts += 1

        for node_obj in p_nodes.values():
            for src in node_obj.get("sources", []):
                _verify_source(src)
        for src_list in arch_last.get("archived_node_sources", {}).values():
            for src in src_list:
                _verify_source(src)

        provenance_audit = {
            "md_nodes": len(md_titles),
            "prov_nodes": len(p_nodes),
            "orphan_md_nodes": only_md,
            "dead_prov_nodes": only_prov,
            "stale_title_count": len(stale_titles),
            "hot_sources_per_l3": {
                "min": min(hot_counts) if hot_counts else 0,
                "max": max(hot_counts) if hot_counts else 0,
                "avg": round(sum(hot_counts) / len(hot_counts), 2) if hot_counts else 0.0,
            },
            "total_sources_checked": tot_src,
            "bad_vid": bad_vid,
            "bad_date": bad_date,
            "bad_ts": bad_ts,
            "exact_single_chunk": exact_single,
            "multi_chunk": multi_chunk,
            "sub_chunk": sub_chunk,
            "long_over_180s": long_180,
            "retired_split_nodes": len(arch_last.get("retired_nodes", {})),
        }

    # 7. 子代理审计日志与底层 thinking 留存核查
    audit_total = 0
    audit_fails = 0
    thinking_present = 0
    for af in sorted((exp_dir / "steps").glob("step_*/subagent_audit.jsonl")):
        for line in af.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            audit_total += 1
            if not obj.get("passed", True):
                audit_fails += 1
            if check_thinking and obj.get("log_path"):
                tf = Path(obj["log_path"]).parent / "transcript_full.jsonl"
                if tf.exists() and '"thinking"' in tf.read_text(encoding="utf-8", errors="ignore"):
                    thinking_present += 1

    summary = {
        "experiment_id": exp_meta.get("experiment_id", exp_dir.name),
        "skill_version": exp_meta.get("skill_version"),
        "state_machine_version": exp_meta.get("state_machine_version"),
        "status": exp_meta.get("status"),
        "max_step": exp_meta.get("max_step"),
        "ledger_steps": len(ledger),
        "forward_step_mean": round(sum(fwd_step_scores) / len(fwd_step_scores), 4) if fwd_step_scores else None,
        "forward_step_min": round(min(fwd_step_scores), 4) if fwd_step_scores else None,
        "forward_step_max": round(max(fwd_step_scores), 4) if fwd_step_scores else None,
        "regression_step_mean": round(sum(reg_step_scores) / len(reg_step_scores), 4) if reg_step_scores else None,
        "regression_step_min": round(min(reg_step_scores), 4) if reg_step_scores else None,
        "regression_step_max": round(max(reg_step_scores), 4) if reg_step_scores else None,
        "tracks": track_stats,
        "forward_entity_novelty": entity_novelty,
        "pre_vs_post_absorption": absorption,
        "growth_curve_endpoints": [growth_curve[0], growth_curve[-1]] if len(growth_curve) >= 2 else growth_curve,
        "latest_structure": latest_structure,
        "provenance_audit": provenance_audit,
        "subagent_audit": {
            "total": audit_total,
            "failed": audit_fails,
            "thinking_verified": thinking_present if check_thinking else None,
        },
        "v01_auxiliary_tracks": {
            "repair_verify_records": len(records.get("repair_verify", [])),
            "consolidation_verify_records": len(records.get("consolidation_verify", [])),
            "exhausted_profiles": exp_meta.get("exhausted_profiles", {}),
        },
    }
    return summary, records


def _head_to_head_forward(
    base_records: dict[str, list[dict[str, Any]]],
    target_records: dict[str, list[dict[str, Any]]],
    q_meta: dict[tuple[int, int], dict[str, Any]],
    top_n: int,
) -> dict[str, Any]:
    """执行双实验前向盲测同题头对头对比并列出最大上升/下降 Case。

    :param base_records: 基线实验评测记录。
    :param target_records: 目标实验评测记录。
    :param q_meta: 题目元信息字典。
    :param top_n: 输出极端 Case 数量上限。
    :returns: 同题对比统计及 Top 上升/下降清单。
    """
    b_map = {(r["seq"], r["sample_index"]): (_score_question(r), r) for r in base_records["forward"] if _score_question(r) is not None}
    t_map = {(r["seq"], r["sample_index"]): (_score_question(r), r) for r in target_records["forward"] if _score_question(r) is not None}
    common = sorted(set(b_map.keys()) & set(t_map.keys()))
    better = [k for k in common if t_map[k][0] > b_map[k][0] + 1e-6]
    worse = [k for k in common if t_map[k][0] < b_map[k][0] - 1e-6]
    same = [k for k in common if abs(t_map[k][0] - b_map[k][0]) <= 1e-6]

    def _pack(keys: list[tuple[int, int]]) -> list[dict[str, Any]]:
        out = []
        for k in keys[:top_n]:
            qm = q_meta.get(k, {})
            out.append(
                {
                    "key": list(k),
                    "step": qm.get("step"),
                    "baseline_score": round(b_map[k][0], 3),
                    "target_score": round(t_map[k][0], 3),
                    "question": qm.get("question", "")[:80],
                    "target_score_file": t_map[k][1]["score_file"],
                }
            )
        return out

    gains = sorted(better, key=lambda k: t_map[k][0] - b_map[k][0], reverse=True)
    drops = sorted(worse, key=lambda k: t_map[k][0] - b_map[k][0])
    return {
        "common_questions": len(common),
        "improved": len(better),
        "unchanged": len(same),
        "regressed": len(worse),
        "top_gains": _pack(gains),
        "top_drops": _pack(drops),
    }


def main() -> int:
    """解析命令行参数并输出实验复盘结构化 JSON 体检结果。

    :returns: 进程退出码（0 表示成功）。
    """
    parser = argparse.ArgumentParser(description="数字人滚动训练实验只读确定性复盘统计工具")
    parser.add_argument("--avatar-slug", required=True, help="数字人目录名，例如 shi_shi_jiu_cai")
    parser.add_argument("--dataset-id", default="common_dataset", help="冻结数据集标识，默认 common_dataset")
    parser.add_argument("--experiment-id", required=True, help="待复盘目标实验 ID")
    parser.add_argument("--baseline-experiment-id", default=None, help="可选，上一代基线实验 ID")
    parser.add_argument("--top-cases", type=int, default=10, help="头对头对比输出的极端 Case 数量，默认 10")
    parser.add_argument("--check-thinking", action="store_true", help="是否核查所有子代理 transcript_full.jsonl 的 thinking 留存")
    parser.add_argument("--json-out", default=None, help="可选，将完整 JSON 结果写入指定文件路径")
    args = parser.parse_args()

    project_root = _find_project_root()
    exp_dir = project_root / "training" / args.avatar_slug / args.experiment_id
    if not exp_dir.is_dir():
        raise FileNotFoundError(f"未找到目标实验目录：{exp_dir}")

    exp_meta = json.loads((exp_dir / "experiment.json").read_text(encoding="utf-8"))
    max_step = int(exp_meta.get("max_step") or exp_meta.get("current_step") or 18)

    steps_by_num, q_meta, topics_by_seq, scenarios_by_anchor = _load_dataset_context(
        project_root / "dataset",
        args.avatar_slug,
        args.dataset_id,
        max_step,
    )

    target_summary, target_records = _summarize_experiment(
        exp_dir,
        steps_by_num,
        q_meta,
        topics_by_seq,
        scenarios_by_anchor,
        check_thinking=args.check_thinking,
    )

    result: dict[str, Any] = {"target": target_summary}

    if args.baseline_experiment_id:
        base_dir = project_root / "training" / args.avatar_slug / args.baseline_experiment_id
        if not base_dir.is_dir():
            raise FileNotFoundError(f"未找到基线实验目录：{base_dir}")
        base_summary, base_records = _summarize_experiment(
            base_dir,
            steps_by_num,
            q_meta,
            topics_by_seq,
            scenarios_by_anchor,
            check_thinking=False,
        )
        result["baseline"] = base_summary
        result["head_to_head_forward"] = _head_to_head_forward(
            base_records,
            target_records,
            q_meta,
            top_n=args.top_cases,
        )

    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
