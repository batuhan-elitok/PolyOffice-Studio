"""PolyOffice Studio — HTTP/1.1 + SSE Request Handler & Route Dispatcher.

Extracted cleanly from `polyoffice.web_server` to isolate HTTP framing, CSP/security
headers, Origin/CSRF verification, LAN/Tunnel role gates, and REST/SSE endpoint dispatch.
"""
from __future__ import annotations

import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler
import ipaddress
import json
import mimetypes
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import threading
from typing import TYPE_CHECKING
import urllib.parse

from . import __version__
from .budget_guard import BillingMode, ProviderKind, default_billing_mode
from .draft_codec import deserialize_draft, serialize_draft
from .mcp_client import MCP_PRESETS
from .pc_fs_tool import UndoConflictError
from .profile_backup import build_diagnostic_report
from .remote_access import is_private_lan_host
from .second_brain import distill_candidate_from_text
from .studio_realtime import _is_lan_route_allowed
from .vault_v2 import validate_cli_path

if TYPE_CHECKING:
    from .web_server import StudioBackend

WEB_UI_DIR = Path(__file__).resolve().parent / "web_ui"
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_UPLOAD_BODY_BYTES = 56_000_000

KIND_SHORT = {
    ProviderKind.ANTIGRAVITY_CLI: "Antigravity",
    ProviderKind.CODEX_CLI: "Codex CLI",
    ProviderKind.GEMINI_CLI: "Gemini CLI",
    ProviderKind.CLAUDE_CLI: "Claude Code",
    ProviderKind.OLLAMA_LOCAL: "Yerel (Ollama)",
    ProviderKind.OPENAI_COMPAT: "OpenAI-Compat",
    ProviderKind.ANTHROPIC_API: "Claude API",
    ProviderKind.GEMINI_API: "Gemini API",
    ProviderKind.MOCK: "Mock",
}


_TUNNEL_LOGIN_HTML = """<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>PolyOffice Studio · Ev Dışı Giriş</title>
<link rel="icon" href="/favicon.ico">
<style>
  :root{color-scheme:dark;--bg:#070b14;--card:#0f172a;--border:rgba(148,163,184,.18);--text:#f1f5f9;--muted:#94a3b8;--accent:#38bdf8;--ok:#34d399;--err:#fb7185;}
  *{box-sizing:border-box}
  body{margin:0;min-height:100dvh;display:flex;align-items:center;justify-content:center;padding:20px;background:radial-gradient(circle at top,#13203d 0%,var(--bg) 62%);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;}
  .card{width:100%;max-width:380px;background:rgba(15,23,42,.92);border:1px solid var(--border);border-radius:18px;padding:26px 22px;box-shadow:0 24px 60px rgba(0,0,0,.55);text-align:center;}
  .badge{display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:999px;font-size:11.5px;font-weight:600;color:#7dd3fc;background:rgba(56,189,248,.12);border:1px solid rgba(56,189,248,.28);margin-bottom:14px;}
  h1{margin:0 0 6px;font-size:20px;font-weight:700;letter-spacing:-.01em;}
  p{margin:0 0 18px;font-size:13.5px;line-height:1.5;color:var(--muted);}
  .pin-input{width:100%;padding:14px 16px;border-radius:12px;border:1px solid rgba(148,163,184,.28);background:#090f1d;color:var(--text);font-size:26px;font-weight:700;letter-spacing:.35em;text-align:center;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;outline:none;transition:border-color .15s;}
  .pin-input:focus{border-color:var(--accent);box-shadow:0 0 0 3px rgba(56,189,248,.18);}
  .btn{margin-top:14px;width:100%;padding:13px 16px;border:0;border-radius:12px;background:linear-gradient(135deg,#0284c7,#2563eb);color:#fff;font-size:15px;font-weight:600;cursor:pointer;transition:opacity .15s;}
  .btn:disabled{opacity:.55;cursor:not-allowed;}
  .pin-msg{min-height:20px;margin-top:12px;font-size:13px;line-height:1.4;}
  .pin-msg.is-err{color:var(--err);}
  .pin-msg.is-ok{color:var(--ok);}
  .pin-msg.is-info{color:#7dd3fc;}
  .foot{margin-top:16px;padding-top:14px;border-top:1px solid var(--border);font-size:11.5px;color:var(--muted);line-height:1.45;}
</style>
</head>
<body>
  <main class="card">
    <div class="badge">🌍 Cloudflare HTTPS Tüneli · Korumalı Erişim</div>
    <h1>PolyOffice Studio</h1>
    <p>Bilgisayardaki PolyOffice ekranında görünen <strong>6 haneli PIN</strong> kodunu girin veya tek kullanımlık QR kodu okutun.</p>
    <form id="pinForm" autocomplete="off">
      <input id="pinInput" class="pin-input" type="password" inputmode="numeric" pattern="[0-9]*" maxlength="6" placeholder="••••••" aria-label="6 haneli PIN" required>
      <button id="pinSubmit" class="btn" type="submit">Giriş Yap</button>
    </form>
    <div id="pinMsg" class="pin-msg" role="alert"></div>
    <div class="foot">Güvenlik: 5 hatalı denemede geçici kilit uygulanır. Uzak oturumlar salt-okunur + sohbet ile sınırlıdır; PC klasörleri ve tam yetki kapalıdır.</div>
  </main>
  <script src="/assets/tunnel_login.js" defer></script>
</body>
</html>
""".encode("utf-8")


