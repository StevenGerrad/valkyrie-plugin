"""提供面向多轮工具调用（Function Calling）子代理的异步文本模型后端。"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import os
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from ..config import load_config_section
from .catalog import ChatModelCatalog
from .configured import _read_environment_file
from .contracts import ChatBackendError, ChatErrorKind


@dataclass(frozen=True)
class ToolCallInfo:
    """表示模型单轮输出中的一次工具调用请求。"""

    #: 模型或网关分配的工具调用唯一标识。
    id: str
    #: 目标工具名称。
    name: str
    #: JSON 字符串格式的原始参数负载。
    arguments: str


@dataclass(frozen=True)
class ToolTurnUsage:
    """记录单轮模型调用的精确 Token 与前缀缓存命中统计。"""

    #: 本轮输入总 Token 数。
    prompt_tokens: int = 0
    #: 本轮输出总 Token 数。
    completion_tokens: int = 0
    #: 本轮合计 Token 数。
    total_tokens: int = 0
    #: 本轮输入中命中前缀缓存的 Token 数。
    cache_hit_tokens: int = 0


@dataclass(frozen=True)
class ToolTurnResponse:
    """表示一次异步多轮对话调用的完整结构化响应。"""

    #: 模型返回的可见正文内容（仅发起工具调用时可能为空串）。
    content: str = ""
    #: 模型返回的内部思考内容（如 DeepSeek 思考模式），无思考字段时为空串。
    reasoning_content: str = ""
    #: 本轮模型请求调用的工具列表。
    tool_calls: tuple[ToolCallInfo, ...] = ()
    #: 供应商返回的结束原因（如 `stop`、`tool_calls`、`length`）。
    finish_reason: str = "stop"
    #: 本轮 Token 用量统计。
    usage: ToolTurnUsage = field(default_factory=ToolTurnUsage)


class ToolChatBackend(Protocol):
    """约定支持多轮消息列表与工具调用的异步模型调用协议。"""

    #: 已绑定的供应商标识。
    provider: str
    #: 已绑定的模型标识。
    model: str

    async def complete_turn(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        max_tokens: int | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> ToolTurnResponse:
        """向模型提交当前多轮消息列表与可选工具定义，返回单轮结构化响应。

        :param messages: OpenAI Chat Completions 兼容消息列表。
        :param tools: 可选的工具 schema 列表。
        :param temperature: 可选采样温度覆盖值。
        :param top_p: 可选核采样概率覆盖值。
        :param max_tokens: 可选单轮最大输出 Token 上限。
        :param extra_body: 可选供应商扩展字段，与渠道默认扩展字段合并。
        :returns: 单轮模型响应详情。
        :raises ChatBackendError: 请求失败、鉴权异常、超时或响应不完整。
        """
        ...

    async def aclose(self) -> None:
        """释放底层异步 HTTP 连接池资源。"""
        ...


class _OpenAIAsyncToolChatBackend:
    """基于 AsyncOpenAI 实现的多轮工具调用文本后端。"""

    def __init__(
        self,
        client: Any,
        provider: str,
        model: str,
        default_extra_body: dict[str, Any],
    ) -> None:
        """初始化异步多轮模型后端。

        :param client: 已配置服务地址、密钥与超时的 AsyncOpenAI 客户端。
        :param provider: 供应商标识。
        :param model: 模型标识。
        :param default_extra_body: 集中配置中的默认供应商扩展参数。
        """
        self._client = client
        self.provider = provider
        self.model = model
        self._default_extra_body = dict(default_extra_body)

    async def complete_turn(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        max_tokens: int | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> ToolTurnResponse:
        """发送一轮异步 Chat Completions 请求并归一化正文、思考、工具调用与用量。

        :param messages: 当前完整多轮消息列表。
        :param tools: 可选工具定义列表。
        :param temperature: 可选采样温度。
        :param top_p: 可选核采样阈值。
        :param max_tokens: 可选最大输出 Token 数。
        :param extra_body: 可选供应商扩展请求体，优先级高于默认配置。
        :returns: 归一化后的单轮响应对象。
        :raises ChatBackendError: 发生网络、超时、限流、鉴权或响应截断错误。
        """
        merged_extra = dict(self._default_extra_body)
        if extra_body:
            merged_extra.update(extra_body)

        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if temperature is not None:
            kwargs["temperature"] = temperature
        if top_p is not None:
            kwargs["top_p"] = top_p
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        if merged_extra:
            kwargs["extra_body"] = merged_extra

        import httpx
        from openai import APIError
        from .client import _error_kind

        try:
            response = await self._client.chat.completions.create(**kwargs)
        except APIError as exc:
            raise ChatBackendError(_error_kind(exc), self.provider, self.model, detail=str(exc)) from None
        except httpx.TimeoutException:
            raise ChatBackendError(ChatErrorKind.TIMEOUT, self.provider, self.model) from None
        except httpx.TransportError:
            raise ChatBackendError(ChatErrorKind.CONNECTION, self.provider, self.model) from None
        except ValueError:
            raise ChatBackendError(ChatErrorKind.INCOMPLETE_RESPONSE, self.provider, self.model) from None

        choices = getattr(response, "choices", None)
        if not choices:
            raise ChatBackendError(ChatErrorKind.INCOMPLETE_RESPONSE, self.provider, self.model)

        choice = choices[0]
        message = choice.message
        content = getattr(message, "content", None) or ""
        reasoning = getattr(message, "reasoning_content", None) or ""
        raw_calls = getattr(message, "tool_calls", None) or []
        parsed_calls = tuple(
            ToolCallInfo(
                id=str(getattr(call, "id", "")),
                name=str(getattr(call.function, "name", "")),
                arguments=str(getattr(call.function, "arguments", "") or "{}"),
            )
            for call in raw_calls
            if getattr(call, "function", None) is not None
        )
        finish_reason = str(getattr(choice, "finish_reason", None) or "")
        usage = _extract_usage(getattr(response, "usage", None))
        return ToolTurnResponse(
            content=content,
            reasoning_content=reasoning,
            tool_calls=parsed_calls,
            finish_reason=finish_reason,
            usage=usage,
        )

    async def aclose(self) -> None:
        """关闭底层异步 HTTP 客户端。"""
        await self._client.close()


def _extract_usage(raw_usage: Any) -> ToolTurnUsage:
    """兼容不同 OpenAI 风格供应商的 Token 与缓存命中字段。

    :param raw_usage: SDK 返回的 usage 对象或空值。
    :returns: 归一化后的 `ToolTurnUsage`。
    """
    if raw_usage is None:
        return ToolTurnUsage()
    prompt_tokens = int(getattr(raw_usage, "prompt_tokens", 0) or 0)
    completion_tokens = int(getattr(raw_usage, "completion_tokens", 0) or 0)
    total_tokens = int(getattr(raw_usage, "total_tokens", 0) or (prompt_tokens + completion_tokens))
    cache_hit = int(getattr(raw_usage, "prompt_cache_hit_tokens", 0) or 0)
    if cache_hit == 0:
        details = getattr(raw_usage, "prompt_tokens_details", None)
        if details is not None:
            cache_hit = int(getattr(details, "cached_tokens", 0) or 0)
    return ToolTurnUsage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        cache_hit_tokens=cache_hit,
    )


def create_tool_chat_backend(
    *,
    api_key: str,
    provider: str | None = None,
    model: str | None = None,
    timeout_seconds: float | None = None,
) -> ToolChatBackend:
    """按集中配置创建异步多轮工具调用模型后端。

    :param api_key: 对应渠道的 API Key。
    :param provider: 可选供应商标识，省略时使用默认渠道。
    :param model: 可选模型标识，省略时使用所选渠道登记的首个模型。
    :param timeout_seconds: 可选单次请求超时秒数覆盖值。
    :returns: 可供异步子代理循环调用的模型后端。
    :raises ChatBackendError: 密钥为空、模型未登记或配置非法。
    """
    if not isinstance(api_key, str) or not api_key.strip():
        raise ChatBackendError(ChatErrorKind.CONFIGURATION)

    try:
        config = load_config_section("llm")
        catalog = ChatModelCatalog(config)
        if model is None:
            requested_provider = config["default_provider"] if provider is None else provider
            selection = next(item for item in catalog.list_models() if item.provider == requested_provider)
        else:
            selection = catalog.resolve(provider=provider, model=model)
        settings = config["providers"][selection.provider]
        base_url = settings["base_url"]
        timeout = config["timeout_seconds"] if timeout_seconds is None else timeout_seconds
        extra = settings.get("extra_body", {})
        url = urlsplit(base_url)
    except (AttributeError, KeyError, OSError, StopIteration, TypeError, ValueError):
        raise ChatBackendError(ChatErrorKind.CONFIGURATION, provider, model) from None

    if (
        url.scheme != "https" or not url.hostname or url.username is not None
        or type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0
        or not isinstance(extra, dict)
        or {"model", "messages", "tools", "tool_choice", "stream"}.intersection(extra)
    ):
        raise ChatBackendError(ChatErrorKind.CONFIGURATION, selection.provider, selection.model)

    try:
        from openai import AsyncOpenAI
    except ImportError:
        raise ChatBackendError(
            ChatErrorKind.CONFIGURATION,
            selection.provider,
            selection.model,
            detail="请先安装 llm 可选依赖",
        ) from None

    client = AsyncOpenAI(
        api_key=api_key.strip(),
        base_url=base_url,
        timeout=float(timeout),
        max_retries=1,
    )
    return _OpenAIAsyncToolChatBackend(client, selection.provider, selection.model, extra)


def create_configured_tool_chat_backend(
    *,
    project_root: str | Path,
    provider: str | None = None,
    model: str | None = None,
    timeout_seconds: float | None = None,
) -> ToolChatBackend:
    """结合运行环境与项目根目录 `.env` 密钥配置创建异步多轮工具调用后端。

    :param project_root: 包含 `.env` 的工作区根目录。
    :param provider: 可选供应商标识。
    :param model: 可选模型标识。
    :param timeout_seconds: 可选单次请求超时秒数。
    :returns: 已绑定密钥和渠道配置的异步模型后端。
    :raises ChatBackendError: 配置缺失、密钥未设置或模型未登记。
    """
    settings = _read_environment_file(Path(project_root) / ".env")
    config = load_config_section("llm")
    catalog = ChatModelCatalog(config)
    if provider is None and model is None:
        default_provider = (
            os.environ.get("VALKYRIE_LLM_PROVIDER", "").strip()
            or settings.get("VALKYRIE_LLM_PROVIDER")
            or config["default_provider"]
        ).strip().lower()
        selection = next(
            (item for item in catalog.list_models() if item.provider == default_provider),
            None,
        )
        if selection is None:
            raise ChatBackendError(ChatErrorKind.CONFIGURATION, default_provider, None)
    elif model is None:
        selection = next(
            (item for item in catalog.list_models() if item.provider == provider),
            None,
        )
        if selection is None:
            raise ChatBackendError(ChatErrorKind.CONFIGURATION, provider, None)
    else:
        try:
            selection = catalog.resolve(provider=provider, model=model)
        except ValueError:
            raise ChatBackendError(ChatErrorKind.CONFIGURATION, provider, model) from None

    key_name = f"{selection.provider.upper()}_API_KEY"
    api_key = os.environ.get(key_name, "").strip() or settings.get(key_name, "")
    if not api_key:
        raise ChatBackendError(
            ChatErrorKind.CONFIGURATION,
            selection.provider,
            selection.model,
            detail=f"请在运行环境或项目根目录的 .env 中设置 {key_name}",
        )
    return create_tool_chat_backend(
        api_key=api_key,
        provider=selection.provider,
        model=selection.model,
        timeout_seconds=timeout_seconds,
    )
