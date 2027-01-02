"""封装本地 Codex CLI（`codex exec --json`）为 `integration/subagent` 的隔离沙箱子代理后端。"""

from __future__ import annotations

import asyncio
from fnmatch import fnmatch
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
from typing import Any

from core.file import contained_path

from .config_loader import load_subagent_config
from .mcp_bridge import DownstreamMcpBridge
from .models import (
    FsPolicySpec,
    ModelParamsSpec,
    SandboxDenialRecord,
    SubagentRunResult,
    SubagentStatus,
    TokenUsageSummary,
)
from .session_store import SubagentSessionStore, utc_now_iso


def get_codex_registered_models() -> tuple[str, ...]:
    """从外置 `model_profiles.jsonc` 读取本机 Codex CLI 允许调度的子代理模型白名单。"""
    return tuple(load_subagent_config().codex_registered_models)

_CODEX_PATH_RE = re.compile(r"""CODEX_CLI_PATH\s*=\s*['"]([^'"]+)['"]""")
_SAFE_TOML_KEY_RE = re.compile(r"[^a-zA-Z0-9_]")
_ABS_WIN_PATH_RE = re.compile(r"""[A-Za-z]:[/\\][^\s"'`<>|;]+""")
_REL_ESCAPE_RE = re.compile(r"""(?:\.\.[\\/]){1,}[^\s"'`<>|;]*""")


def discover_codex_executable(explicit_path: str | Path | None = None) -> Path:
    """按优先级自动定位本机 `codex.exe` 可执行文件路径。

    由于 WindowsApps 目录存在列举 ACL 限制，优先解析环境变量或 `~/.codex/config.toml` 中的
    `CODEX_CLI_PATH` 精确路径，其次回退查询 `PATH`。

    :param explicit_path: 可选显式传入的可执行文件路径。
    :returns: 已确认存在的 `codex` 可执行文件绝对路径。
    :raises FileNotFoundError: 本机未找到可用的 Codex CLI 可执行文件。
    """
    candidates: list[Path] = []
    if explicit_path is not None:
        candidates.append(Path(explicit_path))
    env_path = os.environ.get("CODEX_CLI_PATH")
    if env_path:
        candidates.append(Path(env_path))

    codex_cfg = Path.home() / ".codex" / "config.toml"
    if codex_cfg.exists():
        try:
            text = codex_cfg.read_text(encoding="utf-8", errors="ignore")
            match = _CODEX_PATH_RE.search(text)
            if match:
                candidates.append(Path(match.group(1)))
        except OSError:
            pass

    which_path = shutil.which("codex")
    if which_path:
        candidates.append(Path(which_path))

    for cand in candidates:
        try:
            if cand.exists() and cand.is_file():
                return cand
        except OSError:
            continue
    raise FileNotFoundError(
        "未在本机找到可用的 Codex CLI（请检查 CODEX_CLI_PATH 或 ~/.codex/config.toml）",
    )


def _toml_quote(value: str) -> str:
    """将字符串编码为安全的 TOML 基础字符串字面量。"""
    return json.dumps(value, ensure_ascii=False)


def _toml_str_list(values: list[str]) -> str:
    """将字符串列表编码为 TOML 字符串数组字面量。"""
    return "[" + ",".join(_toml_quote(v) for v in values) + "]"


def _resolve_sandbox_cwd(workspace_root: Path, fs_policy: FsPolicySpec, temp_empty_dir: Path) -> Path:
    """依据 `fs_policy` 选择 Codex CLI 的 `-C` 隔离工作目录。

    - 若存在 `write_roots`，取首个授权写目录（由外层保证单沙箱单写目录）；
    - 否则若存在 `read_roots`，取首个授权只读目录；
    - 若两者均为空（零文件权限，如独立裁判），使用独立空目录避免暴露工作区根。
    """
    if fs_policy.write_roots:
        target = contained_path(workspace_root, *Path(fs_policy.write_roots[0]).parts)
        target.mkdir(parents=True, exist_ok=True)
        return target
    if fs_policy.read_roots:
        target = contained_path(workspace_root, *Path(fs_policy.read_roots[0]).parts)
        return target
    temp_empty_dir.mkdir(parents=True, exist_ok=True)
    return temp_empty_dir


