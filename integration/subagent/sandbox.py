"""提供物理级目录沙箱、动态单文件只读放行、文本分页读写与 PDF 按需分页读取工具。"""

from __future__ import annotations

from fnmatch import fnmatch
import json
from pathlib import Path
from typing import Any

from core.file import atomic, contained_path

from .models import FsPolicySpec

#: 单次 `read_text_file` 最多返回行数。
MAX_TEXT_LINES_PER_READ = 400
#: 单次 `read_text_file` 最多返回字符数。
MAX_TEXT_CHARS_PER_READ = 32_000
#: 单次 `read_pdf_pages` 最多读取页数硬上限（严禁一次倾倒百页财报全文）。
MAX_PDF_PAGES_PER_READ = 10
#: 单次 `read_pdf_pages` 最多返回字符数。
MAX_PDF_CHARS_PER_READ = 32_000


class SandboxPermissionError(PermissionError):
    """表示子代理工具调用触犯沙箱路径白名单或黑名单而被硬拦截。"""


class WorkspaceSandbox:
    """按 `FsPolicySpec` 对子代理的文件读写与 PDF 按需读取施加硬物理隔离。"""

    def __init__(
        self,
        workspace_root: Path,
        policy: FsPolicySpec,
        *,
        initial_dynamic_read_files: list[str] | None = None,
    ) -> None:
        """初始化工作区沙箱，并预解析全部允许的根目录。

        :param workspace_root: 本地工作区根目录。
        :param policy: 本次子代理会话的文件权限策略。
        :param initial_dynamic_read_files: 续聊时恢复的历史动态放行只读文件路径列表。
        """
        self._workspace_root = workspace_root.resolve()
        self._policy = policy
        self._write_roots = [
            contained_path(self._workspace_root, root)
            for root in policy.write_roots
            if root.strip()
        ]
        # 写目录天然具备读权限。
        read_candidates = [*policy.read_roots, *policy.write_roots]
        self._read_roots = [
            contained_path(self._workspace_root, root)
            for root in read_candidates
            if root.strip()
        ]
        self._mcp_file_roots = [
            contained_path(self._workspace_root, root)
            for root in policy.mcp_returned_file_roots
            if root.strip()
        ]
        self._dynamic_read_files: set[Path] = set()
        for raw in initial_dynamic_read_files or []:
            self.grant_dynamic_read_file(raw)

    @property
    def has_read_capability(self) -> bool:
        """判断当前会话是否可能读取本地文件（静态读目录或开启动态 MCP 文件放行）。"""
        return bool(self._read_roots or self._dynamic_read_files or self._policy.allow_mcp_returned_files)

    @property
    def has_write_capability(self) -> bool:
        """判断当前会话是否拥有任何写入目录权限。"""
        return bool(self._write_roots)

    @property
    def dynamic_read_files_rel(self) -> list[str]:
        """返回全部已动态授权的单文件相对路径列表（供断点续聊持久化）。"""
        return sorted(p.relative_to(self._workspace_root).as_posix() for p in self._dynamic_read_files)

    def grant_dynamic_read_file(self, raw_path: str) -> str | None:
        """将下游受控 MCP（如带时间锁的 `valkyrie-scenario`）返回的本地文件路径加入单文件只读白名单。

        :param raw_path: 下游 MCP 返回的相对或绝对文件路径。
        :returns: 成功加入白名单的相对路径；未开启策略或路径越界时返回 None。
        """
        if not self._policy.allow_mcp_returned_files or not raw_path.strip():
            return None
        try:
            resolved = self._resolve_within_workspace(raw_path)
        except SandboxPermissionError:
            return None
        if self._matches_deny_glob(resolved):
            return None
        if self._mcp_file_roots and not any(self._is_under(resolved, root) for root in self._mcp_file_roots):
            return None
        if not resolved.exists() or not resolved.is_file():
            return None
        self._dynamic_read_files.add(resolved)
        return resolved.relative_to(self._workspace_root).as_posix()

    def _resolve_within_workspace(self, raw_path: str) -> Path:
        """将相对或绝对路径规范化，并确保严格落在工作区根目录内。

        :param raw_path: 模型传入的路径字符串。
        :returns: 规范化后的工作区内绝对路径。
        :raises SandboxPermissionError: 路径为空或逃逸出工作区根目录。
        """
        cleaned = raw_path.strip()
        if not cleaned:
            raise SandboxPermissionError("路径参数不能为空")
        candidate = Path(cleaned)
        if candidate.is_absolute():
            resolved = candidate.resolve()
            if not self._is_under(resolved, self._workspace_root):
                raise SandboxPermissionError(f"禁止访问工作区外的绝对路径：{raw_path}")
            return resolved
        try:
            return contained_path(self._workspace_root, cleaned)
        except ValueError as exc:
            raise SandboxPermissionError(f"禁止路径逃逸：{raw_path}") from exc

    @staticmethod
    def _is_under(target: Path, root: Path) -> bool:
        """判断 `target` 是否等于或位于 `root` 之下。"""
        try:
            target.relative_to(root)
            return True
        except ValueError:
            return False

    def _matches_deny_glob(self, resolved: Path) -> bool:
        """检查工作区内路径是否命中 `deny_globs` 黑名单。"""
        if not self._policy.deny_globs:
            return False
        rel = resolved.relative_to(self._workspace_root).as_posix()
        name = resolved.name
        for pat in self._policy.deny_globs:
            if fnmatch(rel, pat) or fnmatch(name, pat) or (
                pat.startswith("**/") and fnmatch(rel, pat[3:])
            ):
                return True
        return False

    def _check_read_path(self, raw_path: str, *, allow_dir: bool = False) -> Path:
        """校验目标路径是否具备只读权限（静态读目录或动态单文件精确命中）。

        :param raw_path: 待校验路径。
        :param allow_dir: 是否允许读取目录本身（`list_dir` 仅允许静态读目录）。
        :returns: 校验通过的规范绝对路径。
        :raises SandboxPermissionError: 路径越界、命中黑名单或未被授权。
        """
        resolved = self._resolve_within_workspace(raw_path)
        if self._matches_deny_glob(resolved):
            raise SandboxPermissionError(f"路径命中安全黑名单禁止访问：{raw_path}")
        if any(self._is_under(resolved, root) for root in self._read_roots):
            return resolved
        if not allow_dir and resolved in self._dynamic_read_files:
            return resolved
        raise SandboxPermissionError(f"越界只读拦截：路径 '{raw_path}' 不在授权目录或动态单文件白名单内")

    def _check_write_path(self, raw_path: str) -> Path:
        """校验目标路径是否严格位于静态允许写入目录内。

        :param raw_path: 待写入路径。
        :returns: 校验通过的规范绝对路径。
        :raises SandboxPermissionError: 无写入权限、越界或命中黑名单。
        """
        if not self._write_roots:
            raise SandboxPermissionError("当前子代理为严格只读模式，禁止任何文件写入操作")
        resolved = self._resolve_within_workspace(raw_path)
        if self._matches_deny_glob(resolved):
            raise SandboxPermissionError(f"路径命中安全黑名单禁止写入：{raw_path}")
        if any(self._is_under(resolved, root) for root in self._write_roots):
            return resolved
        raise SandboxPermissionError(f"越界写入拦截：路径 '{raw_path}' 不在授权写入目录内")

    def openai_tool_schemas(self) -> list[dict[str, Any]]:
        """按当前会话实际拥有的读写权限，生成最小权限集 OpenAI 工具定义列表。

        :returns: 暴露给大模型的工具定义列表。
        """
        tools: list[dict[str, Any]] = []
        if self._read_roots:
            tools.append({
                "type": "function",
                "function": {
                    "name": "sandbox_list_dir",
                    "description": "列出授权目录内的子目录与文件相对路径（自动隐藏黑名单文件）。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "要列出的目录路径（工作区相对路径或绝对路径）"},
                            "recursive": {"type": "boolean", "description": "是否递归列出子目录，默认 false"},
                        },
                        "required": ["path"],
                    },
                },
            })
        if self.has_read_capability:
            tools.extend([
                {
                    "type": "function",
                    "function": {
                        "name": "sandbox_read_text_file",
                        "description": "按行范围分页读取授权文本/Markdown/JSON 文件，避免大文件撑爆上下文。",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string", "description": "目标文件路径"},
                                "start_line": {"type": "integer", "description": "起始行号（1基，默认1）"},
                                "end_line": {"type": "integer", "description": "结束行号（含，单次最多400行）"},
                            },
                            "required": ["path"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "sandbox_search_text",
                        "description": "在授权文本/Markdown 文件或目录内按关键词检索命中行号与局部摘录。",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string", "description": "授权文本文件或目录路径"},
                                "query": {"type": "string", "description": "要检索的中文或英文关键词"},
                                "max_hits": {"type": "integer", "description": "最多返回命中条数（默认20，上限50）"},
                            },
                            "required": ["path", "query"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "sandbox_get_pdf_info",
                        "description": "仅用于 .pdf 文件：获取授权 PDF 的总页数与书签章节目录（TOC），用于大财报/公告按需定位。",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string", "description": "PDF 文件路径（必须以 .pdf 结尾）"},
                            },
                            "required": ["path"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "sandbox_search_pdf",
                        "description": "仅用于 .pdf 文件：在授权 PDF 内按关键词检索命中页码与上下文摘录，不返回全文。",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string", "description": "PDF 文件路径（必须以 .pdf 结尾）"},
                                "query": {"type": "string", "description": "要检索的中文或英文关键词"},
                                "max_hits": {"type": "integer", "description": "最多返回的命中条数（默认15，上限30）"},
                            },
                            "required": ["path", "query"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "sandbox_read_pdf_pages",
                        "description": "仅用于 .pdf 文件：按页码范围按需读取授权 PDF 正文（单次硬上限最多 10 页）。",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string", "description": "PDF 文件路径（必须以 .pdf 结尾）"},
                                "start_page": {"type": "integer", "description": "起始页码（1基，含）"},
                                "end_page": {"type": "integer", "description": "结束页码（1基，含，与起始页跨度不得超过10页）"},
                            },
                            "required": ["path", "start_page", "end_page"],
                        },
                    },
                },
            ])
        if self.has_write_capability:
            tools.extend([
                {
                    "type": "function",
                    "function": {
                        "name": "sandbox_write_text_file",
                        "description": "在授权写入沙箱内新建或覆盖写入 UTF-8 文本文件。",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string", "description": "目标写入文件路径"},
                                "content": {"type": "string", "description": "完整文本内容"},
                            },
                            "required": ["path", "content"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "sandbox_edit_text_file",
                        "description": "在授权写入沙箱内对已有文本文件执行精确片段替换。",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string", "description": "目标文件路径"},
                                "target": {"type": "string", "description": "原文件中必须精确匹配的片段"},
                                "replacement": {"type": "string", "description": "替换后的新文本"},
                            },
                            "required": ["path", "target", "replacement"],
                        },
                    },
                },
            ])
        return tools

    def execute_tool(self, tool_name: str, arguments: dict[str, Any]) -> str:
        """分发并执行内置沙箱工具。

        :param tool_name: 工具名称。
        :param arguments: 工具入参字典。
        :returns: JSON 或结构化文本形式的工具返回值。
        :raises SandboxPermissionError: 越界访问或无权限操作。
        :raises ValueError: 未知工具名或参数非法。
        """
        if tool_name == "sandbox_list_dir":
            return self._list_dir(str(arguments.get("path", "")), bool(arguments.get("recursive", False)))
        if tool_name == "sandbox_read_text_file":
            return self._read_text_file(
                str(arguments.get("path", "")),
                start_line=int(arguments.get("start_line", 1) or 1),
                end_line=arguments.get("end_line"),
            )
        if tool_name == "sandbox_search_text":
            return self._search_text(
                str(arguments.get("path", "")),
                str(arguments.get("query", "")),
                max_hits=int(arguments.get("max_hits", 20) or 20),
            )
        if tool_name == "sandbox_write_text_file":
            return self._write_text_file(str(arguments.get("path", "")), str(arguments.get("content", "")))
        if tool_name == "sandbox_edit_text_file":
            return self._edit_text_file(
                str(arguments.get("path", "")),
                str(arguments.get("target", "")),
                str(arguments.get("replacement", "")),
            )
        if tool_name == "sandbox_get_pdf_info":
            return self._get_pdf_info(str(arguments.get("path", "")))
        if tool_name == "sandbox_search_pdf":
            return self._search_pdf(
                str(arguments.get("path", "")),
                str(arguments.get("query", "")),
                max_hits=int(arguments.get("max_hits", 15) or 15),
            )
        if tool_name == "sandbox_read_pdf_pages":
            return self._read_pdf_pages(
                str(arguments.get("path", "")),
                start_page=int(arguments.get("start_page", 1)),
                end_page=int(arguments.get("end_page", 1)),
            )
        raise ValueError(f"未知的沙箱工具：{tool_name}")

    def _list_dir(self, raw_path: str, recursive: bool) -> str:
        """列出授权目录内的非黑名单文件条目。"""
        target = self._check_read_path(raw_path, allow_dir=True)
        if not target.exists() or not target.is_dir():
            return json.dumps({"error": f"目录不存在：{raw_path}"}, ensure_ascii=False)
        iterator = target.rglob("*") if recursive else target.iterdir()
        entries: list[dict[str, Any]] = []
        for item in sorted(iterator):
            if self._matches_deny_glob(item):
                continue
            entries.append({
                "path": item.relative_to(self._workspace_root).as_posix(),
                "type": "dir" if item.is_dir() else "file",
                "size_bytes": 0 if item.is_dir() else item.stat().st_size,
            })
            if len(entries) >= 300:
                break
        return json.dumps({"dir": target.relative_to(self._workspace_root).as_posix(), "entries": entries}, ensure_ascii=False)

    def _read_text_file(self, raw_path: str, *, start_line: int, end_line: int | None) -> str:
        """按行分页读取授权文本文件。"""
        target = self._check_read_path(raw_path, allow_dir=False)
        if not target.exists() or not target.is_file():
            return json.dumps({"error": f"文件不存在：{raw_path}"}, ensure_ascii=False)
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        total = len(lines)
        start = max(1, start_line)
        requested_end = total if end_line is None else int(end_line)
        end = min(total, start + MAX_TEXT_LINES_PER_READ - 1, max(start, requested_end))
        selected = lines[start - 1 : end]
        body = "\n".join(f"{start + idx}: {line}" for idx, line in enumerate(selected))
        truncated = False
        if len(body) > MAX_TEXT_CHARS_PER_READ:
            body = body[:MAX_TEXT_CHARS_PER_READ] + "\n...[达到单次字符上限，请缩小行范围续读]"
            truncated = True
        return json.dumps(
            {
                "path": target.relative_to(self._workspace_root).as_posix(),
                "total_lines": total,
                "start_line": start,
                "end_line": end,
                "truncated": truncated or end < total,
                "content": body,
            },
            ensure_ascii=False,
        )

    def _write_text_file(self, raw_path: str, content: str) -> str:
        """原子写入授权沙箱内的 UTF-8 文本文件。"""
        target = self._check_write_path(raw_path)
        atomic(target, content.encode("utf-8"))
        return json.dumps(
            {
                "status": "written",
                "path": target.relative_to(self._workspace_root).as_posix(),
                "chars": len(content),
            },
            ensure_ascii=False,
        )

    def _edit_text_file(self, raw_path: str, target_text: str, replacement: str) -> str:
        """在授权写入沙箱内执行精确字符串替换。"""
        target = self._check_write_path(raw_path)
        if not target.exists() or not target.is_file():
            return json.dumps({"error": f"待编辑文件不存在：{raw_path}"}, ensure_ascii=False)
        if not target_text:
            return json.dumps({"error": "target 不能为空字符串"}, ensure_ascii=False)
        original = target.read_text(encoding="utf-8")
        count = original.count(target_text)
        if count == 0:
            return json.dumps({"error": "未在文件中找到精确匹配的 target 片段，未执行修改"}, ensure_ascii=False)
        updated = original.replace(target_text, replacement)
        atomic(target, updated.encode("utf-8"))
        return json.dumps(
            {
                "status": "edited",
                "path": target.relative_to(self._workspace_root).as_posix(),
                "replacements": count,
                "chars": len(updated),
            },
            ensure_ascii=False,
        )

    def _search_text(self, raw_path: str, query: str, *, max_hits: int) -> str:
        """在授权文本文件或目录内检索关键词命中行号与局部上下文。"""
        cleaned_query = query.strip()
        if not cleaned_query:
            return json.dumps({"error": "query 关键词不能为空"}, ensure_ascii=False)
        capped = max(1, min(50, max_hits))
        resolved = self._resolve_within_workspace(raw_path)
        allow_dir = resolved.exists() and resolved.is_dir()
        target = self._check_read_path(raw_path, allow_dir=allow_dir)
        if not target.exists():
            return json.dumps({"error": f"路径不存在：{raw_path}"}, ensure_ascii=False)

        files = (
            [p for p in sorted(target.rglob("*")) if p.is_file() and not self._matches_deny_glob(p)]
            if target.is_dir()
            else [target]
        )
        lower_q = cleaned_query.lower()
        hits: list[dict[str, Any]] = []
        for fpath in files:
            if fpath.suffix.lower() in {".pdf", ".png", ".jpg", ".jpeg", ".mp3", ".mp4", ".zip"}:
                continue
            try:
                lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            rel = fpath.relative_to(self._workspace_root).as_posix()
            for idx, line in enumerate(lines, start=1):
                pos = line.lower().find(lower_q)
                if pos == -1:
                    continue
                left = max(0, pos - 60)
                right = min(len(line), pos + len(cleaned_query) + 120)
                hits.append({
                    "path": rel,
                    "line": idx,
                    "snippet": line[left:right].strip(),
                })
                if len(hits) >= capped:
                    break
            if len(hits) >= capped:
                break
        return json.dumps(
            {
                "path": target.relative_to(self._workspace_root).as_posix(),
                "query": cleaned_query,
                "hit_count": len(hits),
                "hits": hits,
            },
            ensure_ascii=False,
        )

    def _open_pdf(self, raw_path: str) -> tuple[Any, Path]:
        """校验权限与扩展名，并以 `pymupdf` 打开本地 PDF 文件。"""
        target = self._check_read_path(raw_path, allow_dir=False)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"PDF 文件不存在：{raw_path}")
        if target.suffix.lower() != ".pdf":
            raise ValueError(f"目标文件不是 PDF（{target.name}），文本/Markdown 请改用 sandbox_search_text 或 sandbox_read_text_file")
        try:
            import pymupdf
        except ImportError as exc:
            raise RuntimeError("未安装 pymupdf 依赖，无法按需读取 PDF 文档") from exc
        return pymupdf.open(str(target)), target

    def _get_pdf_info(self, raw_path: str) -> str:
        """读取 PDF 总页数与书签目录大纲。"""
        try:
            doc, target = self._open_pdf(raw_path)
        except FileNotFoundError as exc:
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
        try:
            toc = [
                {"level": int(level), "title": str(title).strip(), "page": int(page)}
                for level, title, page in doc.get_toc()[:200]
            ]
            # 若无内嵌书签，则附带第 1 页前 400 字封面摘要辅助定位。
            cover_preview = ""
            if not toc and len(doc) > 0:
                cover_preview = doc[0].get_text("text").strip()[:400]
            return json.dumps(
                {
                    "path": target.relative_to(self._workspace_root).as_posix(),
                    "total_pages": len(doc),
                    "toc_count": len(toc),
                    "toc": toc,
                    "cover_preview": cover_preview,
                },
                ensure_ascii=False,
            )
        finally:
            doc.close()

    def _search_pdf(self, raw_path: str, query: str, *, max_hits: int) -> str:
        """在 PDF 逐页按关键词检索命中页码与局部上下文摘录。"""
        cleaned_query = query.strip()
        if not cleaned_query:
            return json.dumps({"error": "query 关键词不能为空"}, ensure_ascii=False)
        capped_hits = max(1, min(30, max_hits))
        try:
            doc, target = self._open_pdf(raw_path)
        except FileNotFoundError as exc:
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
        try:
            hits: list[dict[str, Any]] = []
            lower_q = cleaned_query.lower()
            for idx in range(len(doc)):
                text = doc[idx].get_text("text")
                pos = text.lower().find(lower_q)
                if pos == -1:
                    continue
                left = max(0, pos - 80)
                right = min(len(text), pos + len(cleaned_query) + 140)
                snippet = text[left:right].replace("\n", " ").strip()
                hits.append({"page": idx + 1, "snippet": snippet})
                if len(hits) >= capped_hits:
                    break
            return json.dumps(
                {
                    "path": target.relative_to(self._workspace_root).as_posix(),
                    "query": cleaned_query,
                    "total_pages": len(doc),
                    "hit_count": len(hits),
                    "hits": hits,
                },
                ensure_ascii=False,
            )
        finally:
            doc.close()

    def _read_pdf_pages(self, raw_path: str, *, start_page: int, end_page: int) -> str:
        """严格按页码窗口（单次上限 10 页）按需提取 PDF 正文。"""
        if start_page < 1 or end_page < start_page:
            return json.dumps({"error": f"非法页码区间：{start_page}..{end_page}"}, ensure_ascii=False)
        if end_page - start_page + 1 > MAX_PDF_PAGES_PER_READ:
            return json.dumps(
                {
                    "error": (
                        f"单次最多读取 {MAX_PDF_PAGES_PER_READ} 页 PDF（当前请求 {start_page}..{end_page}），"
                        "请先用 sandbox_get_pdf_info 或 sandbox_search_pdf 定位后再分页读取"
                    ),
                },
                ensure_ascii=False,
            )
        try:
            doc, target = self._open_pdf(raw_path)
        except FileNotFoundError as exc:
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
        try:
            total = len(doc)
            actual_end = min(total, end_page)
            if start_page > total:
                return json.dumps({"error": f"起始页 {start_page} 超过文档总页数 {total}"}, ensure_ascii=False)
            pages_out: list[dict[str, Any]] = []
            acc_chars = 0
            truncated = False
            for page_no in range(start_page, actual_end + 1):
                text = doc[page_no - 1].get_text("text").strip()
                if acc_chars + len(text) > MAX_PDF_CHARS_PER_READ:
                    remain = max(0, MAX_PDF_CHARS_PER_READ - acc_chars)
                    text = text[:remain] + "\n...[达到单次字符上限，请缩小页码范围续读]"
                    pages_out.append({"page": page_no, "text": text})
                    truncated = True
                    break
                pages_out.append({"page": page_no, "text": text})
                acc_chars += len(text)
            return json.dumps(
                {
                    "path": target.relative_to(self._workspace_root).as_posix(),
                    "total_pages": total,
                    "start_page": start_page,
                    "end_page": actual_end,
                    "truncated": truncated,
                    "pages": pages_out,
                },
                ensure_ascii=False,
            )
        finally:
            doc.close()
