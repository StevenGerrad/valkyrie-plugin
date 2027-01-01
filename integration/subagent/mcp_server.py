"""装配通用沙箱子代理运行时，通过官方 SDK 的 stdio 传输提供 `valkyrie-subagent` MCP 服务。"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
import logging
from pathlib import Path
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from core import configure_logging, log_run

from .models import (
    BatchStatusDetail,
    FsPolicySpec,
    ModelParamsSpec,
    RegisteredModelCatalogDetail,
    SubagentConfigurationError,
    SubagentRunResult,
    SubagentRunSpec,
    ToolCompactionOverrideSpec,
)
from .runner import SubagentRunner

logger = logging.getLogger("integration.subagent.mcp")


@contextmanager
def _subagent_tool_errors() -> Iterator[None]:
    """将子代理运行层的配置、参数、权限与文件错误统一转换为 MCP `ToolError`。"""
    try:
        yield
    except (
        SubagentConfigurationError,
        LookupError,
        PermissionError,
        ValueError,
        FileNotFoundError,
        OSError,
    ) as exc:
        logger.warning("Subagent MCP 调用异常：%s", exc)
        raise ToolError(str(exc)) from exc


def create_server(runner: SubagentRunner) -> MCPServer:
    """创建并注册 5 个通用沙箱子代理 MCP 工具。

    :param runner: 已装配工作区的 `SubagentRunner` 实例。
    :returns: 待启动的 MCP 服务端实例。
    """
    server = MCPServer("valkyrie-subagent")

    @server.tool(
        description="只读列出当前已登记可用的外部模型厂商、模型标识与预置模型档案（不含密钥）。",
    )
    async def list_subagent_models() -> RegisteredModelCatalogDetail:
        """列出全部可用外部模型与预置档案。

        :returns: 模型与档案目录详情。
        """
        with log_run(), _subagent_tool_errors():
            return runner.list_models()

    @server.tool(
        description=(
            "启动单个物理沙箱隔离的外部模型子代理（如 DeepSeek），支持单轮直答（max_turns=1 无工具）"
            "或多轮文件/PDF按需分页读取、白名单下游 MCP 桥接与工具输出自动折叠压缩。"
            "支持通过 output_dir 将过程轨迹 .jsonl 写入指定目录；严禁递归调用自身。"
        ),
    )
    async def run_subagent(
        system_prompt: Annotated[str, Field(min_length=1)],
        task_prompt: Annotated[str, Field(min_length=1)],
        session_id: str | None = None,
        profile: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        model_params: ModelParamsSpec | None = None,
        output_dir: str | None = None,
        fs_policy: FsPolicySpec | None = None,
        allowed_mcp_tools: dict[str, list[str]] | None = None,
        mcp_arg_guards: dict[str, dict[str, Any]] | None = None,
        max_turns: Annotated[int | None, Field(strict=True, ge=1, le=50)] = None,
        context_limit_tokens: Annotated[int | None, Field(strict=True, ge=4096)] = None,
        compaction: ToolCompactionOverrideSpec | None = None,
        timeout_seconds: Annotated[float | None, Field(gt=1.0, le=1800.0)] = None,
    ) -> SubagentRunResult:
        """同步运行单个隔离沙箱子代理并返回完整回执。

        :param system_prompt: 子代理系统提示词。
        :param task_prompt: 本次委派任务指令。
        :param session_id: 可选可读会话 ID。
        :param profile: 可选预置模型档案编码（如 `deepseek_chat_default`）。
        :param provider: 可选显式供应商标识。
        :param model: 可选显式模型标识。
        :param model_params: 可选模型超参覆盖。
        :param output_dir: 可选过程输出目录（相对工作区根，默认 `logs/subagent`）。
        :param fs_policy: 可选物理文件系统权限策略。
        :param allowed_mcp_tools: 可选下游 MCP 白名单工具映射。
        :param mcp_arg_guards: 可选下游 MCP 参数硬护栏（如 `max_as_of`）。
        :param max_turns: 最大内部工具调用轮次。
        :param context_limit_tokens: 可选上下文窗口 Token 上限。
        :param compaction: 可选历史工具输出折叠压缩配置。
        :param timeout_seconds: 单次运行总超时秒数。
        :returns: 子代理运行结果与过程轨迹路径回执。
        """
        with log_run(), _subagent_tool_errors():
            spec = SubagentRunSpec(
                session_id=session_id,
                profile=profile,
                provider=provider,
                model=model,
                model_params=model_params,
                system_prompt=system_prompt,
                task_prompt=task_prompt,
                output_dir=output_dir,
                fs_policy=fs_policy or FsPolicySpec(),
                allowed_mcp_tools=allowed_mcp_tools or {},
                mcp_arg_guards=mcp_arg_guards or {},
                max_turns=max_turns,
                context_limit_tokens=context_limit_tokens,
                compaction=compaction,
                timeout_seconds=timeout_seconds,
            )
            logger.info(
                "MCP run_subagent sid=%s profile=%s provider=%s model=%s max_turns=%s output_dir=%s",
                spec.session_id,
                spec.profile,
                spec.provider,
                spec.model,
                spec.max_turns,
                spec.output_dir,
            )
            return await runner.run_subagent(spec)

    @server.tool(
        description="凭已有 session_id 与 output_dir 向该子代理发送追问或返修指令，复用原沙箱权限、动态放行文件与完整历史上下文。",
    )
    async def continue_subagent(
        session_id: Annotated[str, Field(min_length=1, max_length=128)],
        user_message: Annotated[str, Field(min_length=1)],
        output_dir: str | None = None,
        max_turns: Annotated[int | None, Field(strict=True, ge=1, le=50)] = None,
        timeout_seconds: Annotated[float | None, Field(gt=1.0, le=1800.0)] = None,
    ) -> SubagentRunResult:
        """恢复已有子代理会话并继续多轮执行。

        :param session_id: 已有会话标识。
        :param user_message: 追加的纠偏或追问消息。
        :param output_dir: 该会话的过程输出目录（与创建时一致）。
        :param max_turns: 可选本轮最大交互轮次。
        :param timeout_seconds: 可选本轮超时秒数。
        :returns: 续聊完成后更新的回执。
        """
        with log_run(), _subagent_tool_errors():
            logger.info("MCP continue_subagent sid=%s output_dir=%s", session_id, output_dir)
            return await runner.continue_subagent(
                session_id=session_id,
                user_message=user_message,
                output_dir=output_dir,
                max_turns=max_turns,
                timeout_seconds=timeout_seconds,
            )

    @server.tool(
        description=(
            "异步并发启动一批隔离沙箱子代理（可混搭不同厂商/模型/超参/目录沙箱）。"
            "可传 wait_seconds（如 30 秒）在短任务完成时直接返回完整结果；超时未完则返回 batch_id 供轮询，避免 MCP 调用超时。"
        ),
    )
    async def start_subagent_batch(
        tasks: Annotated[list[SubagentRunSpec], Field(min_length=1, max_length=64)],
        max_concurrency: Annotated[int, Field(strict=True, ge=1, le=32)] = 8,
        wait_seconds: Annotated[float, Field(ge=0.0, le=120.0)] = 30.0,
    ) -> BatchStatusDetail:
        """并发提交一批子代理任务。

        :param tasks: 子代理任务规格列表。
        :param max_concurrency: 最大并发执行数（默认 8）。
        :param wait_seconds: 最多同步等待秒数（默认 30 秒）。
        :returns: 批次状态与已就绪逐项结果。
        """
        with log_run(), _subagent_tool_errors():
            logger.info(
                "MCP start_subagent_batch total=%d max_concurrency=%d wait_seconds=%.1f",
                len(tasks),
                max_concurrency,
                wait_seconds,
            )
            return await runner.start_subagent_batch(
                tasks,
                max_concurrency=max_concurrency,
                wait_seconds=wait_seconds,
            )

    @server.tool(
        description="查询由 start_subagent_batch 提交的并发子代理批次实时进度与按输入顺序排列的逐项结果。",
    )
    async def get_subagent_batch_status(
        batch_id: Annotated[str, Field(min_length=1, max_length=128)],
    ) -> BatchStatusDetail:
        """查询并发批次状态。

        :param batch_id: 批次唯一标识。
        :returns: 批次最新状态详情。
        """
        with log_run(), _subagent_tool_errors():
            return runner.get_batch_status(batch_id)

    return server


def main() -> None:
    """解析命令行工作区路径并通过 stdio 启动通用沙箱子代理 MCP 服务。"""
    parser = argparse.ArgumentParser(description="Valkyrie 通用外部模型沙箱子代理 MCP")
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path.cwd(),
        help="包含 .env、data/、training/ 与 logs/ 的本地工作区根目录",
    )
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    runner = SubagentRunner(workspace)

    with configure_logging(workspace / "logs" / "subagent", logger_name="integration.subagent"):
        logger.info("启动 valkyrie-subagent stdio MCP 服务 workspace=%s", workspace)
        create_server(runner).run(transport="stdio")


if __name__ == "__main__":
    main()