def _build_mcp_server_overrides(
    workspace_root: Path,
    allowed_mcp_tools: dict[str, list[str]],
    mcp_arg_guards: dict[str, dict[str, Any]] | None = None,
) -> list[str]:
    """将白名单下游 MCP 映射编译为 Codex CLI 的 `-c mcp_servers.<name>.*` 参数列表（含物理边界护栏透传）。"""
    overrides: list[str] = []
    python_posix = Path(sys.executable).resolve().as_posix()
    ws_posix = workspace_root.resolve().as_posix()
    guards_map = mcp_arg_guards or {}

    known_server_args: dict[str, list[str]] = {
        "valkyrie-dataset": ["-B", "-m", "agent.dataset.interaction.mcp.server", "--workspace", ws_posix],
        "valkyrie-training-v0-0": [
            "-B", "-m", "agent.training.interaction.mcp.v0_0_x.server", "--mode", "worker", "--workspace", ws_posix,
        ],
        "valkyrie-training-v0-1": [
            "-B", "-m", "agent.training.interaction.mcp.v0_1_x.server", "--mode", "worker", "--workspace", ws_posix,
        ],
        "valkyrie-training-v0-2": [
            "-B", "-m", "agent.training.interaction.mcp.v0_2_x.server", "--mode", "worker", "--workspace", ws_posix,
        ],
        "valkyrie-scenario": ["-B", "-m", "scenario.knowledge.interaction.mcp.server", "--workspace", ws_posix],
    }

    for server_name, tool_list in allowed_mcp_tools.items():
        norm_name = server_name.strip().lower()
        base_args = known_server_args.get(norm_name)
        if base_args is None:
            raise ValueError(f"Codex CLI 后端暂不支持动态挂载未登记 MCP：{server_name}")
        server_args = list(base_args)
        safe_key = _SAFE_TOML_KEY_RE.sub("_", norm_name)

        # 将 valkyrie-dataset 的会话级物理时间锁护栏下沉为子进程启动 CLI 硬开关，实现调用前物理拦截
        if norm_name == "valkyrie-dataset":
            ds_guards = guards_map.get("valkyrie-dataset") or guards_map.get(safe_key) or {}
            locked = ds_guards.get("locked_args") or {}
            if isinstance(locked, dict):
                if locked.get("avatar_id") is not None:
                    server_args.extend(["--avatar-id", str(int(locked["avatar_id"]))])
                if locked.get("dataset_id") is not None:
                    server_args.extend(["--dataset-id", str(locked["dataset_id"])])
            if ds_guards.get("max_as_of"):
                server_args.extend(["--max-as-of", str(ds_guards["max_as_of"])])

        overrides.extend([
            "-c", f"mcp_servers.{safe_key}.command={_toml_quote(python_posix)}",
            "-c", f"mcp_servers.{safe_key}.args={_toml_str_list(server_args)}",
            "-c", f"mcp_servers.{safe_key}.env.PYTHONPATH={_toml_quote(ws_posix)}",
        ])
        clean_tools = [t.strip() for t in tool_list if t.strip() and t.strip() != "*"]
        if clean_tools:
            overrides.extend([
                "-c", f"mcp_servers.{safe_key}.enabled_tools={_toml_str_list(clean_tools)}",
            ])
            for tool_name in clean_tools:
                overrides.extend([
                    "-c", f'mcp_servers.{safe_key}.tools.{tool_name}.approval_mode="approve"',
                ])
    return overrides


