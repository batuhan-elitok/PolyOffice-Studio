"""Guided Local Loopback Google OAuth 2.0 Helper for PolyOffice Studio (zero pip deps).

Lets the user connect Gmail / Google Drive / Google Calendar MCP servers in 3 clicks
using their own Google Cloud Desktop OAuth Client ID/Secret (or credentials.json),
catching the official loopback callback on 127.0.0.1:<ephemeral_port> with CSRF state
verification and saving the refresh token encrypted in the Windows DPAPI NamedSecretVault.
"""

from __future__ import annotations

import json
import logging as _po_logging
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

_po_log = _po_logging.getLogger(__name__)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE_MAP: dict[str, str] = {
    "gmail": "https://www.googleapis.com/auth/gmail.readonly",
    "gdrive": "https://www.googleapis.com/auth/drive.readonly",
    "gcalendar": "https://www.googleapis.com/auth/calendar.readonly",
}


class GoogleOAuthWizard:
    """Thread-safe loopback OAuth 2.0 flow manager backed by NamedSecretVault."""

    def __init__(self, secret_vault) -> None:
        self._secrets = secret_vault
        self._lock = threading.RLock()
        self._status: dict[str, Any] = {
            "state": "idle",
            "message": "",
            "services": [],
            "updated_at": 0,
        }
        self._active_srv: HTTPServer | None = None

    def status(self) -> dict[str, Any]:
        names = {s["name"] for s in self._secrets.list_names()}
        with self._lock:
            st = dict(self._status)
        st["has_client"] = "GOOGLE_OAUTH_CLIENT_ID" in names and "GOOGLE_OAUTH_CLIENT_SECRET" in names
        st["has_refresh_token"] = "GOOGLE_OAUTH_REFRESH_TOKEN" in names
        st["has_gdrive_creds"] = "GDRIVE_CREDENTIALS_PATH" in names
        return st

    def parse_credentials_json(self, raw_json: str) -> tuple[str, str]:
        data = json.loads(raw_json)
        if not isinstance(data, dict):
            raise ValueError("credentials.json geçerli bir JSON nesnesi olmalıdır.")
        node = data.get("installed") or data.get("web") or data
        cid = str(node.get("client_id") or "").strip()
        csec = str(node.get("client_secret") or "").strip()
        if not cid or not csec:
            raise ValueError("JSON içinde `client_id` ve `client_secret` bulunamadı.")
        return cid, csec

    def start_flow(
        self,
        *,
        client_id: str = "",
        client_secret: str = "",
        credentials_json: str = "",
        services: list[str] | None = None,
        open_browser: bool = True,
        timeout_sec: int = 180,
    ) -> dict[str, Any]:
        cid = str(client_id or "").strip()
        csec = str(client_secret or "").strip()
        if credentials_json.strip():
            cid, csec = self.parse_credentials_json(credentials_json)
        if not cid:
            cid = self._secrets.get_secret("GOOGLE_OAUTH_CLIENT_ID") or ""
        if not csec:
            csec = self._secrets.get_secret("GOOGLE_OAUTH_CLIENT_SECRET") or ""
        if not cid or not csec:
            raise ValueError("Google Cloud Desktop OAuth `client_id` ve `client_secret` (veya credentials.json) gerekli.")

        self._secrets.set_secret("GOOGLE_OAUTH_CLIENT_ID", cid, description="Google OAuth Client ID")
        self._secrets.set_secret("GOOGLE_OAUTH_CLIENT_SECRET", csec, description="Google OAuth Client Secret")

        picked = [s for s in (services or ["gmail", "gdrive", "gcalendar"]) if s in SCOPE_MAP]
        if not picked:
            picked = ["gmail", "gdrive", "gcalendar"]
        scope_str = " ".join(SCOPE_MAP[s] for s in picked)
        csrf_state = secrets.token_urlsafe(24)

        self._stop_active_server()
        wizard = self

        class _CbHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):  # noqa: D401
                return

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path != "/oauth2callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                got_state = (qs.get("state") or [""])[0]
                code = (qs.get("code") or [""])[0]
                err = (qs.get("error") or [""])[0]
                if err or not code or not secrets.compare_digest(got_state, csrf_state):
                    msg = f"Google OAuth iptal edildi veya geçersiz state ({err or 'state_mismatch'})."
                    wizard._set_status("error", msg, picked)
                    self._reply_html("<h3>Bağlantı başarısız</h3><p>Bu sekmeyi kapatıp PolyOffice'e dönebilirsin.</p>")
                    threading.Thread(target=wizard._stop_active_server, daemon=True).start()
                    return
                try:
                    wizard._exchange_code(cid, csec, code, redirect_uri, picked)
                    self._reply_html("<h3>✓ Google hesabın PolyOffice DPAPI kasasına bağlandı</h3><p>Bu sekmeyi kapatabilirsin.</p>")
                except Exception as exc:
                    wizard._set_status("error", f"Token değişimi başarısız: {exc}", picked)
                    self._reply_html("<h3>Token alınamadı</h3><p>Lütfen PolyOffice ekranındaki hatayı kontrol et.</p>")
                finally:
                    threading.Thread(target=wizard._stop_active_server, daemon=True).start()

            def _reply_html(self, body: str) -> None:
                raw = f"<!doctype html><meta charset='utf-8'><body style='font-family:Segoe UI,sans-serif;background:#0f172a;color:#f8fafc;padding:32px'>{body}</body>".encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = HTTPServer(("127.0.0.1", 0), _CbHandler)
        srv.timeout = 1.0
        port = srv.server_address[1]
        redirect_uri = f"http://127.0.0.1:{port}/oauth2callback"
        params = urllib.parse.urlencode({
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": scope_str,
            "access_type": "offline",
            "prompt": "consent",
            "state": csrf_state,
        })
        auth_url = f"{GOOGLE_AUTH_URL}?{params}"

        with self._lock:
            self._active_srv = srv
            self._status = {
                "state": "waiting_browser",
                "message": "Tarayıcıda Google izin onayı bekleniyor…",
                "services": picked,
                "redirect_uri": redirect_uri,
                "updated_at": int(time.time()),
            }

        def _serve_until_done() -> None:
            deadline = time.time() + max(15, min(300, int(timeout_sec)))
            try:
                while time.time() < deadline:
                    with self._lock:
                        if self._active_srv is not srv:
                            return
                    srv.handle_request()
            except OSError:
                return
            finally:
                self._stop_active_server()
                with self._lock:
                    if self._status.get("state") == "waiting_browser":
                        self._status["state"] = "timeout"
                        self._status["message"] = "OAuth onayı zaman aşımına uğradı; tekrar deneyebilirsin."
                        self._status["updated_at"] = int(time.time())

        threading.Thread(target=_serve_until_done, name="po-google-oauth", daemon=True).start()
        if open_browser:
            try:
                webbrowser.open(auth_url)
            except Exception as exc:
                _po_log.debug("google oauth browser open failed: %s", exc)
        return {
            "ok": True,
            "auth_url": auth_url,
            "redirect_uri": redirect_uri,
            "services": picked,
            "status": self.status(),
        }

    def _exchange_code(self, cid: str, csec: str, code: str, redirect_uri: str, services: list[str]) -> None:
        form = urllib.parse.urlencode({
            "client_id": cid,
            "client_secret": csec,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }).encode("utf-8")
        req = urllib.request.Request(
            GOOGLE_TOKEN_URL,
            data=form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read(131072).decode("utf-8", errors="replace"))
        rtok = str(data.get("refresh_token") or "").strip()
        atok = str(data.get("access_token") or "").strip()
        if rtok:
            self._secrets.set_secret("GOOGLE_OAUTH_REFRESH_TOKEN", rtok, description="Google OAuth Refresh Token")
        if atok:
            self._secrets.set_secret("GOOGLE_OAUTH_ACCESS_TOKEN", atok, description="Google OAuth Access Token")
        if not rtok and not atok:
            raise ValueError("Google token yanıtı boş döndü.")
        self._set_status("connected", "Google OAuth token DPAPI kasasına şifreli kaydedildi.", services)

    def _set_status(self, state: str, message: str, services: list[str]) -> None:
        with self._lock:
            self._status = {
                "state": state,
                "message": message,
                "services": list(services),
                "updated_at": int(time.time()),
            }

    def _stop_active_server(self) -> None:
        with self._lock:
            srv = self._active_srv
            self._active_srv = None
        if srv is not None:
            try:
                srv.server_close()
            except OSError as exc:
                _po_log.debug("google oauth server close ignored: %s", exc)