def make_handler(backend: StudioBackend, *, lan_mode: bool = False, tunnel_mode: bool = False):
    if tunnel_mode:
        lan_mode = True

    class StudioHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 30.0  # Bound idle/Slowloris sockets on regular REST calls (cleared inside _handle_sse)

        def log_message(self, fmt, *args):
            # Quiet local desktop server logs
            pass

        def _server_port(self) -> int:
            try:
                return int(getattr(self.server, "server_port", 0) or 0)
            except Exception:
                return 0

        def _host_parts(self) -> tuple[str, int | None]:
            host = (self.headers.get("Host") or "").strip().lower()
            if not host:
                return "", None
            if host.startswith("["):
                if "]:" in host:
                    h_part, p_part = host.split("]:", 1)
                    return h_part + "]", (int(p_part) if p_part.isdigit() else None)
                return host.split("]", 1)[0] + "]", None
            if ":" in host:
                h_part, p_part = host.rsplit(":", 1)
                return h_part, (int(p_part) if p_part.isdigit() else None)
            return host, None

        def _active_tunnel_host(self) -> str:
            if backend.remote_controller is None:
                return ""
            return str(backend.remote_controller.active_tunnel_host or "").strip().lower()

        def _host_ok(self) -> bool:
            hostname, hport = self._host_parts()
            if not hostname:
                return False
            srv_port = self._server_port()
            if tunnel_mode:
                thost = self._active_tunnel_host()
                if thost and hostname == thost and hport in (None, 443):
                    return True
                has_cf = bool((self.headers.get("CF-Connecting-IP") or "").strip())
                if not has_cf and hostname in ("127.0.0.1", "localhost") and (hport is None or hport == srv_port):
                    return True
                return False
            if srv_port and hport is not None and hport != srv_port:
                return False
            if lan_mode:
                return is_private_lan_host(hostname)
            return hostname in ("127.0.0.1", "localhost", "[::1]")

        def _origin_ok(self, *, for_mutation: bool = False) -> bool:
            if not self._host_ok():
                return False
            sec_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if sec_site in ("cross-site", "same-site"):
                return False
            origin = (self.headers.get("Origin") or "").strip()
            srv_port = self._server_port()
            host_name, _ = self._host_parts()
            if origin:
                parsed = urllib.parse.urlparse(origin)
                org_host = (parsed.hostname or "").strip().lower()
                org_port = parsed.port or (443 if parsed.scheme == "https" else (80 if parsed.scheme == "http" else 0))
                if tunnel_mode:
                    thost = self._active_tunnel_host()
                    has_cf = bool((self.headers.get("CF-Connecting-IP") or "").strip())
                    if thost and parsed.scheme == "https" and org_host == thost and org_port == 443 and host_name == thost:
                        pass
                    elif (
                        not has_cf
                        and parsed.scheme == "http"
                        and org_host in ("127.0.0.1", "localhost")
                        and (not srv_port or org_port == srv_port)
                        and (not host_name or org_host == host_name.strip("[]"))
                    ):
                        pass
                    else:
                        return False
                elif lan_mode:
                    if srv_port and org_port != srv_port:
                        return False
                    tls_on = bool(backend.remote_controller and backend.remote_controller.tls_enabled)
                    expected_scheme = "https" if tls_on else "http"
                    if parsed.scheme != expected_scheme or not is_private_lan_host(org_host):
                        return False
                    if host_name and org_host != host_name.strip("[]"):
                        return False
                else:
                    if srv_port and org_port != srv_port:
                        return False
                    if parsed.scheme != "http" or org_host not in ("127.0.0.1", "localhost"):
                        return False
            if for_mutation:
                ctype_raw = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if ctype_raw in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
                    return False
                has_explicit_tok = bool((self.headers.get("X-PolyOffice-Token") or "").strip())
                is_browser_req = bool(origin or sec_site or (self.headers.get("Sec-Fetch-Mode") or "").strip())
                if is_browser_req and not has_explicit_tok:
                    has_client_hdr = bool((self.headers.get("X-PolyOffice-Client") or "").strip())
                    if not has_client_hdr and ctype_raw != "application/json":
                        return False
            return True

        def _lan_allowed_projects(self) -> frozenset[str] | None:
            if not lan_mode or backend.remote_controller is None:
                return None
            sess_tok = str(getattr(self, "_active_auth_token", "") or "")
            if not sess_tok:
                return None
            dev_rec = backend.remote_controller.validate_device_session(sess_tok)
            if dev_rec and dev_rec.get("allowed_projects") is not None:
                return frozenset(str(p).strip() for p in dev_rec["allowed_projects"] if str(p).strip())
            return None

        def _lan_project_ok(self, project: str | None) -> bool:
            allowed = self._lan_allowed_projects()
            if allowed is None:
                return True
            p = str(project or "").strip()
            if not p:
                return False
            return p in allowed

        def _extract_token(self, query: dict[str, list[str]]) -> str:
            hdr = self.headers.get("X-PolyOffice-Token", "").strip()
            if hdr:
                return hdr
            if not tunnel_mode:
                req_path = urllib.parse.urlparse(self.path).path
                allow_query_tok = (not lan_mode) or req_path in ("/", "/index.html", "/api/events")
                if allow_query_tok:
                    qtok = (query.get("token") or [""])[0].strip()
                    if qtok:
                        return qtok
            raw_cookie = self.headers.get("Cookie", "")
            cookie_name = "po_remote_session" if lan_mode else "po_session"
            if raw_cookie:
                c = SimpleCookie()
                try:
                    c.load(raw_cookie)
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
                if cookie_name in c:
                    return c[cookie_name].value.strip()
            return ""

        def _client_ip(self) -> str:
            addr = getattr(self, "client_address", None)
            peer = str(addr[0]) if isinstance(addr, tuple) and addr else "unknown"
            if tunnel_mode and peer in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
                cf_ip = (self.headers.get("CF-Connecting-IP") or "").strip()
                if cf_ip:
                    try:
                        return str(ipaddress.ip_address(cf_ip))
                    except ValueError:
                        pass
            return peer

        def _active_auth_guard(self):
            if backend.remote_controller is None:
                return None
            return backend.remote_controller.tunnel_auth_guard if tunnel_mode else backend.remote_controller.auth_guard

        def _remote_cookie_secure_attr(self) -> str:
            if tunnel_mode:
                host_name, _ = self._host_parts()
                thost = self._active_tunnel_host()
                xfp = (self.headers.get("X-Forwarded-Proto") or "").strip().lower()
                if (thost and host_name == thost) or xfp == "https":
                    return "; Secure"
                return ""
            return "; Secure" if (backend.remote_controller and backend.remote_controller.tls_enabled) else ""

        def _scrub_remote_status(self, raw_status: dict) -> dict:
            rst = {**raw_status, "client_is_remote": lan_mode, "via_tunnel": tunnel_mode}
            if lan_mode:
                rst["url"] = ""
                rst["pairing_url"] = ""
                rst["qr_svg"] = ""
                rst["tunnel_pin"] = ""
                rst["tunnel_pairing_url"] = ""
                rst["tunnel_qr_svg"] = ""
                rst["tunnel_url"] = ""
                rst["tunnel_host"] = ""
                rst["cloudflared_path"] = ""
                rst["sessions"] = []
                rst["clients"] = []
            return rst

        def _lan_rate_limited(self) -> int:
            if not lan_mode:
                return 0
            guard = self._active_auth_guard()
            if guard is None:
                return 0
            locked, retry_s = guard.is_locked(self._client_ip())
            return retry_s if locked else 0

        def _is_session_token_valid(self, tok: str, *, touch_device: bool = False) -> bool:
            raw = str(tok or "").strip()
            if not raw:
                return False
            if not lan_mode:
                return bool(backend.token) and secrets.compare_digest(raw, backend.token)
            if not backend.remote_token:
                return False
            if tunnel_mode:
                # Tunnel strictly requires a revocable per-device tunnel session (never static remote_token)
                if backend.remote_controller is None or not backend.remote_controller.tunnel_active:
                    return False
                rec = (
                    backend.remote_controller.validate_device_session(
                        raw, self._client_ip(), self.headers.get("User-Agent", "")
                    )
                    if touch_device
                    else backend.remote_controller.validate_device_session(raw)
                )
                return bool(rec and (rec.get("via") == "tunnel" or raw.startswith("tun-")))
            if secrets.compare_digest(raw, backend.remote_token):
                return True
            if backend.remote_controller is not None:
                if touch_device:
                    return (
                        backend.remote_controller.validate_device_session(
                            raw, self._client_ip(), self.headers.get("User-Agent", "")
                        )
                        is not None
                    )
                return backend.remote_controller.validate_device_session(raw) is not None
            return False

        def _authorized(self, query: dict[str, list[str]]) -> bool:
            guard = self._active_auth_guard() if lan_mode else None
            if guard is not None:
                locked, _ = guard.is_locked(self._client_ip())
                if locked:
                    return False
            tok = self._extract_token(query)
            ok = self._is_session_token_valid(tok, touch_device=True)
            if ok:
                self._active_auth_token = tok
            if guard is not None:
                ip = self._client_ip()
                if ok:
                    guard.record_success(ip, self.headers.get("User-Agent", ""))
                else:
                    guard.record_failure(ip)
            return ok

        def _send_common_headers(self, content_type: str, length: int | None = None, *, extra_headers: list[tuple[str, str]] | None = None):
            extra_keys = {k.lower() for k, _ in (extra_headers or ())}
            self.send_header("Content-Type", content_type)
            if "x-content-type-options" not in extra_keys:
                self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Permissions-Policy", "camera=(), geolocation=(), payment=()")
            if "cache-control" not in extra_keys:
                self.send_header("Cache-Control", "no-store")
            if "content-security-policy" not in extra_keys:
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'",
                )
            if length is not None:
                self.send_header("Content-Length", str(length))
            for k, v in (extra_headers or ()):
                self.send_header(k, v)

        def _send_json(self, payload: dict | list, status: int = 200):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._send_common_headers("application/json; charset=utf-8", len(raw))
            self.end_headers()
            self.wfile.write(raw)

        def _send_error_json(self, message: str, status: int = 400):
            self._send_json({"error": message}, status=status)

        def _read_json(self, max_bytes: int = MAX_BODY_BYTES) -> dict:
            length = int(self.headers.get("Content-Length") or "0")
            if length < 0 or length > max_bytes:
                raise ValueError("İstek gövdesi izin verilen boyutu aşıyor.")
            raw = self.rfile.read(length) if length else b"{}"
            if not raw.strip():
                return {}
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON nesnesi bekleniyordu.")
            return data

        def _serve_static(self, rel_name: str, *, set_cookie: bool = False):
            clean = Path(rel_name).name
            target = (WEB_UI_DIR / clean).resolve()
            if target.parent != WEB_UI_DIR.resolve() or not target.is_file():
                self._send_error_json("Dosya bulunamadı.", 404)
                return
            data = target.read_bytes()
            ctype, _ = mimetypes.guess_type(str(target))
            if clean.endswith(".js"):
                ctype = "application/javascript; charset=utf-8"
            elif clean.endswith(".css"):
                ctype = "text/css; charset=utf-8"
            elif clean.endswith(".html"):
                ctype = "text/html; charset=utf-8"
            elif clean.endswith(".svg"):
                ctype = "image/svg+xml"
            elif clean.endswith(".png"):
                ctype = "image/png"
            elif clean.endswith(".ico"):
                ctype = "image/x-icon"
            elif clean.endswith(".json"):
                ctype = "application/manifest+json; charset=utf-8"
            else:
                ctype = ctype or "application/octet-stream"
            extra = []
            if set_cookie:
                if lan_mode:
                    ck_val = str(getattr(self, "_active_auth_token", "") or ("" if tunnel_mode else (backend.remote_token or "")))
                    if ck_val:
                        sec_attr = self._remote_cookie_secure_attr()
                        extra.append(("Set-Cookie", f"po_remote_session={ck_val}; HttpOnly; SameSite=Strict{sec_attr}; Path=/"))
                else:
                    extra.append(("Set-Cookie", f"po_session={backend.token}; HttpOnly; SameSite=Strict; Path=/"))
            elif not clean.endswith(".html"):
                import hashlib as _hl

                etag = f'"{_hl.sha256(data).hexdigest()[:16]}"'
                inm = (self.headers.get("If-None-Match") or "").strip()
                if inm == etag:
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    return
                extra.append(("ETag", etag))
            self.send_response(200)
            self._send_common_headers(ctype, len(data), extra_headers=extra)
            self.end_headers()
            self.wfile.write(data)

        def _handle_sse(self):
            self.close_connection = True
            try:
                if getattr(self, "connection", None) is not None:
                    self.connection.settimeout(None)
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            sess_tok = str(getattr(self, "_active_auth_token", "") or "")
            allowed_projs = None
            if lan_mode and backend.remote_controller is not None and sess_tok:
                dev_rec = backend.remote_controller.validate_device_session(sess_tok)
                if dev_rec and dev_rec.get("allowed_projects") is not None:
                    allowed_projs = dev_rec.get("allowed_projects")
            q = backend.sse.subscribe(is_lan=lan_mode, session_token=sess_tok, allowed_projects=allowed_projs)
            try:
                if lan_mode and not self._is_session_token_valid(sess_tok):
                    return
                hello = json.dumps({"type": "hello", "version": __version__}).encode("utf-8")
                self.wfile.write(b"event: hello\ndata: " + hello + b"\n\n")
                self.wfile.flush()
                while not backend.closed:
                    if lan_mode and not self._is_session_token_valid(sess_tok):
                        break
                    try:
                        ev = q.get(timeout=12.0)
                        if not isinstance(ev, dict) or ev.get("_close"):
                            break
                        if lan_mode and not self._is_session_token_valid(sess_tok):
                            break
                        etype = str(ev.get("type") or "message")
                        chunk = f"event: {etype}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8")
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except queue.Empty:
                        if lan_mode and not self._is_session_token_valid(sess_tok):
                            break
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                backend.sse.unsubscribe(q)

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            # Official Meta WhatsApp/Instagram webhook challenge verification (GET /api/webhooks/<cid>)
            if path.startswith("/api/webhooks/") and path.count("/") == 3:
                cid = urllib.parse.unquote(path[len("/api/webhooks/"):])
                mode = (query.get("hub.mode") or [""])[0]
                vtok = (query.get("hub.verify_token") or [""])[0]
                chal = (query.get("hub.challenge") or [""])[0]
                ok_v, resp_txt = backend.connectors.verify_meta_challenge(cid, mode, vtok, chal)
                if not ok_v:
                    self._send_error_json(resp_txt, 403)
                    return
                raw_c = resp_txt.encode("utf-8")
                self.send_response(200)
                self._send_common_headers("text/plain; charset=utf-8", len(raw_c))
                self.end_headers()
                self.wfile.write(raw_c)
                return

            if not self._host_ok():
                self._send_error_json("Geçersiz Host başlığı.", 403)
                return

            # Static app brand icons (non-sensitive) so Edge/Chrome reliably paints the Windows Taskbar icon
            if path == "/favicon.ico":
                self._serve_static("favicon.ico")
                return
            if path in ("/assets/favicon.ico", "/assets/favicon.svg", "/assets/icon-256.png", "/assets/manifest.json"):
                self._serve_static(path[len("/assets/"):])
                return
            if tunnel_mode and path == "/assets/tunnel_login.js":
                self._serve_static("tunnel_login.js")
                return

            if path == "/" or path == "/index.html":
                if self._lan_rate_limited():
                    self._send_error_json("Çok fazla hatalı erişim denemesi; lütfen biraz sonra tekrar deneyin.", 429)
                    return
                # Single-use short-lived desktop launch code -> sets HttpOnly cookie & 302 redirects to clean '/'
                launch_code = (query.get("launch") or [""])[0].strip()
                if not lan_mode and launch_code:
                    if backend.redeem_desktop_launch_code(launch_code):
                        self.send_response(302)
                        self._send_common_headers(
                            "text/plain; charset=utf-8",
                            0,
                            extra_headers=[
                                ("Location", "/"),
                                ("Set-Cookie", f"po_session={backend.token}; HttpOnly; SameSite=Strict; Path=/"),
                            ],
                        )
                        self.end_headers()
                        return
                    self.send_response(401)
                    body = b"<h1>401 Unauthorized</h1><p>Launch code is invalid, expired, or already used. Please reopen PolyOffice Studio.</p>"
                    self._send_common_headers("text/html; charset=utf-8", len(body))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                # Short-lived single-use pairing code -> issues per-device HttpOnly cookie & 302 redirects to clean '/'
                pair_code = (query.get("pair") or [""])[0].strip()
                if lan_mode and pair_code:
                    rec = (
                        backend.remote_controller.redeem_pairing_code(
                            pair_code,
                            self._client_ip(),
                            self.headers.get("User-Agent", ""),
                            via=("tunnel" if tunnel_mode else "lan"),
                        )
                        if backend.remote_controller is not None
                        else None
                    )
                    if rec:
                        sec_attr = self._remote_cookie_secure_attr()
                        self.send_response(302)
                        self._send_common_headers(
                            "text/plain; charset=utf-8",
                            0,
                            extra_headers=[
                                ("Location", "/"),
                                ("Set-Cookie", f"po_remote_session={rec['token']}; HttpOnly; SameSite=Strict{sec_attr}; Path=/"),
                            ],
                        )
                        self.end_headers()
                        return
                    guard = self._active_auth_guard()
                    if guard is not None:
                        guard.record_failure(self._client_ip())
                    if self._lan_rate_limited():
                        self._send_error_json("Çok fazla hatalı erişim denemesi; IP geçici olarak engellendi.", 429)
                        return
                    self.send_response(401)
                    body = b"<h1>401 Unauthorized</h1><p>Pairing code is invalid, expired, or already used. Please scan a fresh QR code on the host PC.</p>"
                    self._send_common_headers("text/html; charset=utf-8", len(body))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if tunnel_mode:
                    tok = self._extract_token(query)
                    if tok and self._is_session_token_valid(tok, touch_device=True):
                        self._active_auth_token = tok
                        guard = self._active_auth_guard()
                        if guard is not None:
                            guard.record_success(self._client_ip(), self.headers.get("User-Agent", ""))
                        self._serve_static("index.html", set_cookie=True)
                        return
                    # Explicit static ?token= attempt on tunnel counts as an invalid auth attempt
                    if (query.get("token") or [""])[0].strip():
                        guard = self._active_auth_guard()
                        if guard is not None:
                            guard.record_failure(self._client_ip())
                        if self._lan_rate_limited():
                            self._send_error_json("Çok fazla hatalı erişim denemesi; IP geçici olarak engellendi.", 429)
                            return
                    extra_clear = []
                    if tok:
                        extra_clear.append(("Set-Cookie", f"po_remote_session=; HttpOnly; SameSite=Strict{self._remote_cookie_secure_attr()}; Max-Age=0; Path=/"))
                    self.send_response(401)
                    self._send_common_headers("text/html; charset=utf-8", len(_TUNNEL_LOGIN_HTML), extra_headers=extra_clear)
                    self.end_headers()
                    self.wfile.write(_TUNNEL_LOGIN_HTML)
                    return
                if not self._authorized(query):
                    if self._lan_rate_limited():
                        self._send_error_json("Çok fazla hatalı erişim denemesi; IP geçici olarak engellendi.", 429)
                        return
                    self.send_response(401)
                    body = b"<h1>401 Unauthorized</h1><p>PolyOffice Studio must be opened via its authenticated local launcher URL.</p>"
                    self._send_common_headers("text/html; charset=utf-8", len(body))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self._serve_static("index.html", set_cookie=True)
                return

            if path.startswith("/assets/"):
                if self._lan_rate_limited():
                    self._send_error_json("Çok fazla hatalı erişim denemesi.", 429)
                    return
                if not self._authorized(query):
                    self._send_error_json("Yetkisiz erişim.", 401)
                    return
                self._serve_static(path[len("/assets/"):])
                return

            if self._lan_rate_limited():
                self._send_error_json("Çok fazla hatalı erişim denemesi; lütfen biraz sonra tekrar deneyin.", 429)
                return
            if not self._origin_ok(for_mutation=False) or not self._authorized(query):
                if self._lan_rate_limited():
                    self._send_error_json("Çok fazla hatalı erişim denemesi; IP geçici olarak engellendi.", 429)
                    return
                self._send_error_json("Yetkisiz erişim.", 401)
                return

            if lan_mode and not _is_lan_route_allowed("GET", path):
                self._send_error_json("Bu okuma uç noktası güvenlik gereği yalnızca masaüstü oturumundan erişilebilir.", 403)
                return

            try:
                if path == "/api/events":
                    self._handle_sse()
                    return
                if path == "/api/bootstrap":
                    proj = (query.get("project") or [None])[0]
                    allowed_projs = self._lan_allowed_projects()
                    if allowed_projs is not None:
                        if proj and proj not in allowed_projs:
                            self._send_error_json("Bu cihaz oturumu belirtilen projeye erişim yetkisine sahip değil.", 403)
                            return
                        if not proj:
                            proj = sorted(allowed_projs)[0] if allowed_projs else None
                    boot = backend.bootstrap(proj)
                    rst = self._scrub_remote_status(backend.remote_status())
                    if lan_mode:
                        boot["agent_roots"] = []
                        boot["mcp_servers"] = []
                        boot["project_links"] = {}
                        boot["active_project_folder"] = ""
                        boot["pending_restore_review"] = None
                        boot["pending_approvals"] = []
                        boot["window"] = {"frameless": False, "maximized": False}
                        if allowed_projs is not None:
                            boot["projects"] = [p for p in (boot.get("projects") or []) if p.get("name") in allowed_projs]
                            boot["project_chats"] = {
                                k: v
                                for k, v in (boot.get("project_chats") or {}).items()
                                if k in allowed_projs
                            }
                            boot["project_parents"] = {
                                k: v
                                for k, v in (boot.get("project_parents") or {}).items()
                                if k in allowed_projs and v in allowed_projs
                            }
                            if boot.get("active_project") not in allowed_projs:
                                boot["chats"] = []
                                boot["active_chat"] = None
                                boot["jobs"] = []
                                boot["files"] = []
                                boot["memories"] = []
                    boot["remote"] = rst
                    self._send_json(boot)
                    return
                if path == "/api/remote/status":
                    self._send_json(self._scrub_remote_status(backend.remote_status()))
                    return
                if path == "/api/policy":
                    self._send_json({"policy": backend.policy_store.load().to_dict()})
                    return
                if path == "/api/desktop/settings":
                    if lan_mode:
                        self._send_error_json("Masaüstü ayarları yalnız bilgisayardan görüntülenebilir.", 403)
                        return
                    st = backend.desktop_settings.load()
                    st["tray_active"] = bool(
                        getattr(backend, "desktop_host", None)
                        and getattr(backend.desktop_host, "_tray", None)
                        and backend.desktop_host._tray.active
                    )
                    self._send_json(st)
                    return
                if path == "/api/skills":
                    self._send_json({"skills": backend.list_skills()})
                    return
                if path == "/api/jobs":
                    proj = (query.get("project") or [""])[0]
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(proj):
                        self._send_error_json("Bu cihaz oturumu belirtilen projeye erişim yetkisine sahip değil.", 403)
                        return
                    self._send_json({"jobs": backend.list_jobs(proj)})
                    return
                if path.startswith("/api/jobs/") and "/artifacts/" in path and path.endswith("/diff"):
                    rest = path[len("/api/jobs/"):]
                    job_id, tail = rest.split("/artifacts/", 1)
                    rel_path = urllib.parse.unquote(tail[: -len("/diff")])
                    job = backend.orchestrator.get_job(job_id)
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(job.get("project")):
                        self._send_error_json("Bu cihaz oturumu bu görevin projesine erişim yetkisine sahip değil.", 403)
                        return
                    arts = backend.orchestrator.artifacts(job_id)
                    art = next((a for a in arts if a["path"] == rel_path), None)
                    if not art:
                        self._send_error_json("Aday dosya bulunamadı.", 404)
                        return
                    diff_txt = backend.orchestrator.artifact_diff(job_id, rel_path, backend.workspace, job["project"])
                    ws_exists = False
                    try:
                        backend.workspace.read(job["project"], rel_path)
                        ws_exists = True
                    except Exception:
                        ws_exists = False
                    self._send_json(
                        {
                            "path": rel_path,
                            "diff": diff_txt,
                            "content": art["content"],
                            "published": bool(art["published"]),
                            "workspace_exists": ws_exists,
                            "bytes": len((art["content"] or "").encode("utf-8")),
                        }
                    )
                    return
                if path.startswith("/api/jobs/"):
                    job_id = urllib.parse.unquote(path[len("/api/jobs/"):])
                    detail = backend.serialize_job_detail(job_id)
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(detail.get("project")):
                        self._send_error_json("Bu cihaz oturumu bu görevin projesine erişim yetkisine sahip değil.", 403)
                        return
                    self._send_json(detail)
                    return
                if path == "/api/files":
                    proj = (query.get("project") or [""])[0]
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(proj):
                        self._send_error_json("Bu cihaz oturumu belirtilen projeye erişim yetkisine sahip değil.", 403)
                        return
                    entries = backend.workspace.entries(proj)
                    self._send_json({"project": proj, "entries": [{"path": p, "is_dir": d} for p, d in entries]})
                    return
                if path == "/api/files/read":
                    proj = (query.get("project") or [""])[0]
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(proj):
                        self._send_error_json("Bu cihaz oturumu belirtilen projeye erişim yetkisine sahip değil.", 403)
                        return
                    rel = (query.get("path") or [""])[0]
                    text, digest_sha = backend.workspace.read(proj, rel)
                    self._send_json({"project": proj, "path": rel, "content": text, "sha256": digest_sha})
                    return
                if path == "/api/files/raw":
                    proj = (query.get("project") or [""])[0]
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(proj):
                        self._send_error_json("Bu cihaz oturumu belirtilen projeye erişim yetkisine sahip değil.", 403)
                        return
                    rel = (query.get("path") or [""])[0].strip().lstrip("/\\")
                    if not rel or ".." in Path(rel).parts:
                        self._send_error_json("Geçersiz dosya yolu.", 400)
                        return
                    ws_root = backend.workspace.root(proj).resolve()
                    target = (ws_root / rel).resolve()
                    try:
                        target.relative_to(ws_root)
                    except ValueError:
                        self._send_error_json("Dosya yolu çalışma alanı dışına çıkamaz.", 403)
                        return
                    mime_map = {
                        ".png": "image/png",
                        ".jpg": "image/jpeg",
                        ".jpeg": "image/jpeg",
                        ".webp": "image/webp",
                        ".gif": "image/gif",
                        ".svg": "image/svg+xml",
                        ".mp4": "video/mp4",
                        ".webm": "video/webm",
                        ".mp3": "audio/mpeg",
                        ".wav": "audio/wav",
                        ".ogg": "audio/ogg",
                        ".m4a": "audio/mp4",
                    }
                    ctype = mime_map.get(target.suffix.lower())
                    if not ctype or not target.is_file():
                        self._send_error_json("Önizlenebilir medya/görsel dosyası bulunamadı.", 404)
                        return
                    is_av = ctype.startswith(("video/", "audio/"))
                    size_limit = (100 * 1024 * 1024) if is_av else (10 * 1024 * 1024)
                    fsize = target.stat().st_size
                    if fsize > size_limit:
                        self._send_error_json("Medya dosyası önizleme boyut sınırını aşıyor.", 413)
                        return
                    extra_h = [("X-Content-Type-Options", "nosniff"), ("Cache-Control", "private, max-age=120")]
                    if is_av:
                        extra_h.append(("Accept-Ranges", "bytes"))
                    if ctype == "image/svg+xml":
                        extra_h.append(("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; sandbox"))
                    range_hdr = str(self.headers.get("Range") or "").strip()
                    if is_av and range_hdr.startswith("bytes=") and fsize > 0:
                        spec = range_hdr[6:].split(",", 1)[0].strip()
                        p_a, _, p_b = spec.partition("-")
                        try:
                            start_b = int(p_a) if p_a else 0
                            end_b = int(p_b) if p_b else (fsize - 1)
                        except ValueError:
                            start_b, end_b = 0, fsize - 1
                        start_b = max(0, min(start_b, fsize - 1))
                        end_b = max(start_b, min(end_b, fsize - 1))
                        chunk_len = end_b - start_b + 1
                        with target.open("rb") as fh:
                            fh.seek(start_b)
                            chunk = fh.read(chunk_len)
                        extra_h.append(("Content-Range", f"bytes {start_b}-{end_b}/{fsize}"))
                        self.send_response(206)
                        self._send_common_headers(ctype, len(chunk), extra_headers=extra_h)
                        self.end_headers()
                        self.wfile.write(chunk)
                        return
                    raw_bytes = target.read_bytes()
                    self.send_response(200)
                    self._send_common_headers(ctype, len(raw_bytes), extra_headers=extra_h)
                    self.end_headers()
                    self.wfile.write(raw_bytes)
                    return
                if path == "/api/observer":
                    proj = (query.get("project") or [""])[0]
                    tid = (query.get("thread_id") or [""])[0] or None
                    aid = (query.get("advisor_id") or [""])[0] or None
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(proj):
                        self._send_error_json("Bu cihaz oturumu belirtilen projeye erişim yetkisine sahip değil.", 403)
                        return
                    self._send_json(backend.get_observer_state(proj, thread_id=tid, advisor_id=aid))
                    return
                if path.startswith("/api/observer/") and path.count("/") == 3:
                    aid = urllib.parse.unquote(path[len("/api/observer/"):])
                    st = backend.get_observer_status(aid)
                    if self._lan_allowed_projects() is not None:
                        st_proj = st.get("project") or ""
                        if st_proj and not self._lan_project_ok(st_proj):
                            self._send_error_json("Bu cihaz oturumu belirtilen projenin danışman durumuna erişemez.", 403)
                            return
                    self._send_json(st)
                    return
                if path == "/api/analytics":
                    proj = (query.get("project") or [""])[0]
                    rng = (query.get("range") or ["all"])[0]
                    mode_f = (query.get("mode") or ["all"])[0]
                    lan_allowed = self._lan_allowed_projects()
                    if lan_allowed is not None:
                        if proj in ("", "__all__", "all"):
                            self._send_error_json("Bu cihaz oturumu tüm projeler analizine erişemez.", 403)
                            return
                        if not self._lan_project_ok(proj):
                            self._send_error_json("Bu cihaz oturumu belirtilen projeye erişim yetkisine sahip değil.", 403)
                            return
                    self._send_json(backend.analytics(proj, range_key=rng, mode_filter=mode_f))
                    return
                if path.startswith("/api/plan/") and path.count("/") == 3:
                    pid = urllib.parse.unquote(path[len("/api/plan/"):])
                    self._send_json(backend.get_ai_plan_status(pid))
                    return

                if path == "/api/chats":
                    proj = (query.get("project") or [""])[0]
                    want_all = (query.get("all") or ["0"])[0] in ("1", "true")
                    allowed_c = self._lan_allowed_projects()
                    if want_all:
                        projects_list = backend.office_actor.call(lambda o: o.projects())
                        self._send_json(
                            {
                                "project": proj,
                                "project_chats": backend.all_project_chats(
                                    projects_list,
                                    active_project=proj if (allowed_c is None or proj in allowed_c) else "",
                                    allowed_projects=allowed_c,
                                ),
                            }
                        )
                        return
                    if allowed_c is not None and not self._lan_project_ok(proj):
                        self._send_error_json("Bu cihaz oturumu belirtilen projeye erişim yetkisine sahip değil.", 403)
                        return
                    self._send_json({"project": proj, "chats": backend.list_chats(proj)})
                    return
                if path == "/api/search":
                    q_s = (query.get("q") or [""])[0]
                    proj_s = (query.get("project") or [""])[0]
                    lim_s = int((query.get("limit") or ["24"])[0]) if (query.get("limit") or ["24"])[0].isdigit() else 24
                    allowed_s = self._lan_allowed_projects()
                    if allowed_s is not None and proj_s and proj_s not in allowed_s:
                        self._send_error_json("Bu cihaz oturumu belirtilen projede arama yapamaz.", 403)
                        return
                    self._send_json(
                        backend.unified_search(q_s, project=proj_s, allowed_projects=allowed_s, limit=lim_s)
                    )
                    return
                if path == "/api/quota/live":
                    self._send_json(backend.get_live_quotas())
                    return
                if path.startswith("/api/chats/") and path.endswith("/active"):
                    cid = urllib.parse.unquote(path[len("/api/chats/") : -len("/active")])
                    proj = (query.get("project") or [None])[0]
                    chat_chk = backend.memory.get_chat(cid, project=proj, limit=1)
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(chat_chk.get("project")):
                        self._send_error_json("Bu cihaz oturumu bu sohbetin durumunu okuyamaz.", 403)
                        return
                    self._send_json(backend.get_chat_active_status(cid))
                    return
                if path.startswith("/api/chats/") and path.endswith("/export"):
                    cid = urllib.parse.unquote(path[len("/api/chats/") : -len("/export")])
                    proj = (query.get("project") or [None])[0]
                    chat_chk = backend.memory.get_chat(cid, project=proj, limit=1)
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(chat_chk.get("project")):
                        self._send_error_json("Bu cihaz oturumu bu sohbeti dışa aktaramaz.", 403)
                        return
                    md_text, fname = backend.export_chat_md(cid, project=chat_chk.get("project"))
                    if (query.get("json") or ["0"])[0] in ("1", "true"):
                        self._send_json({"filename": fname, "markdown": md_text})
                        return
                    raw_md = md_text.encode("utf-8")
                    self.send_response(200)
                    self._send_common_headers("text/markdown; charset=utf-8", len(raw_md))
                    self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                    self.end_headers()
                    self.wfile.write(raw_md)
                    return
                if path.startswith("/api/chats/"):
                    cid = urllib.parse.unquote(path[len("/api/chats/"):])
                    proj = (query.get("project") or [None])[0]
                    lim_raw = (query.get("limit") or [""])[0].strip()
                    bef_raw = (query.get("before_rowid") or [""])[0].strip()
                    lim = int(lim_raw) if lim_raw.isdigit() else None
                    bef = int(bef_raw) if bef_raw.isdigit() else None
                    chat_obj = backend.get_chat(cid, proj, limit=lim, before_rowid=bef)
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(chat_obj.get("project")):
                        self._send_error_json("Bu cihaz oturumu bu sohbetin projesine erişim yetkisine sahip değil.", 403)
                        return
                    self._send_json({"chat": chat_obj})
                    return
                if path == "/api/memory":
                    proj = (query.get("project") or [""])[0]
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(proj):
                        self._send_error_json("Bu cihaz oturumu belirtilen projeye erişim yetkisine sahip değil.", 403)
                        return
                    cat = (query.get("category") or [""])[0]
                    q = (query.get("q") or [""])[0]
                    self._send_json({"project": proj, "memories": backend.list_memories(proj, category=cat, query=q)})
                    return
                if path == "/api/brain/notes":
                    proj = (query.get("project") or [""])[0]
                    allowed_p = self._lan_allowed_projects()
                    if allowed_p is not None and not self._lan_project_ok(proj):
                        self._send_error_json("Bu cihaz oturumu belirtilen projeye erişim yetkisine sahip değil.", 403)
                        return
                    para = (query.get("para") or [""])[0]
                    scope = (query.get("scope") or [""])[0]
                    tag = (query.get("tag") or [""])[0]
                    q = (query.get("q") or [""])[0]
                    inc_arch = (query.get("archives") or ["0"])[0] in ("1", "true", "yes")
                    all_proj = (query.get("all_projects") or ["0"])[0] in ("1", "true", "yes") and allowed_p is None
                    self._send_json(
                        backend.brain_list(
                            project=proj,
                            para=para,
                            scope=scope,
                            tag=tag,
                            query=q,
                            include_archives=inc_arch,
                            all_projects=all_proj,
                        )
                    )
                    return
                if path == "/api/brain/graph":
                    proj = (query.get("project") or [""])[0]
                    allowed_p = self._lan_allowed_projects()
                    if allowed_p is not None and not self._lan_project_ok(proj):
                        self._send_error_json("Bu cihaz oturumu belirtilen projeye erişim yetkisine sahip değil.", 403)
                        return
                    all_proj = (query.get("all_projects") or ["0"])[0] in ("1", "true", "yes") and allowed_p is None
                    self._send_json(backend.brain_graph(project=proj, all_projects=all_proj))
                    return
                if path == "/api/brain/hygiene":
                    proj = (query.get("project") or [""])[0]
                    try:
                        stale_days = int((query.get("stale_days") or ["45"])[0])
                    except ValueError:
                        stale_days = 45
                    self._send_json(backend.brain_hygiene(project=proj, stale_days=stale_days))
                    return
                if path.startswith("/api/brain/note/"):
                    key = urllib.parse.unquote(path[len("/api/brain/note/"):])
                    proj = (query.get("project") or [None])[0]
                    note_obj = backend.brain.get_note(key, project=proj)
                    note_proj = str(note_obj.get("project") or "").strip()
                    if self._lan_allowed_projects() is not None and note_proj and not self._lan_project_ok(note_proj):
                        self._send_error_json("Bu cihaz oturumu başka bir projeye ait 2. Beyin notuna erişemez.", 403)
                        return
                    self._send_json({"note": note_obj})
                    return
                if path.startswith("/api/agent/approvals/") and path.endswith("/decide"):
                    if lan_mode:
                        self._send_error_json("Araç onay kararları güvenlik gereği yalnızca bilgisayar ekranından verilebilir.", 403)
                        return
                    aid = urllib.parse.unquote(path[len("/api/agent/approvals/") : -len("/decide")])
                    res = backend.approvals.decide(
                        aid,
                        approved=bool(body.get("approved", False)),
                        remember_for_run=bool(body.get("remember_for_run", False)),
                        reason=str(body.get("reason") or ""),
                    )
                    self._send_json(res)
                    return

                if path == "/api/agent/roots":
                    self._send_json({"roots": backend.pc_fs.list_roots()})
                    return
                if path == "/api/agent/backups":
                    rid = (query.get("run_id") or [""])[0]
                    self._send_json({"backups": backend.pc_fs.list_backups(run_id=rid)})
                    return
                if path == "/api/agent/audit":
                    self._send_json({"audit": backend.pc_fs.list_audit()})
                    return
                if path == "/api/agent/approvals":
                    if lan_mode:
                        self._send_error_json("Araç onayları güvenlik gereği yalnızca bilgisayar ekranından görüntülenebilir.", 403)
                        return
                    self._send_json({"approvals": backend.approvals.list_pending()})
                    return
                if path == "/api/diagnostics":
                    if lan_mode:
                        self._send_error_json("Tanılama raporu güvenlik gereği yalnızca bilgisayar ekranından alınabilir.", 403)
                        return
                    self._send_json(build_diagnostic_report(backend))
                    return
                if path == "/api/mcp/servers":
                    self._send_json({"servers": backend.mcp.list_servers(), "presets": list(MCP_PRESETS)})
                    return
                if path == "/api/automations":
                    self._send_json({"automations": backend.scheduler.list_jobs()})
                    return
                if path == "/api/connectors":
                    self._send_json({
                        "connectors": backend.connectors.list_connectors(),
                        "drafts": backend.connectors.list_drafts(),
                    })
                    return
                if path == "/api/plugins":
                    proj = (query.get("project") or [""])[0]
                    ws_dir = backend.workspace.root(proj) if proj else None
                    from polyoffice.plugin_loader import PLUGIN_PRESETS
                    self._send_json({"plugins": backend.plugins.discover(ws_dir), "presets": list(PLUGIN_PRESETS)})
                    return
                if path == "/api/secrets":
                    if lan_mode:
                        self._send_error_json("Gizli anahtar kasasına yalnızca bilgisayar ekranından erişilebilir.", 403)
                        return
                    self._send_json({"secrets": backend.secrets.list_names()})
                    return
                if path == "/api/model-hub":
                    self._send_json(backend.model_hub.snapshot())
                    return
                if path == "/api/creative/gallery":
                    proj = (query.get("project") or ["Workspace"])[0] or "Workspace"
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(proj):
                        self._send_error_json("Bu cihaz oturumu belirtilen projeye erişemez.", 403)
                        return
                    from polyoffice.video_gen_tool import list_generated_gallery
                    self._send_json({"items": list_generated_gallery(backend.workspace.root(proj))})
                    return
                if path == "/api/creative/video-status":
                    if lan_mode:
                        self._send_error_json("Video durum sorgusu yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    proj = (query.get("project") or ["Workspace"])[0] or "Workspace"
                    op = (query.get("operation") or [""])[0]
                    from polyoffice.video_gen_tool import poll_veo_operation
                    res_v = poll_veo_operation(op, backend.workspace.root(proj), gemini_api_key=backend.secrets.get_secret("GEMINI_API_KEY") or "")
                    self._send_json(res_v, status=200 if res_v.get("ok") else 400)
                    return
                if path == "/api/oauth/google/status":
                    if lan_mode:
                        self._send_error_json("OAuth durumu yalnızca bilgisayar ekranından görüntülenebilir.", 403)
                        return
                    self._send_json(backend.google_oauth.status())
                    return
                if path == "/api/git/status":
                    proj = (query.get("project") or ["Workspace"])[0] or "Workspace"
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(proj):
                        self._send_error_json("Bu cihaz oturumu belirtilen projeye erişemez.", 403)
                        return
                    from polyoffice.studio_git_ops import get_git_status
                    self._send_json(get_git_status(backend.workspace.root(proj)))
                    return
                if path == "/api/git/diff":
                    proj = (query.get("project") or ["Workspace"])[0] or "Workspace"
                    rel = (query.get("path") or [""])[0]
                    staged_flag = (query.get("staged") or ["0"])[0] in ("1", "true", "yes")
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(proj):
                        self._send_error_json("Bu cihaz oturumu belirtilen projeye erişemez.", 403)
                        return
                    from polyoffice.studio_git_ops import get_git_diff
                    self._send_json(get_git_diff(backend.workspace.root(proj), rel, staged=staged_flag))
                    return
                if path == "/api/update/check":
                    force_upd = (query.get("force") or ["0"])[0] in ("1", "true", "yes")
                    offline_upd = (query.get("offline") or ["0"])[0] in ("1", "true", "yes")
                    from polyoffice.updater import check_for_updates
                    self._send_json(
                        check_for_updates(
                            backend.base_dir / "update_check_cache.json",
                            force=force_upd,
                            offline=offline_upd,
                        )
                    )
                    return
                if path == "/api/media/capabilities":
                    from polyoffice.media_tool import find_media_binaries
                    from polyoffice.voice_transcriber import detect_local_stt_engine
                    self._send_json({"media": find_media_binaries(), "voice_stt": detect_local_stt_engine()})
                    return
                if path == "/api/profile/export":
                    if lan_mode:
                        self._send_error_json("Güvenlik gereği profil yedeği yalnızca bilgisayardan (localhost) indirilebilir.", 403)
                        return
                    zip_bytes, zip_name = backend.export_safe_profile_zip()
                    self.send_response(200)
                    self._send_common_headers("application/zip", len(zip_bytes))
                    self.send_header("Content-Disposition", f'attachment; filename="{zip_name}"')
                    self.end_headers()
                    self.wfile.write(zip_bytes)
                    return
                if path.startswith("/api/attachments/"):
                    att_id = urllib.parse.unquote(path[len("/api/attachments/"):]).strip()
                    rec, fpath = backend.attachments.get_file(att_id)
                    att_proj = str(rec.get("project") or "").strip()
                    if self._lan_allowed_projects() is not None and att_proj and not self._lan_project_ok(att_proj):
                        self._send_error_json("Bu cihaz oturumu başka bir projeye ait eke erişemez.", 403)
                        return
                    kind = str(rec.get("kind") or "text")
                    ctype = str(rec.get("mime") or "application/octet-stream")
                    # Force download header on non-media documents/archives so browser never executes active content
                    extra_hdrs: list[tuple[str, str]] = [("Accept-Ranges", "bytes")]
                    if kind in ("document", "archive"):
                        safe_dl_name = re.sub(r'[^A-Za-z0-9._\- ]+', '_', str(rec.get("name") or "file"))[:80] or "file"
                        extra_hdrs.append(("Content-Disposition", f'attachment; filename="{safe_dl_name}"'))
                    total_sz = fpath.stat().st_size
                    range_hdr = (self.headers.get("Range") or "").strip()
                    if range_hdr.startswith("bytes=") and total_sz > 0:
                        spec = range_hdr[len("bytes="):].split(",", 1)[0].strip()
                        parts_r = spec.split("-", 1)
                        try:
                            start_b = int(parts_r[0]) if parts_r[0] else 0
                            end_b = int(parts_r[1]) if len(parts_r) > 1 and parts_r[1] else (total_sz - 1)
                        except ValueError:
                            start_b, end_b = 0, total_sz - 1
                        start_b = max(0, min(start_b, total_sz - 1))
                        end_b = max(start_b, min(end_b, total_sz - 1))
                        chunk_len = (end_b - start_b) + 1
                        with fpath.open("rb") as fp:
                            fp.seek(start_b)
                            chunk = fp.read(chunk_len)
                        extra_hdrs.append(("Content-Range", f"bytes {start_b}-{end_b}/{total_sz}"))
                        self.send_response(206)
                        self._send_common_headers(ctype, len(chunk), extra_headers=extra_hdrs)
                        self.end_headers()
                        self.wfile.write(chunk)
                        return
                    raw = fpath.read_bytes()
                    self.send_response(200)
                    self._send_common_headers(ctype, len(raw), extra_headers=extra_hdrs)
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                self._send_error_json("Bilinmeyen uç nokta.", 404)
            except LookupError as exc:
                self._send_error_json(str(exc), 404)
            except Exception as exc:
                self._send_error_json(str(exc), 400)

        def _drain_small_body(self) -> None:
            """Drain small unread POST bodies before sending early 401/403/429 to prevent Windows TCP RST."""
            try:
                length = int(self.headers.get("Content-Length") or "0")
                if 0 < length <= 65536:
                    self.rfile.read(length)
                elif length > 65536:
                    self.close_connection = True
            except Exception:
                self.close_connection = True

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            # Inbound official webhook listener (HMAC-SHA256 / secret-token authenticated per connector)
            if path.startswith("/api/webhooks/") and path.count("/") == 3:
                cid = urllib.parse.unquote(path[len("/api/webhooks/"):])
                try:
                    clen = int(self.headers.get("Content-Length") or "0")
                except ValueError:
                    clen = 0
                if clen < 0 or clen > 256 * 1024:
                    self._send_error_json("Webhook gövdesi boyut sınırını aşıyor (256 KB).", 413)
                    return
                raw_wh = self.rfile.read(clen) if clen > 0 else b"{}"
                try:
                    res_wh = backend.connectors.handle_inbound_webhook(cid, raw_wh, dict(self.headers.items()))
                    self._send_json(res_wh)
                except KeyError as exc:
                    self._send_error_json(str(exc), 404)
                except PermissionError as exc:
                    self._send_error_json(str(exc), 403)
                except RuntimeError as exc:
                    self._send_error_json(str(exc), 429)
                except Exception as exc:
                    self._send_error_json(str(exc), 400)
                return

            # Tunnel 6-digit PIN login endpoint (strictly only on the isolated tunnel listener)
            if tunnel_mode and path == "/api/remote/pin-login":
                retry_s = self._lan_rate_limited()
                if retry_s:
                    self._drain_small_body()
                    self._send_json(
                        {
                            "error": f"Çok fazla hatalı PIN denemesi; güvenlik kilidi aktif ({retry_s} sn).",
                            "locked": True,
                            "retry_after": retry_s,
                        },
                        status=429,
                    )
                    return
                if not self._origin_ok(for_mutation=True):
                    self._drain_small_body()
                    self._send_error_json("Geçersiz Origin/Host başlığı.", 403)
                    return
                try:
                    pin_body = self._read_json(max_bytes=4096)
                except Exception as exc:
                    self._send_error_json(str(exc), 400)
                    return
                pin_val = str(pin_body.get("pin") or "").strip()
                rec = (
                    backend.remote_controller.verify_tunnel_pin(
                        pin_val,
                        self._client_ip(),
                        self.headers.get("User-Agent", ""),
                    )
                    if backend.remote_controller is not None
                    else None
                )
                if not rec:
                    retry_after = self._lan_rate_limited()
                    if retry_after:
                        self._send_json(
                            {
                                "error": f"5 hatalı PIN denemesi sonrası IP geçici olarak kilitlendi ({retry_after} sn).",
                                "locked": True,
                                "retry_after": retry_after,
                            },
                            status=429,
                        )
                        return
                    self._send_error_json("PIN hatalı. Bilgisayardaki PolyOffice ekranından 6 haneli kodu kontrol edin.", 401)
                    return
                sec_attr = self._remote_cookie_secure_attr()
                payload = json.dumps({"ok": True, "session_id": rec["id"]}, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self._send_common_headers(
                    "application/json; charset=utf-8",
                    len(payload),
                    extra_headers=[
                        ("Set-Cookie", f"po_remote_session={rec['token']}; HttpOnly; SameSite=Strict{sec_attr}; Path=/"),
                    ],
                )
                self.end_headers()
                self.wfile.write(payload)
                return

            if path == "/api/desktop/show" and not lan_mode:
                wake_hdr = str(self.headers.get("X-PolyOffice-Wake") or "").strip()
                wake_expected = str(getattr(backend, "wake_token", "") or "")
                if wake_hdr and wake_expected and secrets.compare_digest(wake_hdr, wake_expected):
                    self._drain_small_body()
                    host = getattr(backend, "desktop_host", None)
                    self._send_json(host.show_window() if host is not None else {"ok": False, "reason": "no_host"})
                    return

            if self._lan_rate_limited():
                self._drain_small_body()
                self._send_error_json("Çok fazla hatalı erişim denemesi; lütfen biraz sonra tekrar deneyin.", 429)
                return
            if not self._origin_ok(for_mutation=True) or not self._authorized(query):
                self._drain_small_body()
                if self._lan_rate_limited():
                    self._send_error_json("Çok fazla hatalı erişim denemesi; IP geçici olarak engellendi.", 429)
                    return
                self._send_error_json("Yetkisiz erişim.", 401)
                return

            if lan_mode and not _is_lan_route_allowed("POST", path):
                self._drain_small_body()
                self._send_error_json(
                    "Bu işlem güvenlik gereği telefon/LAN oturumuna kapalıdır; yalnızca masaüstü ekranından yapılabilir.",
                    403,
                )
                return

            try:
                max_b = (
                    128 * 1024 * 1024
                    if path == "/api/profile/restore"
                    else (MAX_UPLOAD_BODY_BYTES if path == "/api/attachments/upload" else MAX_BODY_BYTES)
                )
                body = self._read_json(max_bytes=max_b)

                if path == "/api/profile/restore":
                    if lan_mode:
                        self._send_error_json("Profil geri yükleme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    res = backend.restore_profile_zip_to_new_dir(
                        str(body.get("data_b64") or ""),
                        profile_name=str(body.get("profile_name") or ""),
                    )
                    self._send_json(res)
                    return

                if path == "/api/profile/review-restored":
                    if lan_mode:
                        self._send_error_json("Geri yüklenen izin onayı yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    self._send_json(backend.resolve_pending_restore_review(body))
                    return

                if path == "/api/attachments/upload":
                    proj_raw = str(body.get("project") or "").strip()
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(proj_raw):
                        self._send_error_json("Bu cihaz oturumu belirtilen projeye dosya ekleyemez.", 403)
                        return
                    proj = backend._ensure_project_exists(proj_raw) if proj_raw else ""
                    meta = backend.attachments.save_upload(
                        project=proj,
                        filename=str(body.get("filename") or body.get("name") or "ek_dosya"),
                        data_b64=str(body.get("data_b64") or body.get("data") or ""),
                        mime_hint=str(body.get("mime") or ""),
                    )
                    self._send_json({"attachment": meta})
                    return

                if path == "/api/policy":
                    saved = backend.policy_store.save(body)
                    backend.sse.publish("policy_updated", {"policy": saved.to_dict()})
                    self._send_json({"policy": saved.to_dict()})
                    return

                if path == "/api/projects":
                    name = str(body.get("name") or "").strip()
                    autonomy = int(body.get("autonomy", 2))
                    parent_raw = str(body.get("parent") or "").strip()
                    if parent_raw:
                        known_before = {p["name"] for p in backend.office_actor.call(lambda o: o.projects())}
                        if parent_raw not in known_before:
                            self._send_error_json("Üst klasör bulunamadı.", 400)
                            return
                    created = backend.office_actor.call(
                        lambda o: (o.create_project(name, autonomy), o.seed_base(name))[0]
                    )
                    created_name = created["name"] if isinstance(created, dict) else str(created)
                    if parent_raw:
                        backend.set_folder_parent(created_name, parent_raw)
                    linked_raw = str(body.get("linked_path") or "").strip()
                    linked_info = None
                    if linked_raw and not lan_mode:
                        linked_info = backend.link_project_folder(created_name, linked_raw)
                    projects_now = backend.office_actor.call(lambda o: o.projects())
                    parents_now = backend.load_folder_parents({p["name"] for p in projects_now})
                    self._send_json(
                        {
                            "project": created,
                            "projects": projects_now,
                            "project_parents": parents_now,
                            "project_links": backend.workspace.list_links(),
                            "project_chats": backend.all_project_chats(projects_now, active_project=created_name),
                            "linked": linked_info,
                        }
                    )
                    return

                if path == "/api/projects/move":
                    if lan_mode:
                        self._send_error_json("Klasör hiyerarşisi değişikliği yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    child_p = str(body.get("project") or body.get("child") or "").strip()
                    parent_p = str(body.get("parent") or "").strip()
                    parents_now = backend.set_folder_parent(child_p, parent_p or None)
                    self._send_json({"ok": True, "project_parents": parents_now})
                    return

                if path == "/api/projects/rename":
                    if lan_mode:
                        self._send_error_json("Klasör yeniden adlandırma yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    old_p = str(body.get("old_name") or body.get("project") or "").strip()
                    new_p = str(body.get("new_name") or body.get("name") or "").strip()
                    self._send_json(backend.rename_project_folder(old_p, new_p))
                    return

                if path == "/api/projects/delete":
                    if lan_mode:
                        self._send_error_json("Klasör silme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    del_p = str(body.get("name") or body.get("project") or "").strip()
                    self._send_json(backend.delete_project_folder(del_p))
                    return

                if path == "/api/window/action":
                    if lan_mode:
                        self._send_error_json("Pencere kontrolleri yalnızca bilgisayar ekranında kullanılabilir.", 403)
                        return
                    ctrl = backend.window_controller
                    if ctrl is None:
                        self._send_json({"ok": False, "frameless": False, "maximized": False})
                        return
                    res = ctrl.handle_action(
                        str(body.get("action") or "status"),
                        dx=int(body.get("dx") or 0),
                        dy=int(body.get("dy") or 0),
                        x=int(body["x"]) if body.get("x") is not None else None,
                        y=int(body["y"]) if body.get("y") is not None else None,
                        ratio_x=float(body["ratio_x"]) if body.get("ratio_x") is not None else None,
                    )
                    self._send_json(res)
                    return

                if path == "/api/projects/link-folder":
                    if lan_mode:
                        self._send_error_json("PC klasörü bağlama yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    proj = str(body.get("project") or "").strip()
                    raw_path = str(body.get("path") or "").strip()
                    if bool(body.get("pick", False)) and not raw_path:
                        picked = backend.pick_pc_folder_dialog()
                        if picked.get("cancelled") or not picked.get("path"):
                            self._send_json({"cancelled": True, "project": proj})
                            return
                        raw_path = str(picked["path"])
                    self._send_json(backend.link_project_folder(proj, raw_path))
                    return

                if path == "/api/projects/unlink-folder":
                    if lan_mode:
                        self._send_error_json("Klasör bağlantısını kaldırma yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    proj = str(body.get("project") or "").strip()
                    self._send_json(backend.unlink_project_folder(proj))
                    return

                if path == "/api/providers/scan":
                    self._send_json({"detected": backend.scan_local()})
                    return

                if path == "/api/providers/add-detected":
                    self._send_json(backend.add_detected_accounts())
                    return

                if path == "/api/providers/oauth-connect":
                    self._send_json(backend.oauth_connect_account(body))
                    return

                if path == "/api/providers/install-cli":
                    self._send_json(backend.install_official_cli(body))
                    return

                if path.startswith("/api/providers/accounts/") and path.endswith("/login"):
                    acc_id = urllib.parse.unquote(path[len("/api/providers/accounts/") : -len("/login")])
                    self._send_json(backend.relogin_cli_account(acc_id))
                    return

                if path.startswith("/api/providers/accounts/") and path.endswith("/update"):
                    acc_id = urllib.parse.unquote(path[len("/api/providers/accounts/") : -len("/update")])
                    if acc_id == "mock-local":
                        raise ValueError("Yerleşik Mock hesabı yeniden adlandırılamaz.")
                    changes: dict = {}
                    if "label" in body:
                        lbl = str(body.get("label") or "").strip()
                        if not lbl:
                            raise ValueError("Hesap adı boş olamaz.")
                        changes["label"] = lbl[:80]
                    if "notes" in body:
                        changes["notes"] = str(body.get("notes") or "").strip()[:240]
                    if "enabled" in body:
                        changes["enabled"] = bool(body["enabled"])
                    if "default_model" in body:
                        changes["default_model"] = str(body.get("default_model") or "").strip()[:100]
                    if not changes:
                        raise ValueError("Güncellenecek alan belirtilmedi.")
                    acc = backend.vault.update_account(acc_id, **changes)
                    backend.sse.publish("providers_updated", {"account_id": acc.id})
                    self._send_json(
                        {
                            "account": backend.serialize_account(acc),
                            "accounts": [backend.serialize_account(a) for a in backend.all_accounts()],
                            "model_pool": backend.serialize_model_pool(),
                        }
                    )
                    return

                if path == "/api/providers/accounts":
                    kind = ProviderKind(str(body.get("kind") or ""))
                    if kind is ProviderKind.MOCK:
                        raise ValueError("Mock hesabı zaten yerleşik olarak mevcut.")
                    raw_bm = str(body.get("billing_mode") or "").strip()
                    bm = BillingMode(raw_bm) if raw_bm else (None if kind is ProviderKind.OPENAI_COMPAT else default_billing_mode(kind))
                    accepts_secret = kind in (
                        ProviderKind.OPENAI_API,
                        ProviderKind.GEMINI_API,
                        ProviderKind.ANTHROPIC_API,
                        ProviderKind.OPENAI_COMPAT,
                    )
                    raw_sec = str(body.get("secret") or "").strip()
                    secret = (raw_sec or None) if accepts_secret else None
                    accepts_url = kind in (ProviderKind.OLLAMA_LOCAL, ProviderKind.OPENAI_COMPAT)
                    raw_cli_path = str(body.get("cli_path") or "").strip() if kind.value.endswith("_cli") else ""
                    clean_cli_path = validate_cli_path(kind, raw_cli_path) if raw_cli_path else ""
                    acc = backend.vault.add_account(
                        label=str(body.get("label") or KIND_SHORT[kind]).strip(),
                        kind=kind,
                        billing_mode=bm,
                        secret=secret,
                        cli_path=clean_cli_path,
                        base_url=str(body.get("base_url") or "").strip() if accepts_url else "",
                        default_model=str(body.get("default_model") or "").strip(),
                        max_concurrency=int(body.get("max_concurrency", 2)),
                        max_daily_calls=int(body.get("max_daily_calls", 200)),
                        max_daily_usd=float(body.get("max_daily_usd", 0.0)),
                    )
                    backend.sse.publish("providers_updated", {"account_id": acc.id})
                    self._send_json(
                        {
                            "account": backend.serialize_account(acc),
                            "accounts": [backend.serialize_account(a) for a in backend.all_accounts()],
                            "model_pool": backend.serialize_model_pool(),
                        }
                    )
                    return

                if path.startswith("/api/providers/accounts/") and path.endswith("/health"):
                    acc_id = urllib.parse.unquote(path[len("/api/providers/accounts/") : -len("/health")])
                    res = backend.check_account_health(acc_id, force_models=True)
                    res["accounts"] = [backend.serialize_account(a) for a in backend.all_accounts()]
                    res["model_pool"] = backend.serialize_model_pool()
                    self._send_json(res)
                    return

                if path == "/api/providers/refresh-all":
                    results = []
                    added_all: list[str] = []
                    removed_all: list[str] = []
                    for acc in backend.all_accounts():
                        if acc.kind is ProviderKind.MOCK:
                            continue
                        if not backend.enabled:
                            continue
                        try:
                            r = backend.check_account_health(acc.id, publish=False, force_models=True)
                            results.append(r)
                            diff = r.get("catalog_diff") or {}
                            for m in diff.get("added") or []:
                                if m not in added_all:
                                    added_all.append(m)
                            for m in diff.get("removed") or []:
                                if m not in removed_all:
                                    removed_all.append(m)
                        except Exception as exc:
                            results.append({"account_id": acc.id, "error": str(exc)})
                    ev_payload: dict = {"reason": "refresh_all"}
                    if added_all or removed_all:
                        ev_payload["catalog_diff"] = {"added": added_all, "removed": removed_all}
                    backend.sse.publish("providers_updated", ev_payload)
                    self._send_json(
                        {
                            "results": results,
                            "catalog_diff": {"added": added_all, "removed": removed_all},
                            "accounts": [backend.serialize_account(a) for a in backend.all_accounts()],
                            "model_pool": backend.serialize_model_pool(),
                        }
                    )
                    return

                if path == "/api/plan/local":
                    self._send_json({"draft": backend.plan_local(body)})
                    return

                if path == "/api/plan/ai":
                    self._send_json(backend.start_ai_plan(body))
                    return

                if path.startswith("/api/plan/") and path.endswith("/cancel"):
                    pid = urllib.parse.unquote(path[len("/api/plan/") : -len("/cancel")])
                    self._send_json(backend.cancel_ai_plan(pid))
                    return

                if path == "/api/plan/validate":
                    draft = deserialize_draft(body.get("draft") or {})
                    self._send_json({"valid": True, "draft": serialize_draft(draft)})
                    return

                if path == "/api/jobs/start":
                    self._send_json(backend.start_job(body))
                    return

                if path.startswith("/api/jobs/") and path.endswith("/pause"):
                    job_id = urllib.parse.unquote(path[len("/api/jobs/") : -len("/pause")])
                    if self._lan_allowed_projects() is not None:
                        job_chk = backend.orchestrator.get_job(job_id)
                        if not self._lan_project_ok(job_chk.get("project")):
                            self._send_error_json("Bu cihaz oturumu bu görevin projesini yönetemez.", 403)
                            return
                    self._send_json(backend.pause_job(job_id))
                    return

                if path.startswith("/api/jobs/") and path.endswith("/terminate"):
                    job_id = urllib.parse.unquote(path[len("/api/jobs/") : -len("/terminate")])
                    if self._lan_allowed_projects() is not None:
                        job_chk = backend.orchestrator.get_job(job_id)
                        if not self._lan_project_ok(job_chk.get("project")):
                            self._send_error_json("Bu cihaz oturumu bu görevin projesini yönetemez.", 403)
                            return
                    self._send_json(backend.terminate_job(job_id))
                    return

                if path.startswith("/api/jobs/") and path.endswith("/stop"):
                    job_id = urllib.parse.unquote(path[len("/api/jobs/") : -len("/stop")])
                    if self._lan_allowed_projects() is not None:
                        job_chk = backend.orchestrator.get_job(job_id)
                        if not self._lan_project_ok(job_chk.get("project")):
                            self._send_error_json("Bu cihaz oturumu bu görevin projesini yönetemez.", 403)
                            return
                    self._send_json(backend.stop_job(job_id))
                    return

                if path.startswith("/api/jobs/") and path.endswith("/resume"):
                    job_id = urllib.parse.unquote(path[len("/api/jobs/") : -len("/resume")])
                    self._send_json(backend.resume_job(job_id, body))
                    return

                if path.startswith("/api/jobs/") and path.endswith("/artifacts/publish"):
                    job_id = urllib.parse.unquote(path[len("/api/jobs/") : -len("/artifacts/publish")])
                    if body.get("confirmed") is not True:
                        raise ValueError("Dosyaları projeye uygulamak için açık kullanıcı onayı gerekli.")
                    project = str(body.get("project") or "").strip()
                    paths = [str(p) for p in (body.get("paths") or [])]
                    if not paths:
                        raise ValueError("Uygulanacak en az bir dosya seçin.")
                    written = backend.orchestrator.publish_artifacts(job_id, paths, backend.workspace, project)
                    backend.sse.publish("files_updated", {"project": project, "paths": written})
                    self._send_json({"written": written, "job": backend.serialize_job_detail(job_id, include_buffers=False)})
                    return

                if path == "/api/files/create":
                    proj = str(body.get("project") or "").strip()
                    rel = str(body.get("path") or "").strip()
                    is_dir = bool(body.get("is_dir", False))
                    backend.workspace.create(proj, rel, directory=is_dir)
                    backend.sse.publish("files_updated", {"project": proj, "paths": [rel]})
                    self._send_json({"created": rel, "is_dir": is_dir})
                    return

                if path == "/api/files/save":
                    proj = str(body.get("project") or "").strip()
                    rel = str(body.get("path") or "").strip()
                    content = str(body.get("content") or "")
                    expected = str(body.get("expected_sha") or "")
                    new_sha = backend.workspace.save(proj, rel, content, expected)
                    self._send_json({"path": rel, "sha256": new_sha})
                    return

                if path == "/api/files/delete":
                    proj = str(body.get("project") or "").strip()
                    rel = str(body.get("path") or "").strip()
                    confirmed = bool(body.get("confirmed", False))
                    backend.workspace.delete(proj, rel, confirmed=confirmed)
                    backend.sse.publish("files_updated", {"project": proj, "paths": [rel]})
                    self._send_json({"deleted": rel})
                    return

                if path == "/api/skills/load-samples":
                    proj = str(body.get("project") or "").strip()
                    self._send_json(backend.load_sample_skills(proj))
                    return

                if path == "/api/skills/create":
                    self._send_json(backend.create_skill(body))
                    return

                if path.startswith("/api/skills/") and path.endswith("/decide"):
                    sid = urllib.parse.unquote(path[len("/api/skills/") : -len("/decide")])
                    self._send_json(backend.decide_skill(sid, body))
                    return

                if path.startswith("/api/skills/") and path.endswith("/revise"):
                    sid = urllib.parse.unquote(path[len("/api/skills/") : -len("/revise")])
                    self._send_json(backend.revise_skill(sid, body))
                    return

                if path.startswith("/api/skills/") and path.endswith("/archive"):
                    sid = urllib.parse.unquote(path[len("/api/skills/") : -len("/archive")])
                    self._send_json(backend.archive_skill(sid, body))
                    return

                if path == "/api/observer/ask":
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(body.get("project")):
                        self._send_error_json("Bu cihaz oturumu belirtilen projenin danışmanına erişemez.", 403)
                        return
                    self._send_json(backend.ask_observer(body))
                    return

                if path.startswith("/api/observer/") and path.endswith("/cancel"):
                    aid = urllib.parse.unquote(path[len("/api/observer/") : -len("/cancel")])
                    if self._lan_allowed_projects() is not None:
                        st_proj = backend.get_observer_status(aid).get("project") or ""
                        if st_proj and not self._lan_project_ok(st_proj):
                            self._send_error_json("Bu cihaz oturumu belirtilen projenin danışmanını iptal edemez.", 403)
                            return
                    self._send_json(backend.cancel_observer(aid))
                    return

                if path == "/api/observer/advisors":
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(body.get("project")):
                        self._send_error_json("Bu cihaz oturumu belirtilen projenin danışmanına erişemez.", 403)
                        return
                    self._send_json(backend.create_observer_advisor(body))
                    return

                if path.startswith("/api/observer/advisors/") and path.endswith("/update"):
                    aid = urllib.parse.unquote(path[len("/api/observer/advisors/") : -len("/update")])
                    if self._lan_allowed_projects() is not None and body.get("project") and not self._lan_project_ok(body.get("project")):
                        self._send_error_json("Bu cihaz oturumu belirtilen projenin danışmanını güncelleyemez.", 403)
                        return
                    self._send_json(backend.update_observer_advisor(aid, body))
                    return

                if path.startswith("/api/observer/advisors/") and path.endswith("/delete"):
                    aid = urllib.parse.unquote(path[len("/api/observer/advisors/") : -len("/delete")])
                    if self._lan_allowed_projects() is not None and body.get("project") and not self._lan_project_ok(body.get("project")):
                        self._send_error_json("Bu cihaz oturumu belirtilen projenin danışmanını silemez.", 403)
                        return
                    self._send_json(backend.delete_observer_advisor(aid, project=body.get("project")))
                    return

                if path == "/api/observer/threads":
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(body.get("project")):
                        self._send_error_json("Bu cihaz oturumu belirtilen projenin danışmanına erişemez.", 403)
                        return
                    self._send_json(backend.create_observer_thread(body))
                    return

                if path.startswith("/api/observer/threads/") and path.endswith("/update"):
                    tid = urllib.parse.unquote(path[len("/api/observer/threads/") : -len("/update")])
                    if self._lan_allowed_projects() is not None and body.get("project") and not self._lan_project_ok(body.get("project")):
                        self._send_error_json("Bu cihaz oturumu belirtilen projenin danışmanını güncelleyemez.", 403)
                        return
                    self._send_json(backend.update_observer_thread(tid, body))
                    return

                if path.startswith("/api/observer/threads/") and path.endswith("/delete"):
                    tid = urllib.parse.unquote(path[len("/api/observer/threads/") : -len("/delete")])
                    if self._lan_allowed_projects() is not None and body.get("project") and not self._lan_project_ok(body.get("project")):
                        self._send_error_json("Bu cihaz oturumu belirtilen projenin danışman sekmesini silemez.", 403)
                        return
                    self._send_json(backend.delete_observer_thread(tid, project=body.get("project"), advisor_id=body.get("advisor_id")))
                    return

                if path == "/api/observer/clear":
                    proj = str(body.get("project") or "").strip()
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(proj):
                        self._send_error_json("Bu cihaz oturumu belirtilen projenin danışman geçmişini temizleyemez.", 403)
                        return
                    self._send_json(backend.clear_observer_history(proj, thread_id=body.get("thread_id")))
                    return

                if path == "/api/compare":
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(body.get("project")):
                        self._send_error_json("Bu cihaz oturumu belirtilen projede karşılaştırma çalıştıramaz.", 403)
                        return
                    self._send_json(backend.run_model_compare(body))
                    return

                if path == "/api/chats":
                    if self._lan_allowed_projects() is not None and not self._lan_project_ok(body.get("project")):
                        self._send_error_json("Bu cihaz oturumu belirtilen projede sohbet oluşturamaz.", 403)
                        return
                    self._send_json({"chat": backend.create_chat(body)})
                    return

                if path == "/api/quota/refresh":
                    if lan_mode:
                        self._send_error_json("Canlı kota yenilemesi yalnızca masaüstünden tetiklenebilir.", 403)
                        return
                    acc_ids = body.get("account_ids")
                    self._send_json(
                        backend.refresh_live_quotas(
                            account_ids=acc_ids if isinstance(acc_ids, list) else None,
                            force=bool(body.get("force", True)),
                            publish=True,
                        )
                    )
                    return

                if path.startswith("/api/chats/") and path.endswith("/suggest-next"):
                    cid = urllib.parse.unquote(path[len("/api/chats/") : -len("/suggest-next")])
                    if self._lan_allowed_projects() is not None:
                        ch_check = backend.memory.get_chat(cid, limit=1)
                        if not self._lan_project_ok(ch_check.get("project")):
                            self._send_error_json("Bu cihaz oturumu bu sohbeti okuyamaz.", 403)
                            return
                    self._send_json(
                        backend.suggest_next_prompt(
                            cid,
                            project=str(body.get("project") or ""),
                            work_mode=str(body.get("work_mode") or "chat"),
                            language=str(body.get("language") or "tr"),
                        )
                    )
                    return

                if path.startswith("/api/chats/") and path.endswith("/send"):
                    cid = urllib.parse.unquote(path[len("/api/chats/") : -len("/send")])
                    if self._lan_allowed_projects() is not None:
                        ch_check = backend.memory.get_chat(cid, limit=1)
                        if not self._lan_project_ok(ch_check.get("project")) or (body.get("project") and not self._lan_project_ok(body.get("project"))):
                            self._send_error_json("Bu cihaz oturumu bu sohbetin projesine mesaj gönderemez.", 403)
                            return
                    self._send_json(backend.send_chat_message(cid, body))
                    return

                if path.startswith("/api/chats/") and path.endswith("/agent/resume"):
                    cid = urllib.parse.unquote(path[len("/api/chats/") : -len("/agent/resume")])
                    self._send_json(backend.resume_agent_message(cid, body))
                    return

                if path.startswith("/api/chats/") and path.endswith("/agent/answer"):
                    cid = urllib.parse.unquote(path[len("/api/chats/") : -len("/agent/answer")])
                    self._send_json(backend.answer_agent_question(cid, body))
                    return

                if path.startswith("/api/chats/") and path.endswith("/agent/close"):
                    cid = urllib.parse.unquote(path[len("/api/chats/") : -len("/agent/close")])
                    self._send_json(backend.close_paused_agent(cid, body))
                    return

                if path.startswith("/api/chats/") and path.endswith("/agent"):
                    cid = urllib.parse.unquote(path[len("/api/chats/") : -len("/agent")])
                    self._send_json(backend.run_agent_message(cid, body))
                    return

                if path.startswith("/api/chats/") and path.endswith("/pause"):
                    cid = urllib.parse.unquote(path[len("/api/chats/") : -len("/pause")])
                    if self._lan_allowed_projects() is not None:
                        ch_check = backend.memory.get_chat(cid, limit=1)
                        if not self._lan_project_ok(ch_check.get("project")):
                            self._send_error_json("Bu cihaz oturumu bu sohbetin projesini yönetemez.", 403)
                            return
                    self._send_json(backend.pause_chat_turn(cid))
                    return

                if path.startswith("/api/chats/") and path.endswith("/stop"):
                    cid = urllib.parse.unquote(path[len("/api/chats/") : -len("/stop")])
                    if self._lan_allowed_projects() is not None:
                        ch_check = backend.memory.get_chat(cid, limit=1)
                        if not self._lan_project_ok(ch_check.get("project")):
                            self._send_error_json("Bu cihaz oturumu bu sohbetin projesini yönetemez.", 403)
                            return
                    self._send_json(backend.stop_chat_turn(cid))
                    return

                if path.startswith("/api/chats/") and path.endswith("/fork"):
                    cid = urllib.parse.unquote(path[len("/api/chats/") : -len("/fork")])
                    if self._lan_allowed_projects() is not None:
                        ch_check = backend.memory.get_chat(cid, limit=1)
                        if not self._lan_project_ok(ch_check.get("project")):
                            self._send_error_json("Bu cihaz oturumu bu sohbeti dallandıramaz.", 403)
                            return
                    self._send_json(backend.fork_chat(cid, body))
                    return

                if path.startswith("/api/chats/") and path.endswith("/adopt-compare"):
                    cid = urllib.parse.unquote(path[len("/api/chats/") : -len("/adopt-compare")])
                    if self._lan_allowed_projects() is not None:
                        ch_check = backend.memory.get_chat(cid, limit=1)
                        if not self._lan_project_ok(ch_check.get("project")):
                            self._send_error_json("Bu cihaz oturumu bu sohbete karşılaştırma sonucu ekleyemez.", 403)
                            return
                    self._send_json(backend.adopt_compare_result(cid, body))
                    return

                if path.startswith("/api/chats/") and path.endswith("/move"):
                    cid = urllib.parse.unquote(path[len("/api/chats/") : -len("/move")])
                    if lan_mode:
                        self._send_error_json("Sohbet taşıma yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    dst_p = str(body.get("to_project") or body.get("project") or "").strip()
                    src_p = str(body.get("from_project") or "").strip() or None
                    self._send_json(backend.move_chat_to_project(cid, dst_p, from_project=src_p))
                    return

                if path.startswith("/api/chats/") and path.endswith("/update"):
                    cid = urllib.parse.unquote(path[len("/api/chats/") : -len("/update")])
                    if self._lan_allowed_projects() is not None:
                        ch_check = backend.memory.get_chat(cid, limit=1)
                        if not self._lan_project_ok(ch_check.get("project")):
                            self._send_error_json("Bu cihaz oturumu bu sohbetin projesini güncelleyemez.", 403)
                            return
                    self._send_json({"chat": backend.update_chat(cid, body)})
                    return

                if path == "/api/memory":
                    self._send_json({"memory": backend.add_memory(body)})
                    return

                if path.startswith("/api/memory/") and path.endswith("/update"):
                    mid = urllib.parse.unquote(path[len("/api/memory/") : -len("/update")])
                    self._send_json({"memory": backend.update_memory(mid, body)})
                    return

                if path == "/api/brain/notes":
                    self._send_json(backend.brain_create(body))
                    return

                if path.startswith("/api/brain/notes/") and path.endswith("/update"):
                    nid = urllib.parse.unquote(path[len("/api/brain/notes/") : -len("/update")])
                    self._send_json(backend.brain_update(nid, body))
                    return

                if path.startswith("/api/brain/notes/") and path.endswith("/feedback"):
                    nid = urllib.parse.unquote(path[len("/api/brain/notes/") : -len("/feedback")])
                    self._send_json(backend.brain_feedback(nid, body))
                    return

                if path == "/api/brain/harvest-chats":
                    proj = str(body.get("project") or "").strip()
                    all_proj = bool(body.get("all_projects", not proj))
                    try:
                        lim = int(body.get("limit") or 600)
                    except (TypeError, ValueError):
                        lim = 600
                    reset_cur = bool(body.get("reset_cursor", False))
                    self._send_json(
                        backend.brain_harvest_chats(
                            project=proj,
                            all_projects=all_proj,
                            limit=lim,
                            reset_cursor=reset_cur,
                        )
                    )
                    return

                if path == "/api/brain/sync":
                    proj = str(body.get("project") or "").strip()
                    self._send_json(backend.brain_sync(proj))
                    return

                if path == "/api/brain/distill":
                    cand = distill_candidate_from_text(
                        str(body.get("text") or ""),
                        fallback_title=str(body.get("fallback_title") or "Sohbet Özeti"),
                    )
                    self._send_json({"candidate": cand})
                    return

                if path == "/api/brain/import-memory":
                    proj = str(body.get("project") or "").strip()
                    self._send_json(backend.brain_import_from_memory(proj))
                    return

                if path == "/api/remote/enable":
                    if lan_mode:
                        self._send_error_json("Uzak erişim ayarı yalnızca bilgisayar ekranından değiştirilebilir.", 403)
                        return
                    if backend.remote_controller is None:
                        raise ValueError("Uzak erişim denetleyicisi başlatılmamış.")
                    st = backend.remote_controller.enable_with_default_policy(
                        port=int(body.get("port") or 0),
                        tls=(bool(body["tls"]) if "tls" in body and body["tls"] is not None else None),
                        insecure_http=bool(body.get("insecure_http", False)),
                        tls_cert=str(body.get("tls_cert") or "").strip() or None,
                        tls_key=str(body.get("tls_key") or "").strip() or None,
                    )
                    backend.sse.publish("remote_updated", {"enabled": st["enabled"], "port": st["port"], "scheme": st.get("scheme", "http")})
                    self._send_json({**st, "client_is_remote": False})
                    return

                if path == "/api/remote/disable":
                    if lan_mode:
                        self._send_error_json("Uzak erişim ayarı yalnızca bilgisayar ekranından değiştirilebilir.", 403)
                        return
                    if backend.remote_controller is None:
                        raise ValueError("Uzak erişim denetleyicisi başlatılmamış.")
                    st = (
                        backend.remote_controller.disable_lan()
                        if bool(body.get("lan_only", False))
                        else backend.remote_controller.disable()
                    )
                    backend.sse.publish(
                        "remote_updated",
                        {"enabled": st["enabled"], "tunnel_enabled": st.get("tunnel_enabled", False), "port": st["port"]},
                    )
                    self._send_json({**st, "client_is_remote": False})
                    return

                if path == "/api/remote/tunnel/enable":
                    if lan_mode:
                        self._send_error_json("Ev dışı tünel ayarı yalnızca bilgisayar ekranından değiştirilebilir.", 403)
                        return
                    if backend.remote_controller is None:
                        raise ValueError("Uzak erişim denetleyicisi başlatılmamış.")
                    st = backend.remote_controller.enable_tunnel(port=int(body.get("port") or 0))
                    backend.sse.publish(
                        "remote_updated",
                        {"enabled": st["enabled"], "tunnel_enabled": True, "port": st["port"]},
                    )
                    self._send_json({**st, "client_is_remote": False})
                    return

                if path == "/api/remote/tunnel/disable":
                    if lan_mode:
                        self._send_error_json("Ev dışı tünel ayarı yalnızca bilgisayar ekranından değiştirilebilir.", 403)
                        return
                    if backend.remote_controller is None:
                        raise ValueError("Uzak erişim denetleyicisi başlatılmamış.")
                    st = backend.remote_controller.disable_tunnel()
                    backend.sse.publish(
                        "remote_updated",
                        {"enabled": st["enabled"], "tunnel_enabled": False, "port": st["port"]},
                    )
                    self._send_json({**st, "client_is_remote": False})
                    return

                if path == "/api/remote/rotate":
                    if lan_mode:
                        self._send_error_json("Token yenileme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    if backend.remote_controller is None:
                        raise ValueError("Uzak erişim denetleyicisi başlatılmamış.")
                    st = backend.remote_controller.rotate_token()
                    backend.sse.publish("remote_updated", {"enabled": st["enabled"], "port": st["port"], "rotated": True})
                    self._send_json({**st, "client_is_remote": False})
                    return

                if path == "/api/remote/pair-code":
                    if lan_mode:
                        self._send_error_json("Eşleştirme kodu yalnızca bilgisayar ekranından üretilebilir.", 403)
                        return
                    if backend.remote_controller is None or not backend.remote_controller.active:
                        raise ValueError("Önce Telefon / Uzak Erişim modunu açın.")
                    backend.remote_controller.create_pairing_code(ttl_sec=int(body.get("ttl_sec") or 180))
                    st = backend.remote_controller.status()
                    self._send_json({**st, "client_is_remote": False})
                    return

                if path.startswith("/api/remote/sessions/") and path.endswith("/revoke"):
                    if lan_mode:
                        self._send_error_json("Cihaz oturumu kaldırma yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    if backend.remote_controller is None:
                        raise ValueError("Uzak erişim denetleyicisi başlatılmamış.")
                    sid = urllib.parse.unquote(path[len("/api/remote/sessions/") : -len("/revoke")])
                    revoked = backend.remote_controller.revoke_device_session(sid)
                    st = backend.remote_controller.status()
                    backend.sse.publish("remote_updated", {"enabled": st["enabled"], "revoked_session": sid})
                    self._send_json({"revoked": revoked, **st, "client_is_remote": False})
                    return

                if path == "/api/desktop/shortcut":
                    if lan_mode:
                        self._send_error_json("Masaüstü kısayolu yalnızca bilgisayardan oluşturulabilir.", 403)
                        return
                    self._send_json(backend.create_desktop_shortcut())
                    return

                if path == "/api/desktop/settings":
                    if lan_mode:
                        self._send_error_json("Masaüstü ayarları yalnızca bilgisayardan değiştirilebilir.", 403)
                        return
                    updated = backend.desktop_settings.update(body)
                    updated["tray_active"] = bool(
                        getattr(backend, "desktop_host", None)
                        and getattr(backend.desktop_host, "_tray", None)
                        and backend.desktop_host._tray.active
                    )
                    backend.sse.publish("desktop_settings_updated", updated)
                    self._send_json(updated)
                    return

                if path == "/api/desktop/notify":
                    if lan_mode:
                        self._send_error_json("Masaüstü bildirimleri yalnızca bilgisayardan tetiklenebilir.", 403)
                        return
                    host = getattr(backend, "desktop_host", None)
                    title = str(body.get("title") or "PolyOffice Studio")[:63]
                    msg = str(body.get("body") or body.get("message") or "")[:255]
                    if host is not None and hasattr(host, "notify"):
                        self._send_json(host.notify(title, msg))
                    else:
                        self._send_json({"ok": True, "shown": False})
                    return

                if path == "/api/desktop/quit":
                    if lan_mode:
                        self._send_error_json("Uygulamayı kapatma yalnızca bilgisayardan yapılabilir.", 403)
                        return
                    host = getattr(backend, "desktop_host", None)
                    if host is not None:
                        threading.Thread(target=host.request_quit, daemon=True, name="po-desktop-quit").start()
                    else:
                        backend.closed = True
                    self._send_json({"ok": True, "quitting": True})
                    return

                if path.startswith("/api/agent/approvals/") and path.endswith("/decide"):
                    if lan_mode:
                        self._send_error_json("Araç onay kararları güvenlik gereği yalnızca bilgisayar ekranından verilebilir.", 403)
                        return
                    aid = urllib.parse.unquote(path[len("/api/agent/approvals/") : -len("/decide")])
                    res = backend.approvals.decide(
                        aid,
                        approved=bool(body.get("approved", False)),
                        remember_for_run=bool(body.get("remember_for_run", False)),
                        reason=str(body.get("reason") or ""),
                    )
                    self._send_json(res)
                    return

                if path == "/api/agent/roots":
                    if lan_mode:
                        self._send_error_json("PC klasör izinleri güvenlik gereği yalnızca bilgisayar ekranından değiştirilebilir.", 403)
                        return
                    root_item = backend.pc_fs.add_root(
                        str(body.get("path") or ""),
                        label=str(body.get("label") or ""),
                        read_only=bool(body.get("read_only", True)),
                    )
                    backend.sse.publish("agent_fs_updated", {"root_id": root_item["id"]})
                    self._send_json({"root": root_item, "roots": backend.pc_fs.list_roots()})
                    return

                if path.startswith("/api/agent/roots/") and path.endswith("/update"):
                    if lan_mode:
                        self._send_error_json("PC klasör izinleri güvenlik gereği yalnızca bilgisayar ekranından değiştirilebilir.", 403)
                        return
                    rid = urllib.parse.unquote(path[len("/api/agent/roots/") : -len("/update")])
                    kwargs = {}
                    if "label" in body:
                        kwargs["label"] = str(body["label"])
                    if "read_only" in body:
                        kwargs["read_only"] = bool(body["read_only"])
                    root_item = backend.pc_fs.update_root(rid, **kwargs)
                    backend.sse.publish("agent_fs_updated", {"root_id": rid})
                    self._send_json({"root": root_item, "roots": backend.pc_fs.list_roots()})
                    return

                if path == "/api/agent/pick-folder":
                    if lan_mode:
                        self._send_error_json("Klasör seçici yalnızca bilgisayar ekranında açılabilir.", 403)
                        return
                    self._send_json(backend.pick_pc_folder_dialog())
                    return

                if path.startswith("/api/agent/backups/") and path.endswith("/undo"):
                    bid = urllib.parse.unquote(path[len("/api/agent/backups/") : -len("/undo")])
                    try:
                        undone = backend.pc_fs.undo_backup(
                            bid,
                            force=bool(body.get("force", False)),
                            save_copy=bool(body.get("save_copy", False)),
                        )
                    except UndoConflictError as c_exc:
                        self._send_json({"error": str(c_exc), "conflict": True, **c_exc.details}, 409)
                        return
                    backend.sse.publish("agent_fs_updated", {"undone": bid, "action": undone.get("action")})
                    self._send_json({"result": undone, "backups": backend.pc_fs.list_backups()})
                    return

                if path == "/api/automations":
                    if lan_mode:
                        self._send_error_json("Zamanlanmış otomasyon oluşturma yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    job = backend.scheduler.create_job(body)
                    self._send_json({"automation": job, "automations": backend.scheduler.list_jobs()})
                    return

                if path.startswith("/api/automations/") and path.endswith("/toggle"):
                    if lan_mode:
                        self._send_error_json("Otomasyon durumu yalnızca bilgisayar ekranından değiştirilebilir.", 403)
                        return
                    aid = urllib.parse.unquote(path[len("/api/automations/") : -len("/toggle")])
                    enabled_val = body.get("enabled") if "enabled" in body else None
                    job = backend.scheduler.toggle_job(aid, enabled_val)
                    self._send_json({"automation": job, "automations": backend.scheduler.list_jobs()})
                    return

                if path.startswith("/api/automations/") and path.endswith("/run"):
                    if lan_mode:
                        self._send_error_json("Otomasyon çalıştırma yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    aid = urllib.parse.unquote(path[len("/api/automations/") : -len("/run")])
                    async_flag = bool(body.get("async", False))
                    res_run = backend.scheduler.run_now(aid, async_run=async_flag)
                    self._send_json({"result": res_run, "automations": backend.scheduler.list_jobs()})
                    return

                if path == "/api/connectors":
                    if lan_mode:
                        self._send_error_json("Bağlayıcı ekleme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    conn = backend.connectors.create_connector(body)
                    self._send_json({"connector": conn, "connectors": backend.connectors.list_connectors()})
                    return

                if path.startswith("/api/connectors/") and path.endswith("/toggle"):
                    if lan_mode:
                        self._send_error_json("Bağlayıcı durumu yalnızca bilgisayar ekranından değiştirilebilir.", 403)
                        return
                    cid = urllib.parse.unquote(path[len("/api/connectors/") : -len("/toggle")])
                    enabled_val = body.get("enabled") if "enabled" in body else None
                    conn = backend.connectors.toggle_connector(cid, enabled=enabled_val)
                    self._send_json({"connector": conn, "connectors": backend.connectors.list_connectors()})
                    return

                if path.startswith("/api/connectors/") and path.endswith("/test"):
                    if lan_mode:
                        self._send_error_json("Bağlayıcı testi yalnızca bilgisayar ekranından çalıştırılabilir.", 403)
                        return
                    cid = urllib.parse.unquote(path[len("/api/connectors/") : -len("/test")])
                    raw_sim = json.dumps(body, ensure_ascii=False).encode("utf-8")
                    res_sim = backend.connectors.handle_inbound_webhook(cid, raw_sim, {}, bypass_signature_local_test=True)
                    self._send_json(res_sim)
                    return

                if path.startswith("/api/connectors/drafts/") and path.endswith("/decide"):
                    if lan_mode:
                        self._send_error_json("Taslak onayı yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    did = urllib.parse.unquote(path[len("/api/connectors/drafts/") : -len("/decide")])
                    dec = backend.connectors.decide_draft(did, approve=bool(body.get("approve", False)))
                    self._send_json({"draft": dec, "drafts": backend.connectors.list_drafts()})
                    return

                if path == "/api/plugins":
                    if lan_mode:
                        self._send_error_json("Eklenti ekleme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    pl = backend.plugins.create_plugin(body)
                    self._send_json({"plugin": pl, "plugins": backend.plugins.discover()})
                    return

                if path.startswith("/api/plugins/") and path.endswith("/toggle"):
                    if lan_mode:
                        self._send_error_json("Eklenti etkinleştirme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    pid = urllib.parse.unquote(path[len("/api/plugins/") : -len("/toggle")])
                    st_p = backend.plugins.set_enabled(pid, bool(body.get("enabled", True)))
                    self._send_json({"plugin": st_p, "plugins": backend.plugins.discover()})
                    return

                if path == "/api/git/action":
                    if lan_mode:
                        self._send_error_json("Git işlemleri güvenlik gereği yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    proj = str(body.get("project") or "Workspace").strip() or "Workspace"
                    from polyoffice.studio_git_ops import get_git_status, run_git_action
                    ws_dir = backend.workspace.root(proj)
                    res_g = run_git_action(ws_dir, body)
                    self._send_json({"result": res_g, "status": get_git_status(ws_dir)})
                    return

                if path == "/api/media/run":
                    if lan_mode:
                        self._send_error_json("Medya işleme yalnızca bilgisayar ekranından çalıştırılabilir.", 403)
                        return
                    proj = str(body.get("project") or "Workspace").strip() or "Workspace"
                    from polyoffice.media_tool import run_media_action
                    data_m = run_media_action(
                        backend.workspace.root(proj),
                        str(body.get("action") or "probe"),
                        body,
                    )
                    self._send_json(data_m, status=200 if data_m.get("ok") else 400)
                    return

                if path == "/api/voice/transcribe":
                    if lan_mode:
                        self._send_error_json("Yerel ses çözümleme yalnızca bilgisayar ekranından çalıştırılabilir.", 403)
                        return
                    import base64 as _b64
                    b64_data = str(body.get("audio_base64") or "").strip()
                    if "," in b64_data:
                        b64_data = b64_data.split(",", 1)[1]
                    try:
                        raw_audio = _b64.b64decode(b64_data) if b64_data else b""
                    except Exception as exc:
                        raise ValueError(f"Geçersiz ses verisi: {exc}") from exc
                    from polyoffice.voice_transcriber import transcribe_audio_bytes
                    res_v = transcribe_audio_bytes(
                        raw_audio,
                        filename=str(body.get("filename") or "voice.webm"),
                        lang=str(body.get("lang") or "tr"),
                    )
                    self._send_json(res_v)
                    return

                if path == "/api/secrets":
                    if lan_mode:
                        self._send_error_json("Gizli anahtar kaydetme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    rec_s = backend.secrets.set_secret(
                        str(body.get("name") or ""),
                        str(body.get("value") or ""),
                        description=str(body.get("description") or ""),
                    )
                    self._send_json({"secret": rec_s, "secrets": backend.secrets.list_names()})
                    return

                if path == "/api/capabilities/resolve":
                    from polyoffice.capability_resolver import resolve_capabilities_for_prompt
                    sec_names = {s["name"] for s in backend.secrets.list_names()} if not lan_mode else set()
                    suggs = resolve_capabilities_for_prompt(
                        str(body.get("prompt") or ""),
                        mcp_servers=backend.mcp.list_servers(),
                        plugins=backend.plugins.discover(),
                        connectors=backend.connectors.list_connectors(),
                        secret_names=sec_names,
                    )
                    self._send_json({"suggestions": suggs})
                    return

                if path == "/api/model-hub/models":
                    if lan_mode:
                        self._send_error_json("Yerel model ekleme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    m_rec = backend.model_hub.register_model(body)
                    self._send_json({"model": m_rec, **backend.model_hub.snapshot()})
                    return

                if path == "/api/model-hub/routing":
                    if lan_mode:
                        self._send_error_json("Model yönlendirme yalnızca bilgisayar ekranından değiştirilebilir.", 403)
                        return
                    rt = backend.model_hub.set_role_routing(
                        str(body.get("role") or ""),
                        str(body.get("model_entry_id") or ""),
                    )
                    self._send_json({"routing": rt, **backend.model_hub.snapshot()})
                    return

                if path.startswith("/api/model-hub/models/") and path.endswith("/activate"):
                    if lan_mode:
                        self._send_error_json("Yerel model etkinleştirme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    mid = urllib.parse.unquote(path[len("/api/model-hub/models/") : -len("/activate")])
                    act_res = backend.model_hub.activate_in_vault(mid, backend.vault)
                    backend.sse.publish("providers_updated", {"activated": act_res["account_id"]})
                    self._send_json({
                        "activated": act_res,
                        "model_pool": backend.serialize_model_pool(),
                        **backend.model_hub.snapshot(),
                    })
                    return

                if path == "/api/oauth/google/start":
                    if lan_mode:
                        self._send_error_json("Google OAuth girişi yalnızca bilgisayar ekranından başlatılabilir.", 403)
                        return
                    res_o = backend.google_oauth.start_flow(
                        client_id=str(body.get("client_id") or ""),
                        client_secret=str(body.get("client_secret") or ""),
                        credentials_json=str(body.get("credentials_json") or ""),
                        services=body.get("services") if isinstance(body.get("services"), list) else None,
                        open_browser=bool(body.get("open_browser", backend.enabled)),
                    )
                    self._send_json(res_o)
                    return

                if path == "/api/model-hub/pull":
                    if lan_mode:
                        self._send_error_json("Model indirme yalnızca bilgisayar ekranından başlatılabilir.", 403)
                        return
                    res_p = backend.model_hub.pull_ollama_model(str(body.get("model") or ""))
                    self._send_json(res_p, status=200 if res_p.get("ok") else 400)
                    return

                if path == "/api/creative/generate":
                    if lan_mode:
                        self._send_error_json("Görsel/video üretimi yalnızca bilgisayar ekranından çalıştırılabilir.", 403)
                        return
                    proj = str(body.get("project") or "Workspace").strip() or "Workspace"
                    ws_root = backend.workspace.root(proj)
                    kind_c = str(body.get("kind") or "image").strip().lower()
                    gem_key = backend.secrets.get_secret("GEMINI_API_KEY") or ""
                    oai_key = backend.secrets.get_secret("OPENAI_API_KEY") or ""
                    allow_paid = bool(body.get("allow_paid_api", False))
                    if kind_c == "video":
                        from polyoffice.video_gen_tool import generate_video_asset
                        res_c = generate_video_asset(
                            str(body.get("prompt") or ""),
                            ws_root,
                            provider=str(body.get("provider") or "auto"),
                            duration_sec=int(body.get("duration_sec") or 4),
                            aspect_ratio=str(body.get("aspect_ratio") or "16:9"),
                            gemini_api_key=gem_key,
                            allow_paid_api=allow_paid,
                        )
                    else:
                        from polyoffice.image_gen_tool import generate_image_asset
                        res_c = generate_image_asset(
                            str(body.get("prompt") or ""),
                            ws_root / "generated_images",
                            title=str(body.get("title") or ""),
                            style=str(body.get("style") or "photo"),
                            provider_preference=str(body.get("provider") or "auto"),
                            openai_api_key=oai_key,
                            gemini_api_key=gem_key,
                            comfyui_url=str(body.get("local_url") or ""),
                            allow_paid_api=allow_paid,
                        )
                        if res_c.get("ok") and res_c.get("path"):
                            try:
                                res_c["workspace_path"] = Path(res_c["path"]).resolve().relative_to(ws_root.resolve()).as_posix()
                            except ValueError as _po_exc:
                                _po_log.debug("creative relpath skipped: %s", _po_exc)
                    self._send_json(res_c, status=200 if res_c.get("ok") else 400)
                    return

                if path == "/api/mcp/servers":
                    if lan_mode:
                        self._send_error_json("MCP sunucu ekleme/izin değişikliği yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    raw_args = body.get("args")
                    if isinstance(raw_args, str):
                        import shlex as _shlex
                        parsed_args = _shlex.split(raw_args, posix=(os.name != "nt"))
                    elif isinstance(raw_args, list):
                        parsed_args = [str(x) for x in raw_args]
                    else:
                        parsed_args = []
                    env_refs = dict(body.get("env_secret_refs") or {}) if isinstance(body.get("env_secret_refs"), dict) else {}
                    inline_env = body.get("env_secrets") if isinstance(body.get("env_secrets"), dict) else {}
                    for ek, ev in inline_env.items():
                        k = str(ek or "").strip()
                        v = str(ev or "").strip()
                        if k and v:
                            backend.secrets.set_secret(k, v, description=f"MCP: {str(body.get('name') or '')[:40]}")
                            env_refs[k] = f"vault:{k}"
                    auth_ref = str(body.get("auth_secret_ref") or "").strip()
                    inline_auth = str(body.get("auth_token") or "").strip()
                    if inline_auth:
                        ak = auth_ref or f"MCP_HTTP_{re.sub(r'[^A-Za-z0-9]+', '_', str(body.get('name') or 'TOKEN')).strip('_').upper()[:32]}"
                        backend.secrets.set_secret(ak, inline_auth, description=f"MCP HTTP: {str(body.get('name') or '')[:40]}")
                        auth_ref = f"vault:{ak}"
                    srv = backend.mcp.add_server(
                        name=str(body.get("name") or "").strip(),
                        command=str(body.get("command") or "").strip(),
                        args=parsed_args,
                        read_only=bool(body.get("read_only", True)),
                        enabled=bool(body.get("enabled", True)),
                        description=str(body.get("description") or "").strip(),
                        transport=str(body.get("transport") or "stdio").strip(),
                        url=str(body.get("url") or "").strip(),
                        env_secret_refs=env_refs,
                        auth_secret_ref=auth_ref,
                    )
                    backend.sse.publish("mcp_updated", {"server_id": srv["id"]})
                    self._send_json({"server": srv, "servers": backend.mcp.list_servers()})
                    return

                if path.startswith("/api/mcp/servers/") and path.endswith("/update"):
                    if lan_mode:
                        self._send_error_json("MCP izinleri yalnızca bilgisayar ekranından değiştirilebilir.", 403)
                        return
                    sid = urllib.parse.unquote(path[len("/api/mcp/servers/") : -len("/update")])
                    changes = {}
                    for k in ("name", "command", "description", "read_only", "enabled"):
                        if k in body:
                            changes[k] = body[k]
                    if "args" in body:
                        ra = body["args"]
                        if isinstance(ra, str):
                            import shlex as _shlex
                            changes["args"] = _shlex.split(ra, posix=(os.name != "nt"))
                        elif isinstance(ra, list):
                            changes["args"] = [str(x) for x in ra]
                    if isinstance(body.get("env_secrets"), dict):
                        env_refs = {}
                        for ek, sv in body["env_secrets"].items():
                            eks = str(ek or "").strip()
                            svs = str(sv or "").strip()
                            if eks and svs:
                                backend.secrets.set_secret(eks, svs, description=f"MCP: {sid}")
                                env_refs[eks] = eks
                        if env_refs:
                            changes["env_secret_refs"] = env_refs
                    srv = backend.mcp.update_server(sid, **changes)
                    backend.sse.publish("mcp_updated", {"server_id": sid})
                    self._send_json({"server": srv, "servers": backend.mcp.list_servers()})
                    return

                if path.startswith("/api/mcp/servers/") and path.endswith("/discover"):
                    sid = urllib.parse.unquote(path[len("/api/mcp/servers/") : -len("/discover")])
                    srv = backend.mcp.discover_tools(sid)
                    backend.sse.publish("mcp_updated", {"server_id": sid})
                    self._send_json({"server": srv, "servers": backend.mcp.list_servers()})
                    return

                self._send_error_json("Bilinmeyen uç nokta.", 404)
            except LookupError as exc:
                self._send_error_json(str(exc), 404)
            except Exception as exc:
                self._send_error_json(str(exc), 400)

        def do_DELETE(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            if self._lan_rate_limited():
                self._send_error_json("Çok fazla hatalı erişim denemesi; lütfen biraz sonra tekrar deneyin.", 429)
                return
            if not self._origin_ok(for_mutation=True) or not self._authorized(query):
                if self._lan_rate_limited():
                    self._send_error_json("Çok fazla hatalı erişim denemesi; IP geçici olarak engellendi.", 429)
                    return
                self._send_error_json("Yetkisiz erişim.", 401)
                return

            if lan_mode and not _is_lan_route_allowed("DELETE", path):
                self._send_error_json(
                    "Silme işlemleri güvenlik gereği telefon/LAN oturumuna kapalıdır; yalnızca masaüstü ekranından yapılabilir.",
                    403,
                )
                return

            try:
                if path.startswith("/api/providers/accounts/"):
                    acc_id = urllib.parse.unquote(path[len("/api/providers/accounts/"):])
                    if acc_id == "mock-local":
                        raise ValueError("Yerleşik Mock hesabı silinemez.")
                    old_profile_dir = ""
                    try:
                        old_acc = backend.vault.get_account(acc_id)
                        old_profile_dir = str(getattr(old_acc, "profile_dir", "") or "").strip()
                    except Exception:
                        old_profile_dir = ""
                    backend.vault.delete_account(acc_id)
                    if old_profile_dir:
                        try:
                            prof_root = (backend.base_dir / "cli_profiles").resolve()
                            p_del = Path(old_profile_dir).resolve()
                            if p_del != prof_root and prof_root in p_del.parents and p_del.is_dir():
                                shutil.rmtree(p_del, ignore_errors=True)
                        except OSError:
                            pass
                    with backend._lock:
                        backend.model_cache.pop(acc_id, None)
                        backend.model_sync_meta.pop(acc_id, None)
                        backend.health_cache.pop(acc_id, None)
                    backend._save_live_model_cache()
                    backend.sse.publish("providers_updated", {"deleted": acc_id})
                    self._send_json(
                        {
                            "deleted": acc_id,
                            "accounts": [backend.serialize_account(a) for a in backend.all_accounts()],
                            "model_pool": backend.serialize_model_pool(),
                        }
                    )
                    return
                if path.startswith("/api/chats/"):
                    cid = urllib.parse.unquote(path[len("/api/chats/"):])
                    proj = (query.get("project") or [None])[0]
                    self._send_json(backend.delete_chat(cid, proj))
                    return
                if path.startswith("/api/memory/"):
                    mid = urllib.parse.unquote(path[len("/api/memory/"):])
                    proj = (query.get("project") or [None])[0]
                    self._send_json(backend.delete_memory(mid, proj))
                    return
                if path.startswith("/api/brain/notes/"):
                    nid = urllib.parse.unquote(path[len("/api/brain/notes/"):])
                    self._send_json(backend.brain_delete(nid))
                    return
                if path.startswith("/api/agent/roots/"):
                    if lan_mode:
                        self._send_error_json("PC klasör izinleri güvenlik gereği yalnızca bilgisayar ekranından değiştirilebilir.", 403)
                        return
                    rid = urllib.parse.unquote(path[len("/api/agent/roots/"):])
                    ok = backend.pc_fs.remove_root(rid)
                    if not ok:
                        raise LookupError("İzinli klasör bulunamadı.")
                    backend.sse.publish("agent_fs_updated", {"removed": rid})
                    self._send_json({"deleted": rid, "roots": backend.pc_fs.list_roots()})
                    return
                if path.startswith("/api/automations/"):
                    if lan_mode:
                        self._send_error_json("Otomasyon silme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    aid = urllib.parse.unquote(path[len("/api/automations/"):])
                    backend.scheduler.delete_job(aid)
                    self._send_json({"deleted": aid, "automations": backend.scheduler.list_jobs()})
                    return
                if path.startswith("/api/connectors/"):
                    if lan_mode:
                        self._send_error_json("Bağlayıcı silme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    cid = urllib.parse.unquote(path[len("/api/connectors/"):])
                    backend.connectors.delete_connector(cid)
                    self._send_json({"deleted": cid, "connectors": backend.connectors.list_connectors()})
                    return
                if path.startswith("/api/plugins/"):
                    if lan_mode:
                        self._send_error_json("Eklenti silme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    pid = urllib.parse.unquote(path[len("/api/plugins/"):])
                    removed = backend.plugins.delete_plugin(pid)
                    self._send_json({"deleted": removed, "plugins": backend.plugins.discover()})
                    return
                if path.startswith("/api/secrets/"):
                    if lan_mode:
                        self._send_error_json("Gizli anahtar silme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    sname = urllib.parse.unquote(path[len("/api/secrets/"):])
                    if not backend.secrets.delete_secret(sname):
                        raise LookupError("Gizli anahtar bulunamadı.")
                    self._send_json({"deleted": sname, "secrets": backend.secrets.list_names()})
                    return
                if path == "/api/creative/gallery":
                    if lan_mode:
                        self._send_error_json("Galeri silme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    proj = (query.get("project") or ["Workspace"])[0] or "Workspace"
                    rel = (query.get("path") or [""])[0]
                    from polyoffice.video_gen_tool import delete_gallery_item, list_generated_gallery
                    delete_gallery_item(backend.workspace.root(proj), rel)
                    self._send_json({"deleted": rel, "items": list_generated_gallery(backend.workspace.root(proj))})
                    return
                if path.startswith("/api/model-hub/models/"):
                    if lan_mode:
                        self._send_error_json("Özel model silme yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    mid = urllib.parse.unquote(path[len("/api/model-hub/models/"):])
                    removed_m = backend.model_hub.delete_model(mid)
                    self._send_json({"deleted": removed_m, **backend.model_hub.snapshot()})
                    return
                if path.startswith("/api/mcp/servers/"):
                    if lan_mode:
                        self._send_error_json("MCP sunucusu silme işlemi yalnızca bilgisayar ekranından yapılabilir.", 403)
                        return
                    sid = urllib.parse.unquote(path[len("/api/mcp/servers/"):])
                    ok = backend.mcp.remove_server(sid)
                    if not ok:
                        raise LookupError("MCP sunucusu bulunamadı.")
                    backend.sse.publish("mcp_updated", {"removed": sid})
                    self._send_json({"deleted": sid, "servers": backend.mcp.list_servers()})
                    return
                self._send_error_json("Bilinmeyen uç nokta.", 404)
            except LookupError as exc:
                self._send_error_json(str(exc), 404)
            except Exception as exc:
                self._send_error_json(str(exc), 400)

    return StudioHandler


