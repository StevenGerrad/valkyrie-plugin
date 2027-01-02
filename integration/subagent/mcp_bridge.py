"""管理下游本地 MCP 服务的白名单桥接、参数护栏与动态返回文件路径提取。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

#: 下游可桥接的本机内置 MCP 服务默认启动映射（严禁包含 valkyrie-subagent 自身）。
BUILTIN_DOWNSTREAM_SERVERS: dict[str, tuple[str, ...]] = {
    "valkyrie-dataset": ("-m", "agent.dataset.interaction.mcp.server", "--workspace"),
    "valkyrie-training-v0-0": (
        "-m", "agent.training.interaction.mcp.v0_0_x.server", "--mode", "worker", "--workspace",
    ),
    "valkyrie-training-v0-1": (
        "-m", "agent.training.interaction.mcp.v0_1_x.server", "--mode", "worker", "--workspace",
    ),
    "valkyrie-training-v0-2": (
        "-m", "agent.training.interaction.mcp.v0_2_x.server", "--mode", "worker", "--workspace",
    ),
    "valkyrie-scenario": ("-m", "scenario.knowledge.interaction.mcp.server", "--workspace"),
    "valkyrie-ingestion": ("-m", "ingestion.interaction.mcp.server", "--workspace"),
}

_SELF_SERVER_NAMES = frozenset({"valkyrie-subagent", "subagent"})
_SANITIZE_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_FILE_PATH_KEYS = frozenset({
    "local_pdf_path",
    "pdf_path",
    "file_path",
    "local_path",
    "document_path",
    "report_path",
    "announcement_path",
})


@dataclass(frozen=True)
class BridgedToolBinding:
    """描述一个已授权给子代理的下游 MCP 工具绑定。"""

    #: 暴露给大模型的 OpenAI 函数名（如 `mcp__valkyrie-training__get_exam_questions`）。
    exposed_name: str
    #: 下游 MCP 服务名。
    server_name: str
    #: 下游 MCP 原始工具名。
    tool_name: str
    #: 转换后的 OpenAI `tools` 函数定义字典。
    openai_schema: dict[str, Any]


def _make_exposed_name(server_name: str, tool_name: str) -> str:
    """将下游服务名与工具名拼接为符合 OpenAI/DeepSeek 规范的唯一函数名。

    :param server_name: 下游 MCP 服务名。
    :param tool_name: 下游工具名。
    :returns: 仅含字母、数字、下划线与连字符的函数名。
    """
    safe_srv = _SANITIZE_RE.sub("_", server_name).strip("_")
    safe_tool = _SANITIZE_RE.sub("_", tool_name).strip("_")
    return f"mcp__{safe_srv}__{safe_tool}"[:64]


_CST = timezone(timedelta(hours=8))


def _parse_iso_cutoff_cst(raw: Any) -> datetime | None:
    """将日期或 ISO 时间戳字符串规范解析为东八区精确截止时刻 `datetime`。

    纯日期（`YYYY-MM-DD`）解释为该北京自然日末刻 `23:59:59+08:00`，带时分秒时间戳精确转换至东八区。
    """
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if len(cleaned) < 10:
        return None
    try:
        if len(cleaned) == 10 and cleaned[4] == "-" and cleaned[7] == "-":
            return datetime.combine(date.fromisoformat(cleaned), time(23, 59, 59), tzinfo=_CST)
        norm = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
        dt = datetime.fromisoformat(norm)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=_CST)
        return dt.astimezone(_CST)
    except ValueError:
        return None


def extract_local_file_paths(payload: Any) -> list[str]:
    """递归提取下游 MCP 返回体中携带的本地文档路径（如 `local_pdf_path`）。

    :param payload: 下游 MCP 返回的任意 JSON 结构。
    :returns: 去重后的原始文件路径字符串列表。
    """
    found: list[str] = []
    seen: set[str] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, val in node.items():
                if key in _FILE_PATH_KEYS and isinstance(val, str) and val.strip():
                    cleaned = val.strip()
                    if cleaned not in seen:
                        seen.add(cleaned)
                        found.append(cleaned)
                else:
                    _walk(val)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(payload)
    return found


@dataclass
class _ManagedServer:
    """保存单个下游 stdio MCP 专属宿主任务句柄与关闭信号（避免跨 Task 退出 anyio 上下文）。"""

    #: 已初始化的 MCP 客户端会话。
    session: ClientSession
    #: 工具名到 MCP Tool 定义的缓存字典。
    tools: dict[str, Any]
    #: 触发宿主任务退出上下文的停止信号。
    stop_event: asyncio.Event
    #: 专属生命周期宿主任务句柄。
    owner_task: asyncio.Task[None]


class DownstreamMcpBridge:
    """按需拉起并复用下游本地 stdio MCP 会话，向子代理提供白名单工具代理与参数硬护栏。"""

    def __init__(
        self,
        workspace_root: Path,
        server_overrides: dict[str, StdioServerParameters] | None = None,
    ) -> None:
        """初始化下游 MCP 桥接管理器。

        :param workspace_root: 本地工作区根目录。
        :param server_overrides: 可选自定义下游 MCP 启动参数（便于单元测试注入假 MCP）。
        """
        self._workspace_root = workspace_root.resolve()
        self._repo_root = Path(__file__).resolve().parents[2]
        self._overrides = dict(server_overrides or {})
        self._servers: dict[str, _ManagedServer] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _server_params(self, server_name: str) -> StdioServerParameters:
        """解析下游 MCP 服务的 stdio 启动命令。

        :param server_name: 下游 MCP 服务名。
        :returns: `StdioServerParameters` 实例。
        :raises PermissionError: 试图启动或递归桥接 `valkyrie-subagent` 自身。
        :raises ValueError: 未知的下游 MCP 服务名。
        """
        if server_name.strip().lower() in _SELF_SERVER_NAMES:
            raise PermissionError("安全红线：禁止子代理递归桥接 valkyrie-subagent 自身")
        if server_name in self._overrides:
            return self._overrides[server_name]
        if server_name not in BUILTIN_DOWNSTREAM_SERVERS:
            known = ", ".join(sorted(BUILTIN_DOWNSTREAM_SERVERS))
            raise ValueError(f"未知的下游 MCP 服务 '{server_name}'，内置支持：{known}")
        args = [*BUILTIN_DOWNSTREAM_SERVERS[server_name], str(self._workspace_root)]
        env = dict(os.environ)
        existing_pp = env.get("PYTHONPATH", "")
        repo_str = str(self._repo_root)
        env["PYTHONPATH"] = f"{repo_str}{os.pathsep}{existing_pp}" if existing_pp else repo_str
        return StdioServerParameters(
            command=sys.executable,
            args=args,
            cwd=str(self._workspace_root),
            env=env,
        )

    async def _get_managed(self, server_name: str) -> _ManagedServer:
        """懒加载并复用指定下游 MCP 的专属宿主任务与客户端会话。

        :param server_name: 下游 MCP 服务名。
        :returns: 已初始化完成的 `_ManagedServer`。
        """
        if server_name in self._servers:
            return self._servers[server_name]
        lock = self._locks.setdefault(server_name, asyncio.Lock())
        async with lock:
            if server_name in self._servers:
                return self._servers[server_name]
            params = self._server_params(server_name)
            ready_event = asyncio.Event()
            stop_event = asyncio.Event()
            holder: dict[str, Any] = {}

            async def _owner_loop() -> None:
                try:
                    async with stdio_client(params) as (read_stream, write_stream):
                        async with ClientSession(read_stream, write_stream) as session:
                            await session.initialize()
                            listed = await session.list_tools()
                            holder["session"] = session
                            holder["tools"] = {tool.name: tool for tool in listed.tools}
                            ready_event.set()
                            await stop_event.wait()
                except BaseException as exc:
                    holder["error"] = exc
                    ready_event.set()

            owner_task = asyncio.create_task(_owner_loop(), name=f"mcp_bridge_{server_name}")
            await ready_event.wait()
            if "error" in holder:
                await asyncio.gather(owner_task, return_exceptions=True)
                raise holder["error"]
            managed = _ManagedServer(
                session=holder["session"],
                tools=holder["tools"],
                stop_event=stop_event,
                owner_task=owner_task,
            )
            self._servers[server_name] = managed
            return managed

    async def resolve_bindings(
        self,
        allowed_mcp_tools: dict[str, list[str]],
    ) -> dict[str, BridgedToolBinding]:
        """根据白名单拉取下游工具定义，并构造仅暴露白名单工具的 OpenAI schema 字典。

        :param allowed_mcp_tools: `server_name -> [tool_name, ...]` 白名单映射。
        :returns: `exposed_name -> BridgedToolBinding` 映射字典。
        :raises PermissionError: 白名单试图包含 `valkyrie-subagent`。
        :raises ValueError: 白名单中声明了下游 MCP 不存在的工具名。
        """
        bindings: dict[str, BridgedToolBinding] = {}
        for server_name, tool_names in allowed_mcp_tools.items():
            if not tool_names:
                continue
            managed = await self._get_managed(server_name)
            available = managed.tools
            for tool_name in tool_names:
                if tool_name not in available:
                    raise ValueError(
                        f"下游 MCP '{server_name}' 不存在白名单工具 '{tool_name}'",
                    )
                tool = available[tool_name]
                exposed = _make_exposed_name(server_name, tool_name)
                raw_schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None)
                input_schema = dict(raw_schema or {"type": "object", "properties": {}})
                bindings[exposed] = BridgedToolBinding(
                    exposed_name=exposed,
                    server_name=server_name,
                    tool_name=tool_name,
                    openai_schema={
                        "type": "function",
                        "function": {
                            "name": exposed,
                            "description": f"[{server_name}.{tool_name}] {tool.description or ''}".strip(),
                            "parameters": input_schema,
                        },
                    },
                )
        return bindings

    @staticmethod
    def check_arg_guards(
        server_name: str,
        arguments: dict[str, Any],
        mcp_arg_guards: dict[str, dict[str, Any]],
    ) -> str | None:
        """在转发下游 MCP 调用前执行参数护栏检查（如 `max_as_of` 时间锁校验）。

        :param server_name: 目标下游 MCP 服务名。
        :param arguments: 模型传入的工具参数字典。
        :param mcp_arg_guards: 会话级参数护栏配置。
        :returns: 违规原因文本；合规时返回 None。
        """
        guards = mcp_arg_guards.get(server_name) or {}
        if "max_as_of" in guards:
            max_cutoff = _parse_iso_cutoff_cst(guards["max_as_of"])
            if max_cutoff is not None:
                for field_name in ("as_of", "end_date", "announcement_start_date"):
                    if field_name not in arguments or arguments[field_name] is None:
                        continue
                    req_cutoff = _parse_iso_cutoff_cst(arguments[field_name])
                    if req_cutoff is None:
                        return (
                            f"时间锁护栏拦截：调用 {server_name} 时参数 {field_name}={arguments[field_name]!r} "
                            "不是合法 YYYY-MM-DD 日期或 ISO 时间戳"
                        )
                    # announcement_start_date 为纯起始日，仅校验不晚于截止日当天
                    if field_name == "announcement_start_date":
                        if req_cutoff.date() > max_cutoff.date():
                            return (
                                f"时间锁护栏拦截：调用 {server_name} 时传入 {field_name}={req_cutoff.date().isoformat()} "
                                f"超过允许上限 max_as_of={max_cutoff.isoformat()}"
                            )
                    elif req_cutoff > max_cutoff:
                        return (
                            f"时间锁护栏拦截：调用 {server_name} 时传入 {field_name}={req_cutoff.isoformat()} "
                            f"超过允许上限 max_as_of={max_cutoff.isoformat()}"
                        )

        # 精确锁定字段值（如锁死 avatar_id / dataset_id）
        locked_args = guards.get("locked_args")
        if isinstance(locked_args, dict):
            for field_name, expected_val in locked_args.items():
                if field_name in arguments and arguments[field_name] != expected_val:
                    return (
                        f"参数锁护栏拦截：调用 {server_name} 时 {field_name}={arguments[field_name]!r} "
                        f"与锁定值 {expected_val!r} 不符"
                    )

        # 允许的离散整数集合（如 A1/B2/R1 锁死允许查询的 seq 白名单）
        allowed_ints = guards.get("allowed_int_values")
        if isinstance(allowed_ints, dict):
            for field_name, allowed_list in allowed_ints.items():
                if field_name not in arguments or arguments[field_name] is None:
                    continue
                try:
                    req_int = int(arguments[field_name])
                except (TypeError, ValueError):
                    return (
                        f"白名单护栏拦截：调用 {server_name} 时 {field_name}={arguments[field_name]!r} 不是合法整数"
                    )
                allowed_set = {int(v) for v in allowed_list}
                if req_int not in allowed_set:
                    return (
                        f"白名单护栏拦截：调用 {server_name} 时 {field_name}={req_int} "
                        f"不在授权集合 {sorted(allowed_set)} 内"
                    )

        # 整数上限护栏（如 B1 锁死 seq <= current_step.end_seq）
        max_ints = guards.get("max_int_values")
        if isinstance(max_ints, dict):
            for field_name, max_val in max_ints.items():
                if field_name not in arguments or arguments[field_name] is None:
                    continue
                try:
                    req_int = int(arguments[field_name])
                except (TypeError, ValueError):
                    return (
                        f"上限护栏拦截：调用 {server_name} 时 {field_name}={arguments[field_name]!r} 不是合法整数"
                    )
                if req_int < 1 or req_int > int(max_val):
                    return (
                        f"上限护栏拦截：调用 {server_name} 时 {field_name}={req_int} "
                        f"超出合法区间 [1, {int(max_val)}]"
                    )
        return None

    async def call_tool(
        self,
        binding: BridgedToolBinding,
        arguments: dict[str, Any],
    ) -> tuple[str, Any]:
        """执行白名单内的下游 MCP 工具调用，并返回序列化文本与解析后的 JSON 对象。

        :param binding: 已校验的下游工具绑定。
        :param arguments: 字典格式的工具参数。
        :returns: `(展示给模型的文本输出, 供动态文件授权扫描的解析对象)`。
        """
        managed = await self._get_managed(binding.server_name)
        result = await managed.session.call_tool(binding.tool_name, arguments)

        is_err = bool(getattr(result, "is_error", False) or getattr(result, "isError", False))
        structured = getattr(result, "structured_content", None)
        if structured is None:
            structured = getattr(result, "structuredContent", None)
        if structured is not None and not is_err:
            text_out = json.dumps(structured, ensure_ascii=False)
            return text_out, structured

        parts: list[str] = []
        parsed_objects: list[Any] = []
        for block in getattr(result, "content", None) or []:
            text = getattr(block, "text", None)
            if isinstance(text, str):
                parts.append(text)
                try:
                    parsed_objects.append(json.loads(text))
                except ValueError:
                    pass
        joined = "\n".join(parts) if parts else "{}"
        if is_err:
            return f"[MCP_TOOL_ERROR] {joined}", None
        return joined, (parsed_objects[0] if len(parsed_objects) == 1 else parsed_objects)

    async def aclose(self) -> None:
        """优雅关闭全部下游 MCP 专属宿主任务与子进程资源。"""
        servers = list(self._servers.values())
        self._servers.clear()
        for managed in servers:
            managed.stop_event.set()
        if servers:
            await asyncio.gather(*(m.owner_task for m in servers), return_exceptions=True)
