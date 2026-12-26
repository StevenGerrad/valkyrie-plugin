"""实现数字人 Skill 内 `references/provenance.json` 多层知识血缘图的免加载增量合并与确定性校验。"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from agent.common.errors import SubmissionValidationError
from agent.training.entity.generation_entity import (
    ProvenanceNodeLayer,
    ProvenancePatchEntity,
)
from core.file import contained_path, read_json, save

_NODE_ID_STR_RE = r"(?:F|W|R)-[A-Z0-9]+(?:-[A-Z0-9]+)+"
_NODE_ID_FULL_RE = re.compile(rf"^{_NODE_ID_STR_RE}$")
_BRACKET_NODE_RE = re.compile(rf"\[({_NODE_ID_STR_RE})\]")
_HEADING_OR_BULLET_DEF_RE = re.compile(
    rf"^(?:\s*#{{1,6}}\s+.*?\[({_NODE_ID_STR_RE})\]|\s*[-*]\s+\*\*\[({_NODE_ID_STR_RE})\])",
    re.MULTILINE,
)
_INLINE_MEDIA_PROVENANCE_RE = re.compile(r"\[(?:bilibili|youtube|podcast):[^\]]+\]", re.IGNORECASE)
_MERMAID_FLOW_BLOCK_RE = re.compile(
    r"```mermaid\s+(?:flowchart|graph)\s+(?:TD|TB|LR|RL|BT)\b[\s\S]*?```",
)


def _scan_markdown_knowledge_tree(workspace_dir: Path) -> tuple[set[str], dict[str, str]]:
    """扫描 `workspace/` 下全部 Markdown 知识文件，核验无行内溯源污染并定位每个节点的归属文件路径。

    :param workspace_dir: 当前步 `B1` 草稿沙箱根目录。
    :returns: `(全部活跃节点 ID 集合, 节点 ID -> 相对 workspace 的定义文件路径)`。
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

    for mf in md_files:
        rel_path = mf.relative_to(workspace_dir).as_posix()
        text = mf.read_text(encoding="utf-8")
        inline_match = _INLINE_MEDIA_PROVENANCE_RE.search(text)
        if inline_match is not None:
            raise SubmissionValidationError(
                f"文件 {rel_path} 中检测到禁止内联写入的底层溯源串 {inline_match.group(0)}；"
                "请保持业务 Markdown 纯净无哈希，并通过 commit_candidate_generation 的 provenance_patch 登记至 references/provenance.json",
            )

        for m_def in _HEADING_OR_BULLET_DEF_RE.finditer(text):
            nid = m_def.group(1) or m_def.group(2)
            if nid:
                explicit_defs.setdefault(nid, []).append(rel_path)

        for m_any in _BRACKET_NODE_RE.finditer(text):
            nid = m_any.group(1)
            all_mentioned.setdefault(nid, []).append(rel_path)

    active_ids = set(all_mentioned.keys())
    resolved_paths: dict[str, str] = {}
    for nid in active_ids:
        defs = explicit_defs.get(nid, [])
        mentions = all_mentioned[nid]
        if nid.startswith("F-") and "SKILL.md" in mentions:
            resolved_paths[nid] = "SKILL.md"
        elif defs:
            non_root_defs = [p for p in defs if p != "SKILL.md"]
            resolved_paths[nid] = non_root_defs[0] if non_root_defs else defs[0]
        else:
            non_root_mentions = [p for p in mentions if p != "SKILL.md"]
            resolved_paths[nid] = (
                non_root_mentions[0] if non_root_mentions else mentions[0]
            )
    return active_ids, resolved_paths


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
        out.append({"ref": key[0], "t": key[1], "date": key[2]})
    return out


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


