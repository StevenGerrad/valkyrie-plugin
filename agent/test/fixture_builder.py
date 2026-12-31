"""构建供 agent 单元测试复用的临时工作区、数字人骨架与三步冻结数据集夹具。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def build_synthetic_workspace(root: Path) -> Path:
    """在临时目录中构建完整的隔离工作区（含 avatar.json、空白数字人骨架与 3 步冻结数据集）。

    数据集设计：
    - Step 1 (`seq=1`, `2025-01-01`)：包含 `腾讯控股`（2 题）、`美团`（2 题）、`其他`（1 题），共 5 题；
    - Step 2 (`seq=2`, `2025-01-10`)：包含 `腾讯控股` 新动态（3 题）与 `贵州茅台`（2 题），共 5 题；
    - Step 3 (`seq=3`, `2025-01-20`)：包含 `百胜中国`（4 题），共 4 题。

    :param root: 临时目录根路径。
    :returns: 初始化完成的工作区根路径。
    """
    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "avatar.json").write_text(
        json.dumps(
            {
                "next_id": 3,
                "records": {
                    "1": {"avatar_id": 1, "slug": "test_blogger", "name": "测试博主"},
                    "2": {"avatar_id": 2, "slug": "other_blogger", "name": "其他博主"},
                },
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    skeleton_v1 = (
        root / "agent" / "training" / "skill" / "v0" / "v0_0" / "v0_0_1"
        / "distill-avatar" / "assets" / "avatar-skeleton"
    )
    (skeleton_v1 / "references" / "companies").mkdir(parents=True, exist_ok=True)
    (skeleton_v1 / "SKILL.md").write_text(
        "---\nname: test-avatar\ndescription: 测试数字人骨架 v0.0.1\n---\n\n# 核心框架\n初始骨架 v0.0.1\n",
        encoding="utf-8",
    )
    (skeleton_v1 / "references" / "methodology.md").write_text("# 方法论\n", encoding="utf-8")
    (skeleton_v1 / "references" / "macro-and-market.md").write_text("# 宏观\n", encoding="utf-8")
    (skeleton_v1 / "references" / "companies" / "_README.md").write_text("# 公司卡说明\n", encoding="utf-8")

    skeleton_v2 = (
        root / "agent" / "training" / "skill" / "v0" / "v0_0" / "v0_0_2"
        / "distill-avatar" / "assets" / "avatar-skeleton"
    )
    (skeleton_v2 / "references").mkdir(parents=True, exist_ok=True)
    (skeleton_v2 / "SKILL.md").write_text(
        "---\nname: test-avatar\ndescription: 测试数字人骨架 v0.0.2\n---\n\n# 核心框架\n初始纯抽象骨架 v0.0.2\n",
        encoding="utf-8",
    )
    (skeleton_v2 / "references" / "business-and-valuation.md").write_text("# 商业模式与估值\n", encoding="utf-8")
    (skeleton_v2 / "references" / "trading-and-risk.md").write_text("# 交易与风控\n", encoding="utf-8")
    (skeleton_v2 / "references" / "macro-and-market.md").write_text("# 宏观与赛道\n", encoding="utf-8")

    ds_base = root / "dataset" / "test_blogger"
    ds_files = ds_base / "common_dataset"
    ds_files.mkdir(parents=True, exist_ok=True)

    specs: list[dict[str, Any]] = [
        {
            "seq": 1,
            "ep": 1,
            "bvid": "BV100001",
            "cid": "1001",
            "title": "第1期 腾讯与美团初探",
            "published_at": "2025-01-01T12:00:00+08:00",
            "chunks": [
                {"key": "腾讯控股", "start_time": 0.0, "end_time": 30.0, "text": "腾讯游戏现金流稳健，2025年初低估值得持有。"},
                {"key": "美团", "start_time": 30.0, "end_time": 60.0, "text": "美团本地生活壁垒仍在，但外卖竞争需观察利润率。"},
                {"key": "其他", "start_time": 60.0, "end_time": 90.0, "text": "组合管理单票仓位不超过30%，严禁加杠杆。"},
            ],
            "questions": [
                ("2025年1月如何评估腾讯控股的配置价值？", "值得持有", 0.0, 30.0),
                ("2025年1月腾讯控股核心现金流支撑来自哪里？", "游戏业务稳健", 0.0, 30.0),
                ("2025年1月对美团本地生活竞争格局怎么看？", "壁垒仍在但需观察利润率", 30.0, 60.0),
                ("2025年1月跟踪美团最核心的验证指标是什么？", "外卖竞争下的利润率表现", 30.0, 60.0),
                ("2025年1月组合单票仓位上限与杠杆纪律是什么？", "单票不超30%且禁杠杆", 60.0, 90.0),
            ],
        },
        {
            "seq": 2,
            "ep": 2,
            "bvid": "BV100002",
            "cid": "1002",
            "title": "第2期 腾讯加仓与茅台观察",
            "published_at": "2025-01-10T12:00:00+08:00",
            "chunks": [
                {"key": "腾讯控股", "start_time": 0.0, "end_time": 40.0, "text": "腾讯大跌后回购力度加大，应在380港元下方果断加仓。"},
                {"key": "贵州茅台", "start_time": 40.0, "end_time": 80.0, "text": "茅台批价企稳，20倍PE附近具备长线吸引力。"},
            ],
            "questions": [
                ("2025年1月中旬腾讯控股回调至380港元下方应如何应对？", "果断加仓", 0.0, 40.0),
                ("2025年1月中旬支持加仓腾讯控股的核心边际变化是什么？", "回购力度加大", 0.0, 40.0),
                ("2025年1月中旬对腾讯控股回购与估值关系的判断是什么？", "低位大额回购增厚股东回报", 0.0, 40.0),
                ("2025年1月中旬贵州茅台在什么估值区间具备长线吸引力？", "20倍PE附近", 40.0, 80.0),
                ("2025年1月中旬评估贵州茅台基本面企稳的关键信号是什么？", "批价企稳", 40.0, 80.0),
            ],
        },
        {
            "seq": 3,
            "ep": 3,
            "bvid": "BV100003",
            "cid": "1003",
            "title": "第3期 百胜中国股东回报分析",
            "published_at": "2025-01-20T12:00:00+08:00",
            "chunks": [
                {"key": "百胜中国", "start_time": 0.0, "end_time": 50.0, "text": "百胜中国净现金充裕，未来三年高比例分红加回购支撑底座。"},
            ],
            "questions": [
                ("2025年1月下旬如何看待百胜中国的下行安全垫？", "净现金加高额分红回购支撑底座", 0.0, 50.0),
                ("2025年1月下旬百胜中国资产负债表有什么突出特征？", "净现金充裕", 0.0, 50.0),
                ("2025年1月下旬百胜中国未来三年股东回报的核心手段是什么？", "高比例分红加持续回购", 0.0, 50.0),
                ("2025年1月下旬投资百胜中国主要依靠什么驱动收益？", "稳健门店现金流与总股本缩减", 0.0, 50.0),
            ],
        },
    ]

    items_json: list[dict[str, Any]] = []
    steps_json: list[dict[str, Any]] = []
    for sp in specs:
        bvid = sp["bvid"]
        cid = sp["cid"]
        slot = ds_files / bvid / cid
        slot.mkdir(parents=True, exist_ok=True)
        sc_rel = f"common_dataset/{bvid}/{cid}/chunk_by_scenario.json"
        ds_rel = f"common_dataset/{bvid}/{cid}/dataset.json"

        sc_bytes = json.dumps(sp["chunks"], ensure_ascii=False, indent=2).encode("utf-8")
        sc_sha = hashlib.sha256(sc_bytes).hexdigest()
        (ds_base / sc_rel).write_bytes(sc_bytes)

        samples = []
        for q_text, concl, st, ed in sp["questions"]:
            matched_chunk = next(
                c for c in sp["chunks"] if c["start_time"] == st and c["end_time"] == ed
            )
            samples.append(
                {
                    "question": q_text,
                    "judgment": {
                        "conclusion": concl,
                        "text": f"{concl}，依据：{matched_chunk['text']}",
                        "original_text": [
                            {"text": matched_chunk["text"], "start_time": st, "end_time": ed},
                        ],
                    },
                    "scoring_points": [
                        {
                            "type": "conclusion",
                            "text": f"明确指出：{concl}",
                            "evidence": [{"start_time": st, "end_time": ed}],
                        },
                        {
                            "type": "reason",
                            "text": f"说明核心依据：{matched_chunk['text']}",
                            "evidence": [{"start_time": st, "end_time": ed}],
                        },
                    ],
                },
            )
        ds_payload = {"schema_version": 1, "scenario_sha256": sc_sha, "samples": samples}
        ds_bytes = json.dumps(ds_payload, ensure_ascii=False, indent=2).encode("utf-8")
        ds_sha = hashlib.sha256(ds_bytes).hexdigest()
        (ds_base / ds_rel).write_bytes(ds_bytes)

        items_json.append(
            {
                "seq": sp["seq"],
                "ep": sp["ep"],
                "bvid": bvid,
                "cid": cid,
                "material_id": sp["seq"],
                "title": sp["title"],
                "published_at": sp["published_at"],
                "scenario_file": sc_rel,
                "scenario_sha256": sc_sha,
                "dataset_file": ds_rel,
                "dataset_sha256": ds_sha,
            },
        )
        steps_json.append(
            {
                "step": sp["seq"],
                "start_seq": sp["seq"],
                "end_seq": sp["seq"],
                "seqs": [sp["seq"]],
                "videos": [{"bvid": bvid, "cid": cid}],
                "published_from": sp["published_at"],
                "published_to": sp["published_at"],
            },
        )

    catalog_payload = {
        "schema_version": 1,
        "dataset_id": "common_dataset",
        "title": "测试冻结数据集",
        "avatar_id": 1,
        "slug": "test_blogger",
        "source_channel": "bilibili",
        "source_series": "custom-training",
        "created_at": "2026-12-21T00:00:00+08:00",
        "items": items_json,
        "steps": steps_json,
    }
    (ds_base / "common_dataset.json").write_text(
        json.dumps(catalog_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return root
