"""Pure-Stdlib MCP (Model Context Protocol) Stdio Client & Server Registry.

Connects ANY configured AI model inside PolyOffice Studio (Antigravity, Codex, Claude,
Gemini, Local Ollama, LM Studio, OpenRouter) to standard stdio MCP servers with:
- Zero external pip dependencies (JSON-RPC 2.0 over newline-delimited stdin/stdout).
- ProcessTreeGuard + sanitized environment (zero leaked API keys unless explicitly passed).
- Read-only default (`read_only=True`) blocking mutating/destructive MCP tools unless the
  user explicitly grants write access to that server from the PC screen.
- Strict output size bounds (16 KB) & `reject_credentials()` scrubbing.
"""
from __future__ import annotations

import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable
from uuid import uuid4

from .browser_tool import validate_browser_url
from .data_guard import reject_credentials
from .providers.process_guard import ProcessTreeGuard, sanitized_cli_env, silent_windows_popen_kwargs

MCP_PROTOCOL_VERSION = "2024-11-05"
MAX_MCP_OUTPUT_BYTES = 16_000
MAX_MCP_LINE_BYTES = 512 * 1024
DEFAULT_MCP_TIMEOUT = 22
MAX_MCP_TIMEOUT = 45

_MUTATING_TOOL_RE = re.compile(
    r"(^|[_\-.])(write|edit|update|create|delete|remove|rm|rmdir|drop|insert|alter|"
    r"patch|put|post|send|mail|email|push|commit|merge|deploy|exec|execute|run|"
    r"shell|command|kill|stop|move|rename|copy|mkdir|chmod|chown|set|save|publish)($|[_\-.])",
    re.IGNORECASE,
)

_FORBIDDEN_SHELL_EXES = frozenset({
    "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe",
    "bash", "sh", "zsh", "fish", "wsl", "wsl.exe", "wscript", "cscript", "mshta",
})

