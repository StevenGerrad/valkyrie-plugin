"""实现数字人 Skill 内冷热双层溯源图（`provenance.json` + `provenance_archive.json`）的免加载增量合并、拆分过户与确定性校验。"""

from __future__ import annotations

from datetime import date
from pathlib import Path
import re
from typing import Any

from agent.common.errors import SubmissionValidationError
from agent.training.entity.generation_entity import (
    ProvenanceNodeLayer,
    ProvenancePatchEntity,
)
from core.file import contained_path, read_json, save

#: 热文件相对每条规则自身最新证据日期保留的近期保鲜天数上限。
DEFAULT_HOT_PROVENANCE_WINDOW_DAYS = 30
#: 热文件中单个知识节点最多保留的最新原始资料引用条数上限。
DEFAULT_HOT_PROVENANCE_MAX_SOURCES = 5

_NODE_ID_STR_RE = r"(?:F|W|R)-[A-Z0-9]+(?:-[A-Z0-9]+)+"
_NODE_ID_FULL_RE = re.compile(rf"^{_NODE_ID_STR_RE}$")
_BRACKET_NODE_RE = re.compile(rf"\[({_NODE_ID_STR_RE})\]")
_HEADING_DEF_TITLE_RE = re.compile(
    rf"^\s*#{{1,6}}\s+(?:[0-9一二三四五六七八九十]+[\.\、]\s*)?`?\[({_NODE_ID_STR_RE})\]`?\s*([^\r\n#]*)",
    re.MULTILINE,
)
_BULLET_DEF_TITLE_RE = re.compile(
    rf"^\s*[-*]\s+\*\*`?\[({_NODE_ID_STR_RE})\]`?\s*([^\*\r\n]*)\*\*",
    re.MULTILINE,
)
_INLINE_MEDIA_PROVENANCE_RE = re.compile(r"\[(?:bilibili|youtube|podcast):[^\]]+\]", re.IGNORECASE)
_VALID_SOURCE_REF_RE = re.compile(r"^(?:bilibili|youtube|podcast):[^\s:]+:[^\s:]+$", re.IGNORECASE)
_MERMAID_FLOW_BLOCK_RE = re.compile(
    r"```mermaid\s+(?:flowchart|graph)\s+(?:TD|TB|LR|RL|BT)\b[\s\S]*?```",
)


def _clean_extracted_title(raw_title: str) -> str:
    """清理从 Markdown 标题行或加粗规则行中提取出的节点中文标题。

    :param raw_title: 正则捕获的原始标题片段。
    :returns: 去除首尾空白及末尾冒号后的纯净标题字符串。
    """
    return raw_title.strip().rstrip("：:").strip()


def _scan_markdown_knowledge_tree(
    workspace_dir: Path,
) -> tuple[set[str], dict[str, str], dict[str, str]]:
    """扫描 `workspace/` 下全部 Markdown 知识文件，核验无行内溯源污染并提取每个节点的归属路径与最新定义标题。

    :param workspace_dir: 当前步 `B1` 草稿沙箱根目录。
    :returns: `(全部活跃节点 ID 集合, 节点 ID -> 相对文件路径, 节点 ID -> Markdown 中显式定义的最新中文标题)`。
    :raises SubmissionValidationError: `SKILL.md` 缺失主干 Mermaid 流程图，或任意 `.md` 混入行内 `[bilibili:...]` 字符串。
    """
    skill_md = workspace_dir / "SKILL.md"
    if not skill_md.exists():
        raise SubmissionValidationError(f"训练工作区缺少 SKILL.md：{workspace_dir}")

    skill_text = skill_md.read_text(encoding="utf-8")
    if not _MERMAID_FLOW_BLOCK_RE.search(skill_text):
        raise SubmissionValidationError(
            "SKILL.md 必须内嵌至少一幅可渲染的全局主干业务判断 Mermaid 流程图（```mermaid flowchart TD ... ```）",
        )

    md_files = sorted(workspace_dir.rglob("*.md"))
    all_mentioned: dict[str, list[str]] = {}
    explicit_defs: dict[str, list[str]] = {}
    live_titles_by_path: dict[tuple[str, str], str] = {}
    first_live_title: dict[str, str] = {}

    for mf in md_files:
        rel_path = mf.relative_to(workspace_dir).as_posix()
        text = mf.read_text(encoding="utf-8")
        inline_match = _INLINE_MEDIA_PROVENANCE_RE.search(text)
        if inline_match is not None:
            raise SubmissionValidationError(
                f"文件 {rel_path} 中检测到禁止内联写入的底层溯源串 {inline_match.group(0)}；"
                "请保持业务 Markdown 纯净无哈希，并通过 commit_candidate_generation 的 provenance_patch 登记至 references/provenance.json",
            )

        for pattern in (_HEADING_DEF_TITLE_RE, _BULLET_DEF_TITLE_RE):
            for m_def in pattern.finditer(text):
                nid = m_def.group(1)
                extracted_title = _clean_extracted_title(m_def.group(2) or "")
                explicit_defs.setdefault(nid, []).append(rel_path)
                if extracted_title:
                    live_titles_by_path.setdefault((nid, rel_path), extracted_title)
                    first_live_title.setdefault(nid, extracted_title)

        for m_any in _BRACKET_NODE_RE.finditer(text):
            nid = m_any.group(1)
            all_mentioned.setdefault(nid, []).append(rel_path)

    active_ids = set(all_mentioned.keys())
    resolved_paths: dict[str, str] = {}
    resolved_titles: dict[str, str] = {}
    for nid in active_ids:
        defs = explicit_defs.get(nid, [])
        mentions = all_mentioned[nid]
        if nid.startswith("F-") and "SKILL.md" in mentions:
            target_path = "SKILL.md"
        elif defs:
            non_root_defs = [p for p in defs if p != "SKILL.md"]
            target_path = non_root_defs[0] if non_root_defs else defs[0]
        else:
            non_root_mentions = [p for p in mentions if p != "SKILL.md"]
            target_path = non_root_mentions[0] if non_root_mentions else mentions[0]
        resolved_paths[nid] = target_path

        title_at_target = live_titles_by_path.get((nid, target_path)) or first_live_title.get(nid)
        if title_at_target:
            resolved_titles[nid] = title_at_target

    return active_ids, resolved_paths, resolved_titles


