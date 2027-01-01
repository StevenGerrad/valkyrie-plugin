"""实现支持单轮直答、多轮工具调用、工具输出折叠压缩、断点续聊与并发批跑的沙箱子代理引擎。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
import json
from pathlib import Path
import time
from typing import Any
from uuid import uuid4

from integration.llm import (
    ToolChatBackend,
    create_configured_tool_chat_backend,
    list_chat_models,
)

from .codex_backend import CodexCliSubagentBackend
from .compactor import build_compacted_active_messages
from .mcp_bridge import DownstreamMcpBridge, extract_local_file_paths
from .models import (
    BatchStatus,
    BatchStatusDetail,
    FsPolicySpec,
    ModelParamsSpec,
    RegisteredModelCatalogDetail,
    SandboxDenialRecord,
    SubagentRunResult,
    SubagentRunSpec,
    SubagentStatus,
    TokenUsageSummary,
    ToolCompactionSpec,
    load_subagent_config,
    resolve_model_selection,
    resolve_runtime_settings,
)
from .sandbox import SandboxPermissionError, WorkspaceSandbox
from .session_store import SubagentSessionStore, generate_session_id, utc_now_iso

#: 后端工厂类型（允许单元测试注入假异步模型后端）。
type ToolBackendFactory = Callable[[str | None, str | None, float | None], ToolChatBackend]


@dataclass
class _BatchTracker:
    """在进程内跟踪单个异步并发子代理批次的实时进度与结果。"""

    #: 批次唯一标识。
    batch_id: str
    #: 批次任务总数。
    total: int
    #: 按输入顺序存放的逐项完成结果。
    results: list[SubagentRunResult | None]
    #: 后台调度任务句柄。
    task: asyncio.Task[None] | None = None
    #: 批次是否已全部结束。
    done: bool = False
    #: 完成事件信号（供 `wait_seconds` 快速等待使用）。
    done_event: asyncio.Event = field(default_factory=asyncio.Event)

    def to_detail(self) -> BatchStatusDetail:
        """导出对外批次状态快照 DTO。"""
        completed = sum(1 for item in self.results if item is not None)
        failed = sum(
            1 for item in self.results
            if item is not None and item.status == SubagentStatus.FAILED
        )
        return BatchStatusDetail(
            batch_id=self.batch_id,
            status=BatchStatus.COMPLETED if self.done else BatchStatus.RUNNING,
            total=self.total,
            completed=completed,
            failed=failed,
            results=list(self.results),
        )


class SubagentRunner:
    """对外提供统一的单次执行、多轮续聊与高并发批跑沙箱子代理服务。"""

    def __init__(
        self,
        workspace_root: Path,
        *,
        backend_factory: ToolBackendFactory | None = None,
        mcp_bridge: DownstreamMcpBridge | None = None,
        codex_backend: CodexCliSubagentBackend | None = None,
    ) -> None:
        """初始化通用沙箱子代理运行时。

        :param workspace_root: 本地工作区根目录。
        :param backend_factory: 可选自定义异步模型后端构造器（默认调用 `integration.llm`）。
        :param mcp_bridge: 可选下游 MCP 桥接管理器。
        :param codex_backend: 可选本地 Codex CLI 子代理后端（默认按工作区自动构建）。
        """
        self._workspace_root = workspace_root.resolve()
        self._backend_factory = backend_factory or self._default_backend_factory
        self._mcp_bridge = mcp_bridge or DownstreamMcpBridge(self._workspace_root)
        self._codex_backend = codex_backend or CodexCliSubagentBackend(self._workspace_root)
        self._batches: dict[str, _BatchTracker] = {}

    def _default_backend_factory(
        self,
        provider: str | None,
        model: str | None,
        timeout_seconds: float | None,
    ) -> ToolChatBackend:
        """通过项目统一 `integration.llm` 读取 `.env` 与集中配置创建异步模型后端。"""
        return create_configured_tool_chat_backend(
            project_root=self._workspace_root,
            provider=provider,
            model=model,
            timeout_seconds=timeout_seconds,
        )

    def list_models(self) -> RegisteredModelCatalogDetail:
        """只读列出当前已接入的模型目录、外置 `model_profiles.jsonc` 全称档案与默认运行护栏（不暴露密钥）。

        :returns: 模型、档案与运行护栏目录详情。
        """
        catalog = load_subagent_config()
        registered = [
            {"provider": item.provider, "model": item.model}
            for item in list_chat_models()
        ]
        for codex_model in catalog.codex_registered_models:
            registered.append({"provider": "codex", "model": codex_model})
        return RegisteredModelCatalogDetail(
            models=registered,
            profiles=list(catalog.profiles.values()),
            runtime_defaults=catalog.runtime_defaults,
        )

    async def run_subagent(self, spec: SubagentRunSpec) -> SubagentRunResult:
        """创建全新隔离会话并运行子代理直至完工、达轮次上限或超时失败。

        :param spec: 完整的子代理运行规格。
        :returns: 结构化运行回执（含过程轨迹路径与越界拦截审计）。
        """
        session_id = spec.session_id or generate_session_id("sub")
        provider, model, canonical_name, params, context_limit = resolve_model_selection(
            profile=spec.profile,
            provider=spec.provider,
            model=spec.model,
            model_params=spec.model_params,
            context_limit_tokens=spec.context_limit_tokens,
        )
        max_turns, timeout_seconds, output_dir, compaction = resolve_runtime_settings(spec)
        store = SubagentSessionStore(self._workspace_root, output_dir, session_id)
        if (provider or "").strip().lower() == "codex":
            if not model:
                raise ValueError("Codex 子代理必须指定有效模型标识（禁止代码兜底）")
            return await self._codex_backend.execute(
                store=store,
                system_prompt=spec.system_prompt,
                user_prompt=spec.task_prompt,
                model=model,
                params=params,
                context_limit=context_limit,
                fs_policy=spec.fs_policy,
                allowed_mcp_tools=spec.allowed_mcp_tools,
                mcp_arg_guards=spec.mcp_arg_guards,
                max_turns=max_turns,
                timeout_seconds=timeout_seconds,
                profile=spec.profile,
                canonical_model_name=canonical_name,
            )

        sandbox = WorkspaceSandbox(self._workspace_root, spec.fs_policy)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": spec.system_prompt},
            {"role": "user", "content": spec.task_prompt},
        ]

        store.append_event(
            "session_start",
            {
                "profile": spec.profile,
                "provider": provider,
                "model": model,
                "canonical_model_name": canonical_name,
                "model_params": params.model_dump(),
                "fs_policy": spec.fs_policy.model_dump(),
                "allowed_mcp_tools": spec.allowed_mcp_tools,
                "mcp_arg_guards": spec.mcp_arg_guards,
                "max_turns": max_turns,
                "context_limit_tokens": context_limit,
                "compaction": compaction.model_dump(),
                "task_prompt": spec.task_prompt,
            },
        )
        return await self._execute_loop(
            store=store,
            sandbox=sandbox,
            messages=messages,
            provider=provider,
            model=model,
            canonical_model_name=canonical_name,
            params=params,
            context_limit=context_limit,
            fs_policy=spec.fs_policy,
            allowed_mcp_tools=spec.allowed_mcp_tools,
            mcp_arg_guards=spec.mcp_arg_guards,
            compaction=compaction,
            max_turns=max_turns,
            timeout_seconds=timeout_seconds,
            profile=spec.profile,
            prior_usage=TokenUsageSummary(),
            prior_tool_counts={},
            prior_compactions=0,
            prior_denials=[],
            prior_turns=0,
        )

    async def continue_subagent(
        self,
        *,
        session_id: str,
        user_message: str,
        output_dir: str | None = None,
        max_turns: int | None = None,
        timeout_seconds: float | None = None,
    ) -> SubagentRunResult:
        """从已落盘会话恢复完整消息与原沙箱权限，发送追问/返修消息继续多轮执行。

        :param session_id: 已有会话标识。
        :param user_message: 本轮追加的新指令或纠偏反馈。
        :param output_dir: 该会话创建时指定的过程输出目录（省略时默认 `logs/subagent`）。
        :param max_turns: 可选本轮续聊允许的最大交互轮次。
        :param timeout_seconds: 可选本轮续聊超时秒数。
        :returns: 续聊完成后更新的结构化回执。
        """
        runtime_defaults = load_subagent_config().runtime_defaults
        effective_output_dir = output_dir or runtime_defaults.output_dir
        store = SubagentSessionStore(self._workspace_root, effective_output_dir, session_id)
        meta, messages, dynamic_files = store.load_checkpoint()
        fs_policy = FsPolicySpec.model_validate(meta.get("fs_policy") or {})
        params = ModelParamsSpec.model_validate(meta.get("model_params") or {})
        raw_compaction = meta.get("compaction")
        compaction = (
            ToolCompactionSpec.model_validate(raw_compaction)
            if isinstance(raw_compaction, dict) and raw_compaction
            else runtime_defaults.compaction
        )
        allowed_mcp = dict(meta.get("allowed_mcp_tools") or {})
        arg_guards = dict(meta.get("mcp_arg_guards") or {})
        context_limit = int(meta["context_limit_tokens"])
        effective_max_turns = (
            max_turns
            if max_turns is not None
            else int(meta.get("max_turns") or runtime_defaults.max_turns)
        )
        effective_timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else float(meta.get("timeout_seconds") or runtime_defaults.timeout_seconds)
        )
        canonical_name = str(meta.get("canonical_model_name") or "")

        sandbox = WorkspaceSandbox(
            self._workspace_root,
            fs_policy,
            initial_dynamic_read_files=dynamic_files,
        )
        messages.append({"role": "user", "content": user_message})
        store.append_event("session_continue", {"user_message": user_message})

        prior_usage = TokenUsageSummary.model_validate(meta.get("usage") or {})
        prior_tool_counts = {str(k): int(v) for k, v in (meta.get("tool_counts") or {}).items()}
        prior_compactions = int(meta.get("compaction_events", 0))
        prior_denials = [
            SandboxDenialRecord.model_validate(item)
            for item in (meta.get("sandbox_denials") or [])
        ]
        prior_turns = int(meta.get("turns_used", 0))

        if str(meta.get("provider", "")).strip().lower() == "codex":
            codex_model = str(meta.get("model") or "").strip()
            if not codex_model:
                raise ValueError(f"会话 '{session_id}' 元数据缺少 model 字段，无法续聊")
            return await self._codex_backend.execute(
                store=store,
                system_prompt="",
                user_prompt=user_message,
                model=codex_model,
                params=params,
                context_limit=context_limit,
                fs_policy=fs_policy,
                allowed_mcp_tools=allowed_mcp,
                mcp_arg_guards=arg_guards,
                max_turns=effective_max_turns,
                timeout_seconds=effective_timeout,
                profile=meta.get("profile"),
                canonical_model_name=canonical_name,
                resume_thread_id=meta.get("codex_thread_id"),
                prior_usage=prior_usage,
                prior_tool_counts=prior_tool_counts,
                prior_denials=prior_denials,
                prior_turns=prior_turns,
            )

        return await self._execute_loop(
            store=store,
            sandbox=sandbox,
            messages=messages,
            provider=meta.get("provider"),
            model=meta.get("model"),
            canonical_model_name=canonical_name,
            params=params,
            context_limit=context_limit,
            fs_policy=fs_policy,
            allowed_mcp_tools=allowed_mcp,
            mcp_arg_guards=arg_guards,
            compaction=compaction,
            max_turns=effective_max_turns,
            timeout_seconds=effective_timeout,
            profile=meta.get("profile"),
            prior_usage=prior_usage,
            prior_tool_counts=prior_tool_counts,
            prior_compactions=prior_compactions,
            prior_denials=prior_denials,
            prior_turns=prior_turns,
        )

    async def start_subagent_batch(
        self,
        tasks: list[SubagentRunSpec],
        *,
        max_concurrency: int = 8,
        wait_seconds: float = 0.0,
    ) -> BatchStatusDetail:
        """并发启动一批隔离沙箱子代理（支持按信号量控并发，单项失败不中断整批）。

        :param tasks: 子代理任务规格列表（支持混搭不同厂商、模型、超参与目录沙箱）。
        :param max_concurrency: 最大同时运行子代理数（默认 8）。
        :param wait_seconds: 可选同步等待秒数；若短任务在等待期内全部跑完可直接拿到完整结果，避免额外轮询。
        :returns: 批次初始或已完成状态详情。
        """
        if not tasks:
            raise ValueError("批量任务列表不能为空")
        concurrency = max(1, min(32, max_concurrency))
        batch_id = f"batch_{uuid4().hex[:10]}"
        tracker = _BatchTracker(
            batch_id=batch_id,
            total=len(tasks),
            results=[None] * len(tasks),
        )
        self._batches[batch_id] = tracker

        sem = asyncio.Semaphore(concurrency)

        async def _run_one(idx: int, spec: SubagentRunSpec) -> None:
            async with sem:
                try:
                    res = await self.run_subagent(spec)
                except Exception as exc:
                    fallback_sid = spec.session_id or f"{batch_id}_item_{idx}"
                    res = SubagentRunResult(
                        session_id=fallback_sid,
                        status=SubagentStatus.FAILED,
                        provider=spec.provider or "",
                        model=spec.model or "",
                        final_output="",
                        turns_used=0,
                        usage=TokenUsageSummary(),
                        tool_counts={},
                        compaction_events=0,
                        sandbox_denials=[],
                        trace_path="",
                        meta_path="",
                        output_dir=spec.output_dir or "logs/subagent",
                        duration_seconds=0.0,
                        error=f"{type(exc).__name__}: {exc}",
                    )
                tracker.results[idx] = res

        async def _orchestrate() -> None:
            try:
                await asyncio.gather(*(_run_one(i, spec) for i, spec in enumerate(tasks)))
            finally:
                tracker.done = True
                tracker.done_event.set()

        tracker.task = asyncio.create_task(_orchestrate())
        if wait_seconds > 0:
            try:
                await asyncio.wait_for(tracker.done_event.wait(), timeout=wait_seconds)
            except asyncio.TimeoutError:
                pass
        return tracker.to_detail()

    def get_batch_status(self, batch_id: str) -> BatchStatusDetail:
        """查询已提交并发批次的执行进度与逐项结果。

        :param batch_id: 并发批次标识。
        :returns: 批次最新状态详情。
        :raises LookupError: 批次标识不存在。
        """
        tracker = self._batches.get(batch_id)
        if tracker is None:
            raise LookupError(f"未找到并发子代理批次：{batch_id}")
        return tracker.to_detail()

    async def _execute_loop(
        self,
        *,
        store: SubagentSessionStore,
        sandbox: WorkspaceSandbox,
        messages: list[dict[str, Any]],
        provider: str | None,
        model: str | None,
        canonical_model_name: str,
        params: ModelParamsSpec,
        context_limit: int,
        fs_policy: FsPolicySpec,
        allowed_mcp_tools: dict[str, list[str]],
        mcp_arg_guards: dict[str, dict[str, Any]],
        compaction: ToolCompactionSpec,
        max_turns: int,
        timeout_seconds: float,
        profile: str | None,
        prior_usage: TokenUsageSummary,
        prior_tool_counts: dict[str, int],
        prior_compactions: int,
        prior_denials: list[SandboxDenialRecord],
        prior_turns: int,
    ) -> SubagentRunResult:
        """执行核心多轮工具调用循环、工具输出折叠压缩、沙箱拦截与状态落盘。"""
        t_start = time.perf_counter()
        backend = self._backend_factory(provider, model, min(timeout_seconds, 120.0))
        resolved_provider = backend.provider
        resolved_model = backend.model

        prompt_tokens = prior_usage.prompt_tokens
        completion_tokens = prior_usage.completion_tokens
        total_tokens = prior_usage.total_tokens
        cache_hit_tokens = prior_usage.cache_hit_tokens
        tool_counts = dict(prior_tool_counts)
        compaction_events = prior_compactions
        denials = list(prior_denials)
        turns_in_run = 0
        final_output = ""
        status = SubagentStatus.RUNNING
        error_msg: str | None = None

        try:
            bridged_bindings = await self._mcp_bridge.resolve_bindings(allowed_mcp_tools)
            sandbox_schemas = sandbox.openai_tool_schemas()
            all_tools: list[dict[str, Any]] = [
                *sandbox_schemas,
                *(binding.openai_schema for binding in bridged_bindings.values()),
            ]
            # 无工具时直接不传 tools，自然退化为纯单轮直答。
            tools_for_api = all_tools or None

            async def _run_turns() -> None:
                nonlocal prompt_tokens, completion_tokens, total_tokens, cache_hit_tokens
                nonlocal compaction_events, turns_in_run, final_output, status
                last_assistant_content = ""

                for local_turn in range(1, max_turns + 1):
                    global_turn = prior_turns + local_turn
                    active_messages, compacted, folded_cnt = build_compacted_active_messages(
                        messages,
                        context_limit_tokens=context_limit,
                        spec=compaction,
                    )
                    if compacted:
                        compaction_events += 1
                        store.append_event(
                            "compaction",
                            {
                                "turn": global_turn,
                                "folded_tool_outputs": folded_cnt,
                                "trigger_ratio": compaction.trigger_ratio,
                            },
                        )

                    response = await backend.complete_turn(
                        active_messages,
                        tools=tools_for_api,
                        temperature=params.temperature,
                        top_p=params.top_p,
                        max_tokens=params.max_tokens,
                        extra_body=params.extra_body or None,
                    )
                    turns_in_run = local_turn
                    prompt_tokens += response.usage.prompt_tokens
                    completion_tokens += response.usage.completion_tokens
                    total_tokens += response.usage.total_tokens
                    cache_hit_tokens += response.usage.cache_hit_tokens
                    if response.content:
                        last_assistant_content = response.content

                    assistant_msg: dict[str, Any] = {
                        "role": "assistant",
                        "content": response.content,
                    }
                    if response.reasoning_content:
                        assistant_msg["reasoning_content"] = response.reasoning_content
                    if response.tool_calls:
                        assistant_msg["tool_calls"] = [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {"name": tc.name, "arguments": tc.arguments},
                            }
                            for tc in response.tool_calls
                        ]
                    messages.append(assistant_msg)
                    store.append_event(
                        "assistant_turn",
                        {
                            "turn": global_turn,
                            "finish_reason": response.finish_reason,
                            "reasoning_content": response.reasoning_content,
                            "content": response.content,
                            "tool_calls": [
                                {"id": tc.id, "name": tc.name, "arguments": tc.arguments}
                                for tc in response.tool_calls
                            ],
                            "usage": {
                                "prompt_tokens": response.usage.prompt_tokens,
                                "completion_tokens": response.usage.completion_tokens,
                                "total_tokens": response.usage.total_tokens,
                                "cache_hit_tokens": response.usage.cache_hit_tokens,
                            },
                        },
                    )

                    if not response.tool_calls:
                        final_output = response.content
                        status = SubagentStatus.COMPLETED
                        return

                    # 逐个执行本轮请求的工具调用，严格走物理沙箱或白名单 MCP 桥接。
                    for tc in response.tool_calls:
                        tool_output = await self._dispatch_tool_call(
                            turn=global_turn,
                            tool_name=tc.name,
                            raw_arguments=tc.arguments,
                            sandbox=sandbox,
                            bridged_bindings=bridged_bindings,
                            mcp_arg_guards=mcp_arg_guards,
                            tool_counts=tool_counts,
                            denials=denials,
                            store=store,
                        )
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": tool_output,
                        })
                        store.append_event(
                            "tool_result",
                            {
                                "turn": global_turn,
                                "tool_call_id": tc.id,
                                "tool_name": tc.name,
                                "output_chars": len(tool_output),
                                "output": tool_output,
                            },
                        )

                # 达到最大轮次上限时保留最近一条助手正文，避免返回原始工具 JSON。
                final_output = last_assistant_content
                status = SubagentStatus.MAX_TURNS_REACHED

            await asyncio.wait_for(_run_turns(), timeout=timeout_seconds)
        except asyncio.TimeoutError:
            status = SubagentStatus.FAILED
            error_msg = f"子代理执行超过总超时上限（{timeout_seconds}s）"
        except Exception as exc:
            status = SubagentStatus.FAILED
            error_msg = f"{type(exc).__name__}: {exc}"
        finally:
            await backend.aclose()

        duration = round(time.perf_counter() - t_start, 3)
        usage_summary = TokenUsageSummary(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cache_hit_tokens=cache_hit_tokens,
        )
        total_turns_used = prior_turns + turns_in_run

        effective_canonical = canonical_model_name or f"{resolved_provider}/{resolved_model}"
        meta_payload = {
            "session_id": store.session_id,
            "updated_at": utc_now_iso(),
            "status": status.value,
            "profile": profile,
            "provider": resolved_provider,
            "model": resolved_model,
            "canonical_model_name": effective_canonical,
            "model_params": params.model_dump(),
            "fs_policy": fs_policy.model_dump(),
            "allowed_mcp_tools": allowed_mcp_tools,
            "mcp_arg_guards": mcp_arg_guards,
            "compaction": compaction.model_dump(),
            "context_limit_tokens": context_limit,
            "max_turns": max_turns,
            "timeout_seconds": timeout_seconds,
            "turns_used": total_turns_used,
            "usage": usage_summary.model_dump(),
            "tool_counts": tool_counts,
            "compaction_events": compaction_events,
            "sandbox_denials": [d.model_dump() for d in denials],
            "passed_sandbox_audit": len(denials) == 0,
            "dynamic_read_files": sandbox.dynamic_read_files_rel,
            "trace_path": store.trace_rel_path,
            "final_output": final_output,
            "duration_seconds": duration,
            "error": error_msg,
        }
        store.append_event(
            "session_end",
            {
                "status": status.value,
                "turns_used": total_turns_used,
                "usage": usage_summary.model_dump(),
                "tool_counts": tool_counts,
                "compaction_events": compaction_events,
                "sandbox_denials_count": len(denials),
                "duration_seconds": duration,
                "error": error_msg,
            },
        )
        store.save_checkpoint(
            meta=meta_payload,
            messages=messages,
            dynamic_read_files=sandbox.dynamic_read_files_rel,
        )
        return SubagentRunResult(
            session_id=store.session_id,
            status=status,
            provider=resolved_provider,
            model=resolved_model,
            canonical_model_name=effective_canonical,
            final_output=final_output,
            turns_used=total_turns_used,
            usage=usage_summary,
            tool_counts=tool_counts,
            compaction_events=compaction_events,
            sandbox_denials=denials,
            trace_path=store.trace_rel_path,
            meta_path=store.meta_rel_path,
            output_dir=store.output_dir_rel,
            duration_seconds=duration,
            error=error_msg,
        )

    async def _dispatch_tool_call(
        self,
        *,
        turn: int,
        tool_name: str,
        raw_arguments: str,
        sandbox: WorkspaceSandbox,
        bridged_bindings: dict[str, Any],
        mcp_arg_guards: dict[str, dict[str, Any]],
        tool_counts: dict[str, int],
        denials: list[SandboxDenialRecord],
        store: SubagentSessionStore,
    ) -> str:
        """解析工具参数并安全分发至内置沙箱或白名单下游 MCP，拦截并记录全部越界行为。"""
        try:
            args = json.loads(raw_arguments) if raw_arguments.strip() else {}
            if not isinstance(args, dict):
                raise ValueError("工具参数必须是 JSON 对象")
        except ValueError as exc:
            return json.dumps({"error": f"工具参数 JSON 解析失败：{exc}"}, ensure_ascii=False)

        # 1. 内置文件与 PDF 沙箱工具
        if tool_name.startswith("sandbox_"):
            try:
                out = sandbox.execute_tool(tool_name, args)
                tool_counts[tool_name] = tool_counts.get(tool_name, 0) + 1
                return out
            except SandboxPermissionError as exc:
                target = str(args.get("path", ""))
                rec = SandboxDenialRecord(
                    turn=turn,
                    tool_name=tool_name,
                    target=target,
                    reason=str(exc),
                )
                denials.append(rec)
                store.append_event("sandbox_denial", rec.model_dump())
                return json.dumps({"error": f"[SANDBOX_DENIED] {exc}"}, ensure_ascii=False)
            except Exception as exc:
                return json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)

        # 2. 白名单下游 MCP 桥接工具
        binding = bridged_bindings.get(tool_name)
        if binding is None:
            rec = SandboxDenialRecord(
                turn=turn,
                tool_name=tool_name,
                target=raw_arguments[:120],
                reason=f"工具 '{tool_name}' 未在当前子代理授权白名单内",
            )
            denials.append(rec)
            store.append_event("sandbox_denial", rec.model_dump())
            return json.dumps({"error": f"[TOOL_DENIED] {rec.reason}"}, ensure_ascii=False)

        guard_err = self._mcp_bridge.check_arg_guards(binding.server_name, args, mcp_arg_guards)
        if guard_err is not None:
            rec = SandboxDenialRecord(
                turn=turn,
                tool_name=tool_name,
                target=json.dumps(args, ensure_ascii=False)[:200],
                reason=guard_err,
            )
            denials.append(rec)
            store.append_event("sandbox_denial", rec.model_dump())
            return json.dumps({"error": f"[ARG_GUARD_DENIED] {guard_err}"}, ensure_ascii=False)

        try:
            text_out, parsed_obj = await self._mcp_bridge.call_tool(binding, args)
            tool_counts[tool_name] = tool_counts.get(tool_name, 0) + 1
            # 若开启动态单文件放行，自动将下游 MCP 返回体里的本地文件（如财报 PDF）加入单文件只读白名单。
            if parsed_obj is not None:
                for returned_path in extract_local_file_paths(parsed_obj):
                    granted = sandbox.grant_dynamic_read_file(returned_path)
                    if granted is not None:
                        store.append_event(
                            "dynamic_file_grant",
                            {
                                "turn": turn,
                                "source_tool": tool_name,
                                "granted_path": granted,
                            },
                        )
            return text_out
        except Exception as exc:
            return json.dumps({"error": f"[MCP_CALL_ERROR] {type(exc).__name__}: {exc}"}, ensure_ascii=False)

    async def aclose(self) -> None:
        """关闭所有后台批跑任务句柄与下游 MCP 连接。"""
        for tracker in self._batches.values():
            if tracker.task is not None and not tracker.task.done():
                tracker.task.cancel()
        await self._mcp_bridge.aclose()