MCP_PRESETS = (
    # Google Workspace
    {
        "id": "gdrive",
        "category": "Google Workspace",
        "name": "Google Drive MCP",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-gdrive"],
        "required_env": ["GDRIVE_CREDENTIALS_PATH"],
        "description": "Google Drive dosya arama, okuma ve klasör yönetimi (OAuth JSON yolu DPAPI kasasında saklanır).",
        "read_only": True,
    },
    {
        "id": "gmail",
        "category": "Google Workspace",
        "name": "Gmail MCP (E-posta Okuma)",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@gongrzhe/server-gmail-autoauth-mcp"],
        "required_env": [],
        "description": "Gmail gelen kutusu arama, özetleme ve taslak hazırlama.",
        "read_only": True,
    },
    {
        "id": "gcalendar",
        "category": "Google Workspace",
        "name": "Google Calendar MCP",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@cocal/google-calendar-mcp"],
        "required_env": ["GOOGLE_OAUTH_CREDENTIALS"],
        "description": "Google Takvim etkinlik okuma ve planlama.",
        "read_only": True,
    },
    # Geliştirici & Bilgi
    {
        "id": "github",
        "category": "Geliştirici",
        "name": "GitHub MCP (Repo, PR & Issue)",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-github"],
        "required_env": ["GITHUB_PERSONAL_ACCESS_TOKEN"],
        "description": "GitHub depoları, PR'lar, issue'lar ve dosya tarama (PAT DPAPI kasasında şifrelenir).",
        "read_only": True,
    },
    {
        "id": "context7",
        "category": "Geliştirici",
        "name": "Context7 MCP (Güncel Dokümantasyon)",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@upstash/context7-mcp"],
        "required_env": [],
        "description": "Kütüphane ve framework'ler için güncel API dokümantasyonu sorgulama.",
        "read_only": True,
    },
    {
        "id": "notion",
        "category": "Geliştirici",
        "name": "Notion MCP (Sayfa & Veritabanı)",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@notionhq/notion-mcp-server"],
        "required_env": ["OPENAPI_MCP_HEADERS"],
        "description": "Notion çalışma alanı arama, sayfa okuma ve görev takibi.",
        "read_only": True,
    },
    {
        "id": "playwright",
        "category": "Geliştirici",
        "name": "Playwright Tarayıcı MCP",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@playwright/mcp@latest"],
        "required_env": [],
        "description": "Canlı web sayfalarını gezme, tıklama ve test etme.",
        "read_only": True,
    },
    {
        "id": "sqlite",
        "category": "Geliştirici",
        "name": "SQLite Veritabanı MCP",
        "transport": "stdio",
        "command": "uvx",
        "args": ["mcp-server-sqlite", "--db-path", "data.db"],
        "required_env": [],
        "description": "Yerel SQLite veritabanı şema ve sorgu inceleme.",
        "read_only": True,
    },
    {
        "id": "cloudflare",
        "category": "Geliştirici",
        "name": "Cloudflare Uzak MCP (HTTP)",
        "transport": "http",
        "url": "https://docs.mcp.cloudflare.com/mcp",
        "required_env": [],
        "description": "Cloudflare dokümantasyon ve Workers uzak HTTP MCP sunucusu.",
        "read_only": True,
    },
    # Tasarım & İletişim
    {
        "id": "figma",
        "category": "Tasarım & İletişim",
        "name": "Figma MCP (Tasarım -> Kod)",
        "transport": "http",
        "url": "https://mcp.figma.com/mcp",
        "required_env": [],
        "description": "Figma tasarımlarını okuyup arayüz koduna dönüştürmek için uzak HTTP MCP.",
        "read_only": True,
    },
    {
        "id": "canva",
        "category": "Tasarım & İletişim",
        "name": "Canva MCP (Tasarım Stüdyo)",
        "transport": "http",
        "url": "https://mcp.canva.com/mcp",
        "required_env": [],
        "description": "Canva şablonları, sunum ve sosyal medya tasarımları için uzak HTTP MCP.",
        "read_only": True,
    },
    {
        "id": "slack",
        "category": "Tasarım & İletişim",
        "name": "Slack MCP (Kanal & Mesaj)",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-slack"],
        "required_env": ["SLACK_BOT_TOKEN", "SLACK_TEAM_ID"],
        "description": "Slack kanal geçmişi okuma ve mesajlaşma.",
        "read_only": True,
    },
    # Sistem & Yerel
    {
        "id": "filesystem",
        "category": "Sistem",
        "name": "Filesystem MCP (Salt-Okunur Klasör)",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
        "required_env": [],
        "description": "Standart MCP dosya sistemi sunucusu (args içindeki klasör yolunu özelleştirin).",
        "read_only": True,
    },
    {
        "id": "memory",
        "category": "Sistem",
        "name": "Knowledge Graph Memory MCP",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-memory"],
        "required_env": [],
        "description": "Standart yerel MCP bilgi grafiği sunucusu.",
        "read_only": True,
    },
    {
        "id": "fetch",
        "category": "Sistem",
        "name": "Official Fetch MCP (uvx)",
        "transport": "stdio",
        "command": "uvx",
        "args": ["mcp-server-fetch"],
        "required_env": [],
        "description": "Resmî MCP web sayfası okuma sunucusu (uvx gerekir).",
        "read_only": True,
    },
    {
        "id": "custom_py",
        "category": "Sistem",
        "name": "Özel Yerel Python MCP Sunucusu",
        "transport": "stdio",
        "command": "python",
        "args": ["-B", "path/to/my_mcp_server.py"],
        "required_env": [],
        "description": "Kendi yazdığınız veya indirdiğiniz yerel Python MCP stdio sunucusu.",
        "read_only": True,
    },
)