def _dedup_sources(sources: list[dict[str, str]]) -> list[dict[str, str]]:
    """按 `(ref, t, date)` 三元组保序去重原始资料证据锚点列表。

    :param sources: 待去重的证据字典列表。
    :returns: 去重后的证据字典列表。
    """
    seen: set[tuple[str, str, str]] = set()
    out: list[dict[str, str]] = []
    for item in sources:
        key = (
            str(item.get("ref", "")).strip(),
            str(item.get("t", "")).strip(),
            str(item.get("date", "")).strip(),
        )
        if not key[0] or key in seen:
            continue
        seen.add(key)
        entry: dict[str, str] = {"ref": key[0], "t": key[1], "date": key[2]}
        claim_note = str(item.get("claim_note", "")).strip()
        if claim_note:
            entry["claim_note"] = claim_note
        out.append(entry)
    return out


def _parse_iso_date_prefix(raw_date: str) -> date | None:
    """尝试解析证据锚点中的 `YYYY-MM-DD` 日期前缀。

    :param raw_date: 原始日期字符串。
    :returns: 解析成功时返回 `date` 对象，格式非标准时返回 None。
    """
    cleaned = raw_date.strip()
    if len(cleaned) < 10:
        return None
    try:
        return date.fromisoformat(cleaned[:10])
    except ValueError:
        return None


