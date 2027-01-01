"""针对历史工具返回结果的无损折叠压缩器（零额外模型调用、保持工具配对完整性）。"""

from __future__ import annotations

import json
from typing import Any

from .models import ToolCompactionSpec


def estimate_text_tokens(text: str) -> int:
    """按中英文混合保守权重估算单段文本的 Token 数量。

    :param text: 待估算文本字符串。
    :returns: 保守估算的 Token 数。
    """
    if not text:
        return 0
    non_ascii = sum(1 for ch in text if ord(ch) > 127)
    ascii_chars = len(text) - non_ascii
    return int(non_ascii * 1.15 + ascii_chars * 0.35) + 4


def estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    """估算当前多轮消息列表的总输入 Token 规模。

    :param messages: OpenAI Chat Completions 兼容消息列表。
    :returns: 保守估算的总 Token 数。
    """
    total = 0
    for msg in messages:
        total += 6
        content = msg.get("content")
        if isinstance(content, str):
            total += estimate_text_tokens(content)
        reasoning = msg.get("reasoning_content")
        if isinstance(reasoning, str):
            total += estimate_text_tokens(reasoning)
        tool_calls = msg.get("tool_calls")
        if isinstance(tool_calls, list) and tool_calls:
            total += estimate_text_tokens(json.dumps(tool_calls, ensure_ascii=False))
    return total


def _build_tool_call_meta(messages: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    """从历史 assistant 消息中建立 `tool_call_id -> (工具名, 精简参数摘要)` 索引。

    :param messages: 完整消息列表。
    :returns: 工具调用元数据映射字典。
    """
    meta: dict[str, tuple[str, str]] = {}
    for msg in messages:
        if msg.get("role") != "assistant":
            continue
        for call in msg.get("tool_calls") or []:
            cid = str(call.get("id", ""))
            fn = call.get("function") or {}
            name = str(fn.get("name", "tool"))
            raw_args = str(fn.get("arguments", ""))
            short_args = raw_args if len(raw_args) <= 120 else raw_args[:117] + "..."
            if cid:
                meta[cid] = (name, short_args)
    return meta


def build_compacted_active_messages(
    messages: list[dict[str, Any]],
    *,
    context_limit_tokens: int,
    spec: ToolCompactionSpec,
) -> tuple[list[dict[str, Any]], bool, int]:
    """在活跃上下文触及阈值时，将早期轮次的大型工具输出原地折叠为可逆短存根。

    该方法**绝不修改传入的原始 `messages` 列表**，也绝不删除任何 `tool_call` 或 `tool` 消息条目，
    仅替换较早轮次中体积超标的 `role == "tool"` 正文，彻底杜绝 API 400 孤立工具配对报错，
    同时磁盘日志永远保持 100% 无损原始记录。

    :param messages: 内存中的完整原始多轮消息列表。
    :param context_limit_tokens: 当前模型的上下文窗口 Token 上限。
    :param spec: 工具输出折叠压缩配置。
    :returns: `(发送给 API 的活跃消息视图, 本轮是否实际执行了折叠, 被折叠的工具输出条数)`。
    """
    if not spec.enabled or not messages:
        return [dict(m) for m in messages], False, 0

    threshold = int(context_limit_tokens * spec.trigger_ratio)
    estimated = estimate_messages_tokens(messages)
    if estimated < threshold:
        return [dict(m) for m in messages], False, 0

    # 找到全部 assistant 轮次的起始下标，保护最近 keep_recent_turns 轮原文不动。
    assistant_indices = [idx for idx, m in enumerate(messages) if m.get("role") == "assistant"]
    if len(assistant_indices) <= spec.keep_recent_turns:
        return [dict(m) for m in messages], False, 0

    protected_start = assistant_indices[-spec.keep_recent_turns]
    call_meta = _build_tool_call_meta(messages)

    active: list[dict[str, Any]] = []
    folded_count = 0
    for idx, msg in enumerate(messages):
        copied = dict(msg)
        if (
            idx < protected_start
            and copied.get("role") == "tool"
            and isinstance(copied.get("content"), str)
            and len(copied["content"]) >= spec.min_tool_chars_to_fold
        ):
            raw_text = copied["content"]
            call_id = str(copied.get("tool_call_id", ""))
            tool_name, short_args = call_meta.get(call_id, ("tool", ""))
            head_preview = raw_text[:180].replace("\n", " ").strip()
            copied["content"] = (
                f"[历史工具输出已折叠] tool={tool_name} args={short_args} "
                f"orig_chars={len(raw_text)} | 开头摘要：{head_preview}... "
                f"（完整原文已无损留存于轨迹日志；请直接沿用前文已提取的事实推进，严禁反复重读同一页码区间导致死循环）"
            )
            folded_count += 1
        active.append(copied)

    return active, folded_count > 0, folded_count