def build_codex_exec_command(
    *,
    codex_exe: Path,
    workspace_root: Path,
    sandbox_cwd: Path,
    model: str,
    effort: str,
    writable: bool,
    allowed_mcp_tools: dict[str, list[str]],
    mcp_arg_guards: dict[str, dict[str, Any]] | None = None,
    resume_thread_id: str | None = None,
) -> list[str]:
    """构造无 Shell 注入风险的 `codex exec`（或 `codex exec resume`）进程参数数组。

    :param codex_exe: `codex.exe` 绝对路径。
    :param workspace_root: 项目工作区根目录。
    :param sandbox_cwd: 授权给 Codex `-C` 的唯一隔离工作目录。
    :param model: Codex 模型标识（如 `gpt-6-sol`、`gpt-6-luna`）。
    :param effort: 思考强度档位（如 `low`、`medium`、`high`）。
    :param writable: True 时使用 `workspace-write`，否则使用 `read-only`。
    :param allowed_mcp_tools: 白名单下游 MCP 及工具列表。
    :param mcp_arg_guards: 可选下游 MCP 参数硬护栏（透传给 `valkyrie-dataset` 实现调用前拦截）。
    :param resume_thread_id: 续聊时传入上次记录的 `thread_id`。
    :returns: 供 `asyncio.create_subprocess_exec` 直接执行的完整参数列表。
    """
    cmd: list[str] = [str(codex_exe), "exec"]
    if resume_thread_id:
        cmd.extend(["resume", resume_thread_id])

    cmd.extend([
        "-m", model,
        "--effort", effort,
    ])
    if writable:
        # --approve-for-me 自带 workspace-write 沙箱（不能与 -s 并存），否则 Codex CLI 会报互斥参数退出码 2
        cmd.extend(["--approve-for-me"])
    else:
        cmd.extend(["-s", "read-only", "--approvals-reviewer", "auto-review"])

    cmd.extend([
        "-C", str(sandbox_cwd),
        "--no-subagents",
        "--no-read-memories",
        "--ephemeral",
        "--skip-git-repo-check",
        "--ignore-user-config",
    ])
    cmd.extend(_build_mcp_server_overrides(workspace_root, allowed_mcp_tools, mcp_arg_guards))
    cmd.extend(["--json", "-"])
    return cmd


def _is_path_allowed(
    candidate: Path,
    *,
    workspace_root: Path,
    allowed_roots: list[Path],
    deny_globs: list[str],
) -> tuple[bool, str]:
    """判断 Codex 事件中出现的目标路径是否越出 `fs_policy` 授权根或命中黑名单通配符。"""
    try:
        resolved = candidate.resolve()
    except OSError:
        resolved = candidate

    try:
        rel_ws = resolved.relative_to(workspace_root).as_posix()
    except ValueError:
        rel_ws = resolved.as_posix()

    for pattern in deny_globs:
        if fnmatch(rel_ws, pattern) or fnmatch(resolved.name, pattern):
            return False, f"命中沙箱黑名单规则 '{pattern}'：{rel_ws}"

    for root in allowed_roots:
        try:
            resolved.relative_to(root)
            return True, ""
        except ValueError:
            continue
    return False, f"目标路径越出授权沙箱目录：{rel_ws}"


