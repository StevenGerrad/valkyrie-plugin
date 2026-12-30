"""管理沙箱子代理会话的过程轨迹（`.jsonl`）、完整消息状态与汇总元数据持久化。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

from core.file import contained_path, read_json, save

#: 未指定过程输出目录时的默认工作区相对路径。
DEFAULT_OUTPUT_DIR = "logs/subagent"
_SAFE_SESSION_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")


def utc_now_iso() -> str:
    """生成 UTC ISO-8601 时间戳字符串。

    :returns: 带时区偏移的标准时间字符串。
    """
    return datetime.now(timezone.utc).isoformat()


def generate_session_id(prefix: str = "sub") -> str:
    """生成时间戳加随机短码的唯一子代理会话标识。

    :param prefix: 可读前缀。
    :returns: 合法的会话标识字符串。
    """
    ts = datetime.now(timezone.utc).strftime("%y%m%d_%H%M%S")
    return f"{prefix}_{ts}_{uuid4().hex[:8]}"


class SubagentSessionStore:
    """负责单次子代理会话的逐轮增量轨迹写入、状态快照落盘与续聊状态恢复。"""

    def __init__(
        self,
        workspace_root: Path,
        output_dir: str | None,
        session_id: str,
    ) -> None:
        """初始化并校验会话落盘目录边界。

        :param workspace_root: 本地工作区根目录。
        :param output_dir: 可选工作区相对输出目录；为空时默认 `logs/subagent`。
        :param session_id: 唯一会话标识。
        :raises ValueError: 会话标识非法或输出目录越出工作区根目录。
        """
        if not _SAFE_SESSION_RE.fullmatch(session_id):
            raise ValueError(f"非法的 session_id：{session_id}")
        self._workspace_root = workspace_root.resolve()
        rel_dir = (output_dir or DEFAULT_OUTPUT_DIR).strip()
        if not rel_dir:
            rel_dir = DEFAULT_OUTPUT_DIR
        self._dir = contained_path(self._workspace_root, rel_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self.output_dir_rel = self._dir.relative_to(self._workspace_root).as_posix()
        self.session_id = session_id
        self.trace_file = contained_path(self._dir, f"{session_id}.jsonl")
        self.meta_file = contained_path(self._dir, f"{session_id}.meta.json")
        self.messages_file = contained_path(self._dir, f"{session_id}.messages.json")

    @property
    def trace_rel_path(self) -> str:
        """返回逐轮过程日志相对工作区的 POSIX 路径。"""
        return self.trace_file.relative_to(self._workspace_root).as_posix()

    @property
    def meta_rel_path(self) -> str:
        """返回汇总元数据文件相对工作区的 POSIX 路径。"""
        return self.meta_file.relative_to(self._workspace_root).as_posix()

    def append_event(self, event_type: str, payload: dict[str, Any]) -> None:
        """向 `.jsonl` 轨迹文件追加一条带时间戳的原子过程记录并立即落盘。

        :param event_type: 事件类别（如 `session_start`、`assistant_turn`、`tool_result`、`compaction`、`sandbox_denial`、`session_end`）。
        :param payload: 事件结构化数据。
        """
        record = {
            "timestamp": utc_now_iso(),
            "session_id": self.session_id,
            "event": event_type,
            **payload,
        }
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with self.trace_file.open("a", encoding="utf-8") as stream:
            stream.write(line)
            stream.flush()

    def save_checkpoint(
        self,
        *,
        meta: dict[str, Any],
        messages: list[dict[str, Any]],
        dynamic_read_files: list[str],
    ) -> None:
        """原子保存会话汇总元数据与完整消息状态，支持后续审计与 `continue_subagent` 续聊。

        :param meta: 会话汇总元数据字典（含厂商、模型、权限策略、用量、工具计数与最终状态）。
        :param messages: 内存中累加的完整原始消息列表（未经压缩删改）。
        :param dynamic_read_files: 本会话经下游 MCP 动态放行的单文件只读路径列表。
        """
        save(self.meta_file, meta)
        save(
            self.messages_file,
            {
                "session_id": self.session_id,
                "saved_at": utc_now_iso(),
                "dynamic_read_files": sorted(set(dynamic_read_files)),
                "messages": messages,
            },
        )

    def load_checkpoint(self) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
        """加载已持久化的会话元数据、完整消息列表与动态授权单文件清单。

        :returns: `(meta, messages, dynamic_read_files)` 三元组。
        :raises FileNotFoundError: 对应会话文件不存在。
        """
        if not self.meta_file.exists() or not self.messages_file.exists():
            raise FileNotFoundError(
                f"未找到会话 '{self.session_id}' 的持久化状态（目录：{self.output_dir_rel}）",
            )
        meta = read_json(self.meta_file)
        msg_state = read_json(self.messages_file)
        messages = list(msg_state.get("messages", []))
        dynamic_files = list(msg_state.get("dynamic_read_files", []))
        return meta, messages, dynamic_files