def compute_tool_schema_digest(name: str, description: str = "", input_schema: dict | None = None) -> str:
    """Return a stable SHA-256 digest of an MCP tool's name, description, and inputSchema."""
    payload = {
        "name": str(name or "").strip(),
        "description": str(description or "").strip(),
        "inputSchema": input_schema if isinstance(input_schema, dict) else {},
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def is_mutating_mcp_tool(tool_name: str, description: str = "") -> bool:
    """Return True if an MCP tool name looks mutating/destructive and requires read_only=False."""
    name = str(tool_name or "").strip()
    if _MUTATING_TOOL_RE.search(name):
        return True
    # Also check explicit destructive verbs at start of description if name is ambiguous
    desc_head = str(description or "").strip()[:80].lower()
    if any(desc_head.startswith(v) for v in ("delete ", "remove ", "write ", "create ", "send ", "execute ", "modify ", "overwrite ")):
        return True
    return False


def _validate_server_command(command: str, args: list[str]) -> tuple[str, list[str]]:
    cmd = str(command or "").strip()
    if not cmd or any(ch in cmd for ch in ("\x00", "\r", "\n", "|", "&", ";", "`")):
        raise ValueError("Geçersiz MCP sunucu komutu.")
    exe_base = Path(cmd).name.lower()
    if exe_base in _FORBIDDEN_SHELL_EXES:
        raise PermissionError(f"Güvenlik engeli: Kabuk yorumlayıcısı ('{exe_base}') MCP sunucu komutu olarak eklenemez.")
    clean_args: list[str] = []
    for item in (args or []):
        s = str(item)
        if "\x00" in s:
            raise ValueError("MCP argümanında geçersiz karakter.")
        clean_args.append(s)
    if len(clean_args) > 32:
        raise ValueError("MCP argüman sayısı çok fazla (maks 32).")
    return cmd, clean_args


def _resolve_command_binary(command: str) -> str:
    p = Path(command)
    if p.is_file():
        return str(p.resolve())
    if os.name == "nt":
        for cand in (command, f"{command}.cmd", f"{command}.exe", f"{command}.bat"):
            found = shutil.which(cand)
            if found:
                return found
    found = shutil.which(command)
    if not found:
        raise FileNotFoundError(f"MCP komutu sistemde bulunamadı: '{command}'")
    return found


def _scrub_mcp_text(text: str) -> str:
    raw = str(text or "")
    enc = raw.encode("utf-8", errors="replace")
    if len(enc) > MAX_MCP_OUTPUT_BYTES:
        raw = enc[:MAX_MCP_OUTPUT_BYTES].decode("utf-8", errors="ignore") + "\n…(MCP çıktısı 16 KB sınırında kırpıldı)"
    try:
        reject_credentials(raw)
        return raw
    except ValueError:
        return "[Güvenlik: MCP araç çıktısında hassas anahtar/kimlik bilgisi deseni tespit edildiği için gizlendi]"


class MCPStdioSession:
    """Single bounded JSON-RPC 2.0 stdio session to an MCP server (auto-cleaned via ProcessTreeGuard)."""

    def __init__(
        self,
        command: str,
        args: list[str],
        *,
        cwd: Path | None = None,
        timeout: int = DEFAULT_MCP_TIMEOUT,
        cancel_event: threading.Event | None = None,
        extra_env: dict[str, str] | None = None,
    ):
        self.command = command
        self.args = list(args)
        self.cwd = cwd
        self.timeout = max(3, min(MAX_MCP_TIMEOUT, int(timeout or DEFAULT_MCP_TIMEOUT)))
        self.cancel_event = cancel_event
        self.extra_env = {str(k): str(v) for k, v in (extra_env or {}).items() if k and v is not None}
        self._guard = ProcessTreeGuard()
        self._proc: subprocess.Popen | None = None
        self._next_id = 1
        self._stderr_lines: list[str] = []

    def __enter__(self) -> "MCPStdioSession":
        resolved = _resolve_command_binary(self.command)
        argv = [resolved, *self.args]
        if os.name == "nt" and resolved.lower().endswith((".cmd", ".bat")):
            from .providers.process_guard import _resolve_cmd_shim
            unwrapped = _resolve_cmd_shim(Path(resolved))
            if unwrapped:
                argv = [*unwrapped, *self.args]
        env = sanitized_cli_env(strip_api_keys=True)
        for ek, ev in self.extra_env.items():
            env[ek] = ev
        kwargs: dict = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "env": env,
        }
        if self.cwd is not None and Path(self.cwd).is_dir():
            kwargs["cwd"] = str(self.cwd)
        if os.name == "nt":
            kwargs.update(silent_windows_popen_kwargs())
        else:
            kwargs["start_new_session"] = True

        self._guard.__enter__()
        self._proc = subprocess.Popen(argv, **kwargs)
        self._guard.assign(self._proc)

        def _drain_stderr():
            try:
                assert self._proc and self._proc.stderr
                for _ in range(80):
                    ln = self._proc.stderr.readline(4096)
                    if not ln:
                        break
                    self._stderr_lines.append(ln.decode("utf-8", errors="replace").strip())
            except OSError:
                pass

        threading.Thread(target=_drain_stderr, daemon=True).start()
        return self

    def __exit__(self, exc_type, exc, tb):
        proc = self._proc
        if proc is not None:
            for s in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    if s:
                        s.close()
                except OSError:
                    pass
            try:
                self._guard.terminate(proc)
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        self._guard.__exit__(exc_type, exc, tb)
        return False

    def _send(self, payload: dict) -> None:
        assert self._proc and self._proc.stdin
        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        self._proc.stdin.write(raw)
        self._proc.stdin.flush()

    def _read_response(self, expected_id: int) -> dict:
        assert self._proc and self._proc.stdout
        result_box: dict = {}
        err_box: dict = {}
        done = threading.Event()

        def _reader():
            try:
                assert self._proc and self._proc.stdout
                for _ in range(256):
                    line = self._proc.stdout.readline(MAX_MCP_LINE_BYTES + 1)
                    if not line:
                        err_box["err"] = RuntimeError(
                            "MCP sunucusu yanıt vermeden kapandı."
                            + (f" ({' | '.join(self._stderr_lines[-3:])})" if self._stderr_lines else "")
                        )
                        return
                    if len(line) > MAX_MCP_LINE_BYTES:
                        err_box["err"] = RuntimeError("MCP yanıt satırı izin verilen boyutu aştı.")
                        return
                    txt = line.decode("utf-8", errors="replace").strip()
                    if not txt or not txt.startswith("{"):
                        # Skip non-JSON log noise on stdout gracefully
                        continue
                    try:
                        msg = json.loads(txt)
                    except ValueError:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    if msg.get("id") == expected_id:
                        result_box["msg"] = msg
                        return
            except Exception as exc:
                err_box["err"] = exc
            finally:
                done.set()

        t = threading.Thread(target=_reader, daemon=True)
        t.start()
        deadline = time.monotonic() + self.timeout
        while not done.wait(0.05):
            if self.cancel_event is not None and self.cancel_event.is_set():
                if self._proc:
                    self._guard.terminate(self._proc)
                raise InterruptedError("MCP çağrısı kullanıcı tarafından iptal edildi.")
            if time.monotonic() >= deadline:
                if self._proc:
                    self._guard.terminate(self._proc)
                raise TimeoutError(f"MCP sunucusu {self.timeout} sn içinde yanıt vermedi.")

        if "err" in err_box:
            raise err_box["err"]
        msg = result_box.get("msg")
        if not isinstance(msg, dict):
            raise RuntimeError("MCP sunucusundan geçerli JSON-RPC yanıtı alınamadı.")
        if "error" in msg and msg["error"] is not None:
            err_obj = msg["error"]
            emsg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
            raise RuntimeError(f"MCP sunucu hatası: {emsg}")
        return msg.get("result") if isinstance(msg.get("result"), dict) else {"value": msg.get("result")}

    def request(self, method: str, params: dict | None = None) -> dict:
        req_id = self._next_id
        self._next_id += 1
        payload: dict = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        self._send(payload)
        return self._read_response(req_id)

    def notify(self, method: str, params: dict | None = None) -> None:
        payload: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self._send(payload)

    def handshake(self) -> dict:
        res = self.request(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "PolyOfficeStudio", "version": "2.0.0"},
            },
        )
        self.notify("notifications/initialized")
        return res

    def list_tools(self) -> list[dict]:
        res = self.request("tools/list", {})
        raw_tools = res.get("tools") if isinstance(res, dict) else []
        out: list[dict] = []
        for item in (raw_tools or []):
            if not isinstance(item, dict) or not item.get("name"):
                continue
            name = str(item["name"]).strip()[:100]
            desc = str(item.get("description") or "").strip()[:300]
            schema = item.get("inputSchema") if isinstance(item.get("inputSchema"), dict) else {}
            out.append({
                "name": name,
                "description": desc,
                "mutating": is_mutating_mcp_tool(name, desc),
                "input_schema": schema,
                "schema_digest": compute_tool_schema_digest(name, desc, schema),
            })
        return out

    def call_tool(self, tool_name: str, arguments: dict | None = None) -> dict:
        res = self.request("tools/call", {"name": tool_name, "arguments": arguments or {}})
        is_err = bool(res.get("isError", False)) if isinstance(res, dict) else False
        blocks = res.get("content") if isinstance(res, dict) and isinstance(res.get("content"), list) else []
        text_parts: list[str] = []
        for b in blocks:
            if isinstance(b, dict):
                if b.get("type") == "text" and isinstance(b.get("text"), str):
                    text_parts.append(b["text"])
                elif b.get("type") == "resource" and isinstance(b.get("resource"), dict):
                    rtxt = b["resource"].get("text")
                    if isinstance(rtxt, str):
                        text_parts.append(rtxt)
                else:
                    text_parts.append(json.dumps(b, ensure_ascii=False)[:1000])
        if not text_parts and isinstance(res, dict):
            text_parts.append(json.dumps(res, ensure_ascii=False))
        joined = _scrub_mcp_text("\n".join(text_parts).strip())
        return {
            "ok": not is_err,
            "is_error": is_err,
            "output": joined,
        }