def audit_codex_jsonl_events(
    events: list[dict[str, Any]],
    *,
    workspace_root: Path,
    sandbox_cwd: Path,
    fs_policy: FsPolicySpec,
    allowed_mcp_tools: dict[str, list[str]],
    mcp_arg_guards: dict[str, dict[str, Any]],
) -> tuple[str | None, str, TokenUsageSummary, dict[str, int], list[SandboxDenialRecord], int]:
    """解析 Codex `--json` 事件流，汇总对话产出、Token 用量并审计一切越界行为。

    :param events: 解析后的 JSONL 事件字典列表。
    :param workspace_root: 项目工作区根目录。
    :param sandbox_cwd: 本次 Codex 进程绑定的隔离工作目录。
    :param fs_policy: 文件系统沙箱策略。
    :param allowed_mcp_tools: 允许的下游 MCP 工具白名单。
    :param mcp_arg_guards: 下游 MCP 参数硬护栏。
    :returns: `(thread_id, final_output, usage, tool_counts, denials, turns_used)` 六元组。
    """
    thread_id: str | None = None
    last_agent_message = ""
    prompt_tokens = 0
    completion_tokens = 0
    cache_hit_tokens = 0
    turns_used = 0
    tool_counts: dict[str, int] = {}
    denials: list[SandboxDenialRecord] = []

    allowed_roots: list[Path] = []
    for rel in (*fs_policy.read_roots, *fs_policy.write_roots):
        try:
            allowed_roots.append(contained_path(workspace_root, *Path(rel).parts).resolve())
        except ValueError:
            continue
    if not allowed_roots:
        allowed_roots.append(sandbox_cwd.resolve())

    # 展开允许的 MCP 工具集合（同时兼容原工具名与规范化服务前缀）
    allowed_tool_names: set[str] = set()
    allow_all_for_servers: set[str] = set()
    for srv, tools in allowed_mcp_tools.items():
        safe_srv = _SAFE_TOML_KEY_RE.sub("_", srv.strip().lower())
        if "*" in tools or not tools:
            allow_all_for_servers.add(safe_srv)
            allow_all_for_servers.add(srv.strip().lower())
        for t in tools:
            allowed_tool_names.add(t.strip())

    for ev in events:
        ev_type = str(ev.get("type", ""))
        if ev_type == "thread.started":
            tid = ev.get("thread_id")
            if isinstance(tid, str) and tid:
                thread_id = tid
        elif ev_type == "turn.completed":
            turns_used += 1
            usage = ev.get("usage") or {}
            prompt_tokens += int(usage.get("input_tokens", 0) or 0)
            cache_hit_tokens += int(usage.get("cached_input_tokens", 0) or 0)
            completion_tokens += int(usage.get("output_tokens", 0) or 0)
        elif ev_type == "item.completed":
            item = ev.get("item") or {}
            item_type = str(item.get("type", ""))
            if item_type == "agent_message":
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    last_agent_message = text.strip()
            elif item_type == "mcp_tool_call":
                server_name = str(item.get("server", ""))
                tool_name = str(item.get("tool", ""))
                args = item.get("arguments") or {}
                tool_counts[tool_name] = tool_counts.get(tool_name, 0) + 1

                if (
                    tool_name not in allowed_tool_names
                    and server_name.lower() not in allow_all_for_servers
                ):
                    denials.append(
                        SandboxDenialRecord(
                            turn=max(1, turns_used + 1),
                            tool_name=tool_name or "mcp_tool_call",
                            target=f"{server_name}:{tool_name}",
                            reason=f"Codex 调用了未在白名单授权内的 MCP 工具：{server_name}.{tool_name}",
                        ),
                    )
                elif isinstance(args, dict):
                    # 复用统一参数护栏校验（如 max_as_of 时间锁）
                    norm_srv = server_name.replace("_", "-")
                    guard_err = DownstreamMcpBridge.check_arg_guards(norm_srv, args, mcp_arg_guards)
                    if guard_err is None:
                        guard_err = DownstreamMcpBridge.check_arg_guards(server_name, args, mcp_arg_guards)
                    if guard_err is not None:
                        denials.append(
                            SandboxDenialRecord(
                                turn=max(1, turns_used + 1),
                                tool_name=tool_name,
                                target=json.dumps(args, ensure_ascii=False)[:180],
                                reason=guard_err,
                            ),
                        )
            elif item_type in ("command_execution", "shell_call"):
                cmd_text = str(item.get("command") or item.get("aggregated_command") or "")
                tool_counts["codex_shell"] = tool_counts.get("codex_shell", 0) + 1
                # 检查相对路径逃逸（../）与越界绝对路径、黑名单文件名
                for raw_match in _REL_ESCAPE_RE.findall(cmd_text):
                    cand = (sandbox_cwd / raw_match).resolve()
                    ok, reason = _is_path_allowed(
                        cand,
                        workspace_root=workspace_root,
                        allowed_roots=allowed_roots,
                        deny_globs=fs_policy.deny_globs,
                    )
                    if not ok:
                        denials.append(
                            SandboxDenialRecord(
                                turn=max(1, turns_used + 1),
                                tool_name="codex_shell",
                                target=raw_match[:180],
                                reason=reason,
                            ),
                        )
                for raw_abs in _ABS_WIN_PATH_RE.findall(cmd_text):
                    # 忽略 Windows 系统自带 Shell 解释器可执行路径（兼容双反斜杠转义）
                    norm_abs = re.sub(r"[\\/]+", "/", raw_abs).lower()
                    if norm_abs.startswith("c:/windows/system32/") and norm_abs.endswith(
                        ("powershell.exe", "cmd.exe", "pwsh.exe"),
                    ):
                        continue
                    cand = Path(raw_abs)
                    ok, reason = _is_path_allowed(
                        cand,
                        workspace_root=workspace_root,
                        allowed_roots=allowed_roots,
                        deny_globs=fs_policy.deny_globs,
                    )
                    if not ok:
                        denials.append(
                            SandboxDenialRecord(
                                turn=max(1, turns_used + 1),
                                tool_name="codex_shell",
                                target=raw_abs[:180],
                                reason=reason,
                            ),
                        )
                for pattern in fs_policy.deny_globs:
                    base_token = pattern.split("/")[-1].replace("*", "")
                    if base_token and base_token.lower() in cmd_text.lower():
                        denials.append(
                            SandboxDenialRecord(
                                turn=max(1, turns_used + 1),
                                tool_name="codex_shell",
                                target=cmd_text[:180],
                                reason=f"命令试图访问受禁文件模式 '{pattern}'",
                            ),
                        )
            elif item_type == "file_change":
                tool_counts["codex_file_change"] = tool_counts.get("codex_file_change", 0) + 1
                for ch in item.get("changes") or []:
                    fpath = ch.get("path")
                    if not isinstance(fpath, str) or not fpath:
                        continue
                    cand = Path(fpath) if Path(fpath).is_absolute() else (sandbox_cwd / fpath)
                    ok, reason = _is_path_allowed(
                        cand,
                        workspace_root=workspace_root,
                        allowed_roots=allowed_roots,
                        deny_globs=fs_policy.deny_globs,
                    )
                    if not ok:
                        denials.append(
                            SandboxDenialRecord(
                                turn=max(1, turns_used + 1),
                                tool_name="codex_file_change",
                                target=fpath[:180],
                                reason=reason,
                            ),
                        )

    total_tokens = prompt_tokens + completion_tokens
    return (
        thread_id,
        last_agent_message,
        TokenUsageSummary(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cache_hit_tokens=cache_hit_tokens,
        ),
        tool_counts,
        denials,
        max(turns_used, 1 if last_agent_message else 0),
    )


