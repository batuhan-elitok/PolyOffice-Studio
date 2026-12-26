"""PolyOffice Second Brain — Standard Stdio MCP Server (Zero External Dependencies).

Exposes PolyOffice Studio's live PARA + Wikilink + FTS5 Second Brain vault directly to
Google Antigravity (AGY), Claude Code, Codex, Cursor, or any MCP-compatible AI client
so both PolyOffice Studio and Antigravity read/learn/update the EXACT SAME shared vault
concurrently via SQLite WAL + busy_timeout.

Run:
    python -B -m polyoffice.brain_mcp_server
    python -B -m polyoffice.brain_mcp_server --codex
    python -B -m polyoffice.brain_mcp_server --codex-project PolyOffice
Environment:
    POLYOFFICE_BRAIN_DIR   Path to second_brain vault (default: %LOCALAPPDATA%/PolyOfficeDemo/second_brain)
"""
from __future__ import annotations

import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import sys
import time

from . import __version__
from .data_guard import reject_credentials
from .second_brain import SecondBrain, should_bypass_brain, should_skip_brain_save

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "polyoffice-second-brain"
_SYNC_INTERVAL_SEC = 5.0
_SECRET_ASSIGNMENT = re.compile(
    r"\b(?:password|passwd|parola|şifre|sifre|token|api[ _-]?key|secret)\b[\s'\"-]*[:=]\s*\S", re.I
)


def default_brain_dir() -> Path:
    env_dir = str(os.environ.get("POLYOFFICE_BRAIN_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        return (Path(local_app) / "PolyOfficeDemo" / "second_brain").resolve()
    return (Path.home() / ".polyoffice" / "second_brain").resolve()


TOOLS_SPEC: list[dict] = [
    {
        "name": "brain_roadmap",
        "description": (
            "Read PolyOffice Second Brain roadmap index and top relevant user preferences/decisions "
            "for a query or project. Lightweight & token-efficient; respects visibility/active policies."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Current user topic or question (can be empty for roadmap overview)."},
                "project": {"type": "string", "description": "Optional project name to include project-scoped notes."},
                "max_notes": {"type": "integer", "description": "Max relevant notes to include (1-8, default 4)."},
                "max_bytes": {"type": "integer", "description": "Max UTF-8 bytes returned (400-4000, default 1800)."},
            },
        },
    },
    {
        "name": "brain_search",
        "description": (
            "Search active, model-visible notes in the shared PolyOffice Second Brain vault by keyword, tag, or project."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keywords (empty lists recent active notes)."},
                "project": {"type": "string", "description": "Optional project filter."},
                "limit": {"type": "integer", "description": "Max notes to return (1-30, default 12)."},
            },
        },
    },
    {
        "name": "brain_read",
        "description": (
            "Read the full Markdown content of an active, model-visible Second Brain note by slug or note ID."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string", "description": "Note slug or ID (from brain_roadmap or brain_search)."},
                "project": {"type": "string", "description": "Optional active project scope."},
            },
            "required": ["slug"],
        },
    },
    {
        "name": "brain_capture",
        "description": (
            "Automatically distill and persist durable user preferences, identity details, workflow rules, "
            "or architectural decisions from a user message into the shared Second Brain (shared with PolyOffice Studio)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "user_message": {"type": "string", "description": "The user's message containing a preference, decision, or profile fact."},
                "assistant_reply": {"type": "string", "description": "Optional assistant reply context."},
                "project": {"type": "string", "description": "Optional project name if project-specific."},
                "source_model": {"type": "string", "description": "Optional client/model label (default: antigravity)."},
            },
            "required": ["user_message"],
        },
    },
    {
        "name": "brain_save",
        "description": (
            "Explicitly save a structured note, preference, or architectural decision into the shared PolyOffice Second Brain."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Concise descriptive note title."},
                "content": {"type": "string", "description": "Markdown body with concrete preference/decision details."},
                "scope": {"type": "string", "enum": ["global", "project"], "description": "global (all projects) or project."},
                "project": {"type": "string", "description": "Project name when scope='project'."},
                "para": {"type": "string", "enum": ["inbox", "projects", "areas", "resources"], "description": "PARA bucket (default: areas)."},
                "use_when": {"type": "string", "description": "Short cue explaining when to apply this note."},
                "tags": {"type": "array", "items": {"type": "string"}, "description": "Optional tags."},
                "supersedes": {"type": "string", "description": "Optional older note slug replaced by this decision."},
            },
            "required": ["title", "content"],
        },
    },
]