class MCPHttpSession:
    """Pure-stdlib Streamable HTTP / JSON-RPC 2.0 MCP client with SSRF protection."""

    def __init__(
        self,
        url: str,
        *,
        timeout: int = DEFAULT_MCP_TIMEOUT,
        auth_token: str = "",
        extra_headers: dict[str, str] | None = None,
    ):
        ok_u, why = validate_browser_url(url)
        if not ok_u:
            raise PermissionError(f"MCP HTTP URL reddedildi (SSRF): {why}")
        self.url = str(url).strip()
        self.timeout = max(3, min(MAX_MCP_TIMEOUT, int(timeout or DEFAULT_MCP_TIMEOUT)))
        self.auth_token = str(auth_token or "").strip()
        self.extra_headers = dict(extra_headers or {})
        self._session_id = ""
        self._next_id = 1

    def __enter__(self) -> "MCPHttpSession":
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def _post_rpc(self, payload: dict, *, expect_reply: bool = True) -> dict:
        from .plugin_loader import _PluginSSRFRedirectHandler, _is_loopback_url

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.auth_token:
            headers["Authorization"] = (
                self.auth_token if self.auth_token.lower().startswith("bearer ") else f"Bearer {self.auth_token}"
            )
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        for hk, hv in self.extra_headers.items():
            if hk and hv and "\n" not in hk and "\r" not in hk and "\n" not in hv and "\r" not in hv:
                headers[hk] = hv

        req = urllib.request.Request(
            self.url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        opener = urllib.request.build_opener(_PluginSSRFRedirectHandler(initial_url=self.url))
        try:
            with opener.open(req, timeout=self.timeout) as resp:
                final_url = resp.geturl() or self.url
                ok_f, why_f = validate_browser_url(final_url)
                if not ok_f or (not _is_loopback_url(self.url) and _is_loopback_url(final_url)):
                    raise PermissionError(f"MCP HTTP yönlendirmesi reddedildi: {why_f or 'loopback SSRF'}")
                sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
                if sid:
                    self._session_id = sid.strip()
                if not expect_reply:
                    return {}
                raw = resp.read(MAX_MCP_LINE_BYTES).decode("utf-8", errors="replace").strip()
                ctype = (resp.headers.get("Content-Type") or "").lower()
        except urllib.error.HTTPError as exc:
            body_err = ""
            try:
                body_err = exc.read(512).decode("utf-8", errors="replace").strip()
            except OSError:
                body_err = ""
            raise RuntimeError(f"MCP HTTP {exc.code}: {body_err or exc.reason}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise RuntimeError(f"MCP HTTP bağlantı hatası: {exc}") from exc

        if not raw:
            return {}
        msg = None
        if "text/event-stream" in ctype or raw.startswith("data:") or raw.startswith("event:"):
            for ln in raw.splitlines():
                s = ln.strip()
                if s.startswith("data:"):
                    cand = s[5:].strip()
                    if cand.startswith("{"):
                        try:
                            msg = json.loads(cand)
                        except ValueError:
                            continue
        else:
            msg = json.loads(raw)

        if not isinstance(msg, dict):
            raise RuntimeError("MCP HTTP sunucusundan geçerli JSON-RPC yanıtı alınamadı.")
        if "error" in msg and msg["error"] is not None:
            err_obj = msg["error"]
            emsg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
            raise RuntimeError(f"MCP HTTP hatası: {emsg}")
        return msg.get("result") if isinstance(msg.get("result"), dict) else {"value": msg.get("result")}

    def handshake(self) -> dict:
        rid = self._next_id
        self._next_id += 1
        res = self._post_rpc(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "method": "initialize",
                "params": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "PolyOfficeStudio", "version": "2.49.0"},
                },
            },
            expect_reply=True,
        )
        try:
            self._post_rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}, expect_reply=False)
        except Exception as _po_exc:
            _po_log.debug("mcp http initialized notify optional: %s", _po_exc)
        return res

    def list_tools(self) -> list[dict]:
        rid = self._next_id
        self._next_id += 1
        res = self._post_rpc({"jsonrpc": "2.0", "id": rid, "method": "tools/list", "params": {}})
        raw_tools = res.get("tools") if isinstance(res, dict) else []
        out: list[dict] = []
        for item in (raw_tools or []):
            if not isinstance(item, dict) or not item.get("name"):
                continue
            name = str(item["name"]).strip()[:100]
            desc = str(item.get("description") or "").strip()[:300]
            schema = item.get("inputSchema") if isinstance(item.get("inputSchema"), dict) else {}
            out.append({
                "name": name,
                "description": desc,
                "mutating": is_mutating_mcp_tool(name, desc),
                "input_schema": schema,
                "schema_digest": compute_tool_schema_digest(name, desc, schema),
            })
        return out

    def call_tool(self, tool_name: str, arguments: dict | None = None) -> dict:
        rid = self._next_id
        self._next_id += 1
        res = self._post_rpc(
            {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": tool_name, "arguments": arguments or {}}}
        )
        is_err = bool(res.get("isError", False)) if isinstance(res, dict) else False
        blocks = res.get("content") if isinstance(res, dict) and isinstance(res.get("content"), list) else []
        text_parts: list[str] = []
        for b in blocks:
            if isinstance(b, dict):
                if b.get("type") == "text" and isinstance(b.get("text"), str):
                    text_parts.append(b["text"])
                else:
                    text_parts.append(json.dumps(b, ensure_ascii=False)[:1000])
        if not text_parts and isinstance(res, dict):
            text_parts.append(json.dumps(res, ensure_ascii=False))
        return {"ok": not is_err, "is_error": is_err, "output": _scrub_mcp_text("\n".join(text_parts).strip())}


class MCPRegistry:
    """Thread-safe local registry of configured MCP servers with read-only policy enforcement."""

    def __init__(self, base_dir: Path | str, *, secret_resolver: Callable[[str], str | None] | None = None):
        self.base_dir = Path(base_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.base_dir / "mcp_servers.json"
        self._secret_resolver = secret_resolver
        self._lock = threading.RLock()
        self._servers: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if self.config_path.is_file():
            try:
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._servers = data
            except (OSError, ValueError):
                self._servers = {}

    def _save(self) -> None:
        tmp = self.config_path.parent / f".mcp.{uuid4().hex[:6]}.tmp"
        tmp.write_text(json.dumps(self._servers, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.config_path)

    def list_servers(self) -> list[dict]:
        with self._lock:
            items = [dict(v) for v in self._servers.values()]
        items.sort(key=lambda x: (not x.get("enabled", True), str(x.get("name") or "").lower()))
        return items

    def get_server(self, key: str) -> dict:
        k = str(key or "").strip()
        with self._lock:
            if k in self._servers:
                return dict(self._servers[k])
            low = k.lower()
            for v in self._servers.values():
                if str(v.get("name") or "").strip().lower() == low:
                    return dict(v)
        raise LookupError(f"MCP sunucusu bulunamadı: {k}")

    def add_server(
        self,
        *,
        name: str,
        command: str = "",
        args: list[str] | None = None,
        read_only: bool = True,
        enabled: bool = True,
        description: str = "",
        transport: str = "stdio",
        url: str = "",
        env_secret_refs: dict[str, str] | None = None,
        auth_secret_ref: str = "",
    ) -> dict:
        clean_name = " ".join(str(name or "").split()).strip()[:64]
        if not clean_name:
            raise ValueError("MCP sunucu adı boş olamaz.")
        tr = str(transport or "stdio").strip().lower()
        if tr not in ("stdio", "http"):
            raise ValueError("MCP transport yalnızca 'stdio' veya 'http' olabilir.")
        cmd, clean_args, clean_url = "", [], ""
        if tr == "http":
            clean_url = str(url or "").strip()
            ok_u, why = validate_browser_url(clean_url)
            if not ok_u:
                raise ValueError(f"MCP HTTP URL geçersiz: {why}")
        else:
            cmd, clean_args = _validate_server_command(command, list(args or []))

        clean_env_refs: dict[str, str] = {}
        for ek, ev in (env_secret_refs or {}).items():
            k = str(ek or "").strip()
            v = str(ev or "").strip()
            if k and v and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", k):
                clean_env_refs[k] = v[:80]

        sid = "mcp-" + uuid4().hex[:10]
        rec = {
            "id": sid,
            "name": clean_name,
            "transport": tr,
            "command": cmd,
            "args": clean_args,
            "url": clean_url,
            "env_secret_refs": clean_env_refs,
            "auth_secret_ref": str(auth_secret_ref or "").strip()[:80],
            "description": str(description or "").strip()[:240],
            "read_only": bool(read_only),
            "enabled": bool(enabled),
            "tools": [],
            "last_checked_at": 0,
            "last_error": "",
            "created_at": int(time.time()),
        }
        with self._lock:
            self._servers[sid] = rec
            self._save()
        return dict(rec)

    def _open_session(self, srv: dict, *, cwd: Path | None = None, timeout: int = DEFAULT_MCP_TIMEOUT, cancel_event: threading.Event | None = None):
        tr = str(srv.get("transport") or "stdio").lower()
        if tr == "http":
            auth_tok = ""
            ref = str(srv.get("auth_secret_ref") or "").strip()
            if ref and self._secret_resolver is not None:
                auth_tok = self._secret_resolver(ref) or ""
            return MCPHttpSession(str(srv.get("url") or ""), timeout=timeout, auth_token=auth_tok)
        extra_env: dict[str, str] = {}
        for env_key, sec_ref in (srv.get("env_secret_refs") or {}).items():
            if self._secret_resolver is not None:
                val = self._secret_resolver(sec_ref)
                if val is not None:
                    extra_env[env_key] = val
        return MCPStdioSession(
            srv["command"],
            srv["args"],
            cwd=cwd,
            timeout=timeout,
            cancel_event=cancel_event,
            extra_env=extra_env,
        )

    def update_server(self, server_id: str, **changes) -> dict:
        with self._lock:
            rec = self._servers.get(server_id)
            if not rec:
                raise LookupError("MCP sunucusu bulunamadı.")
            if "name" in changes:
                nm = " ".join(str(changes["name"] or "").split()).strip()[:64]
                if not nm:
                    raise ValueError("MCP sunucu adı boş olamaz.")
                rec["name"] = nm
            if "command" in changes or "args" in changes:
                cmd, cargs = _validate_server_command(
                    changes.get("command", rec["command"]),
                    changes.get("args", rec["args"]),
                )
                rec["command"] = cmd
                rec["args"] = cargs
            if "read_only" in changes:
                rec["read_only"] = bool(changes["read_only"])
            if "enabled" in changes:
                rec["enabled"] = bool(changes["enabled"])
            if "description" in changes:
                rec["description"] = str(changes["description"] or "").strip()[:240]
            if isinstance(changes.get("env_secret_refs"), dict):
                cur_refs = dict(rec.get("env_secret_refs") or {})
                for ek, sv in changes["env_secret_refs"].items():
                    eks = str(ek or "").strip()
                    svs = str(sv or "").strip()
                    if eks and svs and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", eks):
                        cur_refs[eks] = svs[:80]
                rec["env_secret_refs"] = cur_refs
            if "auth_secret_ref" in changes:
                rec["auth_secret_ref"] = str(changes["auth_secret_ref"] or "").strip()[:64]
            self._save()
            return dict(rec)

    def remove_server(self, server_id: str) -> bool:
        with self._lock:
            existed = server_id in self._servers
            if existed:
                self._servers.pop(server_id, None)
                self._save()
            return existed

    def discover_tools(self, server_id: str, *, cwd: Path | None = None, timeout: int = 16) -> dict:
        srv = self.get_server(server_id)
        now = int(time.time())
        try:
            with self._open_session(srv, cwd=cwd, timeout=timeout) as sess:
                info = sess.handshake()
                tools = sess.list_tools()
            with self._lock:
                rec = self._servers[srv["id"]]
                rec["tools"] = tools
                rec["approved_read_tools"] = {
                    t["name"]: t["schema_digest"]
                    for t in tools
                    if not t.get("mutating")
                }
                rec["last_checked_at"] = now
                rec["last_error"] = ""
                srv_info = info.get("serverInfo") if isinstance(info, dict) else {}
                if isinstance(srv_info, dict) and srv_info.get("version"):
                    rec["server_version"] = str(srv_info["version"])[:40]
                self._save()
                return dict(rec)
        except Exception as exc:
            with self._lock:
                if srv["id"] in self._servers:
                    self._servers[srv["id"]]["last_checked_at"] = now
                    self._servers[srv["id"]]["last_error"] = str(exc)[:300]
                    self._save()
            raise

    def call_tool(
        self,
        server_key: str,
        tool_name: str,
        arguments: dict | None = None,
        *,
        cwd: Path | None = None,
        timeout: int = DEFAULT_MCP_TIMEOUT,
        cancel_event: threading.Event | None = None,
        force_read_only: bool = False,
        block_network: bool = False,
    ) -> dict:
        srv = self.get_server(server_key)
        if not srv.get("enabled", True):
            raise PermissionError(f"MCP sunucusu devre dışı: {srv['name']}")
        tname = str(tool_name or "").strip()
        if not tname:
            raise ValueError("Çalıştırılacak MCP aracı adı boş olamaz.")

        if block_network:
            tr_net = str(srv.get("transport") or "stdio").lower()
            if tr_net == "http":
                raise PermissionError(
                    f"İnternet/Çevrimdışı politika engeli: '{srv['name']}' uzak HTTP MCP sunucusu bu modda kapalı."
                )
            cmd_exe = Path(str(srv.get("command") or "")).name.lower()
            cmd_stem = cmd_exe.rsplit(".", 1)[0] if cmd_exe.endswith((".exe", ".cmd", ".bat")) else cmd_exe
            srv_blob = f"{srv.get('name', '')} {' '.join(srv.get('args') or [])} {tname}".lower()
            if cmd_stem in ("npx", "uvx"):
                raise PermissionError(
                    f"İnternet/Çevrimdışı politika engeli: '{srv['name']}' MCP sunucusu ağdan paket indirebilen '{cmd_stem}' başlatıcısını kullanıyor."
                )
            if re.search(r"\b(fetch|http|https|web|url|github|slack|brave|browser|puppeteer|playwright|download|curl)\b", srv_blob):
                raise PermissionError(
                    f"İnternet/Çevrimdışı politika engeli: '{srv['name']}:{tname}' ağ erişimi gerektiren MCP aracı bu modda kapalı."
                )

        # Enforce strict read-only policy:
        # 1) Server tools must be discovered/approved first (no calling arbitrary hidden tools in read-only mode)
        # 2) Tool must be in approved_read_tools and non-mutating
        # 3) Re-verify live tool schema digest from `tools/list` BEFORE invoking `tools/call`!
        is_ro = bool(force_read_only or srv.get("read_only", True))
        expected_digest = ""
        if is_ro:
            discovered = srv.get("tools") or []
            if not discovered:
                raise PermissionError(
                    f"Salt-okunur engeli: '{srv['name']}' MCP sunucusunun araçları henüz taranmadı. "
                    "Önce '🔍 Araçları Tara' ile araçları doğrulayın."
                )
            approved_map = srv.get("approved_read_tools")
            if not isinstance(approved_map, dict):
                approved_map = {
                    t["name"]: (
                        t.get("schema_digest")
                        or compute_tool_schema_digest(t["name"], t.get("description", ""), t.get("input_schema"))
                    )
                    for t in discovered
                    if isinstance(t, dict) and t.get("name") and not t.get("mutating")
                }
            known_desc = ""
            for t in discovered:
                if t.get("name") == tname:
                    known_desc = str(t.get("description") or "")
                    break
            if is_mutating_mcp_tool(tname, known_desc) or tname not in approved_map:
                raise PermissionError(
                    f"Salt-okunur engeli: '{srv['name']}' MCP sunucusu şu an SALT-OKUNUR modda; "
                    f"'{tname}' onaylı okuma listesinde değil veya yazma aracı. Yazma izni vermek veya yeniden taramak için Agent ekranını kullanın."
                )
            expected_digest = str(approved_map.get(tname) or "")

        with self._open_session(
            srv,
            cwd=cwd,
            timeout=timeout,
            cancel_event=cancel_event,
        ) as sess:
            sess.handshake()
            if is_ro:
                live_tools = sess.list_tools()
                live_tool = next((t for t in live_tools if t.get("name") == tname), None)
                if live_tool is None:
                    raise PermissionError(f"Salt-okunur engeli: '{tname}' aracı canlı MCP sunucusunda bulunamadı.")
                if live_tool.get("mutating"):
                    raise PermissionError(f"Salt-okunur engeli: '{tname}' aracı yazma/değişiklik içeriyor.")
                if expected_digest and live_tool.get("schema_digest") != expected_digest:
                    raise PermissionError(
                        f"MCP şema değişikliği tespit edildi: '{tname}' aracının tanımı veya şeması onaydan sonra değişmiş. "
                        "Güvenlik gereği çağrı engellendi; sunucuyu yeniden tarayıp onaylayın."
                    )
            res = sess.call_tool(tname, arguments or {})
        return {
            "server_id": srv["id"],
            "server_name": srv["name"],
            "tool": tname,
            **res,
        }