def _partition_hot_and_cold_sources(
    sources: list[dict[str, str]],
    *,
    hot_window_days: int = DEFAULT_HOT_PROVENANCE_WINDOW_DAYS,
    hot_max_sources: int = DEFAULT_HOT_PROVENANCE_MAX_SOURCES,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """以节点自身最新证据日期为基准，将引用列表切分为热活跃窗口与冷归档列表。

    切分保障：即使某条规则最后一次被提及是在数月以前，因其自身最新证据日期即为锚点 $D_{\\max}$，
    该节点在热文件中至少保留最新 1 条引用，绝不会因全局时间推进而断根变空。

    :param sources: 当前节点的候选去重引用列表。
    :param hot_window_days: 距该节点自身最新证据日期的最大保留天数（默认 30 天）。
    :param hot_max_sources: 热文件中单节点最多保留的最新引用条数（默认 5 条）。
    :returns: `(保留在 provenance.json 的热引用列表, 滑出窗口需转入 provenance_archive.json 的冷引用列表)`。
    """
    deduped = _dedup_sources(sources)
    if len(deduped) <= 1:
        return deduped, []

    indexed = [
        (idx, _parse_iso_date_prefix(item.get("date", "")), item)
        for idx, item in enumerate(deduped)
    ]
    # 按日期新旧与追加先后倒序排列（最新证据排第一）
    ranked_desc = sorted(
        indexed,
        key=lambda x: (x[1] is not None, x[1] or date.min, x[0]),
        reverse=True,
    )
    anchor_date = ranked_desc[0][1]

    hot_indices: set[int] = set()
    for orig_idx, item_date, _ in ranked_desc:
        if len(hot_indices) >= hot_max_sources:
            break
        if (
            anchor_date is not None
            and item_date is not None
            and (anchor_date - item_date).days > hot_window_days
        ):
            continue
        hot_indices.add(orig_idx)

    # 防御性兜底：确保非空输入至少保留最新 1 条热引用
    if not hot_indices:
        hot_indices.add(ranked_desc[0][0])

    hot_out = [item for idx, _, item in indexed if idx in hot_indices]
    cold_out = [item for idx, _, item in indexed if idx not in hot_indices]
    return hot_out, cold_out


def _validate_provenance_dag(nodes: dict[str, dict[str, Any]]) -> None:
    """校验多层溯源有向图无悬空 `derived_from` 死链、无循环引用，且所有节点均可向下追溯至原始资料锚点。

    :param nodes: `node_id -> 节点元数据字典` 映射。
    :raises SubmissionValidationError: 存在死链、环路或无任何底层证据支撑的空中楼阁节点。
    """
    state: dict[str, int] = {}  # 0=未访问, 1=递归栈中, 2=已验证
    grounded: dict[str, bool] = {}

    def dfs(nid: str, trail: list[str]) -> bool:
        st = state.get(nid, 0)
        if st == 1:
            cycle_path = " -> ".join([*trail, nid])
            raise SubmissionValidationError(
                f"references/provenance.json 中存在循环派生引用链：{cycle_path}",
            )
        if st == 2:
            return grounded[nid]

        state[nid] = 1
        node = nodes[nid]
        has_grounding = len(node.get("sources", [])) > 0
        for child_id in node.get("derived_from", []):
            if child_id not in nodes:
                raise SubmissionValidationError(
                    f"节点 {nid} 的 derived_from 引用了不存在或已删除的下级节点：{child_id}",
                )
            if dfs(child_id, [*trail, nid]):
                has_grounding = True

        state[nid] = 2
        grounded[nid] = has_grounding
        if not has_grounding:
            raise SubmissionValidationError(
                f"节点 {nid} 既无直接原始资料 sources，也未能通过 derived_from 追溯到任何底层证据锚点",
            )
        return has_grounding

    for node_id in sorted(nodes.keys()):
        dfs(node_id, [])


def _load_archive_doc(archive_path: Path) -> tuple[dict[str, list[dict[str, str]]], dict[str, list[dict[str, Any]]]]:
    """读取既有历史冷归档溯源文件 `references/provenance_archive.json`。

    :param archive_path: 冷归档文件物理路径。
    :returns: `(archived_node_sources 映射, retired_nodes 历史快照映射)`。
    :raises SubmissionValidationError: 冷归档 JSON 损坏或顶层结构非法。
    """
    if not archive_path.exists():
        return {}, {}
    try:
        loaded = read_json(archive_path)
    except Exception as exc:
        raise SubmissionValidationError(
            f"references/provenance_archive.json JSON 解析失败：{exc}",
        ) from exc
    if not isinstance(loaded, dict):
        raise SubmissionValidationError(
            "references/provenance_archive.json 结构无效：顶层必须为 JSON 对象",
        )
    raw_arch_sources = loaded.get("archived_node_sources", {})
    raw_retired = loaded.get("retired_nodes", {})
    if not isinstance(raw_arch_sources, dict) or not isinstance(raw_retired, dict):
        raise SubmissionValidationError(
            "references/provenance_archive.json 结构无效：archived_node_sources 与 retired_nodes 必须为字典",
        )
    arch_sources: dict[str, list[dict[str, str]]] = {
        str(k): _dedup_sources(list(v))
        for k, v in raw_arch_sources.items()
        if isinstance(v, list)
    }
    retired_nodes: dict[str, list[dict[str, Any]]] = {
        str(k): [dict(item) for item in v if isinstance(item, dict)]
        for k, v in raw_retired.items()
        if isinstance(v, list)
    }
    return arch_sources, retired_nodes


def _record_retired_snapshot(
    retired_nodes: dict[str, list[dict[str, Any]]],
    *,
    node_id: str,
    node_entry: dict[str, Any],
    cold_sources: list[dict[str, str]],
    retired_step: int,
    reason: str,
    target_ids: list[str],
) -> None:
    """将因拆分、合并或淘汰而退场的节点原貌与完整证据封存入冷归档 `retired_nodes`。

    :param retired_nodes: 冷归档中的历史退场节点字典。
    :param node_id: 退场或拆分前源节点 ID。
    :param node_entry: 该节点退场前的热文件元数据字典。
    :param cold_sources: 该节点此前已滑入冷归档的早期证据列表。
    :param retired_step: 发生结构变更的 1 基步号。
    :param reason: 退场原因标识（`SPLIT` / `MERGED` / `DELETED`）。
    :param target_ids: 承接其语义的目标节点 ID 列表（删除时为空列表）。
    """
    full_sources = _dedup_sources(list(cold_sources) + list(node_entry.get("sources", [])))
    snapshot = {
        "retired_step": retired_step,
        "reason": reason,
        "target_ids": list(target_ids),
        "layer": str(node_entry.get("layer", "")),
        "title": str(node_entry.get("title", "")),
        "doc_path": str(node_entry.get("doc_path", "")),
        "derived_from": list(node_entry.get("derived_from", [])),
        "sources": full_sources,
    }
    retired_nodes.setdefault(node_id, []).append(snapshot)


def apply_and_validate_workspace_provenance(
    workspace_dir: Path,
    *,
    generation_id: str,
    step: int,
    patch: ProvenancePatchEntity | None,
    hot_window_days: int = DEFAULT_HOT_PROVENANCE_WINDOW_DAYS,
    hot_max_sources: int = DEFAULT_HOT_PROVENANCE_MAX_SOURCES,
) -> None:
    """将本步增量溯源补丁合入热文件 `provenance.json` 与冷归档 `provenance_archive.json`，并执行双向一致性与血缘核验。

    当工作区不存在 `references/provenance.json` 且未传入 `patch` 时直接放行，以兼容 `v0.0.1~v0.0.3` 旧实验。

    :param workspace_dir: 当前步 `B1` 草稿沙箱目录路径。
    :param generation_id: 待封存的候选数字人版本号（如 `v0001`）。
    :param step: 当前 1 基训练步号。
    :param patch: 训练子代理提交的增量溯源变更包；未改溯源图时可为空。
    :param hot_window_days: 热文件相对单节点自身最新引用的保鲜窗口天数，默认 30 天。
    :param hot_max_sources: 热文件单节点保留最新引用的最大条数，默认 5 条。
    :raises SubmissionValidationError: 节点命名非法、漏登记溯源、未声明隐式删节点、存在行内哈希或血缘断链/成环。
    """
    prov_path = contained_path(workspace_dir, "references", "provenance.json")
    archive_path = contained_path(workspace_dir, "references", "provenance_archive.json")
    if not prov_path.exists() and patch is None:
        return

    active_md_ids, resolved_doc_paths, live_md_titles = _scan_markdown_knowledge_tree(
        workspace_dir,
    )

    raw_doc: dict[str, Any]
    if prov_path.exists():
        try:
            loaded = read_json(prov_path)
        except Exception as exc:
            raise SubmissionValidationError(
                f"references/provenance.json JSON 解析失败：{exc}",
            ) from exc
        if not isinstance(loaded, dict) or not isinstance(loaded.get("nodes"), dict):
            raise SubmissionValidationError(
                "references/provenance.json 结构无效：顶层必须为包含 nodes 字典的 JSON 对象",
            )
        raw_doc = loaded
    else:
        raw_doc = {"schema_version": 1, "generation_id": generation_id, "nodes": {}}

    archived_node_sources, retired_nodes = _load_archive_doc(archive_path)

    nodes: dict[str, dict[str, Any]] = {
        str(k): dict(v) for k, v in raw_doc["nodes"].items() if isinstance(v, dict)
    }
    split_fallback_sources: dict[str, list[dict[str, str]]] = {}

    if patch is not None:
        # 1. 执行节点一拆多原子化拆分：先将原大杂烩节点完整快照归档入冷文件，再自动展开上游派生引用并为子规则准备保底锚点
        for sp_op in patch.splits:
            src_id = sp_op.source_id.strip()
            if not _NODE_ID_FULL_RE.fullmatch(src_id):
                raise SubmissionValidationError(f"非法的拆分源节点 ID 格式：{src_id}")
            if src_id not in nodes:
                raise SubmissionValidationError(
                    f"拆分操作引用的既有源节点在 provenance.json 中不存在：{src_id}",
                )
            into_ids = list(
                dict.fromkeys(cid.strip() for cid in sp_op.into_ids if cid.strip()),
            )
            if len(into_ids) < 2:
                raise SubmissionValidationError(
                    f"节点 {src_id} 的拆分目标 into_ids 至少须包含 2 个不重复的目标节点 ID",
                )
            for cid in into_ids:
                if not _NODE_ID_FULL_RE.fullmatch(cid):
                    raise SubmissionValidationError(f"非法的拆分目标节点 ID 格式：{cid}")

            orig_entry = dict(nodes[src_id])
            orig_cold = archived_node_sources.pop(src_id, [])
            _record_retired_snapshot(
                retired_nodes,
                node_id=src_id,
                node_entry=orig_entry,
                cold_sources=orig_cold,
                retired_step=step,
                reason="SPLIT",
                target_ids=into_ids,
            )

            # 取拆分前该节点最新 1 条热引用作为子分支未单独传入当步 new_sources 时的保底接地锚点
            orig_hot_part, _ = _partition_hot_and_cold_sources(
                list(orig_entry.get("sources", [])),
                hot_window_days=hot_window_days,
                hot_max_sources=1,
            )
            del nodes[src_id]

            for cid in into_ids:
                try:
                    c_layer = ProvenanceNodeLayer.infer_from_node_id(cid).value
                except ValueError as exc:
                    raise SubmissionValidationError(str(exc)) from exc
                existing_child = nodes.get(cid)
                nodes[cid] = {
                    "layer": existing_child["layer"] if existing_child else c_layer,
                    "title": (
                        live_md_titles.get(cid)
                        or (str(existing_child["title"]) if existing_child else orig_entry.get("title", cid))
                    ),
                    "doc_path": resolved_doc_paths.get(cid, orig_entry.get("doc_path", "SKILL.md")),
                    "derived_from": list(existing_child.get("derived_from", [])) if existing_child else [],
                    "sources": list(existing_child.get("sources", [])) if existing_child else [],
                    "updated_step": step,
                }
                if orig_hot_part:
                    split_fallback_sources[cid] = list(orig_hot_part)

            # 自动展开上游节点的 derived_from（将指向 src_id 的边展开为 into_ids）
            for upstream_id, upstream_entry in nodes.items():
                old_deps = upstream_entry.get("derived_from", [])
                if src_id in old_deps:
                    expanded: list[str] = []
                    for dep in old_deps:
                        replacements = into_ids if dep == src_id else [dep]
                        for cand in replacements:
                            if cand != upstream_id and cand not in expanded:
                                expanded.append(cand)
                    upstream_entry["derived_from"] = expanded

        # 2. 执行节点合并继承：将旧节点快照归档入冷文件，证据过户至目标节点，并自动转发上游 derived_from 引用
        redirect_map: dict[str, str] = {}
        for m_op in patch.merges:
            tid = m_op.target_id.strip()
            if not _NODE_ID_FULL_RE.fullmatch(tid):
                raise SubmissionValidationError(f"非法的合并目标节点 ID 格式：{tid}")
            inherited_hot_sources: list[dict[str, str]] = []
            inherited_cold_sources: list[dict[str, str]] = list(
                archived_node_sources.get(tid, []),
            )
            if tid in nodes:
                inherited_hot_sources.extend(nodes[tid].get("sources", []))
            for src_id in m_op.merged_from_ids:
                sid = src_id.strip()
                if sid == tid:
                    raise SubmissionValidationError(f"合并操作的源节点与目标节点不能相同：{tid}")
                if sid not in nodes:
                    raise SubmissionValidationError(
                        f"合并操作引用的历史源节点在 provenance.json 中不存在：{sid}",
                    )
                sid_entry = nodes[sid]
                sid_cold = archived_node_sources.pop(sid, [])
                _record_retired_snapshot(
                    retired_nodes,
                    node_id=sid,
                    node_entry=sid_entry,
                    cold_sources=sid_cold,
                    retired_step=step,
                    reason="MERGED",
                    target_ids=[tid],
                )
                inherited_cold_sources.extend(sid_cold)
                inherited_hot_sources.extend(sid_entry.get("sources", []))
                del nodes[sid]
                redirect_map[sid] = tid

            target_entry = nodes.get(tid)
            if target_entry is None:
                try:
                    inferred_layer = ProvenanceNodeLayer.infer_from_node_id(tid)
                except ValueError as exc:
                    raise SubmissionValidationError(str(exc)) from exc
                target_entry = {
                    "layer": inferred_layer.value,
                    "title": live_md_titles.get(tid, tid),
                    "doc_path": resolved_doc_paths.get(tid, "SKILL.md"),
                    "derived_from": [],
                    "sources": [],
                    "updated_step": step,
                }
            target_entry["sources"] = _dedup_sources(inherited_hot_sources)
            target_entry["updated_step"] = step
            nodes[tid] = target_entry
            if inherited_cold_sources:
                archived_node_sources[tid] = _dedup_sources(inherited_cold_sources)

        if redirect_map:
            for owner_id, entry in nodes.items():
                old_deps = entry.get("derived_from", [])
                if old_deps:
                    rewritten: list[str] = []
                    for dep in old_deps:
                        mapped = redirect_map.get(dep, dep)
                        if mapped != owner_id and mapped not in rewritten:
                            rewritten.append(mapped)
                    entry["derived_from"] = rewritten

        # 3. 执行显式淘汰删除（退场前将原节点完整快照封存入冷归档）
        for del_id in patch.deleted_node_ids:
            did = del_id.strip()
            removed_entry = nodes.pop(did, None)
            removed_cold = archived_node_sources.pop(did, [])
            if removed_entry is not None:
                _record_retired_snapshot(
                    retired_nodes,
                    node_id=did,
                    node_entry=removed_entry,
                    cold_sources=removed_cold,
                    retired_step=step,
                    reason="DELETED",
                    target_ids=[],
                )

        # 4. 执行新增与局部更新
        for up in patch.upserts:
            nid = up.node_id.strip()
            if not _NODE_ID_FULL_RE.fullmatch(nid):
                raise SubmissionValidationError(
                    f"非法的知识节点 ID 格式：{nid}（须匹配 F-*/W-*/R-* 大写字母数字连字符编码）",
                )
            existing = nodes.get(nid)
            try:
                resolved_layer = (
                    up.layer.value
                    if up.layer is not None
                    else (
                        str(existing["layer"])
                        if existing is not None and existing.get("layer")
                        else ProvenanceNodeLayer.infer_from_node_id(nid).value
                    )
                )
            except ValueError as exc:
                raise SubmissionValidationError(str(exc)) from exc

            resolved_title = (
                live_md_titles.get(nid)
                or (up.title.strip() if up.title is not None and up.title.strip() else "")
                or (str(existing["title"]) if existing is not None and existing.get("title") else "")
            )
            if not resolved_title:
                raise SubmissionValidationError(f"新登记的知识节点 {nid} 必须提供非空中文 title")

            if up.derived_from is not None:
                clean_deps = list(
                    dict.fromkeys(d.strip() for d in up.derived_from if d.strip() and d.strip() != nid),
                )
            elif existing is not None:
                clean_deps = list(existing.get("derived_from", []))
            else:
                clean_deps = []

            prev_sources = list(existing.get("sources", [])) if existing is not None else []
            added_sources: list[dict[str, str]] = []
            for s in up.new_sources:
                clean_ref = s.ref.strip()
                if not _VALID_SOURCE_REF_RE.fullmatch(clean_ref):
                    raise SubmissionValidationError(
                        f"节点 {nid} 的溯源 ref 格式非法（'{clean_ref}'）："
                        "必须为真实原始资料锚点（如 bilibili:<bvid>:<cid>），严禁填写分支路径或自定义标签",
                    )
                src_entry: dict[str, str] = {
                    "ref": clean_ref,
                    "t": s.locator.strip(),
                    "date": s.published_date.strip(),
                }
                if s.claim_note.strip():
                    src_entry["claim_note"] = s.claim_note.strip()
                added_sources.append(src_entry)
            nodes[nid] = {
                "layer": resolved_layer,
                "title": resolved_title,
                "doc_path": resolved_doc_paths.get(
                    nid,
                    str(existing.get("doc_path", "SKILL.md")) if existing else "SKILL.md",
                ),
                "derived_from": clean_deps,
                "sources": _dedup_sources(prev_sources + added_sources),
                "updated_step": step,
            }

        # 对本步拆分产出但未在当步视频中单独追加 new_sources 的历史子分支，赋予原节点最新热锚点保底接地
        for split_child_id, fallback_list in split_fallback_sources.items():
            child_entry = nodes.get(split_child_id)
            if (
                child_entry is not None
                and not child_entry.get("sources")
                and not child_entry.get("derived_from")
            ):
                child_entry["sources"] = _dedup_sources(fallback_list)

    # 5. 双向对齐校验：确保 Markdown 中的活跃节点与 provenance.json 1:1 严格一致
    missing_in_prov = sorted(active_md_ids - set(nodes.keys()))
    if missing_in_prov:
        raise SubmissionValidationError(
            f"以下在 Markdown 中出现的知识节点尚未在 references/provenance.json 中登记溯源：{missing_in_prov}；"
            "请在 commit_candidate_generation 的 provenance_patch.upserts 中补齐其来源或下级派生关系",
        )

    vanished_from_md = sorted(set(nodes.keys()) - active_md_ids)
    if vanished_from_md:
        raise SubmissionValidationError(
            f"以下历史知识节点已从 Markdown 正文中移除，但未在 provenance_patch 的 splits、merges 或 deleted_node_ids 中显式声明：{vanished_from_md}",
        )

    if not nodes:
        raise SubmissionValidationError(
            "数字人知识库至少须包含一个登记了血缘溯源的知识节点（[F-*] / [W-*] / [R-*]）",
        )

    # 6. 自动同步最新中文标题与文件路径，按节点自身最新锚点执行冷热引用分层，并校验多层 DAG
    ordered_nodes: dict[str, dict[str, Any]] = {}
    for nid in sorted(nodes.keys()):
        item = nodes[nid]
        hot_sources, newly_aged_sources = _partition_hot_and_cold_sources(
            list(item.get("sources", [])),
            hot_window_days=hot_window_days,
            hot_max_sources=hot_max_sources,
        )
        if newly_aged_sources:
            prev_cold = archived_node_sources.get(nid, [])
            # 确保未把仍留在 hot_sources 中的相同锚点重复记入冷归档
            hot_keys = {(s["ref"], s["t"], s["date"]) for s in hot_sources}
            merged_cold = [
                s
                for s in _dedup_sources(prev_cold + newly_aged_sources)
                if (s["ref"], s["t"], s["date"]) not in hot_keys
            ]
            if merged_cold:
                archived_node_sources[nid] = merged_cold
        elif nid in archived_node_sources:
            hot_keys = {(s["ref"], s["t"], s["date"]) for s in hot_sources}
            cleaned_cold = [
                s
                for s in archived_node_sources[nid]
                if (s["ref"], s["t"], s["date"]) not in hot_keys
            ]
            if cleaned_cold:
                archived_node_sources[nid] = cleaned_cold
            else:
                del archived_node_sources[nid]

        synced_title = live_md_titles.get(nid) or str(item.get("title", nid))
        ordered_nodes[nid] = {
            "layer": item["layer"],
            "title": synced_title,
            "doc_path": resolved_doc_paths[nid],
            "derived_from": list(item.get("derived_from", [])),
            "sources": hot_sources,
            "updated_step": int(item.get("updated_step", step)),
        }

    _validate_provenance_dag(ordered_nodes)

    ordered_arch_sources = {
        nid: archived_node_sources[nid]
        for nid in sorted(archived_node_sources.keys())
        if archived_node_sources[nid]
    }
    ordered_retired = {
        nid: retired_nodes[nid]
        for nid in sorted(retired_nodes.keys())
        if retired_nodes[nid]
    }

    save(
        prov_path,
        {
            "schema_version": 1,
            "generation_id": generation_id,
            "nodes": ordered_nodes,
        },
    )
    save(
        archive_path,
        {
            "schema_version": 1,
            "generation_id": generation_id,
            "archived_node_sources": ordered_arch_sources,
            "retired_nodes": ordered_retired,
        },
    )


def list_existing_rule_summaries(
    skill_dir: Path,
    *,
    limit: int = 15,
) -> list[dict[str, str]]:
    """只读提取既有数字人知识库中的规则摘要列表（供 B1 增量蒸馏前执行同轨旧规则预检）。

    :param skill_dir: 父代正式快照或草稿沙箱的 `skill/` 目录。
    :param limit: 最多返回的规则摘要条数。
    :returns: 包含 `node_id`、`layer`、`title`、`doc_path` 的字典列表。
    """
    prov_path = skill_dir / "references" / "provenance.json"
    if not prov_path.exists():
        return []
    try:
        raw = read_json(prov_path)
    except Exception:
        return []
    nodes = raw.get("nodes")
    if not isinstance(nodes, dict):
        return []
    ranked = sorted(
        nodes.items(),
        key=lambda kv: (-int(kv[1].get("updated_step", 0)), str(kv[0])),
    )
    out: list[dict[str, str]] = []
    for nid, info in ranked[: max(0, limit)]:
        if not isinstance(info, dict):
            continue
        out.append({
            "node_id": str(nid),
            "layer": str(info.get("layer", "")),
            "title": str(info.get("title", nid)),
            "doc_path": str(info.get("doc_path", "SKILL.md")),
        })
    return out


def find_changed_rule_ids(parent_dir: Path | None, candidate_dir: Path) -> set[str]:
    """比对父代与候选版本的 `provenance.json`，返回本步新增、更新或删除的规则节点 ID 集合。

    :param parent_dir: 父代 `skill/` 目录（首步为空）。
    :param candidate_dir: 候选 `skill/` 目录。
    :returns: 发生变化的规则节点 ID 集合（供 B2 精准反查受影响历史老题）。
    """
    def _load_nodes(root: Path | None) -> dict[str, dict[str, Any]]:
        if root is None:
            return {}
        p = root / "references" / "provenance.json"
        if not p.exists():
            return {}
        try:
            raw = read_json(p)
            nodes = raw.get("nodes")
            return dict(nodes) if isinstance(nodes, dict) else {}
        except Exception:
            return {}

    prev_nodes = _load_nodes(parent_dir)
    curr_nodes = _load_nodes(candidate_dir)
    changed: set[str] = set()
    for nid in set(prev_nodes.keys()) | set(curr_nodes.keys()):
        if prev_nodes.get(nid) != curr_nodes.get(nid):
            changed.add(nid)
    return changed


def measure_skill_markdown_chars(skill_dir: Path) -> int:
    """统计数字人知识目录内全部业务 Markdown 文件的正文总字符数（供整理触发与帕累托紧凑度评估）。

    :param skill_dir: 数字人 `skill/` 目录。
    :returns: Markdown 总字符数。
    """
    if not skill_dir.exists():
        return 0
    total = 0
    for md_file in sorted(skill_dir.rglob("*.md")):
        try:
            total += len(md_file.read_text(encoding="utf-8"))
        except OSError:
            continue
    return total


def scan_skill_health_hints(
    skill_dir: Path,
    *,
    fat_rule_chars_warning: int = 700,
    fat_rule_subclauses_warning: int = 3,
    workflow_max_rules_warning: int = 12,
    workflow_max_chars_warning: int = 8500,
    skill_md_chars_warning: int = 4500,
    timeline_window_chars_warning: int = 900,
) -> dict[str, Any]:
    """扫描数字人知识树 L1/L2/L3 三层软粒度健康指标，输出胖规则、超长开放时间窗与超载子流程提示（仅提示不报错）。

    :param skill_dir: 数字人 `skill/` 或工作区根目录。
    :param fat_rule_chars_warning: L3 单条规则正文字数软预警阈值（默认 700 字）。
    :param fat_rule_subclauses_warning: L3 单条规则内含 `【局部...】` 子段落条数软预警阈值（默认 3 条）。
    :param workflow_max_rules_warning: L2 非时间窗子文件规则条数软预警阈值（默认 12 条）。
    :param workflow_max_chars_warning: L2 非时间窗子文件正文字数软预警阈值（默认 8500 字）。
    :param skill_md_chars_warning: L1 入口 `SKILL.md` 字数软预警阈值（默认 4500 字）。
    :param timeline_window_chars_warning: 时间窗文件单条 `R-MKT-*` 软预警字数阈值（默认 900 字）。
    :returns: 包含 `total_markdown_chars`、`skill_md_chars`、`fat_rules`、`fat_timeline_windows` 与 `oversized_workflows` 的软体检字典。
    """
    if not skill_dir.exists():
        return {
            "total_markdown_chars": 0,
            "skill_md_chars": 0,
            "skill_md_warning": False,
            "workflow_file_count": 0,
            "fat_rules": [],
            "fat_timeline_windows": [],
            "oversized_workflows": [],
        }

    total_chars = 0
    skill_md_chars = 0
    workflow_file_count = 0
    fat_rules: list[dict[str, Any]] = []
    fat_timeline_windows: list[dict[str, Any]] = []
    oversized_workflows: list[dict[str, Any]] = []
    heading_rule_re = re.compile(
        r"^\s*#{1,6}\s+(?:[0-9一二三四五六七八九十]+[\.\、]\s*)?`?\[?(R-[A-Z0-9]+(?:-[A-Z0-9]+)+)\]?`?\s*([^\r\n#]*)",
    )
    bullet_rule_re = re.compile(
        r"^\s*[-*]\s+\*\*`?\[?(R-[A-Z0-9]+(?:-[A-Z0-9]+)+)\]?`?\s*([^\*\r\n]*)\*\*",
    )
    wf_id_re = re.compile(r"\[(W-[A-Z0-9-]+)\]")
    subclause_re = re.compile(r"【局部[^】]*】")
    mermaid_node_re = re.compile(r'\b[A-Za-z0-9_]+(?:\["[^"]+"\]|\{"[^"]+"\})')

    for md_file in sorted(skill_dir.rglob("*.md")):
        try:
            text = md_file.read_text(encoding="utf-8")
        except OSError:
            continue
        rel_path = md_file.relative_to(skill_dir).as_posix()
        chars = len(text)
        total_chars += chars

        if rel_path == "SKILL.md":
            skill_md_chars = chars
            continue

        workflow_file_count += 1
        is_timeline = "市场阶段" in rel_path or "周期环境" in rel_path or "时间窗" in rel_path
        lines = text.splitlines()
        rule_blocks: list[tuple[str, str, str]] = []
        cur_id: str | None = None
        cur_title = ""
        cur_lines: list[str] = []

        for line in lines:
            m_rule = heading_rule_re.match(line) or bullet_rule_re.match(line)
            if m_rule is not None:
                if cur_id is not None:
                    rule_blocks.append((cur_id, cur_title, "\n".join(cur_lines)))
                cur_id = m_rule.group(1)
                cur_title = _clean_extracted_title(m_rule.group(2) or "")
                cur_lines = [line]
            elif cur_id is not None:
                if line.lstrip().startswith("#") or line.lstrip().startswith("```"):
                    rule_blocks.append((cur_id, cur_title, "\n".join(cur_lines)))
                    cur_id = None
                    cur_title = ""
                    cur_lines = []
                else:
                    cur_lines.append(line)
        if cur_id is not None:
            rule_blocks.append((cur_id, cur_title, "\n".join(cur_lines)))

        for rid, rtitle, block_text in rule_blocks:
            b_chars = len(block_text.strip())
            sub_cnt = len(subclause_re.findall(block_text))
            if is_timeline:
                if b_chars > timeline_window_chars_warning:
                    fat_timeline_windows.append({
                        "node_id": rid,
                        "title": rtitle,
                        "doc_path": rel_path,
                        "chars": b_chars,
                        "reason": (
                            f"时间窗单条 {b_chars} 字 > {timeline_window_chars_warning}，"
                            "建议闭合旧窗口并仅保留精炼当期生效快照"
                        ),
                    })
            elif b_chars > fat_rule_chars_warning or sub_cnt >= fat_rule_subclauses_warning:
                reasons: list[str] = []
                if b_chars > fat_rule_chars_warning:
                    reasons.append(f"字数 {b_chars} > {fat_rule_chars_warning}")
                if sub_cnt >= fat_rule_subclauses_warning:
                    reasons.append(f"局部例外/子段 {sub_cnt} >= {fat_rule_subclauses_warning}")
                fat_rules.append({
                    "node_id": rid,
                    "title": rtitle,
                    "doc_path": rel_path,
                    "chars": b_chars,
                    "subclause_count": sub_cnt,
                    "reason": "，".join(reasons),
                })

        wf_ids = sorted(set(wf_id_re.findall(text)))
        mermaid_blocks = _MERMAID_FLOW_BLOCK_RE.findall(text)
        mermaid_nodes = sum(len(mermaid_node_re.findall(mb)) for mb in mermaid_blocks)
        rule_cnt = len(rule_blocks)
        wf_reasons: list[str] = []
        if is_timeline:
            if chars > max(10000, workflow_max_chars_warning):
                wf_reasons.append(f"时间窗文件 {chars} 字建议按时间区间分卷")
        else:
            if rule_cnt > workflow_max_rules_warning:
                wf_reasons.append(f"规则数 {rule_cnt} > {workflow_max_rules_warning}")
            if chars > workflow_max_chars_warning:
                wf_reasons.append(f"字数 {chars} > {workflow_max_chars_warning}")
            if mermaid_nodes > 15:
                wf_reasons.append(f"流程图节点 {mermaid_nodes} > 15")
        if wf_reasons:
            oversized_workflows.append({
                "doc_path": rel_path,
                "workflow_ids": wf_ids,
                "rule_count": rule_cnt,
                "chars": chars,
                "mermaid_nodes": mermaid_nodes,
                "is_timeline": is_timeline,
                "reason": "，".join(wf_reasons),
            })

    fat_rules.sort(key=lambda x: (-int(x["chars"]), str(x["node_id"])))
    fat_timeline_windows.sort(key=lambda x: (-int(x["chars"]), str(x["node_id"])))
    oversized_workflows.sort(key=lambda x: (-int(x["chars"]), str(x["doc_path"])))
    return {
        "total_markdown_chars": total_chars,
        "skill_md_chars": skill_md_chars,
        "skill_md_warning": skill_md_chars > skill_md_chars_warning,
        "workflow_file_count": workflow_file_count,
        "fat_rules": fat_rules,
        "fat_timeline_windows": fat_timeline_windows,
        "oversized_workflows": oversized_workflows,
    }