def _codex_workspace(cwd: Path) -> str:
    """Use the session's Git root, or its working folder for a non-Git project."""
    cwd = cwd.resolve()
    root = next((p for p in (cwd, *cwd.parents) if (p / ".git").exists()), cwd)
    if root == Path(__file__).resolve().parents[1]:
        return "PolyOffice"
    return root.name


def _codex_tools(*, global_memory: bool) -> list[dict]:
    tools = deepcopy(TOOLS_SPEC)
    for tool in tools:
        schema = tool["inputSchema"]
        for field in ("project", "scope", "supersedes", "source_model", "assistant_reply"):
            schema["properties"].pop(field, None)
        schema["additionalProperties"] = False
        if global_memory and tool["name"] in ("brain_capture", "brain_save"):
            schema["properties"]["scope"] = {
                "type": "string", "enum": ["global", "project"],
                "description": "Global for shared user preferences and profile facts, project for workspace decisions.",
            }
            schema["required"].append("scope")
        if tool["name"] == "brain_capture":
            tool["description"] = (
                "Learn one durable preference, profile fact or confirmed decision in the selected scope."
                if global_memory else "Learn a short, durable preference or confirmed decision for this project only."
            )
            schema["properties"]["user_message"]["description"] = (
                "One fact on a single line, up to 340 UTF-8 bytes. No secrets or transcripts."
            )
    return tools