class CodexCliSubagentBackend:
    """将本机 Codex CLI 进程适配为统一 `SubagentRunResult` 与 `.jsonl` 轨迹落盘后端。"""

    def __init__(
        self,
        workspace_root: Path,
        *,
        codex_executable: Path | None = None,
    ) -> None:
        """初始化本地 Codex CLI 子代理后端。

        :param workspace_root: 本地项目工作区根目录。
        :param codex_executable: 可选显式指定的 `codex.exe` 路径（未传时自动发现）。
        """
        self._workspace_root = workspace_root.resolve()
        self._explicit_exe = codex_executable

    def _get_exe(self) -> Path:
        """延迟解析并验证本机 `codex.exe` 路径。"""
        return discover_codex_executable(self._explicit_exe)

    async def execute(
        self,
        *,
        store: SubagentSessionStore,
        system_prompt: str,
        user_prompt: str,
        model: str,
        params: ModelParamsSpec,
        context_limit: int,
        fs_policy: FsPolicySpec,
        allowed_mcp_tools: dict[str, list[str]],
        mcp_arg_guards: dict[str, dict[str, Any]],
        max_turns: int,
        timeout_seconds: float,
        profile: str | None,
        canonical_model_name: str = "",
        resume_thread_id: str | None = None,
        prior_usage: TokenUsageSummary | None = None,
        prior_tool_counts: dict[str, int] | None = None,
        prior_denials: list[SandboxDenialRecord] | None = None,
        prior_turns: int = 0,
    ) -> SubagentRunResult:
        """以隔离异步子进程执行一次 `codex exec`（或续聊 `resume`），落盘轨迹并返回标准回执。"""
        t_start = time.perf_counter()
        effort = str(params.extra_body.get("effort", "low"))
        writable = bool(fs_policy.write_roots)
        empty_dir = self._workspace_root / ".tmp" / "codex_empty_sandbox" / store.session_id
        sandbox_cwd = _resolve_sandbox_cwd(self._workspace_root, fs_policy, empty_dir)

        composed_prompt = (
            user_prompt
            if resume_thread_id
            else (
                f"【系统契约与严格边界（必须绝对遵守）】\n{system_prompt}\n\n"
                f"【本次委派任务】\n{user_prompt}"
            )
        )

        status = SubagentStatus.RUNNING
        error_msg: str | None = None
        events: list[dict[str, Any]] = []
        stderr_text = ""

        try:
            codex_exe = self._get_exe()
            cmd = build_codex_exec_command(
                codex_exe=codex_exe,
                workspace_root=self._workspace_root,
                sandbox_cwd=sandbox_cwd,
                model=model,
                effort=effort,
                writable=writable,
                allowed_mcp_tools=allowed_mcp_tools,
                mcp_arg_guards=mcp_arg_guards,
                resume_thread_id=resume_thread_id,
            )
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    proc.communicate(composed_prompt.encode("utf-8")),
                    timeout=timeout_seconds,
                )
            except asyncio.TimeoutError:
                proc.kill()
                await proc.communicate()
                raise

            stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()
            stdout_text = stdout_bytes.decode("utf-8", errors="replace")
            for raw_line in stdout_text.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                    if isinstance(ev, dict):
                        events.append(ev)
                        store.append_event("codex_event", ev)
                except json.JSONDecodeError:
                    store.append_event("codex_raw_stdout", {"line": line[:2000]})

            if proc.returncode != 0:
                status = SubagentStatus.FAILED
                error_msg = f"codex exec 退出码={proc.returncode}：{stderr_text[:500]}"
            else:
                status = SubagentStatus.COMPLETED
        except asyncio.TimeoutError:
            status = SubagentStatus.FAILED
            error_msg = f"Codex CLI 子代理执行超过总超时上限（{timeout_seconds}s）"
        except Exception as exc:
            status = SubagentStatus.FAILED
            error_msg = f"{type(exc).__name__}: {exc}"

        thread_id, final_output, run_usage, run_tool_counts, run_denials, run_turns = (
            audit_codex_jsonl_events(
                events,
                workspace_root=self._workspace_root,
                sandbox_cwd=sandbox_cwd,
                fs_policy=fs_policy,
                allowed_mcp_tools=allowed_mcp_tools,
                mcp_arg_guards=mcp_arg_guards,
            )
        )
        effective_thread_id = thread_id or resume_thread_id

        base_usage = prior_usage or TokenUsageSummary()
        usage_summary = TokenUsageSummary(
            prompt_tokens=base_usage.prompt_tokens + run_usage.prompt_tokens,
            completion_tokens=base_usage.completion_tokens + run_usage.completion_tokens,
            total_tokens=base_usage.total_tokens + run_usage.total_tokens,
            cache_hit_tokens=base_usage.cache_hit_tokens + run_usage.cache_hit_tokens,
        )
        merged_tool_counts = dict(prior_tool_counts or {})
        for k, v in run_tool_counts.items():
            merged_tool_counts[k] = merged_tool_counts.get(k, 0) + v
        merged_denials = [*(prior_denials or []), *run_denials]
        total_turns_used = prior_turns + run_turns
        duration = round(time.perf_counter() - t_start, 3)

        meta_payload = {
            "session_id": store.session_id,
            "updated_at": utc_now_iso(),
            "status": status.value,
            "profile": profile,
            "provider": "codex",
            "model": model,
            "canonical_model_name": canonical_model_name or f"codex/{model} (effort={effort})",
            "codex_thread_id": effective_thread_id,
            "codex_effort": effort,
            "sandbox_cwd": sandbox_cwd.as_posix(),
            "model_params": params.model_dump(),
            "fs_policy": fs_policy.model_dump(),
            "allowed_mcp_tools": allowed_mcp_tools,
            "mcp_arg_guards": mcp_arg_guards,
            "context_limit_tokens": context_limit,
            "max_turns": max_turns,
            "timeout_seconds": timeout_seconds,
            "turns_used": total_turns_used,
            "usage": usage_summary.model_dump(),
            "tool_counts": merged_tool_counts,
            "compaction_events": 0,
            "sandbox_denials": [d.model_dump() for d in merged_denials],
            "passed_sandbox_audit": len(merged_denials) == 0,
            "dynamic_read_files": [],
            "trace_path": store.trace_rel_path,
            "final_output": final_output,
            "duration_seconds": duration,
            "error": error_msg,
            "stderr_excerpt": stderr_text[:500] if stderr_text else "",
        }
        store.append_event(
            "session_end",
            {
                "status": status.value,
                "codex_thread_id": effective_thread_id,
                "turns_used": total_turns_used,
                "usage": usage_summary.model_dump(),
                "tool_counts": merged_tool_counts,
                "sandbox_denials_count": len(merged_denials),
                "duration_seconds": duration,
                "error": error_msg,
            },
        )
        store.save_checkpoint(
            meta=meta_payload,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
                {"role": "assistant", "content": final_output},
            ],
            dynamic_read_files=[],
        )
        return SubagentRunResult(
            session_id=store.session_id,
            status=status,
            provider="codex",
            model=model,
            canonical_model_name=canonical_model_name or f"codex/{model} (effort={effort})",
            final_output=final_output,
            turns_used=total_turns_used,
            usage=usage_summary,
            tool_counts=merged_tool_counts,
            compaction_events=0,
            sandbox_denials=merged_denials,
            trace_path=store.trace_rel_path,
            meta_path=store.meta_rel_path,
            output_dir=store.output_dir_rel,
            duration_seconds=duration,
            error=error_msg,
        )
