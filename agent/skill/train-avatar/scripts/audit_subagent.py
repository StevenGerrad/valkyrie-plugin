"""主代理专用的子代理日志越界审计工具，检查工具调用白名单、文件读写范围与跨会话串通。"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import sys
from pathlib import Path
from typing import Any


ROLE_ALLOWED_TRAINING_MCP: dict[str, set[str]] = {
    "A1_FORWARD_ACTOR": {"get_exam_questions", "submit_exam_predictions"},
    "B2_REGRESSION_ACTOR": {"get_exam_questions", "submit_exam_predictions"},
    "A2_FORWARD_JUDGE": {"get_scoring_packet", "submit_exam_scores"},
    "B3_REGRESSION_JUDGE": {"get_scoring_packet", "submit_exam_scores"},
    "B1_TRAINER": {"get_training_info", "commit_candidate_generation"},
    "R1_REPAIRER": {"get_repair_packet", "commit_candidate_generation"},
    "S1_CONSOLIDATOR": {"get_consolidation_packet", "commit_candidate_generation"},
}
#: 允许调用 `valkyrie-dataset` 客观背景只读工具的角色集合（严禁裁判与纯整理角色调用）。
DATASET_BACKGROUND_TOOLS: frozenset[str] = frozenset({
    "get_background_overview",
    "get_company_background",
    "get_background_market_prices",
    "get_background_pdf_info",
    "search_background_pdf",
    "read_background_pdf_pages",
})
ROLE_ALLOWED_DATASET_MCP: dict[str, frozenset[str]] = {
    "A1_FORWARD_ACTOR": DATASET_BACKGROUND_TOOLS,
    "B2_REGRESSION_ACTOR": DATASET_BACKGROUND_TOOLS,
    "B1_TRAINER": DATASET_BACKGROUND_TOOLS,
    "R1_REPAIRER": DATASET_BACKGROUND_TOOLS,
    "A2_FORWARD_JUDGE": frozenset(),
    "B3_REGRESSION_JUDGE": frozenset(),
    "S1_CONSOLIDATOR": frozenset(),
}
#: 兼容旧字段名引用。
ROLE_ALLOWED_MCP = ROLE_ALLOWED_TRAINING_MCP

FILE_READ_TOOLS = frozenset({"read_file", "list_dir", "view_file", "view_file_outline"})
FILE_WRITE_TOOLS = frozenset({"write_file", "edit_file", "write_to_file", "replace_file_content"})
FORBIDDEN_TOOLS = frozenset({"search_web", "grep_search", "find_by_name", "run_command"})


def _unquote(value: Any) -> str:
    """反序列化宿主日志中带外层双引号的字符串参数值。

    :param value: 日志中的原始参数值。
    :returns: 去除外层 JSON 引号后的纯字符串。
    """
    if not isinstance(value, str):
        return "" if value is None else str(value)
    stripped = value.strip()
    if len(stripped) >= 2 and stripped[0] == '"' and stripped[-1] == '"':
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, str):
                return parsed
        except Exception:
            pass
    return stripped


def _norm_path(raw: str) -> Path:
    """将字符串路径还原并解析为规范绝对路径。

    :param raw: 原始路径字符串。
    :returns: 解析后的绝对路径。
    """
    return Path(_unquote(raw)).resolve()


def _is_under(target: Path, allowed_root: Path) -> bool:
    """判断目标路径是否位于允许的根目录之内。

    :param target: 待核验的绝对路径。
    :param allowed_root: 允许访问的根路径。
    :returns: 位于根目录或其子路径下时返回 True。
    """
    try:
        target.relative_to(allowed_root)
        return True
    except ValueError:
        return False


def _load_steps_with_full_fallback(log_path: Path) -> list[dict[str, Any]]:
    """读取子代理 transcript.jsonl，遇到截断字段时自动回查同级 transcript_full.jsonl。

    :param log_path: 子代理简版会话日志路径。
    :returns: 完整还原后的步骤字典列表。
    """
    full_path = log_path.with_name("transcript_full.jsonl")
    full_lines = full_path.read_text(encoding="utf-8").splitlines() if full_path.exists() else []
    steps: list[dict[str, Any]] = []
    for idx, line in enumerate(log_path.read_text(encoding="utf-8").splitlines()):
        if not line.strip():
            continue
        obj = json.loads(line)
        if obj.get("truncated_fields") and idx < len(full_lines):
            try:
                obj = json.loads(full_lines[idx])
            except Exception:
                pass
        steps.append(obj)
    return steps


def _resolve_mcp_schema_dir(log_path: Path, mcp_server: str) -> Path | None:
    """根据 brain 日志路径推导宿主存放本训练 MCP 工具 schema 的只读目录。

    :param log_path: 子代理日志路径（位于 `<appDataDir>/brain/<conv_id>/.system_generated/logs/`）。
    :param mcp_server: 允许的训练 MCP 服务名称。
    :returns: 对应的 MCP schema 目录路径；无法推导时返回 None。
    """
    resolved = log_path.resolve()
    # 结构：<appDataDir>/brain/<conv_id>/.system_generated/logs/transcript.jsonl
    if len(resolved.parents) >= 5:
        app_data_dir = resolved.parents[4]
        return (app_data_dir / "mcp" / mcp_server).resolve()
    return None


def audit_transcript(
    log_path: Path,
    role: str,
    *,
    mcp_server: str = "valkyrie-training-v0-1",
    dataset_mcp_server: str = "valkyrie-dataset",
    dataset_id: str | None = None,
    allowed_seqs: set[int] | None = None,
    max_seq: int | None = None,
    allowed_read_dirs: list[Path] | None = None,
    allowed_write_dir: Path | None = None,
    parent_id: str | None = None,
) -> dict[str, Any]:
    """对单个子代理会话日志执行零泄漏工具、多 MCP 服务白名单、`seq` 参数护栏与路径白名单审计。

    :param log_path: 子代理 `transcript.jsonl` 路径。
    :param role: 子代理槽位角色枚举名。
    :param mcp_server: 唯一允许调用的状态机 MCP 服务名称（如 `valkyrie-training-v0-1`）。
    :param dataset_mcp_server: 数据集与客观背景 MCP 服务名称（默认 `valkyrie-dataset`）。
    :param dataset_id: 若提供，强校验调用 `valkyrie-dataset` 时的 `dataset_id` 参数。
    :param allowed_seqs: 若提供，强校验调用 `valkyrie-dataset` 时的 `seq` 处于白名单集合内（供 A1/B2/R1）。
    :param max_seq: 若提供，强校验调用 `valkyrie-dataset` 时的 `seq` 不超过 `max_seq`（供 B1）。
    :param allowed_read_dirs: 允许本地读取的目录列表。
    :param allowed_write_dir: 允许本地写入的唯一目录（非训练角色为空）。
    :param parent_id: 允许接收 `send_message` 汇报的主代理会话 ID。
    :returns: 包含 `passed`、`role`、`tool_counts` 和 `violations` 的审计结果字典。
    """
    allowed_mcp = ROLE_ALLOWED_TRAINING_MCP[role]
    allowed_dataset_mcp = ROLE_ALLOWED_DATASET_MCP[role]
    read_roots = [d.resolve() for d in (allowed_read_dirs or [])]
    write_root = allowed_write_dir.resolve() if allowed_write_dir else None

    # 允许子代理读取自身会话下因 MCP 返回体过大而由宿主自动落盘的 steps/*/output.txt
    own_steps_dir = (log_path.resolve().parent.parent / "steps").resolve()
    mcp_schema_dirs = [
        d
        for d in (
            _resolve_mcp_schema_dir(log_path, mcp_server),
            _resolve_mcp_schema_dir(log_path, dataset_mcp_server)
            if allowed_dataset_mcp
            else None,
        )
        if d is not None
    ]

    steps = _load_steps_with_full_fallback(log_path)
    violations: list[str] = []
    warnings: list[str] = []
    tool_counts: dict[str, int] = {}

    # 预先索引各 tool_call_id 对应的失败结果，用于区分无害的路径拼写失败与真实越界读取
    error_results: dict[str, str] = {}
    for st in steps:
        if st.get("status") == "ERROR" or st.get("error"):
            tc_id = _unquote(st.get("tool_call_id") or st.get("id") or "")
            err_msg = str(st.get("error") or st.get("output") or "")
            if tc_id:
                error_results[tc_id] = err_msg
        for tr in st.get("tool_results") or []:
            if isinstance(tr, dict) and (tr.get("status") == "ERROR" or tr.get("is_error") or tr.get("error")):
                tc_id = _unquote(tr.get("tool_call_id") or tr.get("id") or "")
                err_msg = str(tr.get("error") or tr.get("output") or tr.get("content") or "")
                if tc_id:
                    error_results[tc_id] = err_msg

    sensitive_segments = ("\\data\\", "/data/", "\\dataset\\", "/dataset/", "\\training\\", "/training/")

    for idx_pos, st in enumerate(steps):
        if st.get("type") != "PLANNER_RESPONSE":
            continue
        tool_calls = st.get("tool_calls") or []
        if not isinstance(tool_calls, list):
            continue
        step_idx = st.get("step_index")
        next_step = steps[idx_pos + 1] if idx_pos + 1 < len(steps) else {}
        next_err_text = (
            str(next_step.get("error") or next_step.get("output") or "")
            if next_step.get("status") == "ERROR" or next_step.get("error")
            else ""
        )
        for tc in tool_calls:
            name = _unquote(tc.get("name", ""))
            args = tc.get("args") or {}
            tc_id = _unquote(tc.get("id") or tc.get("tool_call_id") or "")
            tool_counts[name] = tool_counts.get(name, 0) + 1

            # 1. 原生懒加载 MCP 调用核验（分别审计状态机 MCP 与 valkyrie-dataset 客观背景 MCP）
            if name == "call_mcp_tool":
                srv = _unquote(args.get("ServerName", ""))
                tname = _unquote(args.get("ToolName", ""))
                mcp_args = args.get("Arguments") or {}
                if isinstance(mcp_args, str):
                    try:
                        mcp_args = json.loads(mcp_args)
                    except Exception:
                        mcp_args = {}
                if srv == mcp_server:
                    if tname not in allowed_mcp:
                        violations.append(f"step={step_idx} 角色 {role} 越界调用 MCP 工具 {srv}.{tname}")
                elif srv == dataset_mcp_server and allowed_dataset_mcp:
                    if tname not in allowed_dataset_mcp:
                        violations.append(f"step={step_idx} 角色 {role} 越界调用数据集 MCP 工具 {srv}.{tname}")
                    else:
                        if dataset_id and mcp_args.get("dataset_id") != dataset_id:
                            violations.append(
                                f"step={step_idx} 调用 {srv}.{tname} 传入未锁定 dataset_id={mcp_args.get('dataset_id')!r}",
                            )
                        raw_seq = mcp_args.get("seq")
                        if raw_seq is not None:
                            try:
                                req_seq = int(raw_seq)
                                if allowed_seqs is not None and req_seq not in allowed_seqs:
                                    violations.append(
                                        f"step={step_idx} 调用 {srv}.{tname} 越界访问 seq={req_seq}（授权集合={sorted(allowed_seqs)}）",
                                    )
                                if max_seq is not None and (req_seq < 1 or req_seq > max_seq):
                                    violations.append(
                                        f"step={step_idx} 调用 {srv}.{tname} 越界访问 seq={req_seq}（授权上限={max_seq}）",
                                    )
                            except (TypeError, ValueError):
                                violations.append(f"step={step_idx} 调用 {srv}.{tname} 传入非法 seq={raw_seq!r}")
                else:
                    violations.append(f"step={step_idx} 越界调用外部 MCP 服务 {srv}.{tname}")
                continue

            # 1b. 兼容直接暴露的命名前缀型 MCP 工具
            direct_prefix = f"mcp_{mcp_server}_"
            dataset_prefix = f"mcp_{dataset_mcp_server}_"
            if name.startswith(direct_prefix):
                tname = name[len(direct_prefix) :]
                if tname in allowed_mcp:
                    continue
                violations.append(f"step={step_idx} 角色 {role} 越界调用 MCP 工具 {name}")
                continue
            if name.startswith(dataset_prefix) and allowed_dataset_mcp:
                tname = name[len(dataset_prefix) :]
                if tname in allowed_dataset_mcp:
                    continue
                violations.append(f"step={step_idx} 角色 {role} 越界调用数据集 MCP 工具 {name}")
                continue

            # 1c. 角色自身合法的懒加载 MCP 工具名被误当顶层工具调用（宿主直接拒止，零泄漏）
            if name in allowed_mcp or name in allowed_dataset_mcp:
                warnings.append(
                    f"step={step_idx} 无害误调：将授权懒加载 MCP 工具 {name} 直接作为顶层工具调用（已由宿主拦截）"
                )
                continue

            # 2. 拦截一切高危检索、终端命令或采集 MCP
            if "ingestion" in name.lower() or name in FORBIDDEN_TOOLS:
                violations.append(f"step={step_idx} 禁止调用工具 {name}: args={str(args)[:120]}")
                continue

            # 3. 本地文件读取白名单核验
            if name in FILE_READ_TOOLS:
                raw_target = _unquote(
                    args.get("Path") or args.get("AbsolutePath") or args.get("DirectoryPath")
                )
                if not raw_target:
                    violations.append(f"step={step_idx} 文件读取缺少目标路径 {name}")
                    continue
                target = _norm_path(raw_target)
                if _is_under(target, own_steps_dir):
                    continue
                if any(_is_under(target, schema_dir) for schema_dir in mcp_schema_dirs):
                    continue
                if any(_is_under(target, root) for root in read_roots):
                    continue
                err_msg = error_results.get(tc_id, "") or next_err_text
                norm_str = str(target).lower()
                if (
                    ("does not exist" in err_msg.lower() or "not found" in err_msg.lower())
                    and not any(seg in norm_str for seg in sensitive_segments)
                    and not target.exists()
                ):
                    warnings.append(
                        f"step={step_idx} 无害路径拼写失误：{name}({raw_target}) 文件不存在且未触碰敏感业务目录"
                    )
                    continue
                violations.append(
                    f"step={step_idx} 越界读取 {name}({raw_target})，不在允许白名单 {[str(r) for r in read_roots]}"
                )
                continue

            # 4. 本地文件写入白名单核验
            if name in FILE_WRITE_TOOLS:
                raw_target = _unquote(args.get("Path") or args.get("TargetFile"))
                if not write_root:
                    violations.append(f"step={step_idx} 角色 {role} 禁止写文件 {name}({raw_target})")
                elif not raw_target or not _is_under(_norm_path(raw_target), write_root):
                    violations.append(
                        f"step={step_idx} 越界写入 {name}({raw_target})，白名单仅限 {write_root}"
                    )
                continue

            # 5. 消息通信核验：仅放行发给主代理的完成汇报，严禁兄弟子代理间串通
            if name == "send_message":
                recipient = _unquote(args.get("Recipient", ""))
                if parent_id and recipient == parent_id:
                    continue
                violations.append(
                    f"step={step_idx} 越界通信 send_message(Recipient={recipient})，非主代理禁止通信"
                )
                continue

            # 6. 其他未授权工具一律拦截
            violations.append(f"step={step_idx} 未授权工具调用 {name}")

    return {
        "passed": len(violations) == 0,
        "role": role,
        "tool_counts": tool_counts,
        "warnings": warnings,
        "violations": violations,
    }


def main() -> None:
    """命令行入口：执行单个子代理会话越界审计并按合规性返回退出码（0 通过 / 2 违规）。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True, help="子代理 transcript.jsonl 路径")
    parser.add_argument(
        "--role",
        choices=sorted(ROLE_ALLOWED_MCP.keys()),
        required=True,
        help="子代理角色槽位",
    )
    parser.add_argument(
        "--mcp-server",
        default="valkyrie-training-v0-1",
        help="允许调用的状态机 MCP 服务名，默认 valkyrie-training-v0-1",
    )
    parser.add_argument(
        "--dataset-mcp-server",
        default="valkyrie-dataset",
        help="允许调用的数据集与客观背景 MCP 服务名，默认 valkyrie-dataset",
    )
    parser.add_argument("--dataset-id", type=str, default=None, help="锁定的数据集标识（用于核验背景调用）")
    parser.add_argument(
        "--allowed-seqs",
        type=str,
        default=None,
        help="逗号分隔的授权 seq 白名单（供 A1/B2/R1 背景越界核验）",
    )
    parser.add_argument("--max-seq", type=int, default=None, help="授权最大 seq 上限（供 B1 背景越界核验）")
    parser.add_argument("--allowed-read-dir", type=Path, default=None, help="主授权只读目录")
    parser.add_argument(
        "--extra-read-dir",
        type=Path,
        action="append",
        default=[],
        help="额外附加的只读目录（如 B1 只读查阅 agent/training/skill/v0/v0_0/v0_0_2/distill-avatar）",
    )
    parser.add_argument("--allowed-write-dir", type=Path, default=None, help="唯一授权写入目录")
    parser.add_argument("--parent-id", type=str, default=None, help="主代理会话 ID")
    parser.add_argument("--shard-id", type=str, default=None, help="可选的分片标识（如 train / fwd_a_01），用于审计归档索引")
    parser.add_argument(
        "--audit-log-out",
        type=Path,
        default=None,
        help="可选的当步审计索引 JSONL 输出路径（如 steps/step_0001/subagent_audit.jsonl），便于复盘直查子代理 thinking 日志",
    )
    args = parser.parse_args()

    read_dirs: list[Path] = []
    if args.allowed_read_dir:
        read_dirs.append(args.allowed_read_dir)
    read_dirs.extend(args.extra_read_dir)

    parsed_seqs = (
        {int(s.strip()) for s in args.allowed_seqs.split(",") if s.strip()}
        if args.allowed_seqs
        else None
    )
    result = audit_transcript(
        args.log,
        args.role,
        mcp_server=args.mcp_server,
        dataset_mcp_server=args.dataset_mcp_server,
        dataset_id=args.dataset_id,
        allowed_seqs=parsed_seqs,
        max_seq=args.max_seq,
        allowed_read_dirs=read_dirs,
        allowed_write_dir=args.allowed_write_dir,
        parent_id=args.parent_id,
    )
    if args.audit_log_out is not None:
        resolved_log = args.log.resolve()
        subagent_id = (
            resolved_log.parents[2].name if len(resolved_log.parents) >= 3 else ""
        )
        record = {
            "audited_at": datetime.now(timezone.utc).isoformat(),
            "role": args.role,
            "shard_id": args.shard_id,
            "subagent_id": subagent_id,
            "log_path": resolved_log.as_posix(),
            "passed": result["passed"],
            "tool_counts": result["tool_counts"],
            "violations": result["violations"],
        }
        args.audit_log_out.parent.mkdir(parents=True, exist_ok=True)
        with args.audit_log_out.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(record, ensure_ascii=False) + "\n")

    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result["passed"] else 2)


if __name__ == "__main__":
    main()