def apply_and_validate_workspace_provenance(
    workspace_dir: Path,
    *,
    generation_id: str,
    step: int,
    patch: ProvenancePatchEntity | None,
) -> None:
    """将本步增量溯源补丁自动合入 `workspace/references/provenance.json` 并执行双向一致性与多层血缘核验。

    当工作区不存在 `references/provenance.json` 且未传入 `patch` 时直接放行，以兼容 `v0.0.1~v0.0.3` 旧实验。

    :param workspace_dir: 当前步 `B1` 草稿沙箱目录路径。
    :param generation_id: 待封存的候选数字人版本号（如 `v0001`）。
    :param step: 当前 1 基训练步号。
    :param patch: 训练子代理提交的增量溯源变更包；未改溯源图时可为空。
    :raises SubmissionValidationError: 节点命名非法、漏登记溯源、未声明隐式删节点、存在行内哈希或血缘断链/成环。
    """
    prov_path = contained_path(workspace_dir, "references", "provenance.json")
    if not prov_path.exists() and patch is None:
        return

    active_md_ids, resolved_doc_paths = _scan_markdown_knowledge_tree(workspace_dir)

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

    nodes: dict[str, dict[str, Any]] = {
        str(k): dict(v) for k, v in raw_doc["nodes"].items() if isinstance(v, dict)
    }

    if patch is not None:
        # 1. 执行节点合并继承：将旧节点的历史视频出处无损过户给目标节点，并自动转发上游 derived_from 引用
        redirect_map: dict[str, str] = {}
        for m_op in patch.merges:
            tid = m_op.target_id.strip()
            if not _NODE_ID_FULL_RE.fullmatch(tid):
                raise SubmissionValidationError(f"非法的合并目标节点 ID 格式：{tid}")
            inherited_sources: list[dict[str, str]] = []
            if tid in nodes:
                inherited_sources.extend(nodes[tid].get("sources", []))
            for src_id in m_op.merged_from_ids:
                sid = src_id.strip()
                if sid == tid:
                    raise SubmissionValidationError(f"合并操作的源节点与目标节点不能相同：{tid}")
                if sid not in nodes:
                    raise SubmissionValidationError(
                        f"合并操作引用的历史源节点在 provenance.json 中不存在：{sid}",
                    )
                inherited_sources.extend(nodes[sid].get("sources", []))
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
                    "title": tid,
                    "doc_path": resolved_doc_paths.get(tid, "SKILL.md"),
                    "derived_from": [],
                    "sources": [],
                    "updated_step": step,
                }
            target_entry["sources"] = _dedup_sources(inherited_sources)
            target_entry["updated_step"] = step
            nodes[tid] = target_entry

        if redirect_map:
            for entry in nodes.values():
                old_deps = entry.get("derived_from", [])
                if old_deps:
                    rewritten: list[str] = []
                    for dep in old_deps:
                        mapped = redirect_map.get(dep, dep)
                        if mapped != entry.get("node_id") and mapped not in rewritten:
                            rewritten.append(mapped)
                    entry["derived_from"] = rewritten

        # 2. 执行显式淘汰删除
        for del_id in patch.deleted_node_ids:
            did = del_id.strip()
            nodes.pop(did, None)

        # 3. 执行新增与局部更新（保留未改动字段与既有历史视频锚点）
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
                up.title.strip()
                if up.title is not None and up.title.strip()
                else (str(existing["title"]) if existing is not None and existing.get("title") else "")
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
            added_sources = [
                {
                    "ref": s.ref.strip(),
                    "t": s.locator.strip(),
                    "date": s.published_date.strip(),
                }
                for s in up.new_sources
            ]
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

    # 4. 双向对齐校验：确保 Markdown 中的活跃节点与 provenance.json 1:1 严格一致
    missing_in_prov = sorted(active_md_ids - set(nodes.keys()))
    if missing_in_prov:
        raise SubmissionValidationError(
            f"以下在 Markdown 中出现的知识节点尚未在 references/provenance.json 中登记溯源：{missing_in_prov}；"
            "请在 commit_candidate_generation 的 provenance_patch.upserts 中补齐其来源或下级派生关系",
        )

    vanished_from_md = sorted(set(nodes.keys()) - active_md_ids)
    if vanished_from_md:
        raise SubmissionValidationError(
            f"以下历史知识节点已从 Markdown 正文中移除，但未在 provenance_patch 的 merges 或 deleted_node_ids 中显式声明：{vanished_from_md}",
        )

    if not nodes:
        raise SubmissionValidationError(
            "数字人知识库至少须包含一个登记了血缘溯源的知识节点（[F-*] / [W-*] / [R-*]）",
        )

    # 5. 自动同步最新中文文件路径（支持 B1 自由重组 references/ 中文子目录而无需手动刷路径）并验证多层 DAG
    ordered_nodes: dict[str, dict[str, Any]] = {}
    for nid in sorted(nodes.keys()):
        item = nodes[nid]
        item["doc_path"] = resolved_doc_paths[nid]
        ordered_nodes[nid] = {
            "layer": item["layer"],
            "title": item["title"],
            "doc_path": item["doc_path"],
            "derived_from": list(item.get("derived_from", [])),
            "sources": _dedup_sources(list(item.get("sources", []))),
            "updated_step": int(item.get("updated_step", step)),
        }

    _validate_provenance_dag(ordered_nodes)

    save(
        prov_path,
        {
            "schema_version": 1,
            "generation_id": generation_id,
            "nodes": ordered_nodes,
        },
    )
