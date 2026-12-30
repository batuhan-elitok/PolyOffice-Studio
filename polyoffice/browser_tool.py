"""Headless background browser verification via Chrome/Edge DevTools Protocol (CDP).

Zero external pip dependencies: uses system Microsoft Edge or Google Chrome in
``--headless=new`` mode with a compact RFC 6455 WebSocket client over loopback.
Never touches the user's open browser, mouse, or keyboard.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import logging as _po_logging
import os
import secrets
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .desktop_launcher import _find_chromium_app_browser as find_chromium_browser

_po_log = _po_logging.getLogger(__name__)

MAX_BROWSER_ACTIONS = 15
DEFAULT_BROWSER_TIMEOUT_SEC = 25.0
MAX_BROWSER_TIMEOUT_SEC = 60.0
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def validate_browser_url(url: str, *, allow_private_lan: bool = False) -> tuple[bool, str]:
    """Allow loopback dev servers and public HTTP(S) URLs; block file://, metadata, SSRF."""
    raw = str(url or "").strip()
    if not raw or len(raw) > 2048:
        return False, "Geçersiz veya çok uzun URL."
    parsed = urllib.parse.urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, f"İzin verilmeyen protokol: {scheme or 'yok'} (yalnız http/https)."
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "URL içinde geçerli alan adı/IP bulunamadı."
    if host in ("localhost", "127.0.0.1", "::1"):
        return True, ""

    # Block cloud metadata / link-local / private IPs unless explicitly enabled
    def _ip_blocked(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
        if ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_reserved or ip_obj.is_unspecified:
            return f"Yasaklı iç/metadata IP adresi: {ip_obj}"
        if ip_obj.is_loopback:
            return ""
        if ip_obj.is_private and not allow_private_lan:
            return f"Özel LAN IP adresine tarayıcı erişimi kapalı: {ip_obj}"
        return ""

    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        reason = _ip_blocked(ip)
        if reason:
            return False, reason
        return True, ""
    except ValueError:
        pass

    if host.endswith(".local") or host.endswith(".internal"):
        if not allow_private_lan:
            return False, f"İç ağ alan adına tarayıcı erişimi kapalı: {host}"

    # DNS check to stop DNS rebinding to metadata/loopback/private hosts
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if scheme == "https" else 80), type=socket.SOCK_STREAM)
        for info in infos:
            addr = info[4][0]
            try:
                ip = ipaddress.ip_address(addr)
                if ip.is_loopback:
                    return False, f"Alan adı loopback adresine çözülüyor ({addr})."
                reason = _ip_blocked(ip)
                if reason:
                    return False, reason
            except ValueError:
                continue
    except OSError as _po_exc:
        _po_log.debug("browser DNS precheck skipped for %s: %s", host, _po_exc)

    return True, ""


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _CdpClient:
    """Minimal pure-stdlib RFC 6455 WebSocket client for loopback Chrome DevTools Protocol."""

    def __init__(self, ws_url: str, timeout: float = 15.0) -> None:
        parsed = urllib.parse.urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query

        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)
        self._buf = bytearray()
        self._next_id = 1
        self.events: list[dict[str, Any]] = []

        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        self._sock.sendall(req)

        # Read HTTP 101 handshake response
        while b"\r\n\r\n" not in self._buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionError("CDP WebSocket el sıkışması kapandı.")
            self._buf.extend(chunk)
        sep = self._buf.index(b"\r\n\r\n")
        hdr = bytes(self._buf[:sep]).decode("latin-1", errors="replace")
        del self._buf[: sep + 4]
        if " 101 " not in hdr.splitlines()[0]:
            raise ConnectionError(f"CDP WebSocket 101 dönmedi: {hdr.splitlines()[0]}")
        expected_accept = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
        if expected_accept not in hdr:
            raise ConnectionError("CDP WebSocket accept başlığı doğrulanamadı.")

    def close(self) -> None:
        try:
            self._sock.close()
        except Exception as _po_exc:
            _po_log.debug("ignored cdp close: %s", _po_exc)

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self._sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise ConnectionError("CDP WebSocket bağlantısı kesildi.")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _send_frame(self, payload: bytes, opcode: int = 0x1) -> None:
        mask = secrets.token_bytes(4)
        length = len(payload)
        header = bytearray([0x80 | opcode])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _recv_message(self, timeout: float) -> str | None:
        self._sock.settimeout(timeout)
        fragments: list[bytes] = []
        while True:
            hdr = self._read_exact(2)
            fin = bool(hdr[0] & 0x80)
            opcode = hdr[0] & 0x0F
            masked = bool(hdr[1] & 0x80)
            length = hdr[1] & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            mask_key = self._read_exact(4) if masked else b""
            data = self._read_exact(length) if length else b""
            if masked and mask_key:
                data = bytes(b ^ mask_key[i & 3] for i, b in enumerate(data))
            if opcode == 0x8:  # close
                return None
            if opcode == 0x9:  # ping -> pong
                self._send_frame(data, opcode=0xA)
                continue
            if opcode == 0xA:  # pong
                continue
            fragments.append(data)
            if fin:
                return b"".join(fragments).decode("utf-8", errors="replace")

    def call(self, method: str, params: dict | None = None, *, timeout: float = 12.0) -> dict:
        cid = self._next_id
        self._next_id += 1
        msg = json.dumps({"id": cid, "method": method, "params": params or {}}, ensure_ascii=False).encode("utf-8")
        self._send_frame(msg, opcode=0x1)
        deadline = time.monotonic() + timeout
        while True:
            rem = max(0.2, deadline - time.monotonic())
            raw = self._recv_message(rem)
            if raw is None:
                raise ConnectionError("CDP oturumu kapandı.")
            obj = json.loads(raw)
            if obj.get("id") == cid:
                if "error" in obj:
                    raise RuntimeError(f"CDP {method} hatası: {obj['error']}")
                return obj.get("result") or {}
            if "method" in obj:
                self.events.append(obj)
            if time.monotonic() >= deadline:
                raise TimeoutError(f"CDP {method} zaman aşımına uğradı.")

    def drain_events(self, duration_sec: float = 0.3) -> None:
        deadline = time.monotonic() + max(0.05, duration_sec)
        while time.monotonic() < deadline:
            rem = max(0.05, deadline - time.monotonic())
            try:
                raw = self._recv_message(rem)
                if raw is None:
                    break
                obj = json.loads(raw)
                if "method" in obj:
                    self.events.append(obj)
            except socket.timeout:
                break
            except Exception as _po_exc:
                _po_log.debug("cdp drain stopped: %s", _po_exc)
                break