class BrainMcpServer:
    """Stateless-friendly JSON-RPC 2.0 MCP handler over a live PolyOffice SecondBrain vault."""

    def __init__(self, brain_dir: Path | str | None = None, *, codex_project: str | None = None,
                 codex: bool = False):
        self.brain_dir = Path(brain_dir).expanduser().resolve() if brain_dir else default_brain_dir()
        self.global_memory = codex
        if codex:
            codex_project = _codex_workspace(Path.cwd())
        self.codex_project = codex_project.strip() if codex_project is not None else None
        if self.codex_project is not None:
            if not self.codex_project or len(self.codex_project) > 120:
                raise ValueError("Geçersiz Codex proje adı.")
            if not (self.brain_dir / "index.sqlite").is_file():
                raise FileNotFoundError("PolyOffice 2. Beyin bulunamadı. POLYOFFICE_BRAIN_DIR yolunu kontrol et.")
        self.tools = _codex_tools(global_memory=codex) if self.codex_project else TOOLS_SPEC
        self.brain = SecondBrain(self.brain_dir)
        self._last_sync = 0.0

    def close(self) -> None:
        self.brain.close()

    def _maybe_sync(self) -> None:
        now = time.monotonic()
        if (now - self._last_sync) >= _SYNC_INTERVAL_SEC:
            try:
                self.brain.sync_from_vault()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            self._last_sync = now

    def _call_tool(self, name: str, args: dict | None) -> tuple[bool, dict]:
        a = args if isinstance(args, dict) else {}
        t = str(name or "").strip()
        if self.codex_project:
            spec = next((tool for tool in self.tools if tool["name"] == t), None)
            if not spec or a.keys() - spec["inputSchema"]["properties"].keys():
                return False, {"error": "Bu araç veya parametre Codex proje bağlantısında desteklenmiyor."}
            if t in ("brain_capture", "brain_save"):
                if self.global_memory and a.get("scope") not in ("project", "global"):
                    return False, {"error": "scope alanı global veya project olmalı."}
                for value in a.values():
                    text = str(value).strip()
                    if not text:
                        continue
                    if should_skip_brain_save(text):
                        return True, {"saved": False, "captured": 0, "updated": 0, "skipped_by_user_cue": True}
                    reject_credentials(text)
                    if _SECRET_ASSIGNMENT.search(text):
                        return False, {"error": "Olası kimlik bilgisi kaydedilmedi."}
                self._maybe_sync()
            a = dict(a, project=self.codex_project)
            if not self.global_memory:
                a["scope"] = "project"

        if t == "brain_roadmap":
            self._maybe_sync()
            q = str(a.get("query") or "").strip()
            if should_bypass_brain(q):
                return True, {"bypassed": True, "context": "", "stats": {"notes_used": 0, "bypassed": True}}
            proj = str(a.get("project") or "").strip() or None
            max_notes = max(1, min(8, int(a.get("max_notes") or 4)))
            max_bytes = max(400, min(4000, int(a.get("max_bytes") or 1800)))
            ctx, st = self.brain.retrieve_context(
                q,
                project=proj,
                max_notes=max_notes,
                max_bytes=max_bytes,
                include_global=True,
                include_roadmap=True,
            )
            return True, {
                "vault_dir": str(self.brain_dir),
                **({"project": proj} if self.codex_project else {}),
                "context": ctx,
                "stats": st,
                "total_active_notes": self.brain.stats(project=proj).get("active", 0),
            }

        if t == "brain_search":
            self._maybe_sync()
            q = str(a.get("query") or "").strip()
            proj = str(a.get("project") or "").strip() or None
            lim = max(1, min(30, int(a.get("limit") or 12)))
            rows = self.brain.list_model_visible_notes(project=proj, query=q, limit=lim)
            return True, {
                "count": len(rows),
                "notes": [
                    {
                        "slug": r.get("slug", ""),
                        "title": r.get("title", ""),
                        "scope": r.get("scope", "global"),
                        "project": r.get("project", ""),
                        "para": r.get("para", ""),
                        "use_when": r.get("use_when", ""),
                        "tags": r.get("tags", []),
                        "snippet": str(r.get("summary") or r.get("content") or "")[:240],
                    }
                    for r in rows
                ],
            }

        if t == "brain_read":
            self._maybe_sync()
            slug = str(a.get("slug") or a.get("id") or "").strip()
            if not slug:
                return False, {"error": "slug parametresi zorunludur."}
            proj = str(a.get("project") or "").strip() or None
            try:
                note = self.brain.get_note(slug, project=proj, model_visible_only=True)
            except (KeyError, LookupError, PermissionError, ValueError) as exc:
                return False, {"error": str(exc)}
            return True, {
                "slug": note.get("slug", ""),
                "title": note.get("title", ""),
                "scope": note.get("scope", ""),
                "project": note.get("project", ""),
                "para": note.get("para", ""),
                "use_when": note.get("use_when", ""),
                "tags": note.get("tags", []),
                "content": note.get("content", ""),
            }

        if t == "brain_capture":
            msg = str(a.get("user_message") or "").strip()
            if not msg:
                return False, {"error": "user_message boş olamaz."}
            if should_bypass_brain(msg) or should_skip_brain_save(msg):
                return True, {"captured": 0, "updated": 0, "skipped_by_user_cue": True}
            res = self.brain.auto_capture_from_turn(
                msg,
                str(a.get("assistant_reply") or ""),
                project=str(a.get("project") or "").strip(),
                model="codex" if self.codex_project else (str(a.get("source_model") or "antigravity").strip() or "antigravity"),
                chat_id="codex-mcp" if self.codex_project else "antigravity-mcp",
                codex_scope=a["scope"] if self.codex_project else None,
            )
            return True, dict(res)

        if t == "brain_save":
            title = str(a.get("title") or "").strip()
            content = str(a.get("content") or "").strip()
            if not title or not content:
                return False, {"error": "title ve content zorunludur."}
            scope = "project" if str(a.get("scope") or "").strip().lower() == "project" else "global"
            proj = str(a.get("project") or "").strip() if scope == "project" else ""
            if scope == "project" and not proj:
                scope = "global"
            para = str(a.get("para") or "areas").strip().lower()
            if para not in ("inbox", "projects", "areas", "resources"):
                para = "areas"
            tags = a.get("tags") if isinstance(a.get("tags"), list) else []
            note = self.brain.create_note(
                title=title,
                content=content,
                scope=scope,
                project=proj,
                para=para,
                tags=[str(x).strip() for x in tags if str(x).strip()][:12],
                use_when=str(a.get("use_when") or "").strip()[:160],
                supersedes=str(a.get("supersedes") or "").strip(),
                source_model="codex-mcp" if self.codex_project else "antigravity-mcp",
                source_chat_id="codex-mcp" if self.codex_project else "antigravity-mcp",
            )
            return True, {
                "saved": True,
                "id": note.get("id", ""),
                "slug": note.get("slug", ""),
                "title": note.get("title", ""),
                "scope": note.get("scope", ""),
                "project": note.get("project", ""),
                "path": note.get("rel_path", ""),
            }

        return False, {"error": f"Bilinmeyen araç: {t}"}

    def handle_message(self, msg: dict) -> dict | None:
        if not isinstance(msg, dict):
            return None
        req_id = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        # Notifications have no `id` and expect no response
        if req_id is None:
            return None

        if method == "initialize":
            client_proto = str(params.get("protocolVersion") or PROTOCOL_VERSION)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": client_proto,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": __version__},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": self.tools}}

        if method == "tools/call":
            t_name = str(params.get("name") or "")
            t_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            try:
                ok, payload = self._call_tool(t_name, t_args)
            except Exception as exc:
                ok, payload = False, {"error": str(exc)}
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                    "isError": not ok,
                },
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }


def _read_framed_message(stream) -> tuple[dict | None, bool]:
    """Read either newline-delimited JSON-RPC or Content-Length framed JSON-RPC.
    Returns `(message_dict | None, used_content_length_framing)`.
    """
    while True:
        line = stream.readline()
        if not line:
            return None, False
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(b"{"):
            try:
                return json.loads(stripped.decode("utf-8", errors="replace")), False
            except ValueError:
                continue
        # Content-Length header framing (LSP / legacy MCP stdio)
        headers: dict[str, str] = {}
        cur = line
        while cur and cur.strip():
            dec = cur.decode("ascii", errors="ignore")
            if ":" in dec:
                k, v = dec.split(":", 1)
                headers[k.strip().lower()] = v.strip()
            cur = stream.readline()
        clen = int(headers.get("content-length") or "0")
        if clen <= 0 or clen > 4 * 1024 * 1024:
            continue
        body = stream.read(clen)
        if not body:
            return None, True
        try:
            return json.loads(body.decode("utf-8", errors="replace")), True
        except ValueError:
            continue


def _write_framed_message(stream, payload: dict, *, use_content_length: bool) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if use_content_length:
        header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
        stream.write(header + raw)
    else:
        stream.write(raw + b"\n")
    stream.flush()


def serve_stdio(brain_dir: Path | str | None = None, *, codex_project: str | None = None,
                codex: bool = False) -> int:
    srv = BrainMcpServer(brain_dir=brain_dir, codex_project=codex_project, codex=codex)
    stdin_buf = sys.stdin.buffer
    stdout_buf = sys.stdout.buffer
    try:
        while True:
            msg, framed = _read_framed_message(stdin_buf)
            if msg is None:
                break
            resp = srv.handle_message(msg)
            if resp is not None:
                _write_framed_message(stdout_buf, resp, use_content_length=framed)
    except (KeyboardInterrupt, BrokenPipeError, OSError):
        pass
    finally:
        srv.close()
    return 0


def install_antigravity_mcp_config(*, config_path: Path | None = None, brain_dir: Path | None = None) -> dict:
    """Register `polyoffice-second-brain` in Antigravity's global mcp_config.json safely (merges existing servers)."""
    cfg_path = (
        Path(config_path).expanduser().resolve()
        if config_path is not None
        else (Path.home() / ".gemini" / "config" / "mcp_config.json").resolve()
    )
    repo_root = Path(__file__).resolve().parent.parent
    bdir = (Path(brain_dir).expanduser().resolve() if brain_dir is not None else default_brain_dir())
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    data: dict = {}
    if cfg_path.is_file():
        raw = cfg_path.read_text(encoding="utf-8", errors="replace").strip()
        if raw:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                data = parsed
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
        data["mcpServers"] = servers
    servers[SERVER_NAME] = {
        "command": sys.executable,
        "args": ["-B", "-m", "polyoffice.brain_mcp_server"],
        "env": {
            "PYTHONPATH": str(repo_root),
            "POLYOFFICE_BRAIN_DIR": str(bdir),
            "PYTHONIOENCODING": "utf-8",
        },
    }
    cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"config_path": str(cfg_path), "brain_dir": str(bdir), "server": SERVER_NAME}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--install-agy", action="store_true")
    mode.add_argument("--codex", action="store_true", help="Use global memory and the current workspace")
    mode.add_argument("--codex-project", metavar="NAME")
    args = parser.parse_args(argv)
    if args.install_agy:
        info = install_antigravity_mcp_config()
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    return serve_stdio(codex_project=args.codex_project, codex=args.codex)


if __name__ == "__main__":
    raise SystemExit(main())
