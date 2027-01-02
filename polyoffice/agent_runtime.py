"""Universal, Model-Agnostic ReAct Agent Runtime for PolyOffice Studio.

Why model-agnostic:
- Local models (Ollama, LM Studio, vLLM), subscription CLIs (Codex, Antigravity,
  Gemini CLI, Claude CLI), and cloud APIs (OpenAI, Gemini, Anthropic, DeepSeek,
  OpenRouter, Groq) have incompatible or absent native tool-calling wire formats.
- This engine executes a clean, bounded ReAct tool loop (`<<<TOOL_CALL>>>` JSON
  protocol) on top of `ProviderRegistry.execute_turn`, keeping `allow_native_cli_tools=False`
  so EVERY PC file edit, Second Brain operation, and future Mail/MCP tool passes
  strictly through PolyOffice's allowlist, atomic Undo backup, DLP, and Audit Log.
"""
from __future__ import annotations

import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass, field
import fnmatch
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Callable
import urllib.parse
from uuid import uuid4

from .budget_guard import AccountProfile, ExecutionConsent
from .data_guard import reject_credentials
from .mcp_client import MCPRegistry
from .memory_store import MEMORY_FENCE_NOTICE
from .pc_fs_tool import (
    MAX_READ_BYTES,
    MAX_SEARCH_FILES,
    MAX_SEARCH_HITS,
    PCFilesystemGuard,
    _SKIP_WALK_DIRS,
    _is_reparse_or_symlink,
    _is_sensitive_name,
)
from .providers.base import (
    ProviderAuthError,
    ProviderCancelledError,
    ProviderError,
    ProviderKind,
    ProviderQuotaError,
    TurnEvent,
    TurnRequest,
)
from .providers.registry import ProviderRegistry
from .safe_cmd_tool import run_bounded_argv, run_developer_command, run_git_readonly, validate_safe_command
from .second_brain import BRAIN_FENCE_NOTICE, SecondBrain
from .browser_tool import run_browser_verify
from .image_gen_tool import generate_image_asset
from .media_tool import run_media_action
from .studio_control_tool import execute_studio_control, host_identity_block
from .video_gen_tool import generate_video_asset
from .web_fetch_tool import DEFAULT_FETCH_TIMEOUT, download_public_file, fetch_web_page, search_web_public

_MUTATING_TOOLS = frozenset({
    "ws_write", "ws_edit", "ws_mkdir", "ws_delete",
    "fs_write", "fs_edit", "fs_mkdir", "web_download",
    "generate_image", "generate_video", "git_worktree", "media_edit",
})
_READ_ONLY_BATCH_TOOLS = frozenset({
    "ws_list", "ws_search", "ws_read", "ws_outline",
    "fs_roots", "fs_list", "fs_search", "fs_read",
    "git_status", "git_diff", "git_log",
    "brain_search", "brain_read",
    "web_fetch", "web_search", "browser_verify",
    "mcp_list_tools",
})
# Subscription CLIs that support stateful conversation resume (--conversation / resume / -r / --resume)
# avoiding cold-session system prompt reload across multi-step ReAct loops.
_SESSION_REUSE_KINDS = frozenset({
    ProviderKind.ANTIGRAVITY_CLI,
    ProviderKind.CODEX_CLI,
    ProviderKind.GEMINI_CLI,
    ProviderKind.CLAUDE_CLI,
})
# CLIs whose resumed turns report CUMULATIVE session token usage (require delta accounting).
_CUMULATIVE_SESSION_USAGE_KINDS = frozenset({
    ProviderKind.ANTIGRAVITY_CLI,
    ProviderKind.CODEX_CLI,
})

DEFAULT_MAX_STEPS = 24
HARD_MAX_STEPS = 60
MAX_TOOLS_PER_TURN = 6
MAX_TOOL_RESULT_BYTES = 28_000
MAX_SCRATCHPAD_BYTES = 96_000