def _wait_for_cdp_ws(port: int, timeout: float = 12.0) -> str:
    deadline = time.monotonic() + timeout
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    last_err = ""
    while time.monotonic() < deadline:
        try:
            with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=1.5) as resp:
                targets = json.loads(resp.read().decode("utf-8", errors="replace"))
            for t in targets:
                if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                    return str(t["webSocketDebuggerUrl"])
        except Exception as exc:
            last_err = str(exc)
        time.sleep(0.15)
    raise TimeoutError(f"Headless tarayıcı CDP bağlantı noktasına ulaşamadı ({last_err}).")


def run_browser_verify(
    url: str,
    *,
    actions: list[dict] | None = None,
    viewport_width: int = 1280,
    viewport_height: int = 800,
    wait_ms: int = 600,
    capture_screenshot: bool = True,
    screenshot_path: Path | None = None,
    timeout_sec: float = DEFAULT_BROWSER_TIMEOUT_SEC,
    allow_private_lan: bool = False,
) -> dict[str, Any]:
    """Open URL in an isolated headless Chrome/Edge instance, run actions, inspect DOM/console/network, and capture PNG."""
    ok_url, reason = validate_browser_url(url, allow_private_lan=allow_private_lan)
    if not ok_url:
        return {"ok": False, "error": reason, "url": url}

    browser = find_chromium_browser()
    if not browser:
        return {
            "ok": False,
            "error": "Sistemde headless çalıştırılabilecek Chrome veya Microsoft Edge bulunamadı.",
            "url": url,
        }

    vw = max(320, min(2560, int(viewport_width or 1280)))
    vh = max(320, min(1600, int(viewport_height or 800)))
    settle_ms = max(0, min(5000, int(wait_ms or 600)))
    budget = max(5.0, min(MAX_BROWSER_TIMEOUT_SEC, float(timeout_sec or DEFAULT_BROWSER_TIMEOUT_SEC)))
    safe_actions = list(actions or [])[:MAX_BROWSER_ACTIONS]

    port = _pick_free_port()
    profile_dir = tempfile.mkdtemp(prefix="po_headless_")
    proc: subprocess.Popen | None = None
    cdp: _CdpClient | None = None
    t0 = time.perf_counter()

    cmd = [
        browser,
        "--headless=new",
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-gpu",
        "--disable-background-networking",
        "--disable-sync",
        "--mute-audio",
        f"--window-size={vw},{vh}",
        "about:blank",
    ]
    from polyoffice.providers.process_guard import silent_windows_popen_kwargs
    kwargs: dict[str, Any] = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "stdin": subprocess.DEVNULL,
        **silent_windows_popen_kwargs(),
    }

    try:
        proc = subprocess.Popen(cmd, **kwargs)
        ws_url = _wait_for_cdp_ws(port, timeout=min(12.0, budget))
        cdp = _CdpClient(ws_url, timeout=min(15.0, budget))

        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        cdp.call("Log.enable")
        cdp.call("Network.enable")
        cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": vw, "height": vh, "deviceScaleFactor": 1, "mobile": vw <= 480},
        )

        cdp.call("Page.navigate", {"url": url}, timeout=min(15.0, budget))
        # Wait briefly for loadEventFired or settle
        load_deadline = time.monotonic() + min(10.0, budget * 0.5)
        while time.monotonic() < load_deadline:
            cdp.drain_events(0.15)
            if any(ev.get("method") == "Page.loadEventFired" for ev in cdp.events):
                break
        if settle_ms > 0:
            cdp.drain_events(settle_ms / 1000.0)

        action_results: list[dict[str, Any]] = []
        for idx, act in enumerate(safe_actions):
            if not isinstance(act, dict):
                continue
            kind = str(act.get("type") or act.get("action") or "").strip().lower()
            sel = str(act.get("selector") or "").strip()
            val = str(act.get("value") or act.get("text") or "")
            if kind == "click" and sel:
                expr = (
                    f"(() => {{ const el = document.querySelector({json.dumps(sel)}); "
                    "if (!el) return {ok:false, error:'selector_not_found'}; "
                    "el.scrollIntoView({block:'center'}); el.click(); "
                    "return {ok:true, tag:el.tagName, text:(el.innerText||'').slice(0,80)}; })()"
                )
                r = cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
                action_results.append({"step": idx + 1, "action": "click", "selector": sel, "result": (r.get("result") or {}).get("value")})
                cdp.drain_events(0.25)
            elif kind == "fill" and sel:
                expr = (
                    f"(() => {{ const el = document.querySelector({json.dumps(sel)}); "
                    "if (!el) return {ok:false, error:'selector_not_found'}; "
                    f"el.focus(); el.value = {json.dumps(val)}; "
                    "el.dispatchEvent(new Event('input', {bubbles:true})); "
                    "el.dispatchEvent(new Event('change', {bubbles:true})); "
                    "return {ok:true, len:el.value.length}; })()"
                )
                r = cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
                action_results.append({"step": idx + 1, "action": "fill", "selector": sel, "result": (r.get("result") or {}).get("value")})
                cdp.drain_events(0.15)
            elif kind == "wait":
                ms = max(50, min(3000, int(act.get("ms") or 300)))
                cdp.drain_events(ms / 1000.0)
                action_results.append({"step": idx + 1, "action": "wait", "ms": ms, "result": {"ok": True}})
            elif kind == "scroll":
                y = int(act.get("y") or 400)
                cdp.call("Runtime.evaluate", {"expression": f"window.scrollTo(0, {y}); true", "returnByValue": True})
                cdp.drain_events(0.15)
                action_results.append({"step": idx + 1, "action": "scroll", "y": y, "result": {"ok": True}})
            elif kind == "eval" and (act.get("expression") or act.get("js") or act.get("code")):
                expr_code = str(act.get("expression") or act.get("js") or act.get("code"))[:2000]
                r = cdp.call(
                    "Runtime.evaluate",
                    {"expression": expr_code, "returnByValue": True},
                )
                action_results.append({"step": idx + 1, "action": "eval", "result": (r.get("result") or {}).get("value")})

        # Comprehensive DOM, layout overflow, broken images & media inspection
        inspect_js = """(() => {
            const docEl = document.documentElement;
            const body = document.body;
            const overflowX = Math.max(0, (docEl ? docEl.scrollWidth : 0) - window.innerWidth);
            const imgs = Array.from(document.querySelectorAll('img'));
            const brokenImages = imgs.filter(i => i.complete && i.naturalWidth === 0).map(i => i.src || i.alt || '(img)').slice(0, 12);
            const media = Array.from(document.querySelectorAll('audio, video')).map(m => ({
                tag: m.tagName.toLowerCase(),
                src: (m.currentSrc || m.src || '').slice(0, 140),
                readyState: m.readyState,
                hasError: Boolean(m.error),
                muted: Boolean(m.muted),
            })).slice(0, 12);
            const text = (body ? body.innerText : '').replace(/\\s+/g, ' ').trim().slice(0, 1200);
            return {
                title: document.title || '',
                final_url: window.location.href,
                viewport: { width: window.innerWidth, height: window.innerHeight },
                overflow_x_px: overflowX,
                image_count: imgs.length,
                broken_images: brokenImages,
                media_elements: media,
                visible_text: text,
            };
        })()"""
        dom_res = cdp.call("Runtime.evaluate", {"expression": inspect_js, "returnByValue": True})
        dom_info = (dom_res.get("result") or {}).get("value") or {}

        # Extract console errors, uncaught exceptions & HTTP 4xx/5xx failures from collected CDP events
        console_errors: list[str] = []
        page_errors: list[str] = []
        network_errors: list[dict[str, Any]] = []
        for ev in cdp.events:
            m = ev.get("method")
            p = ev.get("params") or {}
            if m == "Runtime.consoleAPICalled" and p.get("type") in ("error", "assert"):
                parts = [str(a.get("value") if a.get("value") is not None else a.get("description") or "") for a in (p.get("args") or [])]
                msg = " ".join(x for x in parts if x).strip()
                if msg:
                    console_errors.append(msg[:300])
            elif m == "Log.entryAdded":
                entry = p.get("entry") or {}
                if entry.get("level") == "error":
                    console_errors.append(str(entry.get("text") or "log error")[:300])
            elif m == "Runtime.exceptionThrown":
                det = p.get("exceptionDetails") or {}
                exc_obj = det.get("exception") or {}
                msg = exc_obj.get("description") or det.get("text") or "Uncaught exception"
                page_errors.append(str(msg)[:300])
            elif m == "Network.responseReceived":
                resp = p.get("response") or {}
                status = int(resp.get("status") or 0)
                if status >= 400:
                    network_errors.append({"status": status, "url": str(resp.get("url") or "")[:200]})
            elif m == "Network.loadingFailed":
                err_txt = str(p.get("errorText") or "loading_failed")
                if "ERR_ABORTED" not in err_txt:
                    network_errors.append({"status": 0, "error": err_txt[:120]})

        screenshot_saved = ""
        screenshot_bytes = 0
        if capture_screenshot:
            shot = cdp.call("Page.captureScreenshot", {"format": "png"})
            b64 = shot.get("data") or ""
            if b64:
                raw_png = base64.b64decode(b64)
                screenshot_bytes = len(raw_png)
                if screenshot_path is not None:
                    screenshot_path.parent.mkdir(parents=True, exist_ok=True)
                    screenshot_path.write_bytes(raw_png)
                    screenshot_saved = str(screenshot_path)

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return {
            "ok": True,
            "url": url,
            "final_url": dom_info.get("final_url") or url,
            "title": dom_info.get("title") or "",
            "viewport": dom_info.get("viewport") or {"width": vw, "height": vh},
            "overflow_x_px": int(dom_info.get("overflow_x_px") or 0),
            "image_count": int(dom_info.get("image_count") or 0),
            "broken_images": dom_info.get("broken_images") or [],
            "media_elements": dom_info.get("media_elements") or [],
            "visible_text": dom_info.get("visible_text") or "",
            "actions": action_results,
            "console_errors": console_errors[:25],
            "page_errors": page_errors[:25],
            "network_errors": network_errors[:25],
            "screenshot_path": screenshot_saved,
            "screenshot_bytes": screenshot_bytes,
            "browser": Path(browser).name,
            "elapsed_ms": elapsed_ms,
        }
    except Exception as exc:
        return {
            "ok": False,
            "url": url,
            "error": str(exc),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }
    finally:
        if cdp is not None:
            cdp.close()
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception as _po_exc:
                _po_log.debug("headless terminate fallback kill: %s", _po_exc)
                try:
                    proc.kill()
                except Exception as _po_exc2:
                    _po_log.debug("headless kill ignored: %s", _po_exc2)
        shutil.rmtree(profile_dir, ignore_errors=True)