_TOOL_BLOCK_RE = re.compile(r"<<<TOOL_CALL>>>\s*(\{.*?\})\s*<<<END_TOOL_CALL>>>", re.S)
_TOOL_OPEN_TAG = "<<<TOOL_CALL>>>"
_TOOL_CLOSE_TAG = "<<<END_TOOL_CALL>>>"
_TOOL_UNCLOSED_RE = re.compile(r"<<<TOOL_CALL>>>[\s\S]*$", re.S)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\{\[].*?[\}\]])\s*```", re.S)


def strip_tool_call_blocks(text: str) -> str:
    """Remove internal `<<<TOOL_CALL>>>...<<<END_TOOL_CALL>>>` protocol blocks from user-visible text."""
    s = str(text or "")
    if "<<<TOOL_CALL" not in s:
        return s
    s = _TOOL_BLOCK_RE.sub("", s)
    s = _TOOL_UNCLOSED_RE.sub("", s)
    return s.strip()


def format_tool_focus(tool_name: str, tool_args: dict | None = None, *, is_en: bool = False) -> str:
    """Return a concise, human-friendly Antigravity-style live focus label for a tool call."""
    name = str(tool_name or "").strip().lower()
    args = tool_args if isinstance(tool_args, dict) else {}

    def _short_path(val) -> str:
        raw = str(val or "").strip().replace("\\", "/")
        if not raw:
            return ""
        parts = [p for p in raw.split("/") if p]
        return "/".join(parts[-2:]) if len(parts) >= 2 else parts[-1]

    def _short_q(val, limit: int = 48) -> str:
        s = re.sub(r"\s+", " ", str(val or "").strip())
        return (s[: limit - 1] + "…") if len(s) > limit else s

    p_arg = _short_path(args.get("path") or args.get("file") or args.get("target") or args.get("dir"))
    q_arg = _short_q(args.get("query") or args.get("pattern") or args.get("q"))
    cmd_arg = _short_q(args.get("command") or args.get("cmd"), 56)

    if name == "fs_roots":
        return "Listing allowed folders" if is_en else "İzinli klasörleri kontrol ediyor"
    if name in ("fs_list", "ws_list"):
        if is_en:
            return f"Listing files in {p_arg}" if p_arg else "Listing project files"
        return f"Klasör içeriğini listeliyor: {p_arg}" if p_arg else "Proje dosyalarını listeliyor"
    if name == "ws_outline":
        return (f"Outlining symbols in {p_arg}" if p_arg else "Outlining project symbols") if is_en else (f"Kod iskeletini çıkarıyor: {p_arg}" if p_arg else "Proje kod iskeletini çıkarıyor")
    if name in ("fs_read", "ws_read"):
        if is_en:
            return f"Reading {p_arg or 'file'}"
        return f"Dosya okuyor: {p_arg}" if p_arg else "Dosya okuyor"
    if name in ("fs_write", "ws_write"):
        if is_en:
            return f"Writing {p_arg or 'file'}"
        return f"Dosya yazıyor: {p_arg}" if p_arg else "Dosya yazıyor"
    if name in ("fs_edit", "ws_edit", "fs_patch", "ws_patch"):
        if is_en:
            return f"Editing {p_arg or 'file'}"
        return f"Dosya düzenliyor: {p_arg}" if p_arg else "Dosya düzenliyor"
    if name in ("fs_delete", "ws_delete"):
        if is_en:
            return f"Deleting {p_arg or 'file'}"
        return f"Dosya siliyor: {p_arg}" if p_arg else "Dosya siliyor"
    if name in ("fs_mkdir", "ws_mkdir"):
        if is_en:
            return f"Creating folder {p_arg}" if p_arg else "Creating folder"
        return f"Klasör oluşturuyor: {p_arg}" if p_arg else "Klasör oluşturuyor"
    if name in ("fs_search", "ws_search"):
        if is_en:
            return f"Searching code for '{q_arg}'" if q_arg else "Searching codebase"
        return f"Kod içinde arıyor: '{q_arg}'" if q_arg else "Kod tabanında arıyor"
    if name == "cmd_run":
        if is_en:
            return f"Running command: {cmd_arg}" if cmd_arg else "Running verification command"
        return f"Komut çalıştırıyor: {cmd_arg}" if cmd_arg else "Komut çalıştırıyor"
    if name == "git_readonly":
        sub = _short_q(args.get("subcommand") or args.get("cmd") or "status", 24)
        return f"Inspecting Git ({sub})" if is_en else f"Git durumunu inceliyor ({sub})"
    if name == "git_status":
        return f"Checking Git status ({p_arg})" if (is_en and p_arg) else ("Checking Git status" if is_en else (f"Git durumunu kontrol ediyor ({p_arg})" if p_arg else "Git durumunu kontrol ediyor"))
    if name == "git_diff":
        f_arg = _short_path(args.get("file"))
        return f"Inspecting Git diff: {f_arg or p_arg or 'repo'}" if is_en else f"Git farklarını inceliyor: {f_arg or p_arg or 'repo'}"
    if name == "git_log":
        return "Reading recent Git commits" if is_en else "Son Git geçmişini okuyor"
    if name == "brain_search":
        if is_en:
            return f"Searching 2nd Brain: '{q_arg}'" if q_arg else "Searching 2nd Brain"
        return f"2. Beyin'de arıyor: '{q_arg}'" if q_arg else "2. Beyin'de arıyor"
    if name == "brain_read":
        slug = _short_q(args.get("slug") or args.get("id") or args.get("title"), 40)
        return f"Reading 2nd Brain note: {slug}" if is_en else f"2. Beyin notu okuyor: {slug}"
    if name == "brain_capture":
        sc = str(args.get("scope") or "project")
        return f"Distilling into 2nd Brain ({sc})" if is_en else f"2. Beyin'e damıtıyor ({sc})"
    if name == "brain_save":
        title = _short_q(args.get("title"), 40)
        return f"Saving to 2nd Brain: {title}" if is_en else f"2. Beyin'e kaydediyor: {title}"
    if name == "web_search":
        return f"Searching web: '{q_arg}'" if is_en else f"Web'de arıyor: '{q_arg}'"
    if name == "web_fetch":
        url = _short_q(args.get("url"), 48)
        return f"Fetching web page: {url}" if is_en else f"Web sayfası okuyor: {url}"
    if name == "web_download":
        fn = _short_path(args.get("filename") or args.get("url"))
        return f"Downloading: {fn}" if is_en else f"Dosya indiriyor: {fn}"
    if name == "browser_verify":
        url = _short_q(args.get("url"), 48)
        return f"Verifying page in headless browser: {url}" if is_en else f"Arka plan tarayıcıda doğruluyor: {url}"
    if name == "ask_question":
        return "Waiting for your selection" if is_en else "Etkileşimli seçiminiz bekleniyor"
    if name == "git_worktree":
        act = _short_q(args.get("action") or "list", 20)
        return f"Managing isolated Git worktree ({act})" if is_en else f"İzole Git worktree işlemi ({act})"
    if name == "generate_image":
        ttl = _short_q(args.get("title") or args.get("prompt"), 40)
        return f"Generating visual: {ttl}" if is_en else f"Görsel üretiyor: {ttl}"
    if name == "generate_video":
        ttl = _short_q(args.get("prompt"), 40)
        return f"Generating video: {ttl}" if is_en else f"Video üretiyor: {ttl}"
    if name == "studio_control":
        act = _short_q(args.get("action") or "info", 28)
        return f"PolyOffice Studio action ({act})" if is_en else f"PolyOffice kontrolü ({act})"
    if name.startswith("mcp_"):
        return f"Calling MCP tool: {tool_name}" if is_en else f"MCP aracı çağırıyor: {tool_name}"
    return f"Running {tool_name}" if is_en else f"Araç yürütülüyor: {tool_name}"


class _ToolProtocolStreamFilter:
    """Suppress raw `<<<TOOL_CALL>>>...<<<END_TOOL_CALL>>>` tokens during live streaming."""

    def __init__(self, on_visible, on_tool_building=None):
        self._on_visible = on_visible
        self._on_tool_building = on_tool_building
        self._in_block = False
        self._buf = ""
        self._notified_building = False

    def feed(self, chunk: str) -> None:
        if not chunk:
            return
        self._buf += chunk
        while self._buf:
            if not self._in_block:
                idx = self._buf.find(_TOOL_OPEN_TAG)
                if idx >= 0:
                    before = self._buf[:idx]
                    if before:
                        self._on_visible(before)
                    self._buf = self._buf[idx + len(_TOOL_OPEN_TAG) :]
                    self._in_block = True
                    if not self._notified_building and self._on_tool_building is not None:
                        self._notified_building = True
                        self._on_tool_building()
                    continue
                # Hold back any suffix that could be the start of `<<<TOOL_CALL>>>`
                hold = 0
                max_check = min(len(self._buf), len(_TOOL_OPEN_TAG) - 1)
                for n in range(max_check, 0, -1):
                    if _TOOL_OPEN_TAG.startswith(self._buf[-n:]):
                        hold = n
                        break
                emit_part = self._buf[: len(self._buf) - hold] if hold else self._buf
                if emit_part:
                    self._on_visible(emit_part)
                self._buf = self._buf[len(self._buf) - hold :] if hold else ""
                break
            else:
                end_idx = self._buf.find(_TOOL_CLOSE_TAG)
                if end_idx >= 0:
                    self._buf = self._buf[end_idx + len(_TOOL_CLOSE_TAG) :]
                    self._in_block = False
                    self._notified_building = False
                    continue
                # Keep only enough tail to detect closing tag across chunk boundary
                keep = len(_TOOL_CLOSE_TAG) - 1
                if len(self._buf) > keep:
                    self._buf = self._buf[-keep:]
                break

    def flush(self) -> None:
        if not self._in_block and self._buf and not self._buf.lstrip().startswith("<<<"):
            self._on_visible(self._buf)
        self._buf = ""


def _truncate_utf8(text: str, max_bytes: int) -> str:
    raw = (text or "").encode("utf-8")
    if len(raw) <= max_bytes:
        return text or ""
    return raw[:max_bytes].decode("utf-8", "ignore").rstrip() + "\n…[kırpıldı]"


def _utf8_len(text: str) -> int:
    return len((text or "").encode("utf-8"))


_TEST_PASS_LINE_RE = re.compile(
    r"(?:\.\.\.\s+(?:ok|skipped\b)|^ok\s+\d+\b|\bPASSED\b|^---\s+PASS:|^\s*[✓✔]\s)",
    re.IGNORECASE,
)
_TEST_CMD_HINT_RE = re.compile(r"\b(?:unittest|pytest|node\s+--test|npm\s+test|cargo\s+test|go\s+test|vitest|jest)\b", re.IGNORECASE)


def _compact_test_runner_stream(text: str) -> tuple[str, int]:
    """Collapse verbose passing test lines into a single summary while preserving 100% of failures/tracebacks."""
    raw = str(text or "")
    if len(raw) < 1500:
        return raw, 0
    lines = raw.splitlines()
    kept: list[str] = []
    passed_count = 0
    in_traceback = False
    for ln in lines:
        s = ln.strip()
        if s.startswith(("======", "------", "Traceback ", "FAIL:", "ERROR:", "FAILED", "AssertionError")):
            in_traceback = True
            kept.append(ln)
            continue
        if in_traceback:
            kept.append(ln)
            if not s:
                in_traceback = False
            continue
        if _TEST_PASS_LINE_RE.search(ln) and not any(k in ln for k in ("FAIL", "ERROR", "Traceback")):
            passed_count += 1
            continue
        kept.append(ln)
    if passed_count < 4:
        return raw, 0
    header = f"[Test çıktısı sıkıştırıldı: {passed_count} geçen/atlanan test satırı özetlendi; tüm hata/özet satırları korundu]"
    return header + "\n" + "\n".join(kept), passed_count


_OUTLINE_PATTERNS: tuple[tuple[tuple[str, ...], re.Pattern[str]], ...] = (
    (
        (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"),
        re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:class\s+[A-Za-z_$]\w*|function\s+[A-Za-z_$]\w*|(?:const|let|var)\s+[A-Za-z_$]\w*\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)"),
    ),
    (
        (".v", ".sv", ".vh"),
        re.compile(r"^\s*(?:module|interface|package|function|task)\s+[A-Za-z_]\w*"),
    ),
    (
        (".go", ".rs", ".c", ".h", ".cpp", ".hpp", ".cs", ".java", ".lua"),
        re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?(?:func|fn|struct|enum|trait|impl|class|interface|local\s+function|function)\s+[A-Za-z_][\w.:]*"),
    ),
    (
        (".md", ".markdown"),
        re.compile(r"^\s*#{1,3}\s+\S"),
    ),
)


def _outline_source_file(rel_path: str, text: str, *, max_symbols: int = 45) -> list[str]:
    """Zero-token local AST/regex code skeleton with exact line numbers."""
    ext = Path(rel_path).suffix.lower()
    symbols: list[str] = []
    if ext == ".py":
        try:
            tree = ast.parse(text)
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    end_ln = getattr(node, "end_lineno", node.lineno)
                    methods = [
                        f"{m.name}(L{m.lineno})"
                        for m in node.body
                        if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                    ][:12]
                    m_tail = (": " + ", ".join(methods)) if methods else ""
                    symbols.append(f"L{node.lineno}-{end_ln} class {node.name}{m_tail}")
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    end_ln = getattr(node, "end_lineno", node.lineno)
                    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
                    symbols.append(f"L{node.lineno}-{end_ln} {prefix} {node.name}()")
                if len(symbols) >= max_symbols:
                    break
            return symbols
        except SyntaxError:
            pass
    for exts, pat in _OUTLINE_PATTERNS:
        if ext in exts:
            for idx, ln in enumerate(text.splitlines(), 1):
                if pat.match(ln):
                    symbols.append(f"L{idx} {ln.strip()[:96]}")
                    if len(symbols) >= max_symbols:
                        break
            return symbols
    # Fallback for unknown text files: line count only
    return [f"({len(text.splitlines())} satır)"]


def _compact_tool_result_for_llm(tool_name: str, tool_res: dict) -> dict:
    """Strip repetitive path prefixes & verbose entry boilerplate before feeding results back to the LLM.

    Cuts `fs_list` / `ws_list` / `fs_search` observation bytes by 3-6x without losing any filename,
    size, directory structure, or line-number evidence.
    """
    if not isinstance(tool_res, dict):
        return {}
    t = (tool_name or "").strip().lower()
    if t in ("fs_list", "ws_list") and isinstance(tool_res.get("entries"), list):
        compact_entries = []
        for e in tool_res["entries"]:
            if not isinstance(e, dict):
                compact_entries.append(e)
                continue
            name = str(e.get("name") or e.get("path") or "")
            if e.get("is_dir"):
                compact_entries.append(f"{name}/")
            else:
                sz = e.get("bytes")
                compact_entries.append(f"{name} ({sz}B)" if isinstance(sz, int) and sz > 0 else name)
        out = {k: v for k, v in tool_res.items() if k != "entries"}
        out["entries"] = compact_entries
        return out
    if t == "fs_search" and isinstance(tool_res.get("hits"), list) and tool_res.get("path"):
        base = str(tool_res["path"]).rstrip("\\/")
        base_fwd = base.replace("\\", "/")
        compact_hits = []
        for h in tool_res["hits"]:
            if not isinstance(h, dict):
                compact_hits.append(h)
                continue
            hp = str(h.get("path") or "").replace("\\", "/")
            if hp.lower().startswith(base_fwd.lower() + "/"):
                hp = hp[len(base_fwd) + 1 :]
            compact_hits.append({"file": hp, "line": h.get("line", 0), "match": h.get("match", "")})
        out = {k: v for k, v in tool_res.items() if k != "hits"}
        out["hits"] = compact_hits
        return out
    if t == "cmd_run":
        out = dict(tool_res)
        cmd_str = str(out.get("command") or "")
        is_test_cmd = bool(_TEST_CMD_HINT_RE.search(cmd_str))
        for stream_key in ("stdout", "stderr"):
            raw_s = out.get(stream_key)
            if isinstance(raw_s, str) and len(raw_s) >= 1500 and (is_test_cmd or "... ok" in raw_s or "PASSED" in raw_s):
                comp_s, saved_n = _compact_test_runner_stream(raw_s)
                if saved_n > 0:
                    out[stream_key] = comp_s
                    out["test_output_compacted"] = True
        return out
    if t == "web_fetch" and isinstance(tool_res.get("text"), str):
        compact_web = {
            "ok": bool(tool_res.get("ok", True)),
            "url": tool_res.get("url", ""),
            "status": tool_res.get("status", 200),
            "title": tool_res.get("title", ""),
            "text": _truncate_utf8(tool_res.get("text", ""), 5_500),
        }
        if tool_res.get("truncated") or _utf8_len(tool_res.get("text", "")) > 5_500:
            compact_web["truncated"] = True
        return compact_web
    return dict(tool_res)


def _serialize_tool_result_for_llm(tool_name: str, tool_res: dict, max_bytes: int) -> str:
    """Serialize a tool result as ALWAYS-VALID UTF-8 JSON within `max_bytes`.

    Instead of slicing raw JSON strings mid-token, shrinks `content` (at exact line boundaries
    for `ws_read`/`fs_read`, updating `end_line`, `delivered_end_line`, `truncated`, and
    `next_start_line`), lists (`entries`/`hits`), or long text fields BEFORE `json.dumps`.
    """
    cap = max(512, int(max_bytes or MAX_TOOL_RESULT_BYTES))
    compact = _compact_tool_result_for_llm(tool_name, tool_res)
    raw = json.dumps(compact, ensure_ascii=False)
    if _utf8_len(raw) <= cap:
        return raw

    t = (tool_name or "").strip().lower()

    # 1. Line-numbered file reads (`ws_read` / `fs_read`): trim by whole lines and report exact continuation line
    if t in ("ws_read", "fs_read") and isinstance(compact.get("content"), str):
        lines = compact["content"].splitlines()
        orig_start = max(1, int(compact.get("start_line") or 1))
        orig_end = max(orig_start, int(compact.get("end_line") or (orig_start + max(0, len(lines) - 1))))
        total_lines = max(orig_end, int(compact.get("total_lines") or orig_end))
        base_meta = {k: v for k, v in compact.items() if k != "content"}
        base_meta["requested_end_line"] = orig_end
        base_meta["truncated"] = True
        base_meta["output_truncated"] = True

        def _pack_lines(k: int) -> str:
            cand = dict(base_meta)
            deliv_end = orig_start + k - 1 if k > 0 else orig_start - 1
            next_start = (deliv_end + 1) if k > 0 else orig_start
            cand["end_line"] = max(orig_start, deliv_end) if k > 0 else orig_start
            cand["delivered_end_line"] = deliv_end
            cand["next_start_line"] = next_start
            cand["truncation_notice"] = (
                f"Çıktı {cap} B sınırı nedeniyle satır {orig_start}-{deliv_end}/{total_lines} aralığında kısaltıldı; "
                f"devamı için start_line={next_start} ile tekrar oku."
                if k > 0
                else f"İlk satır tek başına {cap} B sınırını aşıyor; kısaltılmış önizleme sunuldu, devamı için start_line={orig_start + 1} kullan."
            )
            cand["content"] = "\n".join(lines[:k])
            return json.dumps(cand, ensure_ascii=False)

        lo, hi, best_k = 0, len(lines), 0
        while lo <= hi:
            mid = (lo + hi) // 2
            if _utf8_len(_pack_lines(mid)) <= cap:
                best_k = mid
                lo = mid + 1
            else:
                hi = mid - 1

        if best_k > 0:
            return _pack_lines(best_k)

        # Single line alone exceeded `cap`: binary-search characters of line 1 inside valid JSON
        first_line = lines[0] if lines else ""
        lo_c, hi_c, best_c = 0, len(first_line), 0
        while lo_c <= hi_c:
            mid_c = (lo_c + hi_c) // 2
            cand = dict(base_meta)
            cand["end_line"] = orig_start
            cand["delivered_end_line"] = orig_start
            cand["line_truncated"] = True
            cand["next_start_line"] = orig_start + 1
            cand["truncation_notice"] = (
                f"Satır {orig_start} tek başına {cap} B sınırını aştığı için kısaltıldı; devamı için start_line={orig_start + 1} ile tekrar oku."
            )
            cand["content"] = first_line[:mid_c] + "…[satır kırpıldı]"
            if _utf8_len(json.dumps(cand, ensure_ascii=False)) <= cap:
                best_c = mid_c
                lo_c = mid_c + 1
            else:
                hi_c = mid_c - 1
        cand = dict(base_meta)
        cand["end_line"] = orig_start
        cand["delivered_end_line"] = orig_start
        cand["line_truncated"] = True
        cand["next_start_line"] = orig_start + 1
        cand["truncation_notice"] = (
            f"Satır {orig_start} tek başına {cap} B sınırını aştığı için kısaltıldı; devamı için start_line={orig_start + 1} ile tekrar oku."
        )
        cand["content"] = first_line[:best_c] + "…[satır kırpıldı]"
        out_str = json.dumps(cand, ensure_ascii=False)
        if _utf8_len(out_str) <= cap:
            return out_str

    # 2. List-oriented results (`entries` / `hits` / `notes` / `files`)
    out = dict(compact)
    for list_key in ("entries", "hits", "notes", "files"):
        if isinstance(out.get(list_key), list) and out[list_key]:
            full_list = out[list_key]
            total_n = len(full_list)
            lo, hi, best_k = 0, total_n, 0
            while lo <= hi:
                mid = (lo + hi) // 2
                cand = dict(out)
                cand[list_key] = full_list[:mid]
                cand["truncated"] = True
                cand["output_truncated"] = True
                cand["delivered_count"] = mid
                cand["total_count"] = total_n
                if _utf8_len(json.dumps(cand, ensure_ascii=False)) <= cap:
                    best_k = mid
                    lo = mid + 1
                else:
                    hi = mid - 1
            out[list_key] = full_list[:best_k]
            out["truncated"] = True
            out["output_truncated"] = True
            out["delivered_count"] = best_k
            out["total_count"] = total_n
            res_s = json.dumps(out, ensure_ascii=False)
            if _utf8_len(res_s) <= cap:
                return res_s

    # 3. Text-heavy results (`content`, `stdout`, `stderr`, `diff`, `text`, `body`, or any long str field)
    str_keys = sorted(
        (k for k, v in out.items() if isinstance(v, str) and len(v) > 80),
        key=lambda k: len(out[k]),
        reverse=True,
    )
    for sk in str_keys:
        full_s = out[sk]
        lo_c, hi_c, best_c = 0, len(full_s), 0
        while lo_c <= hi_c:
            mid_c = (lo_c + hi_c) // 2
            cand = dict(out)
            cand[sk] = full_s[:mid_c] + "\n…[kırpıldı]"
            cand["truncated"] = True
            cand["output_truncated"] = True
            if _utf8_len(json.dumps(cand, ensure_ascii=False)) <= cap:
                best_c = mid_c
                lo_c = mid_c + 1
            else:
                hi_c = mid_c - 1
        out[sk] = full_s[:best_c] + "\n…[kırpıldı]"
        out["truncated"] = True
        out["output_truncated"] = True
        res_s = json.dumps(out, ensure_ascii=False)
        if _utf8_len(res_s) <= cap:
            return res_s

    # 4. Guaranteed valid-JSON fallback even under extreme metadata bloat
    minimal = {
        "truncated": True,
        "output_truncated": True,
        "tool": tool_name,
        "path": str(compact.get("path") or compact.get("workspace_path") or "")[:180],
        "truncation_notice": f"Araç çıktısı {cap} B sınırını aştığı için özetlendi.",
    }
    return json.dumps(minimal, ensure_ascii=False)


_WIN_PATH_STRING_RE = re.compile(r'"([A-Za-z]:\\[^"\r\n]*)"')


def _escape_windows_drive_paths(cand: str) -> str:
    """Safely double single backslashes inside JSON string values starting with a Windows drive letter."""

    def _fix_match(m: re.Match) -> str:
        inner = m.group(1)
        # Preserve already-escaped backslashes while escaping raw single ones (even before n/t/r/u/b/f!)
        fixed_inner = re.sub(r'(?<!\\)\\(?!\\|")', r"\\\\", inner)
        return f'"{fixed_inner}"'

    return _WIN_PATH_STRING_RE.sub(_fix_match, cand)


def _parse_tool_json_object(cand: str) -> list[dict]:
    """Parse one JSON object or JSON array of tool call dicts with Windows path & minor syntax repair."""
    obj = None
    cleaned = str(cand or "").strip()
    # Unwrap accidental markdown code fence inside <<<TOOL_CALL>>> block
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    # Normalize smart quotes & trailing commas produced occasionally by LLMs
    repaired = (
        cleaned.replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2018", "'")
        .replace("\u2019", "'")
    )
    repaired = re.sub(r",\s*([}\]])", r"\1", repaired)
    pre_fixed = _escape_windows_drive_paths(repaired)
    for attempt_str in (pre_fixed, repaired, cand):
        try:
            obj = json.loads(attempt_str)
            break
        except ValueError:
            try:
                fixed = re.sub(r'\\(?![\\"/bfnrtu])', r"\\\\", attempt_str)
                obj = json.loads(fixed)
                break
            except ValueError:
                continue
    items = obj if isinstance(obj, list) else ([obj] if isinstance(obj, dict) else [])
    out: list[dict] = []
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("tool"), str) and item["tool"].strip():
            args = item.get("args")
            if args is None:
                args = {}
            if isinstance(args, dict):
                out.append({"tool": item["tool"].strip(), "args": args})
    return out


def parse_tool_calls(text: str, *, max_calls: int = MAX_TOOLS_PER_TURN) -> list[dict]:
    """Extract 1..N structured tool calls `{"tool": str, "args": dict}` emitted in a single turn.

    Supports consecutive `<<<TOOL_CALL>>>...<<<END_TOOL_CALL>>>` blocks (enabling parallel
    read-only batching like Antigravity/Codex), with fallback for smaller local models that
    emit a fenced or bare JSON object/array.
    """
    raw = (text or "").strip()
    if not raw:
        return []
    cap = max(1, int(max_calls or MAX_TOOLS_PER_TURN))
    results: list[dict] = []

    block_matches = list(_TOOL_BLOCK_RE.finditer(raw))
    if block_matches:
        for m in block_matches:
            for parsed in _parse_tool_json_object(m.group(1).strip()):
                results.append(parsed)
                if len(results) >= cap:
                    return results
        return results

    # Fallback for smaller local models that wrap the JSON object/array in ```json ... ``` or emit bare JSON
    candidates: list[str] = []
    for fm in _JSON_FENCE_RE.finditer(raw):
        if len(raw) < 6000:
            candidates.append(fm.group(1).strip())
    if not candidates and ((raw.startswith("{") and raw.endswith("}")) or (raw.startswith("[") and raw.endswith("]"))) and len(raw) < 6000:
        candidates.append(raw)

    for cand in candidates:
        for parsed in _parse_tool_json_object(cand):
            results.append(parsed)
            if len(results) >= cap:
                return results
    return results


def detect_malformed_tool_protocol(text: str) -> str | None:
    """Detect broken or truncated tool-call syntax in model output.

    Returns a short diagnostic reason (`"unclosed_tool_block"` or `"invalid_tool_json"`) when the
    model clearly attempted a tool call that could not be parsed cleanly — including responses
    that mix a valid `final` block with a truncated or broken sibling tool block — or `None` when
    all tool markers are clean.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    open_exact = raw.count(_TOOL_OPEN_TAG)
    close_exact = raw.count(_TOOL_CLOSE_TAG)
    has_open = open_exact > 0 or "<<<TOOL_CALL" in raw
    has_close = close_exact > 0 or "<<<END_TOOL_CALL" in raw
    if has_open or has_close:
        if open_exact != close_exact or open_exact == 0 or close_exact == 0:
            return "unclosed_tool_block"
        # Check every matched block actually parses as valid tool call JSON
        matched_blocks = list(_TOOL_BLOCK_RE.finditer(raw))
        if len(matched_blocks) != open_exact:
            return "unclosed_tool_block"
        for m in matched_blocks:
            if not _parse_tool_json_object(m.group(1).strip()):
                return "invalid_tool_json"
        # Check no stray/partial marker remains outside closed blocks
        remainder = _TOOL_BLOCK_RE.sub("", raw)
        if "<<<TOOL_CALL" in remainder or "<<<END_TOOL_CALL" in remainder:
            return "unclosed_tool_block"
        return None
    # Catch standalone broken JSON / fenced JSON that clearly attempted `{"tool": ...}`
    if len(raw) < 6000 and '"tool"' in raw and not parse_tool_calls(raw):
        stripped = raw
        if stripped.startswith("```") and stripped.endswith("```"):
            return "invalid_tool_json"
        if stripped.startswith("{") or stripped.startswith("["):
            return "invalid_tool_json"
    return None


def parse_tool_call(text: str) -> dict | None:
    """Extract the first structured tool call `{"tool": str, "args": dict}` if present."""
    calls = parse_tool_calls(text, max_calls=1)
    return calls[0] if calls else None


@dataclass
class AgentRunResult:
    run_id: str
    text: str
    thinking: str = ""
    model: str = ""
    reported_model: str = ""
    usage: dict = field(default_factory=dict)
    steps: list[dict] = field(default_factory=list)
    backups: list[dict] = field(default_factory=list)
    brain_notes_saved: list[dict] = field(default_factory=list)
    workspace_files: list[str] = field(default_factory=list)
    scratchpad: list[str] = field(default_factory=list)
    stopped_reason: str = "completed"
    next_step: int = 1
    steps_executed: int = 0
    failover_account_id: str = ""
    failover_from: str = ""
    failover_to: str = ""
    failover_requested_model: str = ""
    pending_questions: list[dict] = field(default_factory=list)


class AgentToolRegistry:
    """Extensible tool catalog shared across all AI models (Project Workspace, PC FS, Second Brain)."""

    def __init__(
        self,
        pc_fs: PCFilesystemGuard,
        brain: SecondBrain,
        workspace=None,
        mcp: MCPRegistry | None = None,
        plugins=None,
        secret_resolver=None,
        backend=None,
    ):
        self.pc_fs = pc_fs
        self.brain = brain
        self.workspace = workspace
        self.mcp = mcp
        self.plugins = plugins
        self._secret_resolver = secret_resolver
        self._backend = backend

    def _ws_prepare_target(self, project: str, rel: str, *, create_parents: bool = False) -> tuple[str, Path]:
        if self.workspace is None:
            raise ValueError("Proje çalışma alanı (workspace) bağlı değil.")
        clean = str(rel or "").strip().replace("\\", "/").lstrip("/")
        if not clean:
            raise ValueError("Göreli dosya yolu boş olamaz (ör: src/main.py).")
        from .workspace import components, _check
        parts = components(clean)
        root = self.workspace.root(project)
        cur = root
        for part in parts[:-1]:
            cur = cur / part
            info = _check(cur)
            if info is None:
                if not create_parents:
                    raise ValueError(f"Üst klasör bulunamadı: {'/'.join(parts[:-1])}")
                cur.mkdir(exist_ok=False)
        target = self.workspace.path(project, clean)
        return clean, target

    def catalog_prompt(
        self,
        *,
        project: str,
        language: str = "tr",
        use_brain: bool = True,
        allow_brain_write: bool | None = None,
        allow_web: bool = False,
        allow_cmd: bool = False,
        allowed_root_ids: list[str] | None = None,
        full_access: bool = False,
        read_only_tools: bool = False,
    ) -> str:
        eff_brain_write = bool(use_brain and (use_brain if allow_brain_write is None else allow_brain_write))
        roots = self.pc_fs.list_roots(allowed_root_ids=allowed_root_ids)
        is_en = (language or "tr").lower().startswith("en")
        if full_access:
            from . import __version__ as _po_version

            app_root = str(Path(__file__).resolve().parent.parent)
            roots_lines = (
                "  - ⚡ FULL DESKTOP ACCESS ENABLED: You can access ANY user PC folder directly via full path in `fs_*` (OS system folders, browser profiles, `.ssh` and vault remain protected; every write takes an automatic SHA-256 Undo backup).\n"
                f"  - 🏠 Running PolyOffice Studio Source (v{_po_version}): {app_root} — If the user asks to audit or improve PolyOffice itself, inspect THIS exact directory with `fs_list`/`fs_search`/`fs_read` (do NOT search `%TEMP%` or old unpacked folders)."
                if is_en
                else "  - ⚡ TAM YETKİ (MASAÜSTÜ GELİŞTİRİCİ MODU) AÇIK: `fs_*` araçlarıyla bilgisayarındaki herhangi bir kullanıcı klasörüne doğrudan tam yol vererek erişebilirsin (Windows sistem klasörleri, tarayıcı profilleri, `.ssh` ve şifre kasası korunur; her düzenlemede otomatik SHA-256 Geri Al yedeği alınır).\n"
                f"  - 🏠 Çalışan PolyOffice Studio Kaynak Dizini (v{_po_version}): {app_root} — Kullanıcı içinde çalıştığımız PolyOffice uygulamasını taramanı/geliştirmeni isterse doğrudan BU gerçek klasörü `fs_list`/`fs_search`/`fs_read` ile incele (`%TEMP%` veya eski kopyaları arama)."
            )
            if roots:
                roots_lines += "\n" + "\n".join(f"  - [Kısayol] {r['label']}: {r['path']}" for r in roots)
        elif roots:
            roots_lines = "\n".join(
                f"  - {r['label']}: {r['path']} ({'READ-ONLY' if r['read_only'] else 'READ+WRITE · Auto-Backup'})"
                if is_en
                else f"  - {r['label']}: {r['path']} ({'SALT-OKUNUR' if r['read_only'] else 'OKU+YAZ · Otomatik Yedekli'})"
                for r in roots
            )
        else:
            roots_lines = (
                "  - (No external PC folders added yet; for project development use `ws_*` tools directly!)"
                if is_en
                else "  - (Henüz harici PC klasörü eklenmedi; aktif proje içinde geliştirme yapmak için doğrudan `ws_*` araçlarını kullan!)"
            )

        ws_block = ""
        if self.workspace is not None:
            linked_dir = None
            if hasattr(self.workspace, "linked_path"):
                try:
                    linked_dir = self.workspace.linked_path(project)
                except Exception:
                    linked_dir = None
            try:
                ws_entries = self.workspace.entries(project)
                ws_preview = ", ".join(p + ("/" if d else "") for p, d in ws_entries[:30]) or ("(empty)" if is_en else "(boş)")
            except Exception:
                ws_preview = ""
            linked_note_en = f" (Linked PC Repo: `{linked_dir}`)" if linked_dir else ""
            linked_note_tr = f" (Bağlı PC Klasörü: `{linked_dir}`)" if linked_dir else ""
            if is_en:
                ws_mut_en = (
                    ""
                    if read_only_tools
                    else (
                        '4. `ws_write` — args: `{"path":"src/main.py","content":"<full content>"}` — Create or update a project file (auto-creates parent dirs & Undo backup).\n'
                        '5. `ws_edit` — args: `{"path":"src/main.py","target":"<old text>","replacement":"<new text>","replace_all":false}` — Targeted edit inside a project file (Undo backup).\n'
                        '6. `ws_mkdir` — args: `{"path":"src/utils"}` — Create a folder inside the project workspace.\n'
                        '7. `ws_delete` — args: `{"path":"old.py"}` — Delete a project file (creates Undo backup first).\n'
                    )
                )
                ws_block = (
                    f"\nProject Workspace Tools{linked_note_en}:\n"
                    '1. `ws_list` — args: `{"path":"","max_entries":120}` — List workspace files.\n'
                    '2. `ws_search` — args: `{"query":"<text>","glob":"*","max_hits":35}` — Search files & text.\n'
                    '3. `ws_read` — args: `{"path":"src/main.py","start_line":1,"end_line":220}` — Read file lines.\n'
                    '3b. `ws_outline` — args: `{"path":"src/main.py|<dir>"}` — Fast class/function line-number map.\n'
                    + ws_mut_en
                    + f"Workspace Preview: {ws_preview}\n"
                )
            else:
                ws_mut_tr = (
                    ""
                    if read_only_tools
                    else (
                        '4. `ws_write` — args: `{"path":"src/main.py","content":"<tam içerik>"}` — Dosya oluştur/yaz (otomatik yedek).\n'
                        '5. `ws_edit` — args: `{"path":"src/main.py","target":"<eski>","replacement":"<yeni>","replace_all":false}` — Hedefli düzenle (yedekli).\n'
                        '6. `ws_mkdir` — args: `{"path":"src/utils"}` — Klasör oluştur.\n'
                        '7. `ws_delete` — args: `{"path":"old.py"}` — Yedekleyip sil.\n'
                    )
                )
                ws_block = (
                    f"\nProje İçi Araçlar{linked_note_tr}:\n"
                    '1. `ws_list` — args: `{"path":"","max_entries":120}` — Proje dosyalarını listele.\n'
                    '2. `ws_search` — args: `{"query":"<metin>","glob":"*","max_hits":35}` — Dosya adı ve içerik ara.\n'
                    '3. `ws_read` — args: `{"path":"src/main.py","start_line":1,"end_line":220}` — Dosya satırlarını oku.\n'
                    '3b. `ws_outline` — args: `{"path":"src/main.py|<klasör>"}` — Hızlı sınıf/fonksiyon satır haritası (token tasarrufu).\n'
                    + ws_mut_tr
                    + f"Çalışma Alanı Önizleme: {ws_preview}\n"
                )

        has_external_fs = bool(full_access or roots)
        has_git_repo = bool(full_access)
        if not has_git_repo:
            try:
                if self.workspace is not None and (self.workspace.root(project).resolve() / ".git").exists():
                    has_git_repo = True
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        if not has_git_repo and roots:
            for r in roots[:6]:
                try:
                    if (Path(str(r.get("path") or "")).resolve() / ".git").exists():
                        has_git_repo = True
                        break
                except Exception:
                    continue

        enabled_mcp = [s for s in (self.mcp.list_servers() if self.mcp else []) if s.get("enabled", True)]
        if is_en:
            fs_block_en = (
                "\nExternal PC Tools:\n"
                '7. `fs_roots` — args: `{}` — List allowlisted external PC folders.\n'
                '8. `fs_list` — args: `{"path":"<folder>","max_entries":80}` — List external folder contents.\n'
                '9. `fs_search` — args: `{"path":"<folder>","query":"<text>","glob":"*"}` — Search files & text.\n'
                '10. `fs_read` — args: `{"path":"<file>","start_line":1,"end_line":250}` — Read external file lines (up to 400 lines/call).\n'
                + (
                    ""
                    if read_only_tools
                    else (
                        '11. `fs_edit` — args: `{"path":"<file>","target":"<old>","replacement":"<new>","replace_all":false}` — Edit external file (auto Undo backup).\n'
                        '12. `fs_write` — args: `{"path":"<file>","content":"<full content>"}` — Write external file (auto Undo backup).\n'
                        '13. `fs_mkdir` — args: `{"path":"<folder>"}` — Create external subfolder.\n'
                    )
                )
                if has_external_fs
                else "\n(No external PC folders attached — use `ws_*` tools for project files.)\n"
            )
            git_block_en = (
                '15. `git_status` — args: `{"path":"workspace|<allowed_dir>"}` — Read-only git status.\n'
                '16. `git_diff` — args: `{"path":"workspace|<allowed_dir>","file":"","staged":false}` — Read-only git diff.\n'
                '17. `git_log` — args: `{"path":"workspace|<allowed_dir>","limit":8}` — Read-only recent git commits.\n'
                '17b. `git_worktree` — args: `{"action":"list|create|diff|remove","branch":"feat/x"}` — Isolated Git worktree.\n'
                if has_git_repo
                else ""
            )
            web_line_en = (
                '18a. `web_search` — args: `{"query":"<keywords>","max_results":8}` — Fast SSRF-protected web/news search returning structured titles, direct URLs & snippets.\n'
                '18. `web_fetch` — args: `{"url":"https://..."}` — Fast read-only SSRF-protected web page text reader (8s hard deadline, parallel-safe).\n'
                + (
                    '18b. `web_download` — args: `{"url":"https://...","path":"downloads/file.ext"}` — Download a public HTTP/HTTPS file into the active project workspace or allowed PC path (SSRF-protected, SHA-256 verified).\n'
                    if not read_only_tools
                    else ""
                )
                if allow_web
                else ""
            )
            mcp_lines_en = ""
            if enabled_mcp:
                srv_summ = "; ".join(
                    f"{s['name']} ({'RO' if s.get('read_only', True) else 'RW'}"
                    + (f": {', '.join(t['name'] for t in (s.get('tools') or [])[:8])}" if s.get("tools") else "")
                    + ")"
                    for s in enabled_mcp[:8]
                )
                mcp_lines_en = (
                    '19. `mcp_list_tools` — args: `{}` — List enabled MCP plugin servers & their tools.\n'
                    '20. `mcp_call` — args: `{"server":"<server_name_or_id>","tool":"<tool_name>","arguments":{...}}` — Call a tool on a configured MCP server.\n'
                    f"Enabled MCP Servers: {srv_summ}\n"
                )
            brain_lines = (
                '21. `brain_search` — args: `{"query":"<query or empty for roadmap>"}` — Search active Second Brain notes, prior domain revision rules (`revision-rule`), and reusable asset blueprints (`reusable-asset`) BEFORE building from scratch so you can reuse existing items/modules and honor prior revisions.\n'
                '22. `brain_read` — args: `{"slug":"<note-slug>"}` — Read full Second Brain note (treat preferences as direction, not rigid bans; reuse existing `source_path` files when helpful to save tokens).\n'
                + (
                    '23. `brain_capture` — args: `{"user_message":"<clean distilled 1-sentence preference/revision rule (<=300 bytes, never raw slang)>","scope":"global|project"}` — Record a durable user preference, recurring revision directive, or project decision.\n'
                    '24. `brain_save` — args: `{"title":"<title>","content":"<markdown incl. source_path & reuse steps>","scope":"global|project","para":"inbox|projects|areas|resources","use_when":"<cue>","tags":["reusable-asset","domain"]}` — Save a reusable item/prefab/script/module blueprint (`para:"resources"`, `scope:"global"`) or domain revision guide (`para:"areas"`, `scope:"global"`) so future projects reuse it with minimal tokens.\n\n'
                    if eff_brain_write
                    else "(Saving new Second Brain notes is DISABLED for this task — read-only memory access only; do not attempt to save.)\n\n"
                )
                if use_brain
                else "(Second Brain is DISABLED for this task — do not attempt to read or write Second Brain memory notes.)\n\n"
            )
            cmd_line_en = (
                (
                    '14. `cmd_run` — args: `{"command":"<dev command: python, pytest, pip, npm, git, curl>","cwd":"workspace|<dir>","timeout":60}` — FULL DEV MODE command runner.\n'
                    if (full_access and not read_only_tools)
                    else '14. `cmd_run` — args: `{"command":"python -m unittest ...","cwd":"workspace|<allowed_dir>","timeout":25}` — Allowlisted test/lint/build runner (`python -m unittest/pytest/py_compile`, `pytest`, `node --check/--test`, `npm test`, `dotnet/cargo/go`).\n'
                )
                if allow_cmd
                else '(Command execution `cmd_run` is DISABLED for this task.)\n'
            )
            advanced_lines_en = (
                '25. `browser_verify` — args: `{"url":"http://127.0.0.1:PORT","actions":[...]}` — Headless check + PNG.\n'
                '26. `ask_question` — args: `{"questions":[{"question":"?","options":["(Recommended) A","B"],"multi":false}]}` — Choice card.\n'
                + (
                    '27. `generate_image`/`generate_video`/`media_edit` — Image, video (Veo/FFmpeg), or FFmpeg edit.\n'
                    '28. `studio_control` — PolyOffice app control (`action:"list_settings_map|create_chat|create_automation|update_automation|run_automation|update_setting"`).\n\n'
                    if not read_only_tools
                    else '28. `studio_control` — Read PolyOffice settings/automations (`action:"list_settings_map|list_capabilities|list_automations"`).\n\n'
                )
            )
            scope_en = f"External PC Access Scope:\n{roots_lines}\n" if has_external_fs else ""
            return (
                host_identity_block(lang="en") + "\n\n"
                "## AVAILABLE TOOLS (PolyOffice Universal Agent Protocol)\n"
                f"To invoke tools, emit 1 to {MAX_TOOLS_PER_TURN} consecutive blocks in a SINGLE turn "
                "(read-only calls run in parallel — batch reads/searches to save turns & tokens):\n"
                "<<<TOOL_CALL>>>\n"
                '{"tool":"tool_name","args":{...}}\n'
                "<<<END_TOOL_CALL>>>\n"
                + ws_block
                + fs_block_en
                + cmd_line_en
                + git_block_en
                + web_line_en
                + mcp_lines_en
                + brain_lines
                + advanced_lines_en
                + scope_en
                + f"Active Project: {project}\n\n"
                + "Engineering & Evidence Rules:\n"
                f"- BATCH independent read/search/web calls (up to {MAX_TOOLS_PER_TURN} `<<<TOOL_CALL>>>` blocks in one turn) instead of burning one turn per item!\n"
                + ("- For web research: start with 1–2 `web_search` calls, then `web_fetch` ONLY the 3–6 most relevant verified URLs in parallel (do NOT crawl 15–30 speculative URLs; report unreachable/timed-out sites concisely).\n" if allow_web else "")
                + "- Prefer `ws_list`/`ws_search`/`ws_read` and `fs_list`/`fs_search`/`fs_read` for inspection; use `cmd_run` for targeted tests, builds, or syntax checks.\n"
                + (
                    "- SPEED RULE: Never run full `unittest discover` across 100+ files in one `cmd_run` (timeouts); run 2–6 targeted test files (`timeout: 30–45`) and <=2 heavy `cmd_run` in parallel.\n"
                    if allow_cmd
                    else ""
                )
                + "- NEVER report a bug or security issue (`shell=True`, `0.0.0.0`, XSS, SQLi) from a raw keyword count alone; read exact surrounding lines first.\n"
                "- After editing code, run `cmd_run` (if enabled) to verify changes actually pass. Always read existing files before editing.\n"
                "- When finished, reply WITHOUT `<<<TOOL_CALL>>>` in crisp, verified English Markdown citing exact `file:line` evidence."
            )

        fs_block_tr = (
            "\nHarici PC Araçları:\n"
            '7. `fs_roots` — args: `{}` — İzinli harici PC klasörlerini listele.\n'
            '8. `fs_list` — args: `{"path":"<klasör>","max_entries":80}` — Harici klasör içeriğini listele.\n'
            '9. `fs_search` — args: `{"path":"<klasör>","query":"<metin>","glob":"*"}` — Dosya adı ve içerik ara.\n'
            '10. `fs_read` — args: `{"path":"<dosya>","start_line":1,"end_line":250}` — Harici dosyadan satır oku (çağrı başına en fazla 400 satır).\n'
            + (
                ""
                if read_only_tools
                else (
                    '11. `fs_edit` — args: `{"path":"<dosya>","target":"<eski metin>","replacement":"<yeni metin>","replace_all":false}` — Harici dosyada hedefli düzenleme yap (otomatik Geri Al yedeği).\n'
                    '12. `fs_write` — args: `{"path":"<dosya>","content":"<tam içerik>"}` — Harici dosya oluştur/yaz (otomatik Geri Al yedeği).\n'
                    '13. `fs_mkdir` — args: `{"path":"<klasör>"}` — Harici alt klasör oluştur.\n'
                )
            )
            if has_external_fs
            else "\n(Harici PC klasörü eklenmedi — proje dosyaları için doğrudan `ws_*` araçlarını kullan.)\n"
        )
        git_block_tr = (
            '15. `git_status` — args: `{"path":"workspace|<izinli_klasör>"}` — Salt-okunur Git durumu.\n'
            '16. `git_diff` — args: `{"path":"workspace|<izinli_klasör>","file":"","staged":false}` — Salt-okunur Git farkı.\n'
            '17. `git_log` — args: `{"path":"workspace|<izinli_klasör>","limit":8}` — Salt-okunur son Git commit geçmişi.\n'
            '17b. `git_worktree` — args: `{"action":"list|create|diff|remove","branch":"feat/x"}` — İzole Git worktree.\n'
            if has_git_repo
            else ""
        )
        web_line_tr = (
            '18a. `web_search` — args: `{"query":"<anahtar kelimeler>","max_results":8}` — Hızlı, SSRF korumalı web/haber araması (başlık, doğrudan URL ve kısa özet döndürür).\n'
            '18. `web_fetch` — args: `{"url":"https://..."}` — Salt-okunur, SSRF korumalı hızlı web sayfası okuyucu (8sn tavan, paralel çalışır).\n'
            + (
                '18b. `web_download` — args: `{"url":"https://...","path":"downloads/dosya.ext"}` — Genel HTTP/HTTPS dosyasını aktif projeye veya izinli PC yoluna indir (SSRF korumalı, SHA-256 doğrulamalı).\n'
                if not read_only_tools
                else ""
            )
            if allow_web
            else ""
        )
        mcp_lines_tr = ""
        if enabled_mcp:
            srv_summ_tr = "; ".join(
                f"{s['name']} ({'Salt-Okunur' if s.get('read_only', True) else 'Yazma Açık'}"
                + (f": {', '.join(t['name'] for t in (s.get('tools') or [])[:8])}" if s.get("tools") else "")
                + ")"
                for s in enabled_mcp[:8]
            )
            mcp_lines_tr = (
                '19. `mcp_list_tools` — args: `{}` — Etkin MCP eklenti sunucularını ve araçlarını listele.\n'
                '20. `mcp_call` — args: `{"server":"<sunucu_adi_veya_id>","tool":"<arac_adi>","arguments":{...}}` — Kayıtlı MCP sunucusundaki aracı çalıştır.\n'
                f"Aktif MCP Sunucuları: {srv_summ_tr}\n"
            )
        brain_lines_tr = (
            '21. `brain_search` — args: `{"query":"<sorgu veya boş=yol haritası>"}` — Önce 2. Beyin notlarını, revize kurallarını (`revision-rule`) ve yeniden kullanılabilir varlıkları (`reusable-asset`) tara.\n'
            '22. `brain_read` — args: `{"slug":"<not-slug>"}` — 2. Beyin notunun tam içeriğini oku.\n'
            + (
                '23. `brain_capture` — args: `{"user_message":"<3. şahıs/kural diliyle tek kısa cümle (<=300B)>","scope":"global|project"}` — Kalıcı tercih, revize kuralı veya proje kararı kaydet.\n'
                '24. `brain_save` — args: `{"title":"<başlık>","content":"<markdown + source_path>","scope":"global|project","para":"inbox|projects|areas|resources","use_when":"<ipucu>","tags":["reusable-asset"]}` — Yeniden kullanılabilir varlık (`resources`) veya alan revize rehberi (`areas`) kaydet.\n'
                if eff_brain_write
                else "(Bu görevde 2. Beyin salt-okunurdur; yeni kayıt oluşturma.)\n"
            )
            if use_brain
            else "(Bu görev için 2. Beyin KAPALI — hafıza notlarını okuma veya kaydetme araçları devre dışıdır.)\n"
        )
        advanced_lines_tr = (
            '25. `browser_verify` — args: `{"url":"http://127.0.0.1:PORT","actions":[...]}` — Headless tarayıcı + PNG.\n'
            '26. `ask_question` — args: `{"questions":[{"question":"?","options":["(Önerilen) A","B"],"multi":false}]}` — Seçim kartı.\n'
            + (
                '27. `generate_image`/`generate_video`/`media_edit` — Görsel, video (Veo/FFmpeg) veya FFmpeg düzenleme.\n'
                '28. `studio_control` — PolyOffice ayar/sohbet/otomasyon (`action:"list_settings_map|create_chat|create_automation|update_automation|run_automation|update_setting"`).\n\n'
                if not read_only_tools
                else '28. `studio_control` — PolyOffice ayar/otomasyon oku (`action:"list_settings_map|list_capabilities|list_automations"`).\n\n'
            )
        )
        cmd_line_tr = (
            (
                '14. `cmd_run` — args: `{"command":"<geliştirici komutu: python, pytest, pip, npm, git, curl>","cwd":"workspace|<klasör>","timeout":60}` — TAM YETKİ geliştirici komut çalıştırıcı.\n'
                if (full_access and not read_only_tools)
                else '14. `cmd_run` — args: `{"command":"python -m unittest ...","cwd":"workspace|<izinli_klasör>","timeout":25}` — İzinli test/derleme/sözdizimi komutlarını çalıştır (`python -m unittest/pytest/py_compile`, `pytest`, `node --check/--test`, `npm test`, `dotnet/cargo/go`).\n'
            )
            if allow_cmd
            else '(Bu görev için komut çalıştırma `cmd_run` KAPALIDIR.)\n'
        )
        scope_tr = f"Harici PC Erişim Kapsamı:\n{roots_lines}\n" if has_external_fs else ""
        return (
            host_identity_block(lang="tr") + "\n\n"
            "## KULLANABİLECEĞİN ARAÇLAR (PolyOffice Evrensel Agent Protokolü)\n"
            f"Tek adımda 1 ile {MAX_TOOLS_PER_TURN} arası bağımsız bloğu art arda gönderebilirsin "
            "(salt-okunur çağrılar paralel çalışır — okuma/aramaları toplu göndererek tur ve token kazan):\n"
            "<<<TOOL_CALL>>>\n"
            '{"tool":"arac_adi","args":{...}}\n'
            "<<<END_TOOL_CALL>>>\n"
            + ws_block
            + fs_block_tr
            + cmd_line_tr
            + git_block_tr
            + web_line_tr
            + mcp_lines_tr
            + brain_lines_tr
            + advanced_lines_tr
            + scope_tr
            + f"Aktif Proje: {project}\n\n"
            + "Mühendislik ve Doğrulama Kuralları:\n"
            f"- Bağımsız okuma/arama/web çağrılarını tek seferde TOPLU gönder (en fazla {MAX_TOOLS_PER_TURN} `<<<TOOL_CALL>>>` bloğu).\n"
            + ("- Web araştırmasında önce 1–2 `web_search` çağrısıyla güncel sonuç ve gerçek URL'leri bul; ardından YALNIZCA en ilgili 3–6 sayfayı paralel `web_fetch` ile oku (15–30 tahminî site gezme; açılmayan/zaman aşımına uğrayan siteleri kısa erişim notuyla geç).\n" if allow_web else "")
            + "- Kod incelemede `ws_list`/`ws_search`/`ws_read` (veya `fs_*`) kullan; test/derleme/sözdizimi için `cmd_run` çalıştır.\n"
            + (
                "- HIZ KURALI: 100+ test dosyasını tek `unittest discover` ile çalıştırma (zaman aşımı); yalnız 2–6 hedef test dosyasını (`timeout: 30–45`) ve paralel en fazla 2 ağır `cmd_run` çalıştır.\n"
                if allow_cmd
                else ""
            )
            + "- Ham anahtar kelime sayısıyla (`shell=True`, `0.0.0.0`, XSS, SQL enjeksiyonu) hata raporlama; önce ilgili satırları okuyup doğrula.\n"
            "- Kod düzenledikten sonra izinliyse `cmd_run` ile test et. Mevcut dosyayı düzenlemeden önce mutlaka oku.\n"
            "- Görev tamamlandığında `<<<TOOL_CALL>>>` OLMADAN, `dosya:satır` kanıtlarıyla net Türkçe Markdown yanıt ver."
        )

    def native_tool_schemas(
        self,
        *,
        allow_cmd: bool = False,
        allow_web: bool = False,
        use_brain: bool = True,
        read_only_tools: bool = False,
    ) -> list[dict]:
        """Compact OpenAI/Gemini-compatible JSON tool declarations for API providers."""
        def _fn(name: str, desc: str, props: dict, req: list[str] | None = None) -> dict:
            schema: dict = {"type": "object", "properties": props}
            if req:
                schema["required"] = req
            return {"type": "function", "function": {"name": name, "description": desc, "parameters": schema}}

        tools: list[dict] = [
            _fn("ws_list", "List project workspace files.", {"path": {"type": "string"}, "max_entries": {"type": "integer"}}),
            _fn("ws_search", "Search text/files in project workspace.", {"query": {"type": "string"}, "glob": {"type": "string"}}, ["query"]),
            _fn("ws_read", "Read lines from a project file.", {"path": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, ["path"]),
            _fn("ws_outline", "Fast class/function line map for a file or folder.", {"path": {"type": "string"}}, ["path"]),
            _fn("browser_verify", "Open URL in isolated headless Chrome/Edge, run actions, inspect DOM/console/network, capture PNG.", {"url": {"type": "string"}, "actions": {"type": "array", "items": {"type": "object"}}, "viewport_width": {"type": "integer"}, "viewport_height": {"type": "integer"}}, ["url"]),
            _fn("ask_question", "Pause and show interactive clickable multiple-choice card to user.", {"questions": {"type": "array", "items": {"type": "object"}}}, ["questions"]),
            _fn("git_status", "Read-only git status.", {"path": {"type": "string"}}),
            _fn("git_diff", "Read-only git diff.", {"path": {"type": "string"}, "file": {"type": "string"}}),
            _fn("git_worktree", "Manage isolated git worktrees under .polyoffice_worktrees.", {"action": {"type": "string"}, "branch": {"type": "string"}, "name": {"type": "string"}}, ["action"]),
            _fn("studio_control", "Control PolyOffice Studio itself: list exact settings/menus, create chats, create/update/run project chat-linked automations, or adjust safe settings.", {"action": {"type": "string"}, "project": {"type": "string"}, "title": {"type": "string"}, "name": {"type": "string"}, "prompt": {"type": "string"}, "chat_id": {"type": "string"}, "parent_chat_id": {"type": "string"}, "job_id": {"type": "string"}, "schedule_type": {"type": "string"}, "interval_min": {"type": "integer"}, "hhmm": {"type": "string"}, "mode": {"type": "string"}, "enabled": {"type": "boolean"}, "auto_failover": {"type": "boolean"}, "network_mode": {"type": "string"}, "max_effort": {"type": "string"}}, ["action"]),
        ]
        if not read_only_tools:
            tools.extend([
                _fn("ws_write", "Create/overwrite a workspace file with Undo backup.", {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
                _fn("ws_edit", "Targeted edit in a workspace file with Undo backup.", {"path": {"type": "string"}, "target": {"type": "string"}, "replacement": {"type": "string"}}, ["path", "target", "replacement"]),
                _fn("generate_image", "Generate image/diagram (Nano Banana, OpenAI, local GPU or SVG) into project.", {"prompt": {"type": "string"}, "title": {"type": "string"}, "style": {"type": "string"}, "provider": {"type": "string"}}, ["prompt"]),
                _fn("generate_video", "Generate video clip (Google Veo when DPAPI GEMINI_API_KEY saved, or local FFmpeg preview) into project.", {"prompt": {"type": "string"}, "duration_sec": {"type": "integer"}, "aspect_ratio": {"type": "string"}, "provider": {"type": "string"}}, ["prompt"]),
                _fn("media_edit", "Local FFmpeg video/audio editor (probe, trim, audio_clean -14 LUFS, extract_audio, extract_frame, reels_format).", {"action": {"type": "string"}, "input": {"type": "string"}, "output": {"type": "string"}, "start_sec": {"type": "number"}, "end_sec": {"type": "number"}, "profile": {"type": "string"}}, ["action"]),
            ])
        if allow_cmd:
            tools.append(_fn("cmd_run", "Run allowlisted dev/test/lint command.", {"command": {"type": "string"}, "cwd": {"type": "string"}, "timeout": {"type": "integer"}}, ["command"]))
        if allow_web:
            tools.extend([
                _fn("web_search", "SSRF-protected web search.", {"query": {"type": "string"}, "max_results": {"type": "integer"}}, ["query"]),
                _fn("web_fetch", "SSRF-protected read-only web page reader.", {"url": {"type": "string"}}, ["url"]),
            ])
        if use_brain:
            tools.extend([
                _fn("brain_search", "Search active 2nd Brain notes.", {"query": {"type": "string"}}),
                _fn("brain_read", "Read full 2nd Brain note by slug.", {"slug": {"type": "string"}}, ["slug"]),
            ])
        if self.plugins is not None:
            try:
                tools.extend(self.plugins.native_schemas())
            except Exception as _po_exc:
                _po_log.debug("plugin native schemas skipped: %s", _po_exc)
        return tools

    def _resolve_exec_dir(
        self,
        raw_dir: str,
        project: str,
        *,
        allowed_root_ids: list[str] | None = None,
        full_access: bool = False,
    ) -> Path:
        raw = str(raw_dir or "").strip()
        if not raw or raw.lower() in ("workspace", "project", "."):
            if self.workspace is None:
                raise ValueError("Proje çalışma alanı bağlı değil; izinli bir PC klasörü yolu verin.")
            ws_dir = self.workspace.root(project).resolve()
            ws_dir.mkdir(parents=True, exist_ok=True)
            return ws_dir
        target, _ = self.pc_fs.resolve_allowed_path(
            raw, write=False, allowed_root_ids=allowed_root_ids, full_access=full_access
        )
        if not target.is_dir():
            raise ValueError(f"Çalışma dizini bulunamadı veya klasör değil: {target}")
        return target

    def execute(
        self,
        tool: str,
        args: dict,
        *,
        project: str,
        run_id: str,
        model: str,
        account_label: str,
        use_brain: bool = True,
        allow_brain_write: bool | None = None,
        allow_web: bool = False,
        allow_cmd: bool = False,
        allowed_root_ids: list[str] | None = None,
        full_access: bool = False,
        read_only_tools: bool = False,
        offline_mode: bool = False,
        network_mode: str = "default",
        cancel_event: threading.Event | None = None,
    ) -> tuple[bool, dict, str]:
        """Run one validated tool call. Returns `(ok, result_dict, short_human_summary)`."""
        t = (tool or "").strip().lower()
        a = args if isinstance(args, dict) else {}
        eff_brain_write = bool(use_brain and (use_brain if allow_brain_write is None else allow_brain_write))
        raw_net = str(network_mode or "default").strip().lower()
        eff_net = "offline" if (offline_mode and raw_net == "default") else raw_net
        no_net_tools = bool(offline_mode or eff_net in ("limit", "offline"))
        if read_only_tools and t in _MUTATING_TOOLS:
            self.pc_fs._log_audit(t, str(a.get("path") or ""), "denied", "read_only_tools=True", run_id=run_id, model=model)
            return (
                False,
                {"error": f"Salt-okunur rol sınırından dolayı '{t}' yazma aracı kapalıdır; yalnızca inceleme ve doğrulama araçlarını kullanın."},
                f"Engellendi: Salt-okunur rolde '{t}' kapalı.",
            )
        try:
            # --- Active Project Workspace Tools (in-project AI development) ---
            if t == "ws_list":
                if self.workspace is None:
                    raise ValueError("Proje çalışma alanı kullanılamıyor.")
                sub = str(a.get("path") or "").strip().replace("\\", "/").strip("/")
                cap = max(1, min(300, int(a.get("max_entries") or 200)))
                if sub:
                    _, sub_target = self._ws_prepare_target(project, sub, create_parents=False)
                    if not sub_target.exists() or not sub_target.is_dir():
                        raise FileNotFoundError(f"Proje alt klasörü bulunamadı: {sub}")
                    entries = []
                    for child in sorted(sub_target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
                        if _is_sensitive_name(child.name) or _is_reparse_or_symlink(child):
                            continue
                        if child.is_dir() and child.name.lower() in _SKIP_WALK_DIRS:
                            continue
                        entries.append({"path": f"{sub}/{child.name}", "is_dir": child.is_dir()})
                        if len(entries) >= cap:
                            break
                else:
                    entries = [
                        {"path": rel, "is_dir": is_dir}
                        for rel, is_dir in self.workspace.entries(project)[:cap]
                    ]
                linked = str(self.workspace.linked_path(project) or "") if hasattr(self.workspace, "linked_path") else ""
                return (
                    True,
                    {"project": project, "linked_path": linked, "entries": entries},
                    f"Proje dosyaları listelendi ({len(entries)} öğe)",
                )

            if t == "ws_search":
                if self.workspace is None:
                    raise ValueError("Proje çalışma alanı kullanılamıyor.")
                q = str(a.get("query") or "").strip()
                if not q:
                    raise ValueError("Arama metni (query) boş olamaz.")
                q_low = q.lower()
                pat = str(a.get("glob") or a.get("glob_pattern") or "*").strip() or "*"
                cap = max(1, min(MAX_SEARCH_HITS, int(a.get("max_hits") or 35)))
                ws_root = self.workspace.root(project).resolve()
                sub = str(a.get("path") or "").strip().replace("\\", "/").strip("/")
                if sub:
                    _, search_root = self._ws_prepare_target(project, sub, create_parents=False)
                else:
                    search_root = ws_root
                if not search_root.exists() or not search_root.is_dir():
                    raise FileNotFoundError(f"Arama klasörü bulunamadı: {sub or '.'}")
                hits = []
                scanned = 0
                for dirpath, dirnames, filenames in os.walk(search_root):
                    dirnames[:] = [
                        d for d in sorted(dirnames)
                        if d.lower() not in _SKIP_WALK_DIRS
                        and not _is_sensitive_name(d)
                        and not _is_reparse_or_symlink(Path(dirpath) / d)
                    ]
                    for fname in sorted(filenames):
                        if _is_sensitive_name(fname) or not fnmatch.fnmatch(fname.lower(), pat.lower()):
                            continue
                        fpath = Path(dirpath) / fname
                        if _is_reparse_or_symlink(fpath):
                            continue
                        scanned += 1
                        if scanned > MAX_SEARCH_FILES:
                            break
                        try:
                            rel_p = fpath.resolve().relative_to(ws_root).as_posix()
                        except ValueError:
                            continue
                        if q_low in fname.lower() or q_low in rel_p.lower():
                            hits.append({"path": rel_p, "line": 0, "match": f"[dosya adı] {rel_p}"})
                            if len(hits) >= cap:
                                break
                        try:
                            st = fpath.stat()
                            if st.st_size > MAX_READ_BYTES:
                                continue
                            raw_b = fpath.read_bytes()
                            if b"\x00" in raw_b[:4096]:
                                continue
                            text = raw_b.decode("utf-8", errors="ignore")
                        except OSError:
                            continue
                        for idx, line in enumerate(text.splitlines(), 1):
                            if q_low in line.lower():
                                snippet = line.strip()[:200]
                                try:
                                    reject_credentials(snippet)
                                except ValueError:
                                    snippet = "[hassas satır gizlendi]"
                                hits.append({"path": rel_p, "line": idx, "match": snippet})
                                if len(hits) >= cap:
                                    break
                        if len(hits) >= cap:
                            break
                    if len(hits) >= cap or scanned > MAX_SEARCH_FILES:
                        break
                self.pc_fs._log_audit("ws_search", str(search_root), "ok", f"q={q[:40]} hits={len(hits)}", run_id=run_id, model=model)
                return (
                    True,
                    {"project": project, "query": q, "scanned_files": scanned, "hits": hits},
                    f"Proje içi '{q}' araması: {len(hits)} eşleşme ({scanned} dosya)",
                )

            if t == "ws_outline":
                if self.workspace is None:
                    raise ValueError("Proje çalışma alanı etkin değil.")
                raw_p = str(a.get("path") or "").strip()
                max_files = max(1, min(40, int(a.get("max_files") or 20)))
                ws_root = self.workspace.root(project).resolve()
                target = ws_root
                if raw_p:
                    _, target = self._ws_prepare_target(project, raw_p, create_parents=False)
                outlines: list[dict] = []
                if target.is_file():
                    rel_f = str(target.relative_to(ws_root)).replace("\\", "/")
                    txt_f, _ = self.workspace.read(project, rel_f)
                    syms = _outline_source_file(rel_f, txt_f, max_symbols=80)
                    outlines.append({"path": rel_f, "lines": len(txt_f.splitlines()), "symbols": syms})
                elif target.is_dir():
                    for cur_root, dirs, files in os.walk(target):
                        dirs[:] = sorted(d for d in dirs if d not in _SKIP_WALK_DIRS and not d.startswith("."))
                        for fname in sorted(files):
                            if _is_sensitive_name(fname):
                                continue
                            fpath = Path(cur_root) / fname
                            if _is_reparse_or_symlink(fpath):
                                continue
                            try:
                                if fpath.stat().st_size > MAX_READ_BYTES:
                                    continue
                                raw_b = fpath.read_bytes()
                                if b"\x00" in raw_b[:2048]:
                                    continue
                                txt_f = raw_b.decode("utf-8", errors="ignore")
                            except OSError:
                                continue
                            rel_f = str(fpath.relative_to(ws_root)).replace("\\", "/")
                            syms = _outline_source_file(rel_f, txt_f, max_symbols=20)
                            outlines.append({"path": rel_f, "lines": len(txt_f.splitlines()), "symbols": syms})
                            if len(outlines) >= max_files:
                                break
                        if len(outlines) >= max_files:
                            break
                else:
                    raise ValueError(f"Hedef bulunamadı: {raw_p}")
                self.pc_fs._log_audit("ws_outline", str(target), "ok", f"files={len(outlines)}", run_id=run_id, model=model)
                return (
                    True,
                    {"project": project, "path": raw_p or ".", "files": outlines},
                    f"Kod iskeleti çıkarıldı: {len(outlines)} dosya",
                )

            if t == "ws_read":
                clean, _ = self._ws_prepare_target(project, str(a.get("path") or ""), create_parents=False)
                text, digest_sha = self.workspace.read(project, clean)
                lines = text.splitlines()
                total = len(lines)
                s_ln = max(1, int(a.get("start_line") or 1))
                e_ln = min(total, max(s_ln, int(a.get("end_line") or (s_ln + 399))))
                if e_ln - s_ln > 800:
                    e_ln = s_ln + 800
                excerpt = "\n".join(f"{i}: {lines[i - 1]}" for i in range(s_ln, e_ln + 1)) if total else ""
                if excerpt:
                    reject_credentials(excerpt)
                return (
                    True,
                    {
                        "workspace_path": clean,
                        "total_lines": total,
                        "start_line": s_ln,
                        "end_line": e_ln,
                        "sha256": digest_sha[:12],
                        "content": excerpt,
                    },
                    f"Proje dosyası okundu: {clean} ({s_ln}-{e_ln}/{total})",
                )

            if t == "ws_write":
                clean, target = self._ws_prepare_target(project, str(a.get("path") or ""), create_parents=True)
                content = str(a.get("content") or "")
                res = self.pc_fs._record_backup_and_write(
                    target, content, op="ws_write", run_id=run_id, model=model, account_label=account_label, project=project
                )
                res["workspace_path"] = clean
                verb = "Güncellendi" if res["existed_before"] else "Oluşturuldu"
                return True, res, f"Proje dosyası {verb.lower()}: {clean} ({res['bytes']} B · yedek {res['backup_id']})"

            if t == "ws_edit":
                clean, target = self._ws_prepare_target(project, str(a.get("path") or ""), create_parents=False)
                if not target.exists() or not target.is_file():
                    raise FileNotFoundError(f"Proje dosyası bulunamadı: {clean}")
                target_text = str(a.get("target") or "")
                replacement = str(a.get("replacement") or "")
                replace_all = bool(a.get("replace_all", False))
                if not target_text:
                    raise ValueError("Değiştirilecek hedef metin (target) boş olamaz.")
                raw = target.read_bytes()
                if b"\x00" in raw[:4096]:
                    raise ValueError("İkili dosya düzenlenemez.")
                has_bom = raw.startswith(b"\xef\xbb\xbf")
                orig_raw = (raw[3:] if has_bom else raw).decode("utf-8", errors="replace")
                uses_crlf = "\r\n" in orig_raw
                norm_orig = orig_raw.replace("\r\n", "\n")
                norm_target = target_text.replace("\r\n", "\n")
                norm_repl = replacement.replace("\r\n", "\n")
                count = norm_orig.count(norm_target)
                if count == 0:
                    raise ValueError("Hedef metin proje dosyasında bulunamadı; önce ws_read ile güncel içeriği okuyun.")
                if count > 1 and not replace_all:
                    raise ValueError(f"Hedef metin {count} kez geçiyor; daha geniş bağlam verin veya replace_all=true kullanın.")
                updated_norm = norm_orig.replace(norm_target, norm_repl) if replace_all else norm_orig.replace(norm_target, norm_repl, 1)
                updated = updated_norm.replace("\n", "\r\n") if uses_crlf else updated_norm
                if has_bom:
                    updated = "\ufeff" + updated
                res = self.pc_fs._record_backup_and_write(
                    target, updated, op="ws_edit", run_id=run_id, model=model, account_label=account_label, project=project
                )
                res["workspace_path"] = clean
                res["replacements"] = count if replace_all else 1
                return True, res, f"Proje dosyası düzenlendi: {clean} ({res['replacements']} değişiklik · yedek {res['backup_id']})"

            if t == "ws_mkdir":
                clean, target = self._ws_prepare_target(project, str(a.get("path") or ""), create_parents=True)
                target.mkdir(exist_ok=True)
                return True, {"workspace_path": clean, "created": True}, f"Proje klasörü oluşturuldu: {clean}"

            if t == "ws_delete":
                clean, target = self._ws_prepare_target(project, str(a.get("path") or ""), create_parents=False)
                res = self.pc_fs._record_backup_and_delete(
                    target, op="ws_delete", run_id=run_id, model=model, account_label=account_label, project=project
                )
                res["workspace_path"] = clean
                return True, res, f"Proje dosyası silindi (yedekli): {clean} ({res['backup_id']})"

            if t == "fs_roots":
                roots = self.pc_fs.list_roots(allowed_root_ids=allowed_root_ids)
                payload: dict = {"roots": roots, "full_access": bool(full_access)}
                if full_access:
                    from . import __version__ as _po_version

                    payload["running_polyoffice_root"] = str(Path(__file__).resolve().parent.parent)
                    payload["running_polyoffice_version"] = _po_version
                return (
                    True,
                    payload,
                    f"{len(roots)} izinli klasör" + (" · ⚡ Tam Yetki açık" if full_access else " listelendi"),
                )

            if t == "fs_list":
                res = self.pc_fs.list_dir(
                    str(a.get("path") or ""),
                    max_entries=int(a.get("max_entries") or 80),
                    run_id=run_id,
                    model=model,
                    allowed_root_ids=allowed_root_ids,
                    full_access=full_access,
                )
                return True, res, f"{res['path']} ({len(res['entries'])} öğe)"

            if t == "fs_search":
                res = self.pc_fs.search_files(
                    str(a.get("path") or ""),
                    str(a.get("query") or ""),
                    glob_pattern=str(a.get("glob") or a.get("glob_pattern") or "*"),
                    max_hits=int(a.get("max_hits") or 35),
                    run_id=run_id,
                    model=model,
                    allowed_root_ids=allowed_root_ids,
                    full_access=full_access,
                )
                return True, res, f"'{res['query']}' için {len(res['hits'])} eşleşme ({res['scanned_files']} dosya)"

            if t == "fs_read":
                res = self.pc_fs.read_file(
                    str(a.get("path") or ""),
                    start_line=int(a.get("start_line") or 1),
                    end_line=int(a.get("end_line") or 220),
                    run_id=run_id,
                    model=model,
                    allowed_root_ids=allowed_root_ids,
                    full_access=full_access,
                )
                return True, res, f"{res['path']} (satır {res['start_line']}-{res['end_line']}/{res['total_lines']})"

            if t == "fs_edit":
                res = self.pc_fs.edit_file(
                    str(a.get("path") or ""),
                    str(a.get("target") or ""),
                    str(a.get("replacement") or ""),
                    replace_all=bool(a.get("replace_all", False)),
                    run_id=run_id,
                    model=model,
                    account_label=account_label,
                    project=project,
                    allowed_root_ids=allowed_root_ids,
                    full_access=full_access,
                )
                return True, res, f"Düzenlendi: {res['path']} ({res['replacements']} değişiklik · yedek {res['backup_id']})"

            if t == "fs_write":
                res = self.pc_fs.write_file(
                    str(a.get("path") or ""),
                    str(a.get("content") or ""),
                    run_id=run_id,
                    model=model,
                    account_label=account_label,
                    project=project,
                    allowed_root_ids=allowed_root_ids,
                    full_access=full_access,
                )
                verb = "Güncellendi" if res["existed_before"] else "Oluşturuldu"
                return True, res, f"{verb}: {res['path']} ({res['bytes']} B · yedek {res['backup_id']})"

            if t == "fs_mkdir":
                res = self.pc_fs.make_dir(
                    str(a.get("path") or ""),
                    run_id=run_id,
                    model=model,
                    allowed_root_ids=allowed_root_ids,
                    full_access=full_access,
                )
                return True, res, f"Klasör oluşturuldu: {res['path']}"

            if t == "cmd_run":
                cmd_raw = a.get("command") or ""
                if not allow_cmd:
                    self.pc_fs._log_audit("cmd_run", str(cmd_raw)[:140], "denied", "allow_cmd=False", run_id=run_id, model=model)
                    return (
                        False,
                        {"error": "Komut çalıştırma (cmd_run) bu görev için kapalı; yalnızca dosya araçları etkin."},
                        "Engellendi: Bu görevde komut çalıştırma yetkisi kapalı.",
                    )
                cwd_dir = self._resolve_exec_dir(
                    str(a.get("cwd") or "workspace"),
                    project,
                    allowed_root_ids=allowed_root_ids,
                    full_access=full_access,
                )
                use_dev_unisolated = bool(full_access and not read_only_tools and not no_net_tools)
                if use_dev_unisolated:
                    req_t = int(a.get("timeout") or 45)
                    eff_dev_t = max(5, min(75, req_t))
                    res = run_developer_command(
                        cmd_raw,
                        cwd=cwd_dir,
                        timeout=eff_dev_t,
                        cancel_event=cancel_event,
                    )
                    if res.get("timed_out"):
                        res["hint"] = (
                            "Komut süre aşımına uğradı. Tüm test paketini tek seferde (`unittest discover`) çalıştırma; "
                            "yalnızca ilgili 2-5 test dosyasını seçip hedef odaklı çalıştır veya elindeki bulgularla sonuca geç."
                        )
                else:
                    try:
                        argv = validate_safe_command(cmd_raw)
                    except PermissionError as p_exc:
                        if no_net_tools and full_access:
                            mode_lbl = "✈ Çevrimdışı Mod (0 İnternet)" if eff_net == "offline" else "🪫 İnternet Limit Modu (0 İndirme)"
                            self.pc_fs._log_audit("cmd_run", str(cmd_raw)[:140], "denied", f"{eff_net}_blocks_dev_cmd", run_id=run_id, model=model)
                            return (
                                False,
                                {
                                    "error": (
                                        f"{mode_lbl} açıkken yalıtımsız/ağ erişimli Tam Yetki komutları engellidir. "
                                        f"Yalnızca ağsız Windows MXC yalıtımlı doğrulama komutları çalıştırılabilir ({p_exc})."
                                    ),
                                    "offline_blocked": True,
                                },
                                f"Engellendi: {mode_lbl} açıkken yalnızca ağsız MXC yalıtımlı doğrulama komutları çalışır.",
                            )
                        raise
                    res = run_bounded_argv(
                        argv,
                        cwd=cwd_dir,
                        timeout=int(a.get("timeout") or 25),
                        cancel_event=cancel_event,
                        require_isolation=True,
                        allow_network=False,
                    )
                if res.get("error") and not res.get("isolated") and not use_dev_unisolated:
                    status_tag = "isolation_unavailable"
                    self.pc_fs._log_audit(
                        "cmd_run",
                        str(cwd_dir),
                        status_tag,
                        f"backend={res.get('isolation_backend')} cmd={str(cmd_raw)[:140]}",
                        run_id=run_id,
                        model=model,
                    )
                    return False, res, f"Yalıtım başlatılamadı: {res['error']}"
                status_tag = "ok" if res["ok"] else ("cancelled" if res["cancelled"] else ("timeout" if res["timed_out"] else "fail"))
                self.pc_fs._log_audit(
                    "cmd_run",
                    str(cwd_dir),
                    status_tag,
                    f"rc={res['returncode']} iso={res.get('isolation_backend')} offline={offline_mode} cmd={str(cmd_raw)[:140]}",
                    run_id=run_id,
                    model=model,
                )
                label_prefix = "Geliştirici komutu" if use_dev_unisolated else "Yalıtılmış komut"
                summary = (
                    f"{label_prefix} geçti (rc=0, {res['duration_ms']} ms): {str(cmd_raw)[:70]}"
                    if res["ok"]
                    else f"Komut hata/süre aşımı (rc={res['returncode']}, {res['duration_ms']} ms): {str(cmd_raw)[:70]}"
                )
                return res["ok"], res, summary

            if t == "git_status":
                cwd_dir = self._resolve_exec_dir(
                    str(a.get("path") or a.get("cwd") or "workspace"),
                    project,
                    allowed_root_ids=allowed_root_ids,
                    full_access=full_access,
                )
                res = run_git_readonly(cwd_dir, "status", ["--short", "--branch"])
                self.pc_fs._log_audit("git_status", str(cwd_dir), "ok" if res["ok"] else "fail", "", run_id=run_id, model=model)
                first_line = (res["stdout"].splitlines() or ["(temiz)"])[0][:80]
                return res["ok"], res, f"Git durumu ({cwd_dir.name}): {first_line}"

            if t == "git_diff":
                cwd_dir = self._resolve_exec_dir(
                    str(a.get("path") or a.get("cwd") or "workspace"),
                    project,
                    allowed_root_ids=allowed_root_ids,
                    full_access=full_access,
                )
                extra = ["--no-color"]
                if bool(a.get("staged", False)):
                    extra.append("--cached")
                rel_file = str(a.get("file") or "").strip()
                if rel_file:
                    if rel_file.startswith("-") or ".." in Path(rel_file).parts:
                        raise ValueError("Geçersiz göreli dosya yolu.")
                    extra += ["--", rel_file]
                res = run_git_readonly(cwd_dir, "diff", extra)
                self.pc_fs._log_audit("git_diff", str(cwd_dir), "ok" if res["ok"] else "fail", rel_file[:80], run_id=run_id, model=model)
                lines_n = len(res["stdout"].splitlines()) if res["stdout"] else 0
                return res["ok"], res, f"Git diff ({cwd_dir.name}): {lines_n} satır"

            if t == "git_log":
                cwd_dir = self._resolve_exec_dir(
                    str(a.get("path") or a.get("cwd") or "workspace"),
                    project,
                    allowed_root_ids=allowed_root_ids,
                    full_access=full_access,
                )
                lim = max(1, min(25, int(a.get("limit") or 8)))
                res = run_git_readonly(cwd_dir, "log", [f"-n{lim}", "--oneline", "--date=short", "--format=%h %ad %s"])
                self.pc_fs._log_audit("git_log", str(cwd_dir), "ok" if res["ok"] else "fail", f"n={lim}", run_id=run_id, model=model)
                cnt = len(res["stdout"].splitlines()) if res["stdout"] else 0
                return res["ok"], res, f"Git geçmişi ({cwd_dir.name}): {cnt} commit"

            if t == "web_search":
                q_str = str(a.get("query") or a.get("q") or "").strip()
                if no_net_tools or not allow_web:
                    reason = f"network_mode={eff_net}" if no_net_tools else "allow_web=False"
                    self.pc_fs._log_audit("web_search", q_str[:200], "denied", reason, run_id=run_id, model=model)
                    err_msg = (
                        "✈ Çevrimdışı Mod (0 İnternet) açık; web araması engellendi."
                        if eff_net == "offline"
                        else "🪫 İnternet Limit Modu (0 İndirme) açık; web araması engellendi."
                        if no_net_tools
                        else "Web erişimi bu görevde kapalı. Composer Ayarları'ndan '🌐 Web' iznini açın."
                    )
                    return False, {"error": err_msg}, f"Engellendi: {err_msg}"
                res = search_web_public(
                    q_str,
                    max_results=int(a.get("max_results") or 8),
                    timeout=int(a.get("timeout") or DEFAULT_FETCH_TIMEOUT),
                    language=str(a.get("language") or "tr"),
                    cancel_event=cancel_event,
                )
                self.pc_fs._log_audit("web_search", q_str[:200], "ok", f"{res['count']} sonuc", run_id=run_id, model=model)
                return True, res, f"Web araması: '{q_str[:48]}' ({res['count']} sonuç)"

            if t == "web_fetch":
                url = str(a.get("url") or "").strip()
                if no_net_tools or not allow_web:
                    reason = f"network_mode={eff_net}" if no_net_tools else "allow_web=False"
                    self.pc_fs._log_audit("web_fetch", url[:200], "denied", reason, run_id=run_id, model=model)
                    err_msg = (
                        "✈ Çevrimdışı Mod (0 İnternet) açık; web erişimi engellendi."
                        if eff_net == "offline"
                        else "🪫 İnternet Limit Modu (0 İndirme) açık; web okuma engellendi."
                        if no_net_tools
                        else "Web erişimi bu görevde kapalı. Composer Ayarları'ndan '🌐 Web' iznini açın."
                    )
                    return False, {"error": err_msg}, f"Engellendi: {err_msg}"
                res = fetch_web_page(
                    url,
                    timeout=int(a.get("timeout") or DEFAULT_FETCH_TIMEOUT),
                    cancel_event=cancel_event,
                )
                self.pc_fs._log_audit("web_fetch", res["url"][:200], "ok", f"{res['bytes']} B", run_id=run_id, model=model)
                return True, res, f"Web okundu: {res['title'] or res['url'][:60]} ({res['bytes']} B)"

            if t == "web_download":
                url = str(a.get("url") or "").strip()
                if no_net_tools or not allow_web:
                    reason = f"network_mode={eff_net}" if no_net_tools else "allow_web=False"
                    self.pc_fs._log_audit("web_download", url[:200], "denied", reason, run_id=run_id, model=model)
                    err_msg = (
                        "✈ Çevrimdışı Mod (0 İnternet) açık; dosya indirme engellendi."
                        if eff_net == "offline"
                        else "🪫 İnternet Limit Modu (0 İndirme) açık; hiçbir dosya indirilemez."
                        if no_net_tools
                        else "Web indirme kapalı. '🌐 Web' iznini veya Tam Yetki modunu açın."
                    )
                    return False, {"error": err_msg}, f"Engellendi: {err_msg}"
                raw_dest = str(a.get("path") or a.get("dest") or "").strip()
                if not raw_dest:
                    raise ValueError("İndirilecek hedef dosya yolu (`path`) belirtilmelidir (ör: downloads/veri.json).")
                _BLOCKED_DL_EXTS = frozenset({
                    ".exe", ".dll", ".bat", ".cmd", ".ps1", ".vbs", ".vbe",
                    ".js", ".jse", ".wsf", ".wsh", ".msi", ".msp", ".scr",
                    ".com", ".pif", ".hta", ".lnk", ".reg", ".sys", ".sh",
                })
                if Path(raw_dest).suffix.lower() in _BLOCKED_DL_EXTS:
                    self.pc_fs._log_audit("web_download", f"{url[:120]} -> {raw_dest}", "blocked", "executable_ext", run_id=run_id, model=model)
                    raise PermissionError(
                        f"Güvenlik engeli: '{Path(raw_dest).suffix}' gibi çalıştırılabilir/betik dosyalar web_download ile doğrudan indirilemez."
                    )
                cand_dest = Path(raw_dest).expanduser()
                if cand_dest.is_absolute():
                    target_path, _ = self.pc_fs.resolve_allowed_path(
                        raw_dest, write=True, allowed_root_ids=allowed_root_ids, full_access=full_access
                    )
                    ws_rel = ""
                else:
                    ws_rel, target_path = self._ws_prepare_target(project, raw_dest, create_parents=True)
                # Internet Saver mode allows small downloads up to 2 MiB ("ufak indirmeler açık, abartma")
                dl_cap = 2 * 1024 * 1024 if eff_net == "saver" else 25 * 1024 * 1024
                res = download_public_file(
                    url,
                    target_path,
                    max_bytes=dl_cap,
                    timeout=int(a.get("timeout") or 30),
                )
                if ws_rel:
                    res["workspace_path"] = ws_rel
                self.pc_fs._log_audit("web_download", f"{res['url'][:120]} -> {target_path}", "ok", f"{res['bytes']} B (net={eff_net})", run_id=run_id, model=model)
                return True, res, f"İndirildi: {ws_rel or target_path.name} ({res['bytes']} B · sha256 {res['sha256'][:10]})"

            if t == "mcp_list_tools":
                if self.mcp is None:
                    return True, {"servers": []}, "Kayıtlı MCP eklentisi yok."
                srvs = [
                    {
                        "id": s["id"],
                        "name": s["name"],
                        "read_only": bool(s.get("read_only", True)),
                        "tools": [{"name": x["name"], "description": x.get("description", ""), "mutating": bool(x.get("mutating", False))} for x in (s.get("tools") or [])],
                    }
                    for s in self.mcp.list_servers()
                    if s.get("enabled", True)
                ]
                return True, {"servers": srvs}, f"MCP sunucuları listelendi ({len(srvs)} aktif sunucu)"

            if t == "mcp_call":
                if self.mcp is None:
                    raise ValueError("MCP eklenti köprüsü etkin değil.")
                srv_key = str(a.get("server") or "").strip()
                mcp_tool = str(a.get("tool") or "").strip()
                mcp_args = a.get("arguments") if isinstance(a.get("arguments"), dict) else {}
                cwd_dir = self.workspace.root(project).resolve() if self.workspace is not None else None
                res = self.mcp.call_tool(
                    srv_key,
                    mcp_tool,
                    mcp_args,
                    cwd=cwd_dir,
                    cancel_event=cancel_event,
                    force_read_only=bool(read_only_tools),
                    block_network=bool(no_net_tools),
                )
                self.pc_fs._log_audit(
                    "mcp_call",
                    f"{res['server_name']}:{mcp_tool}",
                    "ok" if res["ok"] else "fail",
                    str(res.get("output") or "")[:140],
                    run_id=run_id,
                    model=model,
                )
                return res["ok"], res, f"MCP ({res['server_name']}/{mcp_tool}): {'tamamlandı' if res['ok'] else 'hata'}"

            if t in ("brain_search", "brain_read", "brain_capture", "brain_save") and not use_brain:
                return (
                    False,
                    {"error": "2. Beyin bu görev için kapalı; hafıza araçları kullanılamaz."},
                    "Engellendi: 2. Beyin bu görevde kapalı.",
                )

            if t == "brain_search":
                q = str(a.get("query") or "").strip()
                if not q:
                    rm = self.brain.roadmap_entries(project=project, limit=15)
                    return True, {"roadmap": rm, "notes": rm}, f"2. Beyin Yol Haritası: {len(rm)} aktif not"
                notes = self.brain.list_notes(project=project, query=q, active_only=True, limit=8)
                compact = [
                    {
                        "slug": n["slug"],
                        "title": n["title"],
                        "scope": n["scope"],
                        "para": n["para"],
                        "use_when": n.get("use_when", ""),
                        "updated_date": n.get("updated_date", ""),
                        "tags": n["tags"],
                        "excerpt": n["content"][:320],
                    }
                    for n in notes
                ]
                return True, {"notes": compact}, f"2. Beyin araması '{q}': {len(compact)} not"

            if t == "brain_read":
                key = str(a.get("slug") or a.get("id") or "").strip()
                note = self.brain.get_note(key, project=project, model_visible_only=True)
                return True, {"note": note}, f"2. Beyin notu okundu: {note['title']}"

            if t == "brain_capture":
                if not eff_brain_write:
                    return (
                        False,
                        {"error": "Kullanıcı bu görevde 2. Beyin'e kayıt yapılmasını yasakladı (salt-okunur hafıza)."},
                        "Engellendi: 2. Beyin yazma izni bu görevde kapalı.",
                    )
                distilled_msg = str(a.get("user_message") or a.get("content") or "").strip()
                sc = str(a.get("scope") or ("project" if project else "global")).strip().lower()
                if sc not in ("global", "project"):
                    sc = "project" if project else "global"
                cap = self.brain.apply_distilled_learnings(
                    [{"scope": sc, "kind": str(a.get("kind") or "preference"), "content": distilled_msg}],
                    user_prompt=distilled_msg,
                    project=project if sc == "project" else "",
                    model=model,
                )
                return True, cap, f"2. Beyin'e damıtıldı ({sc}): +{cap.get('captured', 0) + cap.get('updated', 0)}"

            if t == "brain_save":
                if not eff_brain_write:
                    return (
                        False,
                        {"error": "Kullanıcı bu görevde 2. Beyin'e kayıt yapılmasını yasakladı (salt-okunur hafıza)."},
                        "Engellendi: 2. Beyin yazma izni bu görevde kapalı.",
                    )
                sc = str(a.get("scope") or "global").strip().lower()
                note = self.brain.create_note(
                    title=str(a.get("title") or "").strip(),
                    content=str(a.get("content") or ""),
                    para=str(a.get("para") or "inbox"),
                    scope=sc,
                    project=project if sc == "project" else "",
                    tags=a.get("tags"),
                    pinned=bool(a.get("pinned", False)),
                    use_when=str(a.get("use_when") or ""),
                    supersedes=a.get("supersedes") or "",
                    source_model=model,
                )
                return True, {"id": note["id"], "slug": note["slug"], "title": note["title"], "scope": note["scope"]}, f"2. Beyin'e kaydedildi: {note['title']}"

            if t == "browser_verify":
                url = str(a.get("url") or "").strip()
                parsed_u = urllib.parse.urlparse(url) if "urllib" in globals() else None
                if parsed_u is None:
                    import urllib.parse as _up
                    parsed_u = _up.urlparse(url)
                is_loopback_u = (parsed_u.hostname or "").lower() in ("127.0.0.1", "localhost", "::1")
                if not is_loopback_u and (offline_mode or str(network_mode or "").lower() in ("offline", "limit")):
                    return (
                        False,
                        {"error": "Çevrimdışı/limit modda yalnız localhost/127.0.0.1 tarayıcı doğrulamasına izin verilir."},
                        "Engellendi: Dış URL tarayıcı erişimi çevrimdışı modda kapalı.",
                    )
                if not is_loopback_u and not allow_web:
                    return (
                        False,
                        {"error": "Dış URL tarayıcı erişimi için web erişimi açık olmalıdır (localhost her zaman açıktır)."},
                        "Engellendi: Web erişimi kapalı.",
                    )
                shot_path = None
                if self.workspace is not None:
                    try:
                        ws_root = self.workspace.root(project)
                        shot_path = ws_root / "artifacts" / f"browser_verify_{int(time.time() * 1000)}.png"
                    except Exception as _po_exc:
                        _po_log.debug("browser screenshot path fallback: %s", _po_exc)
                res_b = run_browser_verify(
                    url,
                    actions=a.get("actions") if isinstance(a.get("actions"), list) else None,
                    viewport_width=int(a.get("viewport_width") or 1280),
                    viewport_height=int(a.get("viewport_height") or 800),
                    wait_ms=int(a.get("wait_ms") or 600),
                    capture_screenshot=bool(a.get("capture_screenshot", True)),
                    screenshot_path=shot_path,
                    timeout_sec=float(a.get("timeout_sec") or 25.0),
                )
                if not res_b.get("ok"):
                    return False, res_b, f"Tarayıcı doğrulama hatası: {res_b.get('error', '')[:120]}"
                if shot_path is not None and shot_path.is_file():
                    res_b["workspace_path"] = f"artifacts/{shot_path.name}"
                    res_b["preview_mime"] = "image/png"
                n_ce = len(res_b.get("console_errors") or [])
                n_pe = len(res_b.get("page_errors") or [])
                n_ne = len(res_b.get("network_errors") or [])
                ov = int(res_b.get("overflow_x_px") or 0)
                return (
                    True,
                    res_b,
                    f"Tarayıcı doğrulandı ({res_b.get('browser', 'headless')}): console={n_ce}, pageErr={n_pe}, netErr={n_ne}, overflow={ov}px, PNG={res_b.get('screenshot_bytes', 0)}B",
                )

            if t == "ask_question":
                raw_qs = a.get("questions")
                if not isinstance(raw_qs, list) or not raw_qs:
                    return False, {"error": "ask_question en az 1 soru içeren 'questions' listesi bekler."}, "Geçersiz ask_question çağrısı"
                cleaned_qs: list[dict] = []
                for q_item in raw_qs[:5]:
                    if not isinstance(q_item, dict):
                        continue
                    q_txt = str(q_item.get("question") or "").strip()[:300]
                    raw_opts = q_item.get("options")
                    if not q_txt or not isinstance(raw_opts, list):
                        continue
                    opts = [str(o).strip()[:160] for o in raw_opts if str(o).strip()][:6]
                    if len(opts) < 2:
                        continue
                    cleaned_qs.append({
                        "question": q_txt,
                        "options": opts,
                        "multi": bool(q_item.get("multi") or q_item.get("is_multi_select", False)),
                    })
                if not cleaned_qs:
                    return False, {"error": "Her soruda metin ve en az 2 seçenek bulunmalıdır."}, "Geçersiz ask_question şeması"
                return (
                    True,
                    {"awaiting_user_answer": True, "questions": cleaned_qs},
                    f"Kullanıcıya {len(cleaned_qs)} etkileşimli soru yöneltildi",
                )

            if t == "git_worktree":
                action = str(a.get("action") or "list").strip().lower()
                if action not in ("list", "create", "diff", "remove"):
                    return False, {"error": f"Geçersiz git_worktree işlemi: {action}"}, f"Geçersiz git_worktree: {action}"
                if action in ("create", "remove") and read_only_tools:
                    return False, {"error": "Salt-okunur modda worktree oluşturulamaz veya silinemez."}, "Engellendi: Salt-okunur mod"
                repo_dir = self._resolve_exec_dir(
                    str(a.get("path") or "workspace"),
                    project,
                    allowed_root_ids=allowed_root_ids,
                    full_access=full_access,
                )
                git_bin = shutil.which("git")
                if not git_bin:
                    return False, {"error": "Sistemde git bulunamadı."}, "Git bulunamadı"
                from polyoffice.providers.process_guard import silent_windows_popen_kwargs
                kwargs: dict = {
                    "capture_output": True,
                    "text": True,
                    "encoding": "utf-8",
                    "errors": "replace",
                    "timeout": 20,
                    **silent_windows_popen_kwargs(),
                }
                wt_root = (repo_dir / ".polyoffice_worktrees").resolve()
                if action == "list":
                    p_wt = subprocess.run([git_bin, "-C", str(repo_dir), "worktree", "list", "--porcelain"], **kwargs)
                    return (p_wt.returncode == 0), {"stdout": p_wt.stdout[:4000], "stderr": p_wt.stderr[:1000]}, f"Git worktree listesi (rc={p_wt.returncode})"
                if action == "diff":
                    wt_name = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(a.get("name") or "").strip()).strip("-")
                    target_dir = (wt_root / wt_name).resolve() if wt_name else repo_dir
                    if wt_name and not str(target_dir).startswith(str(wt_root)):
                        return False, {"error": "Geçersiz worktree yolu."}, "Engellendi: Yol dışarı taşıyor"
                    p_df = subprocess.run([git_bin, "-C", str(target_dir), "diff", "--stat"], **kwargs)
                    return (p_df.returncode == 0), {"stdout": p_df.stdout[:4000], "stderr": p_df.stderr[:1000]}, f"Worktree diff (rc={p_df.returncode})"
                if action == "create":
                    branch = str(a.get("branch") or "").strip()
                    if not branch or not re.match(r"^[a-zA-Z0-9._/-]{2,80}$", branch) or ".." in branch or branch.startswith("-"):
                        return False, {"error": "Geçerli bir dal adı verin (ör. feat/yeni-ozellik)."}, "Geçersiz dal adı"
                    wt_slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", branch).strip("-")[:48] or "wt"
                    dest = (wt_root / wt_slug).resolve()
                    if not str(dest).startswith(str(wt_root)):
                        return False, {"error": "Geçersiz worktree hedef yolu."}, "Engellendi"
                    wt_root.mkdir(parents=True, exist_ok=True)
                    base_ref = str(a.get("base") or "HEAD").strip()
                    if not re.match(r"^[a-zA-Z0-9._/^~-]{1,80}$", base_ref) or base_ref.startswith("-"):
                        base_ref = "HEAD"
                    p_cr = subprocess.run([git_bin, "-C", str(repo_dir), "worktree", "add", "-b", branch, str(dest), base_ref], **kwargs)
                    ok_cr = p_cr.returncode == 0
                    return ok_cr, {"worktree_path": str(dest), "branch": branch, "stdout": p_cr.stdout[:1000], "stderr": p_cr.stderr[:1000]}, (
                        f"İzole worktree açıldı: {branch}" if ok_cr else f"Worktree açılamadı: {p_cr.stderr[:120]}"
                    )
                # action == "remove"
                wt_name = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(a.get("name") or a.get("branch") or "").strip()).strip("-")
                if not wt_name:
                    return False, {"error": "Silinecek worktree adı/dalı belirtilmeli."}, "Eksik worktree adı"
                dest = (wt_root / wt_name).resolve()
                if not str(dest).startswith(str(wt_root)) or dest == wt_root:
                    return False, {"error": "Yalnız .polyoffice_worktrees altındaki izole dizinler kaldırılabilir."}, "Engellendi"
                p_rm = subprocess.run([git_bin, "-C", str(repo_dir), "worktree", "remove", "--force", str(dest)], **kwargs)
                ok_rm = p_rm.returncode == 0
                return ok_rm, {"removed": str(dest), "stdout": p_rm.stdout[:1000], "stderr": p_rm.stderr[:1000]}, (
                    f"Worktree temizlendi: {wt_name}" if ok_rm else f"Worktree silinemedi: {p_rm.stderr[:120]}"
                )

            if t == "generate_image":
                if read_only_tools:
                    return False, {"error": "Salt-okunur modda görsel dosyası yazılamaz."}, "Engellendi: Salt-okunur mod"
                out_dir = self.workspace.root(project) / "generated_images" if self.workspace is not None else Path(tempfile.gettempdir()) / "polyoffice_generated"
                gem_key = self._secret_resolver("GEMINI_API_KEY") if callable(self._secret_resolver) else ""
                oai_key = self._secret_resolver("OPENAI_API_KEY") if callable(self._secret_resolver) else ""
                pref_p = str(a.get("provider") or "auto").strip().lower()
                res_img = generate_image_asset(
                    str(a.get("prompt") or ""),
                    out_dir,
                    title=str(a.get("title") or ""),
                    style=str(a.get("style") or ("photo" if pref_p in ("nano_banana", "openai", "local_gpu") else "diagram")),
                    width=int(a.get("width") or 960),
                    height=int(a.get("height") or 540),
                    provider_preference=pref_p,
                    gemini_api_key=gem_key or "",
                    openai_api_key=oai_key or "",
                    allow_paid_api=bool(gem_key or oai_key),
                )
                if not res_img.get("ok"):
                    return False, res_img, f"Görsel üretilemedi: {res_img.get('error', '')}"
                rel_ws = f"generated_images/{res_img['filename']}"
                res_img["workspace_path"] = rel_ws
                res_img["preview_mime"] = res_img.get("mime") or ("image/png" if str(res_img.get("filename", "")).lower().endswith(".png") else "image/svg+xml")
                return True, res_img, f"Görsel üretildi ({res_img.get('provider')}): {rel_ws}"

            if t == "generate_video":
                if read_only_tools:
                    return False, {"error": "Salt-okunur modda video dosyası yazılamaz."}, "Engellendi: Salt-okunur mod"
                ws_dir = self.workspace.root(project) if self.workspace is not None else Path(tempfile.gettempdir()) / "polyoffice_media"
                ws_dir.mkdir(parents=True, exist_ok=True)
                gem_key = self._secret_resolver("GEMINI_API_KEY") if callable(self._secret_resolver) else ""
                res_vid = generate_video_asset(
                    str(a.get("prompt") or ""),
                    ws_dir,
                    provider=str(a.get("provider") or "auto"),
                    duration_sec=int(a.get("duration_sec") or 4),
                    aspect_ratio=str(a.get("aspect_ratio") or "16:9"),
                    gemini_api_key=gem_key or "",
                    allow_paid_api=bool(gem_key),
                )
                if not res_vid.get("ok"):
                    return False, res_vid, f"Video üretilemedi: {res_vid.get('error', '')}"
                return True, res_vid, f"Video üretildi ({res_vid.get('provider')}): {res_vid.get('workspace_path') or res_vid.get('operation', '')}"

            if t == "media_edit":
                act_m = str(a.get("action") or "probe").strip().lower()
                if act_m != "probe" and read_only_tools:
                    return False, {"error": "Salt-okunur modda medya dosyası üretilemez/düzenlenemez."}, "Engellendi: Salt-okunur mod"
                ws_dir = self.workspace.root(project) if self.workspace is not None else Path(tempfile.gettempdir()) / "polyoffice_media"
                ws_dir.mkdir(parents=True, exist_ok=True)
                res_m = run_media_action(ws_dir, act_m, a)
                if not res_m.get("ok"):
                    return False, res_m, f"Medya hatası ({act_m}): {res_m.get('error', '')[:140]}"
                return True, res_m, f"Medya işlemi tamamlandı ({act_m}): {res_m.get('workspace_path', '')}"

            if t == "studio_control":
                return execute_studio_control(
                    self._backend,
                    a,
                    project=project,
                    chat_id=str(a.get("chat_id") or ""),
                    read_only_tools=read_only_tools,
                )

            if t.startswith("plugin_") and self.plugins is not None:
                ws_dir = self.workspace.root(project) if self.workspace is not None else None
                return self.plugins.execute(t, a, workspace_root=ws_dir)

            return False, {"error": f"Bilinmeyen araç: {t}"}, f"Bilinmeyen araç: {t}"
        except Exception as exc:
            return False, {"error": str(exc)}, f"Engellendi / Hata: {exc}"


def classify_tool_risk(
    tool_name: str,
    args: dict | None = None,
    *,
    full_access: bool = False,
    mcp_registry=None,
) -> tuple[str, str]:
    """Classify an Agent tool call into ('low' | 'medium' | 'high', Turkish summary).

    Used by the interactive HITL approval gate so risky actions require explicit desktop consent.
    """
    t = str(tool_name or "").strip().lower()
    a = args if isinstance(args, dict) else {}
    if t == "cmd_run":
        if full_access:
            return "high", "Tam Yetki geliştirici komutu (ağ erişimli, dosya yalıtımsız)"
        return "medium", "Doğrulama / test komutu çalıştırma"
    if t == "web_download":
        return "high", f"İnternetten dosya indirme ({str(a.get('url') or '')[:90]})"
    if t == "fs_delete":
        return "high", f"PC dosyası silme ({str(a.get('path') or '')[:90]})"
    if t in ("fs_write", "fs_patch"):
        if full_access:
            return "high", f"Tam Yetki ile PC dosyası düzenleme ({str(a.get('path') or '')[:90]})"
        return "medium", f"Harici PC dosyası düzenleme ({str(a.get('path') or '')[:90]})"
    if t == "studio_control":
        act = str(a.get("action") or "list_settings_map").strip().lower()
        if act in ("list_settings_map", "list_capabilities", "list_automations"):
            return "low", f"PolyOffice bilgi okuma ({act})"
        return "medium", f"PolyOffice uygulama işlemi ({act})"
    if t == "git_worktree":
        act = str(a.get("action") or "list").strip().lower()
        if act in ("create", "remove"):
            return "medium", f"İzole Git worktree işlemi ({act}: {str(a.get('branch') or a.get('name') or '')[:60]})"
        return "low", "Salt-okunur Git worktree sorgusu"
    if t == "mcp_call":
        srv_key = str(a.get("server") or "").strip()
        is_mut = True
        if mcp_registry is not None and srv_key:
            try:
                srv = mcp_registry.get_server(srv_key)
                if bool(srv.get("read_only", True)):
                    is_mut = False
            except Exception:
                is_mut = True
        if is_mut:
            return "high", f"Yazma yetkili MCP aracı ({srv_key}:{str(a.get('tool') or '')})"
        return "low", "Salt-okunur MCP aracı"
    return "low", "Salt-okunur / çalışma alanı içi işlem"


class UniversalAgentRunner:
    """Bounded ReAct Agent loop executing tools across ANY configured AI provider."""

    def __init__(self, registry: ProviderRegistry, tools: AgentToolRegistry):
        self.registry = registry
        self.tools = tools

    def run(
        self,
        *,
        account: AccountProfile,
        model: str,
        effort: str,
        project: str,
        user_prompt: str,
        consent: ExecutionConsent,
        base_context: str = "",
        skills_notice: str = "",
        max_steps: int = DEFAULT_MAX_STEPS,
        run_id: str | None = None,
        on_event: Callable[[dict], None] | None = None,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
        initial_steps: list[dict] | None = None,
        initial_scratchpad: list[str] | None = None,
        initial_backups: list[dict] | None = None,
        initial_workspace_files: list[str] | None = None,
        language: str = "tr",
        use_brain: bool = True,
        allow_brain_write: bool | None = None,
        allow_web: bool = False,
        allow_cmd: bool = False,
        allowed_root_ids: list[str] | None = None,
        full_access: bool = False,
        read_only_tools: bool = False,
        offline_mode: bool = False,
        network_mode: str = "default",
        role_instruction: str = "",
        budget_job_id: str | None = None,
        step_prefix: str = "",
        policy_resolver: Callable[[], dict] | None = None,
        approval_gate: Callable[..., tuple[bool, bool, str]] | None = None,
        max_output_tokens: int = 4096,
        start_step: int | None = None,
        attachments: tuple[dict, ...] = (),
        synthesize_on_max_steps: bool = False,
        small_talk_fast_path: bool = False,
    ) -> AgentRunResult:
        limit = max(1, min(HARD_MAX_STEPS, int(max_steps or DEFAULT_MAX_STEPS)))
        with ExitStack() as session_stack:
            if not small_talk_fast_path and account.kind in _SESSION_REUSE_KINDS and limit > 1 and hasattr(self.registry, "adapter_for"):
                try:
                    _ad = self.registry.adapter_for(account.kind)
                    if hasattr(_ad, "persistent_session"):
                        session_stack.enter_context(_ad.persistent_session(account, model=model, effort=effort))
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            return self._run_impl(
                account=account,
                model=model,
                effort=effort,
                project=project,
                user_prompt=user_prompt,
                consent=consent,
                base_context=base_context,
                skills_notice=skills_notice,
                max_steps=limit,
                run_id=run_id,
                on_event=on_event,
                cancel_event=cancel_event,
                pause_event=pause_event,
                initial_steps=initial_steps,
                initial_scratchpad=initial_scratchpad,
                initial_backups=initial_backups,
                initial_workspace_files=initial_workspace_files,
                language=language,
                use_brain=use_brain,
                allow_brain_write=allow_brain_write,
                allow_web=allow_web,
                allow_cmd=allow_cmd,
                allowed_root_ids=allowed_root_ids,
                full_access=full_access,
                read_only_tools=read_only_tools,
                offline_mode=offline_mode,
                network_mode=network_mode,
                role_instruction=role_instruction,
                budget_job_id=budget_job_id,
                step_prefix=step_prefix,
                policy_resolver=policy_resolver,
                approval_gate=approval_gate,
                max_output_tokens=max_output_tokens,
                start_step=start_step,
                attachments=attachments,
                synthesize_on_max_steps=synthesize_on_max_steps,
                small_talk_fast_path=small_talk_fast_path,
            )

    def _run_impl(
        self,
        *,
        account: AccountProfile,
        model: str,
        effort: str,
        project: str,
        user_prompt: str,
        consent: ExecutionConsent,
        base_context: str = "",
        skills_notice: str = "",
        max_steps: int = DEFAULT_MAX_STEPS,
        run_id: str | None = None,
        on_event: Callable[[dict], None] | None = None,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
        initial_steps: list[dict] | None = None,
        initial_scratchpad: list[str] | None = None,
        initial_backups: list[dict] | None = None,
        initial_workspace_files: list[str] | None = None,
        language: str = "tr",
        use_brain: bool = True,
        allow_brain_write: bool | None = None,
        allow_web: bool = False,
        allow_cmd: bool = False,
        allowed_root_ids: list[str] | None = None,
        full_access: bool = False,
        read_only_tools: bool = False,
        offline_mode: bool = False,
        network_mode: str = "default",
        role_instruction: str = "",
        budget_job_id: str | None = None,
        step_prefix: str = "",
        policy_resolver: Callable[[], dict] | None = None,
        approval_gate: Callable[..., tuple[bool, bool, str]] | None = None,
        max_output_tokens: int = 4096,
        start_step: int | None = None,
        attachments: tuple[dict, ...] = (),
        synthesize_on_max_steps: bool = False,
        small_talk_fast_path: bool = False,
    ) -> AgentRunResult:
        rid = run_id or ("agent-" + str(uuid4())[:8])
        limit = max(1, min(HARD_MAX_STEPS, int(max_steps or DEFAULT_MAX_STEPS)))
        cancel_ev = cancel_event or threading.Event()
        pause_ev = pause_event or threading.Event()
        is_en = (language or "tr").lower().startswith("en")

        def emit(payload: dict) -> None:
            if on_event is not None:
                try:
                    on_event({"run_id": rid, **payload})
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

        if small_talk_fast_path:
            base_st = "Reply in 1 short sentence without calling any tools." if is_en else "Araç çağırmadan tek çok kısa cümleyle Türkçe yanıt ver."
            instruction = f"{base_st} {role_instruction.strip()}".strip() if role_instruction else base_st
        else:
            if is_en:
                lead_inst = (
                    "You are PolyOffice Studio's autonomous Universal Agent. "
                    "Analyze the task step-by-step, develop files directly inside the active project workspace (`ws_*`) "
                    + ("or allowlisted PC folders (`fs_*`) and use Second Brain (`brain_*`) as needed. " if use_brain else "or allowlisted PC folders (`fs_*`). ")
                    + "Verify every step and reply with clear English Markdown.\n\n"
                )
            else:
                lead_inst = (
                    "Sen PolyOffice Studio'nun otonom Evrensel Agent'ısın. "
                    "Verilen görevi adım adım analiz et, gerektiğinde aktif proje çalışma alanında (`ws_*`) doğrudan dosya "
                    + ("oluşturup düzenle, izinli harici PC klasörlerini (`fs_*`) veya 2. Beyin'i (`brain_*`) kullan ve " if use_brain else "oluşturup düzenle, izinli harici PC klasörlerini (`fs_*`) kullan ve ")
                    + "her işlemin sonucunu doğrulayarak net Türkçe Markdown yanıt ver.\n\n"
                )
            instruction = (
                (f"{role_instruction.strip()}\n\n" if role_instruction and role_instruction.strip() else "")
                + lead_inst
                + self.tools.catalog_prompt(
                    project=project,
                    language=language,
                    use_brain=use_brain,
                    allow_brain_write=allow_brain_write,
                    allow_web=allow_web,
                    allow_cmd=allow_cmd,
                    allowed_root_ids=allowed_root_ids,
                    full_access=full_access,
                    read_only_tools=read_only_tools,
                )
                + (f"\n\n{skills_notice}" if skills_notice else "")
                + "\n\n"
                + MEMORY_FENCE_NOTICE
                + (f"\n{BRAIN_FENCE_NOTICE}" if use_brain else "")
            )

        scratchpad: list[str] = list(initial_scratchpad or [])
        steps_trace: list[dict] = list(initial_steps or [])
        backups_created: list[dict] = list(initial_backups or [])
        workspace_files: list[str] = list(initial_workspace_files or [])
        brain_saved: list[dict] = []
        thinking_chunks: list[str] = []
        total_usage = {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0, "reasoning_tokens": 0, "total_tokens": 0}
        actual_model = model
        reported_model = ""
        failover_account_id = ""
        failover_from = ""
        failover_to = ""
        failover_requested_model = ""
        final_text = ""
        stopped_reason = "completed"
        last_failed_sig: tuple[str, str] | None = None
        repeat_fail_count = 0
        failed_sig_counts: dict[tuple[str, str], int] = {}
        cmd_timeout_count = 0
        pending_questions: list[dict] = []
        pending_visual_attachments: list[dict] = []
        read_cache_sigs: set[tuple[str, str]] = set()
        last_policy_sig: tuple | None = None
        protocol_err_count = 0
        eff_start_step = max(1, int(start_step)) if start_step is not None else (len(steps_trace) + 1)
        end_step = eff_start_step + limit - 1
        last_completed_step = eff_start_step - 1
        steps_executed = 0
        tool_seq = max((int(s.get("step") or 0) for s in steps_trace), default=eff_start_step - 1)

        # Conversation continuity across ReAct turns for stateful subscription CLIs
        can_reuse_session = account.kind in _SESSION_REUSE_KINDS
        active_session_id = ""
        prev_session_usage: dict[str, int] = {}
        last_batch_entries: list[str] = []

        def _paused_or_cancelled_text(reason: str) -> str:
            if steps_trace:
                hdr = (
                    ("Agent paused. Click **Resume** to continue right from this step or **Close** to finish." if reason == "paused" else "Agent stopped and closed by user. Completed steps:")
                    if is_en
                    else ("Agent duraklatıldı. Kaldığı yerden **Devam Et** veya görevi **Kapat** butonlarını kullanabilirsin. Tamamlanan adımlar:" if reason == "paused" else "Agent kullanıcı tarafından bitirilip kapatıldı. Tamamlanan adımlar:")
                )
                return hdr + "\n\n" + "\n".join(f"- **#{s['step']} (`{s['tool']}`):** {s['summary']}" for s in steps_trace)
            return (
                ("Agent paused." if reason == "paused" else "Agent stopped by user.")
                if is_en
                else ("Agent duraklatıldı." if reason == "paused" else "Agent çalışması kullanıcı tarafından durduruldu.")
            )

        run_approved_tool_keys: set[str] = set()
        for step_idx in range(eff_start_step, end_step + 1):
            if pause_ev.is_set() or cancel_ev.is_set():
                stopped_reason = "paused" if pause_ev.is_set() else "cancelled"
                final_text = _paused_or_cancelled_text(stopped_reason)
                break

            prompt_parts = [f"Project: {project}" if is_en else f"Proje: {project}"]
            if base_context:
                prompt_parts.append(base_context)
            prompt_parts.append((f"### USER TASK\n{user_prompt}") if is_en else (f"### KULLANICI GÖREVİ\n{user_prompt}"))
            if scratchpad:
                history_txt = "\n\n".join(scratchpad)
                if len(history_txt.encode("utf-8")) > MAX_SCRATCHPAD_BYTES:
                    # Keep the newest tool observations within budget
                    kept = []
                    used = 0
                    for entry in reversed(scratchpad):
                        eb = len(entry.encode("utf-8")) + 2
                        if used + eb > MAX_SCRATCHPAD_BYTES and kept:
                            break
                        kept.append(entry)
                        used += eb
                    history_txt = "\n\n".join(reversed(kept))
                if is_en:
                    wrap_note = ""
                    if limit >= 2 and step_idx == end_step:
                        wrap_note = (
                            "\n⚠ FINAL TURN: Do NOT emit any new `<<<TOOL_CALL>>>` blocks. "
                            "Synthesize all verified evidence gathered so far into your complete, final English Markdown answer NOW."
                        )
                    elif limit >= 3 and step_idx == end_step - 1:
                        wrap_note = (
                            "\nℹ ALMOST AT STEP LIMIT (1 turn left after this): run only the single most essential verification if needed, then conclude."
                        )
                    prompt_parts.append(
                        f"### PREVIOUS AGENT STEPS & TOOL OUTPUTS (Turn {step_idx}/{end_step})\n{history_txt}\n\n"
                        f"Based on the tool results above, either emit 1..{MAX_TOOLS_PER_TURN} `<<<TOOL_CALL>>>` blocks "
                        "for the next batch of actions, or — if verified and ready — return the final English Markdown "
                        f"answer WITHOUT any `<<<TOOL_CALL>>>` blocks.{wrap_note}"
                    )
                else:
                    wrap_note = ""
                    if limit >= 2 and step_idx == end_step:
                        wrap_note = (
                            "\n⚠ SON TUR: Yeni `<<<TOOL_CALL>>>` bloğu ÇAĞIRMA! "
                            "Şimdiye kadar topladığın doğrulanmış kanıtlarla eksiksiz nihai Türkçe Markdown yanıtını HEMEN yaz."
                        )
                    elif limit >= 3 and step_idx == end_step - 1:
                        wrap_note = (
                            "\nℹ ADIM SINIRINA YAKLAŞTIN (bundan sonra son 1 tur kaldı): yalnız en kritik tek doğrulamayı yapıp ardından net sonuca bağla."
                        )
                    prompt_parts.append(
                        f"### ÖNCEKİ AGENT ADIMLARI VE ARAÇ ÇIKTILARI (Tur {step_idx}/{end_step})\n{history_txt}\n\n"
                        f"Yukarıdaki araç sonuçlarına göre sıradaki 1..{MAX_TOOLS_PER_TURN} `<<<TOOL_CALL>>>` çağrısını "
                        f"toplu yap veya kanıtların tamamsa araç bloğu OLMADAN nihai Türkçe Markdown yanıtını ver.{wrap_note}"
                    )

            full_step_prompt = "\n\n".join(prompt_parts)
            reject_credentials(full_step_prompt)

            # Reuse stateful CLI conversation on Turn 2+ to avoid paying cold-start prompt overhead every step
            use_session = bool(can_reuse_session and active_session_id and last_batch_entries)
            if use_session:
                batch_txt = "\n\n".join(last_batch_entries)
                if len(batch_txt.encode("utf-8")) > MAX_SCRATCHPAD_BYTES:
                    batch_txt = _truncate_utf8(batch_txt, MAX_SCRATCHPAD_BYTES)
                if is_en:
                    sess_wrap = (
                        " FINAL TURN: do NOT call tools; deliver the complete verified final answer NOW."
                        if (limit >= 2 and step_idx == end_step)
                        else (
                            " (Penultimate turn: only essential checks left.)"
                            if (limit >= 3 and step_idx == end_step - 1)
                            else ""
                        )
                    )
                    req_instruction = (
                        f"Continue the ongoing PolyOffice Agent task (Turn {step_idx}/{end_step}). "
                        f"You may batch up to {MAX_TOOLS_PER_TURN} independent `<<<TOOL_CALL>>>` blocks in one turn, "
                        f"or give your final verified answer without `<<<TOOL_CALL>>>`.{sess_wrap}"
                    )
                    req_prompt = (
                        f"### LATEST TOOL RESULTS (Turn {step_idx - 1})\n{batch_txt}\n\n"
                        "Inspect these results carefully. Emit your next `<<<TOOL_CALL>>>` batch if more verification/edits "
                        f"are needed, or deliver your final verified Markdown response without `<<<TOOL_CALL>>>`.{sess_wrap}"
                    )
                else:
                    sess_wrap = (
                        " SON TUR: Yeni araç ÇAĞIRMA; topladığın tüm kanıtlarla eksiksiz nihai yanıtını HEMEN yaz."
                        if (limit >= 2 and step_idx == end_step)
                        else (
                            " (Sondan bir önceki tur: yalnız en kritik doğrulamayı yapıp bitir.)"
                            if (limit >= 3 and step_idx == end_step - 1)
                            else ""
                        )
                    )
                    req_instruction = (
                        f"Devam eden PolyOffice Agent görevini sürdür (Tur {step_idx}/{end_step}). "
                        f"Gerekirse tek turda {MAX_TOOLS_PER_TURN} adede kadar bağımsız `<<<TOOL_CALL>>>` bloğunu toplu çağır "
                        f"veya bulguların doğrulandıysa `<<<TOOL_CALL>>>` OLMADAN nihai yanıtını ver.{sess_wrap}"
                    )
                    req_prompt = (
                        f"### SON ARAÇ ÇIKTILARI (Tur {step_idx - 1})\n{batch_txt}\n\n"
                        "Yukarıdaki sonuçlara göre sıradaki `<<<TOOL_CALL>>>` çağrılarını (toplu) yap veya görev tamamlandıysa "
                        f"`<<<TOOL_CALL>>>` OLMADAN doğrulamalı Türkçe Markdown yanıtını ver.{sess_wrap}"
                    )
                reject_credentials(req_prompt)
                req_session_id = active_session_id
            else:
                req_instruction = instruction
                req_prompt = full_step_prompt
                req_session_id = None

            step_focus = (
                (f"Step {step_idx}/{end_step}: Analyzing task & deciding next action…" if step_idx == eff_start_step else f"Step {step_idx}/{end_step}: Reviewing tool output & continuing…")
                if is_en
                else (f"Adım {step_idx}/{end_step}: Görev inceleniyor ve sıradaki adım planlanıyor…" if step_idx == eff_start_step else f"Adım {step_idx}/{end_step}: Araç sonuçları değerlendiriliyor…")
            )
            emit({"kind": "step_start", "step": step_idx, "max_steps": end_step, "focus": step_focus})

            def _make_turn_hooks():
                sf = _ToolProtocolStreamFilter(
                    on_visible=lambda vis: emit({"kind": "text_delta", "step": step_idx, "text": vis}),
                    on_tool_building=lambda: emit(
                        {
                            "kind": "focus",
                            "step": step_idx,
                            "max_steps": end_step,
                            "focus": "Preparing tool actions…" if is_en else "Araç çağrıları hazırlanıyor…",
                        }
                    ),
                )

                def _on_ev(ev: TurnEvent):
                    if ev.kind == "thinking_delta" and ev.text:
                        emit({"kind": "thinking_delta", "step": step_idx, "text": ev.text})
                    elif ev.kind == "text_delta" and ev.text:
                        sf.feed(ev.text)
                    elif ev.kind == "progress" and ev.detail:
                        prog_lbl = (
                            "Model connected, reasoning…"
                            if is_en
                            else "Model bağlandı, düşünüyor…"
                        )
                        emit({"kind": "focus", "step": step_idx, "max_steps": end_step, "focus": prog_lbl})

                return sf, _on_ev

            stream_filter, on_turn_ev = _make_turn_hooks()
            out_cap = max(128 if small_talk_fast_path else 512, min(32768, int(max_output_tokens or 16384)))
            used_session_id = req_session_id or ""
            turn_attachments = (
                tuple(attachments) + tuple(pending_visual_attachments)
                if step_idx == eff_start_step
                else tuple(pending_visual_attachments)
            )
            pending_visual_attachments = []
            # When returning fresh visual screenshots to the model, hint clearly in prompt so vision models inspect them
            if turn_attachments and step_idx > eff_start_step:
                vis_names = ", ".join(str(a.get("name") or "screenshot.png") for a in turn_attachments)
                req_prompt += (
                    f"\n\n[ATTACHED VISUAL EVIDENCE: {vis_names} — Inspect the attached screenshot(s) for layout, overflow, contrast, or visual defects before concluding.]"
                    if is_en
                    else f"\n\n[EKLİ GÖRSEL KANIT: {vis_names} — Sonuç vermeden önce ekli ekran görüntüsünü düzen, taşma, kontrast ve görsel hatalar açısından doğrudan incele.]"
                )
            req_meta: dict = {
                "kind": "universal_agent",
                "project": project,
                "run_id": rid,
                "step": step_idx,
                "persist_session": bool(can_reuse_session and limit > 1),
            }
            if account.kind in (ProviderKind.OPENAI_COMPAT, ProviderKind.OPENAI_API, ProviderKind.GEMINI_API) and not small_talk_fast_path:
                req_meta["native_tools_schema"] = self.tools.native_tool_schemas(
                    allow_cmd=allow_cmd,
                    allow_web=allow_web,
                    use_brain=use_brain,
                    read_only_tools=read_only_tools,
                )
            req = TurnRequest(
                account_id=account.id,
                model=model,
                effort=effort,
                instruction=req_instruction,
                prompt=req_prompt,
                session_id=req_session_id,
                max_output_tokens=out_cap,
                allow_native_tools=False,
                metadata=req_meta,
                attachments=turn_attachments,
            )
            exec_extra: dict = {}
            if use_session:
                code_obj = getattr(self.registry.execute_turn, "__code__", None)
                if code_obj is None or "auto_failover" in code_obj.co_varnames:
                    exec_extra["auto_failover"] = False
            try:
                res = self.registry.execute_turn(
                    req,
                    consent,
                    job_id=(budget_job_id or rid),
                    step_id=(f"{step_prefix}:s{step_idx}" if step_prefix else f"s{step_idx}"),
                    on_event=on_turn_ev,
                    cancel_event=cancel_ev,
                    **exec_extra,
                )
            except ProviderCancelledError:
                stopped_reason = "paused" if pause_ev.is_set() else "cancelled"
                final_text = _paused_or_cancelled_text(stopped_reason)
                break
            except ProviderError as exc:
                # If a resumed CLI session fails (expired, quota hit -> failover needs full history, etc.),
                # cleanly fall back ONCE to a stateless turn with the complete instruction & scratchpad!
                if use_session and not isinstance(exc, ProviderAuthError):
                    active_session_id = ""
                    prev_session_usage = {}
                    used_session_id = ""
                    emit({"kind": "step_reset", "step": step_idx, "max_steps": end_step})
                    stream_filter, on_turn_ev = _make_turn_hooks()
                    fallback_req = TurnRequest(
                        account_id=account.id,
                        model=model,
                        effort=effort,
                        instruction=instruction,
                        prompt=full_step_prompt,
                        session_id=None,
                        max_output_tokens=out_cap,
                        allow_native_tools=False,
                        metadata={"kind": "universal_agent", "project": project, "run_id": rid, "step": step_idx, "session_fallback": True},
                        attachments=turn_attachments,
                    )
                    try:
                        res = self.registry.execute_turn(
                            fallback_req,
                            consent,
                            job_id=(budget_job_id or rid),
                            step_id=(f"{step_prefix}:s{step_idx}:fb" if step_prefix else f"s{step_idx}:fb"),
                            on_event=on_turn_ev,
                            cancel_event=cancel_ev,
                        )
                    except ProviderCancelledError:
                        stopped_reason = "paused" if pause_ev.is_set() else "cancelled"
                        final_text = _paused_or_cancelled_text(stopped_reason)
                        break
                else:
                    raise

            stream_filter.flush()
            res_diag = dict(res.diagnostics or {})
            turn_rep_model = str(
                res_diag.get("reported_model") if "reported_model" in res_diag else (res.model or "")
            ).strip()
            if turn_rep_model:
                reported_model = turn_rep_model
            actual_model = turn_rep_model or res.model or actual_model
            if res.thinking:
                thinking_chunks.append(f"[Adım {step_idx}]\n{res.thinking}")

            did_failover = bool(res_diag.get("failover_account_id"))
            if did_failover or res_diag.get("failover_to"):
                failover_account_id = str(res_diag.get("failover_account_id") or failover_account_id)
                failover_from = str(res_diag.get("failover_from") or failover_from)
                failover_to = str(res_diag.get("failover_to") or failover_to)
                failover_requested_model = str(res_diag.get("failover_requested_model") or failover_requested_model)
            # Antigravity CLI (--conversation) & Codex CLI (exec resume) report cumulative session usage;
            # compute positive deltas so multi-turn token totals are never double-counted.
            if (
                used_session_id
                and not did_failover
                and account.kind in _CUMULATIVE_SESSION_USAGE_KINDS
                and (not res.session_id or res.session_id == used_session_id)
            ):
                for k in total_usage:
                    v = (res.usage or {}).get(k)
                    if isinstance(v, int):
                        prev_v = prev_session_usage.get(k, 0)
                        delta = (v - prev_v) if v >= prev_v else v
                        total_usage[k] += max(0, delta)
                        prev_session_usage[k] = v
                if res.session_id:
                    active_session_id = res.session_id
            else:
                for k in total_usage:
                    v = (res.usage or {}).get(k)
                    if isinstance(v, int):
                        total_usage[k] += v
                if can_reuse_session and res.session_id and not did_failover:
                    active_session_id = res.session_id
                    prev_session_usage = {k: int((res.usage or {}).get(k) or 0) for k in total_usage}
                elif did_failover:
                    active_session_id = ""
                    prev_session_usage = {}

            calls = parse_tool_calls(res.text, max_calls=MAX_TOOLS_PER_TURN)
            if not calls:
                malformed_reason = detect_malformed_tool_protocol(res.text)
                if malformed_reason is not None:
                    protocol_err_count += 1
                    if protocol_err_count <= 2 and step_idx < end_step:
                        proto_msg = (
                            f"#### Turn {step_idx} — PROTOCOL ERROR (`{malformed_reason}`)\n"
                            "Your previous output contained a truncated or malformed tool-call block; ZERO tools were executed. "
                            "Re-emit valid, complete `<<<TOOL_CALL>>> {\"tool\": ..., \"args\": {...}} <<<END_TOOL_CALL>>>` JSON, "
                            "or reply in plain Markdown without `<<<TOOL_CALL>>>` if no tool is needed."
                            if is_en
                            else f"#### Tur {step_idx} — PROTOKOL HATASI (`{malformed_reason}`)\n"
                            "Önceki yanıtın yarım kalmış veya bozuk JSON içeren bir araç bloğu içeriyordu; HİÇBİR araç çalıştırılmadı. "
                            "Geçerli ve kapalı `<<<TOOL_CALL>>> {\"tool\": ..., \"args\": {...}} <<<END_TOOL_CALL>>>` bloğu gönder "
                            "veya araç gerekmiyorsa `<<<TOOL_CALL>>>` OLMADAN yanıt ver."
                        )
                        scratchpad.append(proto_msg)
                        last_batch_entries = [proto_msg]
                        last_completed_step = step_idx
                        steps_executed += 1
                        emit({"kind": "step_reset", "step": step_idx + 1, "max_steps": end_step})
                        continue
                    stopped_reason = "protocol_error"
                    final_text = (
                        f"Agent stopped with a tool protocol error (`{malformed_reason}`): model output contained a truncated or malformed tool block and could not be executed."
                        if is_en
                        else f"Agent araç protokolü hatası nedeniyle durduruldu (`{malformed_reason}`): model yarım kalmış veya bozuk JSON araç bloğu ürettiği için işlem doğrulanamadı."
                    )
                    if steps_trace:
                        final_text += "\n\n" + "\n".join(f"- **#{s['step']} (`{s['tool']}`):** {s['summary']}" for s in steps_trace)
                    break

                clean_plain = strip_tool_call_blocks(res.text).strip()
                if not clean_plain and not steps_trace:
                    stopped_reason = "protocol_error"
                    final_text = (
                        "Agent received an empty response without executing any tools."
                        if is_en
                        else "Model boş yanıt döndürdü; hiçbir araç çalışmadı ve görev doğrulanamadı."
                    )
                    break
                final_text = clean_plain
                stopped_reason = "completed"
                break

            non_final_calls = [c for c in calls if c["tool"].lower() != "final"]
            final_calls = [c for c in calls if c["tool"].lower() == "final"]
            partial_malformed = detect_malformed_tool_protocol(res.text)
            if not non_final_calls:
                # NEVER accept a `final` answer if the same turn also contained a truncated/malformed tool call!
                if partial_malformed:
                    protocol_err_count += 1
                    if protocol_err_count <= 2 and step_idx < end_step:
                        proto_msg = (
                            f"#### Turn {step_idx} — PROTOCOL ERROR (`{partial_malformed}`)\n"
                            "Your reply combined `final` with a truncated or malformed tool block; ZERO tools were executed. "
                            "Do NOT claim completion without running the tool first; emit a valid "
                            "`<<<TOOL_CALL>>> {\"tool\": ..., \"args\": {...}} <<<END_TOOL_CALL>>>` block now."
                            if is_en
                            else f"#### Tur {step_idx} — PROTOKOL HATASI (`{partial_malformed}`)\n"
                            "Yanıtında `final` ile birlikte yarım kalmış veya bozuk bir araç bloğu vardı; HİÇBİR araç çalışmadı. "
                            "Doğrulama araçlarını çalıştırmadan görevi tamamlamış sayma; önce geçerli "
                            "`<<<TOOL_CALL>>> {\"tool\": ..., \"args\": {...}} <<<END_TOOL_CALL>>>` bloğunu gönder."
                        )
                        scratchpad.append(proto_msg)
                        last_batch_entries = [proto_msg]
                        last_completed_step = step_idx
                        steps_executed += 1
                        emit({"kind": "step_reset", "step": step_idx + 1, "max_steps": end_step})
                        continue
                    stopped_reason = "protocol_error"
                    final_text = (
                        f"Agent stopped with a tool protocol error (`{partial_malformed}`): reply mixed `final` with a truncated or malformed tool block, so verification was NOT completed."
                        if is_en
                        else f"Agent araç protokolü hatası nedeniyle durduruldu (`{partial_malformed}`): yanıt `final` ile yarım/bozuk araç bloğunu birlikte içerdiği için doğrulama tamamlanmadı."
                    )
                    if steps_trace:
                        final_text += "\n\n" + "\n".join(f"- **#{s['step']} (`{s['tool']}`):** {s['summary']}" for s in steps_trace)
                    break
                fargs = final_calls[0]["args"]
                explicit_ans = str(fargs.get("answer") or fargs.get("text") or "").strip()
                plain_outside = strip_tool_call_blocks(res.text).strip()
                final_text = explicit_ans or plain_outside
                if not final_text:
                    protocol_err_count += 1
                    if protocol_err_count <= 2 and step_idx < end_step:
                        proto_msg = (
                            f"#### Turn {step_idx} — PROTOCOL ERROR (`empty_final`)\n"
                            "Your `final` tool call contained no usable answer text. "
                            "Either run the required verification tools first or emit a non-empty answer in `final.args.answer` (or plain Markdown)."
                            if is_en
                            else f"#### Tur {step_idx} — PROTOKOL HATASI (`empty_final`)\n"
                            "`final` çağrısında kullanılabilir hiçbir yanıt metni yoktu. "
                            "Gerekli araçları çalıştır veya `final.args.answer` içinde (ya da düz Markdown olarak) dolu bir yanıt döndür."
                        )
                        scratchpad.append(proto_msg)
                        last_batch_entries = [proto_msg]
                        last_completed_step = step_idx
                        steps_executed += 1
                        emit({"kind": "step_reset", "step": step_idx + 1, "max_steps": end_step})
                        continue
                    stopped_reason = "protocol_error"
                    final_text = (
                        "Agent stopped with a tool protocol error (`empty_final`): model emitted an empty `final` tool call without any usable answer."
                        if is_en
                        else "Agent araç protokolü hatası nedeniyle durduruldu (`empty_final`): model boş bir `final` çağrısı üretti ve kullanılabilir yanıt vermedi."
                    )
                    if steps_trace:
                        final_text += "\n\n" + "\n".join(f"- **#{s['step']} (`{s['tool']}`):** {s['summary']}" for s in steps_trace)
                    break
                stopped_reason = "completed"
                break

            # Execute real tools BEFORE accepting any final response; discard premature `final` emitted in the same turn!
            had_premature_final = bool(final_calls) or bool(partial_malformed)
            calls = non_final_calls

            # Re-evaluate live policy before EVERY batch (monotonically narrows if user tightened access mid-run!)
            step_full = full_access
            step_net = str(network_mode or ("offline" if offline_mode else "default")).strip().lower()
            step_offline = offline_mode or (step_net in ("limit", "offline"))
            step_allow_web = allow_web and not step_offline
            step_allow_cmd = allow_cmd
            step_roots = allowed_root_ids
            if policy_resolver is not None:
                try:
                    live_pol = policy_resolver() or {}
                    live_mode = str(live_pol.get("access_mode") or "safe")
                    live_net = str(live_pol.get("network_mode") or "default").strip().lower()
                    net_rank = {"default": 0, "saver": 1, "limit": 2, "offline": 3}
                    if net_rank.get(live_net, 0) > net_rank.get(step_net, 0):
                        step_net = live_net
                    if live_mode != "full":
                        step_full = False
                    if live_mode == "safe" and full_access:
                        # User explicitly downgraded from Full Access to Safe mid-run: revoke implicit dev cmd permission!
                        step_allow_cmd = False
                    if step_net in ("limit", "offline"):
                        step_offline = True
                        step_allow_web = False
                    if "live_root_ids" in live_pol and step_roots is not None:
                        live_set = set(live_pol["live_root_ids"])
                        step_roots = [r for r in step_roots if r in live_set]
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

            cur_policy_sig = (
                bool(step_full),
                bool(step_allow_cmd),
                bool(step_allow_web),
                step_net,
                tuple(step_roots) if step_roots is not None else None,
            )
            if last_policy_sig is not None and cur_policy_sig != last_policy_sig:
                # Policy narrowed/changed mid-run: drop read dedup cache so live access guards always re-run!
                read_cache_sigs.clear()
            last_policy_sig = cur_policy_sig

            prepared_calls: list[dict] = []
            for call in calls:
                tool_seq += 1
                t_name = call["tool"]
                t_args = call["args"]
                a_prev = _truncate_utf8(json.dumps(t_args, ensure_ascii=False), 220)
                t_focus = format_tool_focus(t_name, t_args, is_en=is_en)
                prepared_calls.append(
                    {
                        "seq": tool_seq,
                        "tool": t_name,
                        "args": t_args,
                        "args_preview": a_prev,
                        "focus": t_focus,
                    }
                )
                emit(
                    {
                        "kind": "tool_start",
                        "step": tool_seq,
                        "turn": step_idx,
                        "max_steps": end_step,
                        "batch_size": len(calls),
                        "tool": t_name,
                        "focus": t_focus,
                        "args_summary": a_prev,
                    }
                )

            def _exec_one(item: dict) -> tuple[bool, dict, str, int]:
                t0 = time.monotonic()
                t_low = item["tool"].lower()
                # Fast dedup for identical unchanged file reads in the same run (saves latency & context tokens)
                if t_low in ("ws_read", "fs_read"):
                    rc_sig = (t_low, item["args_preview"])
                    if rc_sig in read_cache_sigs:
                        return (
                            True,
                            {
                                "already_read": True,
                                "path": str((item["args"] or {}).get("path") or ""),
                                "hint": "Bu dosya ve satır aralığını bu görevde zaten okudun (değişmedi); önceki çıktıdan devam et.",
                            },
                            f"Önbellekten atlandı (zaten okundu): {item['focus']}",
                            0,
                        )
                if approval_gate is not None:
                    risk_lvl, risk_reason = classify_tool_risk(
                        item["tool"],
                        item["args"],
                        full_access=step_full,
                        mcp_registry=getattr(self.tools, "mcp", None),
                    )
                    if risk_lvl in ("high", "medium"):
                        tool_key = f"{item['tool'].lower()}:{risk_lvl}"
                        if tool_key not in run_approved_tool_keys:
                            emit(
                                {
                                    "kind": "approval_waiting",
                                    "step": item["seq"],
                                    "tool": item["tool"],
                                    "risk": risk_lvl,
                                    "focus": f"Onay bekleniyor: {item['focus']}",
                                    "args_summary": item["args_preview"],
                                }
                            )
                            approved, remember, deny_reason = approval_gate(
                                run_id=rid,
                                project=project,
                                tool=item["tool"],
                                args=item["args"],
                                args_summary=item["args_preview"],
                                risk=risk_lvl,
                                risk_reason=risk_reason,
                                focus=item["focus"],
                                cancel_event=cancel_ev,
                                pause_event=pause_ev,
                            )
                            if not approved:
                                msg_deny = deny_reason or "Kullanıcı bu riskli araç çağrısını reddetti."
                                self.tools.pc_fs._log_audit(
                                    item["tool"],
                                    item["args_preview"][:140],
                                    "user_denied",
                                    msg_deny[:140],
                                    run_id=rid,
                                    model=actual_model,
                                )
                                return (
                                    False,
                                    {"error": msg_deny, "user_denied": True, "risk": risk_lvl},
                                    f"Kullanıcı reddetti ({item['tool']}): {msg_deny[:90]}",
                                    int((time.monotonic() - t0) * 1000),
                                )
                            if remember:
                                run_approved_tool_keys.add(tool_key)
                ok_i, res_i, sum_i = self.tools.execute(
                    item["tool"],
                    item["args"],
                    project=project,
                    run_id=rid,
                    model=actual_model,
                    account_label=account.label,
                    use_brain=use_brain,
                    allow_brain_write=allow_brain_write,
                    allow_web=step_allow_web,
                    allow_cmd=step_allow_cmd,
                    allowed_root_ids=step_roots,
                    full_access=step_full,
                    read_only_tools=read_only_tools,
                    offline_mode=step_offline,
                    network_mode=step_net,
                    cancel_event=cancel_ev,
                )
                return ok_i, res_i, sum_i, int((time.monotonic() - t0) * 1000)

            executed_results: list[tuple[dict, bool, dict, str, int]] = []
            interrupted_mid_batch = False
            # Execute consecutive runs of read-only tools in parallel even inside mixed batches (e.g. ws_read + cmd_run)!
            idx_p = 0
            n_prep = len(prepared_calls)
            while idx_p < n_prep:
                if pause_ev.is_set() or cancel_ev.is_set():
                    interrupted_mid_batch = True
                    break
                if prepared_calls[idx_p]["tool"].lower() in _READ_ONLY_BATCH_TOOLS:
                    ro_end = idx_p + 1
                    while ro_end < n_prep and prepared_calls[ro_end]["tool"].lower() in _READ_ONLY_BATCH_TOOLS:
                        ro_end += 1
                    ro_slice = prepared_calls[idx_p:ro_end]
                    if len(ro_slice) > 1:
                        with ThreadPoolExecutor(max_workers=min(MAX_TOOLS_PER_TURN, len(ro_slice))) as pool:
                            futures = [pool.submit(_exec_one, item) for item in ro_slice]
                            for item, fut in zip(ro_slice, futures):
                                ok_i, res_i, sum_i, ms_i = fut.result()
                                executed_results.append((item, ok_i, res_i, sum_i, ms_i))
                    else:
                        ok_i, res_i, sum_i, ms_i = _exec_one(ro_slice[0])
                        executed_results.append((ro_slice[0], ok_i, res_i, sum_i, ms_i))
                    idx_p = ro_end
                else:
                    item = prepared_calls[idx_p]
                    ok_i, res_i, sum_i, ms_i = _exec_one(item)
                    executed_results.append((item, ok_i, res_i, sum_i, ms_i))
                    idx_p += 1

            current_batch_entries: list[str] = []
            abort_repeated_tool: tuple[str, str] | None = None
            pending_questions: list[dict] = []
            for item, ok, tool_res, human_summary, measured_ms in executed_results:
                tool_name = item["tool"]
                args_preview = item["args_preview"]
                tool_focus = item["focus"]
                seq_no = item["seq"]

                step_record = {
                    "step": seq_no,
                    "turn": step_idx,
                    "tool": tool_name,
                    "focus": tool_focus,
                    "args_summary": args_preview,
                    "ok": ok,
                    "summary": human_summary,
                    "backup_id": tool_res.get("backup_id", ""),
                    "path": tool_res.get("path", ""),
                    "workspace_path": tool_res.get("workspace_path", ""),
                    "preview_path": tool_res.get("workspace_path", "") if tool_res.get("preview_mime") else "",
                    "preview_mime": str(tool_res.get("preview_mime") or ""),
                    "diff": (tool_res.get("diff") or "")[:3000],
                    "isolation_backend": str(tool_res.get("isolation_backend") or ""),
                    "isolated": tool_res.get("isolated") if "isolated" in tool_res else None,
                    "returncode": tool_res.get("returncode") if "returncode" in tool_res else None,
                    "duration_ms": tool_res.get("duration_ms") if "duration_ms" in tool_res else measured_ms,
                    "stdout_preview": str(tool_res.get("stdout") or "")[:600],
                }
                steps_trace.append(step_record)

                if ok and tool_res.get("workspace_path") and tool_name.lower() in _MUTATING_TOOLS:
                    wp = str(tool_res["workspace_path"])
                    if wp not in workspace_files:
                        workspace_files.append(wp)

                if ok and tool_res.get("backup_id"):
                    backups_created.append(
                        {
                            "backup_id": tool_res["backup_id"],
                            "path": tool_res.get("workspace_path") or tool_res.get("path", ""),
                            "workspace_path": tool_res.get("workspace_path", ""),
                            "op": tool_res.get("op", tool_name),
                            "diff": (tool_res.get("diff") or "")[:4000],
                        }
                    )
                if ok and tool_name.lower() == "ask_question" and tool_res.get("awaiting_user_answer"):
                    pending_questions = list(tool_res.get("questions") or [])
                    emit({"kind": "agent_question", "run_id": rid, "questions": pending_questions})

                # Feed browser_verify / generate_image / media_edit(extract_frame) PNGs directly into next ReAct turn!
                if ok and tool_name.lower() in ("browser_verify", "generate_image", "media_edit") and len(pending_visual_attachments) < 2:
                    raw_img_p = str(tool_res.get("screenshot_path") or tool_res.get("path") or "").strip()
                    if raw_img_p:
                        try:
                            import base64
                            p_img = Path(raw_img_p)
                            ext_l = p_img.suffix.lower()
                            mime_map = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
                            if ext_l in mime_map and p_img.is_file() and p_img.stat().st_size <= 2_500_000:
                                pending_visual_attachments.append({
                                    "mime": mime_map[ext_l],
                                    "data_b64": base64.b64encode(p_img.read_bytes()).decode("ascii"),
                                    "name": p_img.name,
                                    "path": str(p_img),
                                })
                        except Exception as _po_exc:
                            _po_log.debug("visual attachment encode skipped: %s", _po_exc)

                if ok and tool_name.lower() in ("brain_save", "brain_capture"):
                    if tool_res.get("id"):
                        brain_saved.append(tool_res)
                    elif isinstance(tool_res.get("notes"), list):
                        brain_saved.extend([n for n in tool_res["notes"] if isinstance(n, dict)])

                emit({"kind": "tool_done", "max_steps": end_step, **step_record})

                batch_n = len(executed_results)
                if batch_n <= 2:
                    per_tool_cap = MAX_TOOL_RESULT_BYTES
                elif batch_n <= 4:
                    per_tool_cap = 10_000
                else:
                    per_tool_cap = 7_500
                if tool_name.lower() == "web_fetch":
                    per_tool_cap = min(per_tool_cap, 6_000)
                serialized_res = _serialize_tool_result_for_llm(tool_name, tool_res, per_tool_cap)
                nudge = ""
                if tool_name.lower() == "web_fetch":
                    total_web_fetches = sum(1 for s in steps_trace if str(s.get("tool") or "").lower() == "web_fetch")
                    if total_web_fetches >= 8 and item is executed_results[-1][0]:
                        nudge += (
                            "\nℹ VERİMLİLİK NOTU: Bu görevde zaten 8+ web sayfası tarandı. "
                            "Daha fazla tahminî URL açmak yerine elindeki doğrulanmış bulgularla artık net ve eksiksiz nihai yanıtını oluştur."
                            if not is_en
                            else "\nℹ EFFICIENCY NOTE: 8+ web pages have already been fetched in this run. "
                            "Synthesize your verified findings into the final answer now instead of crawling more speculative URLs."
                        )
                if ok and tool_name.lower() in _MUTATING_TOOLS:
                    read_cache_sigs.clear()
                elif ok and tool_name.lower() in ("ws_read", "fs_read") and not tool_res.get("already_read"):
                    read_cache_sigs.add((tool_name.lower(), args_preview))

                if not ok:
                    fail_sig = (tool_name.lower(), args_preview)
                    failed_sig_counts[fail_sig] = failed_sig_counts.get(fail_sig, 0) + 1
                    total_sig_fails = failed_sig_counts[fail_sig]
                    if tool_name.lower() == "cmd_run" and tool_res.get("timed_out"):
                        cmd_timeout_count += 1
                        if cmd_timeout_count >= 2:
                            nudge += (
                                "\n⚠ ZAMAN AŞIMI KORUMASI: Bu görevde 2+ komut zaman aşımına uğradı. "
                                "Geniş test paketlerini tekrar çalıştırma; elindeki kanıtlarla doğrudan net yanıtını yaz."
                                if not is_en
                                else "\n⚠ TIMEOUT GUARD: 2+ commands already timed out in this run. "
                                "Stop running slow suites and synthesize your final verified answer now."
                            )
                    if fail_sig == last_failed_sig or total_sig_fails >= 2:
                        repeat_fail_count = max(repeat_fail_count + 1, total_sig_fails)
                        nudge += (
                            "\n⚠ UYARI: Aynı başarısız araç çağrısını tekrarladın. "
                            "Aynı girdiyi tekrar deneme — farklı bir yol/araç dene veya durumu kullanıcıya açıkça raporlayıp bitir."
                        )
                        if (repeat_fail_count >= 3 or total_sig_fails >= 3) and abort_repeated_tool is None:
                            abort_repeated_tool = (tool_name, human_summary)
                    else:
                        last_failed_sig = fail_sig
                        repeat_fail_count = 1
                else:
                    last_failed_sig = None
                    repeat_fail_count = 0

                entry_txt = (
                    f"#### Tur {step_idx} · Araç #{seq_no} — `{tool_name}` ({'BAŞARILI' if ok else 'HATA'})\n"
                    f"Girdi: `{args_preview}`\n"
                    f"Çıktı:\n```json\n{serialized_res}\n```{nudge}"
                )
                scratchpad.append(entry_txt)
                current_batch_entries.append(entry_txt)

            if had_premature_final:
                prem_note = (
                    "⚠ NOTE: You emitted a `final` block in the same turn as tool call(s). "
                    "The premature `final` was discarded until the tools executed. "
                    "Now review the real tool outputs above and provide your verified final response (or call more tools if needed)."
                    if is_en
                    else "⚠ NOT: Araç çağrısı ile aynı turda erken `final` gönderdin; erken `final` yok sayıldı ve önce araçlar çalıştırıldı. "
                    "Yukarıdaki gerçek araç çıktılarını inceleyip doğrulanmış nihai yanıtını şimdi ver (veya gerekirse ek araç çağır)."
                )
                scratchpad.append(prem_note)
                current_batch_entries.append(prem_note)

            last_batch_entries = current_batch_entries
            last_completed_step = step_idx
            steps_executed += 1
            emit({"kind": "step_reset", "step": step_idx + 1, "max_steps": end_step})

            if pending_questions:
                stopped_reason = "awaiting_user_answer"
                q_preview = "\n".join(f"- {q.get('question', '')}" for q in pending_questions)
                final_text = (
                    f"Devam etmek için aşağıdaki seçenekleri işaretle:\n\n{q_preview}"
                    if not is_en
                    else f"Please select your preferences below to continue:\n\n{q_preview}"
                )
                break
            if interrupted_mid_batch:
                stopped_reason = "paused" if pause_ev.is_set() else "cancelled"
                final_text = _paused_or_cancelled_text(stopped_reason)
                break
            if abort_repeated_tool is not None:
                stopped_reason = "repeated_failure"
                t_bad, s_bad = abort_repeated_tool
                final_text = (
                    f"Agent aynı araç hatasını 3 kez tekrarladığı için döngü güvenle durduruldu ({t_bad}: {s_bad}).\n\n"
                    "Tamamlanan adımlar:\n"
                    + "\n".join(f"- **#{s['step']} (`{s['tool']}`):** {s['summary']}" for s in steps_trace)
                )
                break
            if step_idx == end_step:
                stopped_reason = "max_steps"
                synthesized_text = ""
                if synthesize_on_max_steps and limit >= 2 and steps_trace and not pause_ev.is_set() and not cancel_ev.is_set():
                    emit(
                        {
                            "kind": "focus",
                            "step": end_step,
                            "max_steps": end_step,
                            "focus": "Synthesizing final answer from collected evidence…" if is_en else "Toplanan kanıtlardan nihai yanıt derleniyor…",
                        }
                    )
                    syn_hist = "\n\n".join(scratchpad[-14:])
                    if len(syn_hist.encode("utf-8")) > MAX_SCRATCHPAD_BYTES:
                        syn_hist = _truncate_utf8(syn_hist, MAX_SCRATCHPAD_BYTES)
                    syn_inst = (
                        "You have reached the tool step limit. Do NOT output any `<<<TOOL_CALL>>>` blocks. "
                        "Using ONLY the verified evidence already gathered below, write the complete, clear final English Markdown answer."
                        if is_en
                        else "Araç adım sınırına ulaşıldı. HİÇBİR `<<<TOOL_CALL>>>` bloğu yazma. "
                        "Yalnızca aşağıda toplanmış doğrulanmış kanıtlara dayanarak kullanıcıya eksiksiz, net ve kanıtlı nihai Türkçe Markdown yanıtını yaz."
                    )
                    syn_prompt = (
                        f"### USER TASK\n{user_prompt}\n\n### VERIFIED EVIDENCE COLLECTED\n{syn_hist}"
                        if is_en
                        else f"### KULLANICI GÖREVİ\n{user_prompt}\n\n### TOPLANAN DOĞRULANMIŞ KANITLAR\n{syn_hist}"
                    )
                    try:
                        reject_credentials(syn_prompt)
                        syn_sf, syn_on_ev = _make_turn_hooks()
                        syn_req = TurnRequest(
                            account_id=account.id,
                            model=model,
                            effort=effort,
                            instruction=syn_inst,
                            prompt=syn_prompt,
                            session_id=None,
                            max_output_tokens=out_cap,
                            timeout_seconds=120,
                            allow_native_tools=False,
                            metadata={"kind": "universal_agent_synthesis", "project": project, "run_id": rid},
                        )
                        syn_res = self.registry.execute_turn(
                            syn_req,
                            consent,
                            job_id=(budget_job_id or rid),
                            step_id=(f"{step_prefix}:syn" if step_prefix else "syn"),
                            on_event=syn_on_ev,
                            cancel_event=cancel_ev,
                        )
                        syn_sf.flush()
                        for k in total_usage:
                            v = (syn_res.usage or {}).get(k)
                            if isinstance(v, int):
                                total_usage[k] += v
                        cand_syn = strip_tool_call_blocks(syn_res.text).strip()
                        if cand_syn:
                            synthesized_text = cand_syn
                            stopped_reason = "completed"
                    except Exception:
                        synthesized_text = ""
                if synthesized_text:
                    final_text = synthesized_text
                else:
                    final_text = (
                        f"Agent maksimum adım sınırına ({limit}) ulaştı. Yapılan işlemler:\n\n"
                        + "\n".join(f"- **#{s['step']} (`{s['tool']}`):** {s['summary']}" for s in steps_trace)
                    )

        if not total_usage["total_tokens"]:
            total_usage["total_tokens"] = total_usage["input_tokens"] + total_usage["output_tokens"]

        return AgentRunResult(
            run_id=rid,
            text=final_text or ("Agent completed the task." if is_en else "Agent görevi tamamladı."),
            thinking="\n\n".join(thinking_chunks),
            model=actual_model,
            reported_model=reported_model,
            usage=total_usage,
            steps=steps_trace,
            backups=backups_created,
            brain_notes_saved=brain_saved,
            workspace_files=workspace_files,
            scratchpad=scratchpad[-24:],
            stopped_reason=stopped_reason,
            next_step=last_completed_step + 1,
            steps_executed=steps_executed,
            failover_account_id=failover_account_id,
            failover_from=failover_from,
            failover_to=failover_to,
            failover_requested_model=failover_requested_model,
            pending_questions=pending_questions,
        )
