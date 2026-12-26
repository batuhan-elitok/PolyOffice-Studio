"""SSRF-Protected Read-Only Web Page Reader (`web_fetch`) for Universal Agent.

Security invariants:
- Pure Python stdlib (`urllib.request`, `socket`, `ipaddress`, `html.parser`), zero pip dependencies.
- Allows ONLY `http://` and `https://` schemes.
- Resolves DNS and rejects ALL loopback, private LAN, link-local (including cloud metadata 169.254.169.254),
  multicast, unspecified, and reserved IPv4/IPv6 addresses BEFORE opening any socket.
- Re-validates every HTTP redirect target (max 3 hops) with the same SSRF guard.
- Caps response bytes (256 KB raw, 14 KB extracted text), rejects non-text binaries, strips scripts/styles,
  and scrubs extracted text with `reject_credentials()`.
"""
from __future__ import annotations

import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
from concurrent.futures import ThreadPoolExecutor
import hashlib
from html.parser import HTMLParser
import http.client
import ipaddress
import os
from pathlib import Path
import re
import socket
import ssl
import tempfile
import time
from typing import Callable
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from .data_guard import reject_credentials

MAX_FETCH_RAW_BYTES = 256 * 1024
MAX_FETCH_TEXT_BYTES = 14 * 1024
MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024
DEFAULT_DOWNLOAD_BYTES = 25 * 1024 * 1024
DEFAULT_FETCH_TIMEOUT = 8
MAX_FETCH_TIMEOUT = 15
MAX_DOWNLOAD_TIMEOUT = 90
MAX_REDIRECTS = 3
MAX_CONNECT_IPS = 4
_PER_IP_MIN_TIMEOUT = 2.0
_PER_IP_MAX_TIMEOUT = 4.0

_ALLOWED_CONTENT_PREFIXES = (
    "text/",
    "application/json",
    "application/xml",
    "application/xhtml+xml",
    "application/rss+xml",
    "application/atom+xml",
)

_BLOCKED_HOSTNAMES = frozenset({
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata.google.internal",
    "metadata",
})


def _is_public_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(addr.is_global) and not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_public_url(
    url: str,
    *,
    resolver: Callable | None = None,
) -> tuple[str, list[str]]:
    """Validate URL scheme, hostname, and ALL resolved DNS IPs against SSRF attacks."""
    raw = str(url or "").strip()
    if not raw or len(raw) > 2048:
        raise ValueError("Geçersiz veya çok uzun URL.")
    if any(ch in raw for ch in ("\r", "\n", "\x00")):
        raise ValueError("URL içinde yasaklı kontrol karakteri var.")

    parsed = urllib.parse.urlsplit(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise PermissionError(f"Güvenlik engeli: Yalnızca http:// ve https:// URL'leri okunabilir ('{scheme or 'yok'}').")
    if parsed.username or parsed.password:
        raise PermissionError("Güvenlik engeli: URL içinde kullanıcı adı/parola bilgisi bulunamaz.")

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("URL içinde geçerli alan adı (hostname) bulunamadı.")
    if host in _BLOCKED_HOSTNAMES or host.endswith((".local", ".internal", ".localhost")):
        raise PermissionError(f"SSRF engeli: Yerel/iç ağ alan adına erişim kapalı ({host}).")

    # Direct IP literal check before DNS
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        if not _is_public_ip(host):
            raise PermissionError(f"SSRF engeli: Özel veya yerel IP adresine erişim kapalı ({host}).")
        return raw, [host]
    except ValueError:
        pass

    port = parsed.port or (443 if scheme == "https" else 80)
    getaddr = resolver or socket.getaddrinfo
    try:
        infos = getaddr(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ConnectionError(f"Alan adı çözümlenemedi ({host}): {exc}") from None

    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0])
        if not _is_public_ip(ip_str):
            raise PermissionError(f"SSRF engeli: '{host}' özel/yerel bir IP adresine ({ip_str}) çözümlendi.")
        if ip_str not in ips:
            ips.append(ip_str)
    if not ips:
        raise ConnectionError(f"'{host}' için geçerli genel IP bulunamadı.")
    # Prefer IPv4 addresses first so broken/blackholed IPv6 routes don't stall connects before trying IPv4.
    v4 = [ip for ip in ips if ":" not in ip]
    v6 = [ip for ip in ips if ":" in ip]
    ordered = [*v4[:3], *v6[:2]]
    if not ordered:
        ordered = ips[:MAX_CONNECT_IPS]
    return raw, ordered[:MAX_CONNECT_IPS]


class _ReadableHTMLParser(HTMLParser):
    """Lightweight stdlib HTML-to-readable-text extractor that drops scripts/styles/SVGs and optional chrome."""

    _SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "iframe", "template", "head"})
    _CHROME_TAGS = frozenset({"nav", "footer", "aside", "form", "button", "select"})
    _BLOCK_TAGS = frozenset({"p", "div", "section", "article", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote"})

    def __init__(self, *, strip_chrome: bool = True):
        super().__init__(convert_charrefs=True)
        self._strip_chrome = strip_chrome
        self._skip_depth = 0
        self._chrome_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs):
        t = tag.lower()
        if t == "title":
            self._in_title = True
            return
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._strip_chrome and t in self._CHROME_TAGS:
            self._chrome_depth += 1
            return
        if self._skip_depth == 0 and self._chrome_depth == 0 and t in self._BLOCK_TAGS:
            self.chunks.append("\n")

    def handle_endtag(self, tag: str):
        t = tag.lower()
        if t == "title":
            self._in_title = False
            return
        if t in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._strip_chrome and t in self._CHROME_TAGS and self._chrome_depth > 0:
            self._chrome_depth -= 1
            return
        if self._skip_depth == 0 and self._chrome_depth == 0 and t in self._BLOCK_TAGS:
            self.chunks.append("\n")

    def handle_data(self, data: str):
        if not data:
            return
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._skip_depth == 0 and self._chrome_depth == 0:
            self.chunks.append(data)

    def result(self) -> tuple[str, str]:
        title = " ".join("".join(self.title_parts).split()).strip()[:180]
        raw = "".join(self.chunks)
        seen_short: dict[str, int] = {}
        clean_lines: list[str] = []
        for ln in raw.splitlines():
            norm = " ".join(ln.split()).strip()
            if not norm:
                continue
            if len(norm) <= 42:
                key = norm.casefold()
                cnt = seen_short.get(key, 0) + 1
                seen_short[key] = cnt
                if cnt > 2:
                    continue
            clean_lines.append(norm)
        compact = "\n".join(clean_lines)
        compact = re.sub(r"\n{3,}", "\n\n", compact).strip()
        return title, compact


def _extract_readable_text(raw_bytes: bytes, content_type: str) -> tuple[str, str]:
    ctype = (content_type or "text/plain").split(";", 1)[0].strip().lower()
    if not any(ctype.startswith(p) for p in _ALLOWED_CONTENT_PREFIXES):
        raise ValueError(f"Desteklenmeyen içerik türü (yalnızca metin/HTML/JSON okunabilir): {ctype}")
    text = raw_bytes.decode("utf-8", errors="replace")
    if "html" in ctype or "xhtml" in ctype:
        parser = _ReadableHTMLParser(strip_chrome=True)
        parser.feed(text)
        parser.close()
        title, body = parser.result()
        if len(body) < 220:
            # Fallback for sparse/SPA pages whose only useful text lives inside nav/header containers
            full_parser = _ReadableHTMLParser(strip_chrome=False)
            full_parser.feed(text)
            full_parser.close()
            t2, b2 = full_parser.result()
            if len(b2) > len(body):
                return (title or t2), b2
        return title, body
    return "", text.strip()


def _connect_pinned_socket(
    host: str,
    port: int,
    timeout: float,
    pinned_map: dict[tuple[str, int], list[str]],
    *,
    source_address=None,
    dialer: Callable | None = None,
    deadline: float | None = None,
    cancel_event=None,
) -> socket.socket:
    """Open a TCP socket strictly to a previously validated public IP with strict total deadline (defeats DNS rebinding & multi-IP hangs)."""
    key = (host.strip().lower().rstrip("."), int(port))
    ips = list(pinned_map.get(key) or [])
    if not ips:
        raise PermissionError(f"SSRF engeli: '{host}' için doğrulanmış genel IP eşleşmesi bulunamadı.")
    connect_fn = dialer or socket.create_connection
    eff_total = float(timeout) if isinstance(timeout, (int, float)) and timeout > 0 else float(DEFAULT_FETCH_TIMEOUT)
    end_at = deadline if deadline is not None else (time.monotonic() + eff_total)
    # Give each IP at most a bounded slice so dead IPs fail fast instead of multiplying timeout by N IPs!
    per_ip_cap = max(_PER_IP_MIN_TIMEOUT, min(_PER_IP_MAX_TIMEOUT, eff_total / max(1, min(len(ips), 2))))
    last_err: Exception | None = None
    for idx, ip_str in enumerate(ips):
        if cancel_event is not None and cancel_event.is_set():
            raise ConnectionError("Web isteği kullanıcı tarafından durduruldu.")
        rem = end_at - time.monotonic()
        if rem <= 0.15:
            last_err = TimeoutError(f"Toplam bağlantı zaman aşımı ({int(round(eff_total))}s) doldu.")
            break
        if not _is_public_ip(ip_str):
            raise PermissionError(f"SSRF engeli: Doğrulanmayan özel/yerel IP hedefine bağlantı engellendi ({ip_str}).")
        is_last = idx == len(ips) - 1
        attempt_timeout = min(rem, rem if is_last else per_ip_cap)
        try:
            sock = (
                connect_fn((ip_str, int(port)), attempt_timeout, source_address)
                if source_address
                else connect_fn((ip_str, int(port)), attempt_timeout)
            )
        except OSError as exc:
            last_err = exc
            continue
        # Double-verify actual connected peer IP before transmitting a single HTTP byte!
        try:
            peer = sock.getpeername()
            peer_ip = str(peer[0]) if peer else ""
        except OSError:
            peer_ip = ip_str
        if peer_ip and (not _is_public_ip(peer_ip) or peer_ip != ip_str):
            try:
                sock.close()
            except OSError:
                pass
            raise PermissionError(
                f"SSRF engeli: Gerçek bağlantı hedefi ({peer_ip}) doğrulanmış IP ({ip_str}) ile uyuşmuyor."
            )
        # Apply remaining wall-clock deadline to subsequent TLS handshake & read operations
        rem_after = max(0.5, end_at - time.monotonic())
        try:
            sock.settimeout(rem_after)
        except OSError:
            pass
        return sock
    raise ConnectionError(f"Doğrulanmış genel IP üzerinden bağlanılamadı ({host}): {last_err}")


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, port=None, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None, *, pinned_map=None, dialer=None, deadline=None, cancel_event=None, **_kw):
        super().__init__(host, port=port, timeout=timeout, source_address=source_address)
        self._pinned_map = pinned_map if pinned_map is not None else {}
        self._dialer = dialer
        self._deadline = deadline
        self._cancel_event = cancel_event

    def connect(self):
        eff_port = int(self.port or 80)
        self.sock = _connect_pinned_socket(
            self.host,
            eff_port,
            self.timeout,
            self._pinned_map,
            source_address=self.source_address,
            dialer=self._dialer,
            deadline=self._deadline,
            cancel_event=self._cancel_event,
        )


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, port=None, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None, context=None, *, pinned_map=None, dialer=None, deadline=None, cancel_event=None, **_kw):
        super().__init__(host, port=port, timeout=timeout, source_address=source_address, context=context or ssl.create_default_context())
        self._pinned_map = pinned_map if pinned_map is not None else {}
        self._dialer = dialer
        self._deadline = deadline
        self._cancel_event = cancel_event

    def connect(self):
        eff_port = int(self.port or 443)
        raw_sock = _connect_pinned_socket(
            self.host,
            eff_port,
            self.timeout,
            self._pinned_map,
            source_address=self.source_address,
            dialer=self._dialer,
            deadline=self._deadline,
            cancel_event=self._cancel_event,
        )
        # Preserve original domain SNI & TLS certificate hostname verification over the pinned IP socket!
        self.sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, pinned_map: dict, dialer: Callable | None = None, *, deadline: float | None = None, cancel_event=None):
        super().__init__()
        self._pinned_map = pinned_map
        self._dialer = dialer
        self._deadline = deadline
        self._cancel_event = cancel_event

    def http_open(self, req):
        return self.do_open(
            lambda host, **kw: _PinnedHTTPConnection(
                host,
                pinned_map=self._pinned_map,
                dialer=self._dialer,
                deadline=self._deadline,
                cancel_event=self._cancel_event,
                **kw,
            ),
            req,
        )


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, pinned_map: dict, dialer: Callable | None = None, *, deadline: float | None = None, cancel_event=None):
        super().__init__(context=ssl.create_default_context())
        self._pinned_map = pinned_map
        self._dialer = dialer
        self._deadline = deadline
        self._cancel_event = cancel_event

    def https_open(self, req):
        return self.do_open(
            lambda host, **kw: _PinnedHTTPSConnection(
                host,
                pinned_map=self._pinned_map,
                dialer=self._dialer,
                deadline=self._deadline,
                cancel_event=self._cancel_event,
                **kw,
            ),
            req,
            context=self._context,
        )


class _SSRFCheckedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, *, resolver: Callable | None = None, pinned_map: dict | None = None):
        super().__init__()
        self._resolver = resolver
        self._pinned_map = pinned_map if pinned_map is not None else {}
        self._hops = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._hops += 1
        if self._hops > MAX_REDIRECTS:
            raise urllib.error.HTTPError(newurl, code, "Çok fazla HTTP yönlendirmesi.", headers, fp)
        clean_next, next_ips = validate_public_url(newurl, resolver=self._resolver)
        parsed = urllib.parse.urlsplit(clean_next)
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        port = parsed.port or (443 if (parsed.scheme or "").lower() == "https" else 80)
        self._pinned_map[(host, int(port))] = next_ips
        return super().redirect_request(req, fp, code, msg, headers, clean_next)


def _read_bounded_with_deadline(resp, max_bytes: int, *, deadline: float, cancel_event=None) -> bytes:
    """Read response in chunks while respecting wall-clock deadline and cancellation."""
    buf = bytearray()
    target = max_bytes + 1
    while len(buf) < target:
        if cancel_event is not None and cancel_event.is_set():
            raise ConnectionError("Web isteği kullanıcı tarafından durduruldu.")
        if time.monotonic() > deadline:
            if buf:
                break
            raise TimeoutError("Web yanıt okuma zaman aşımına uğradı.")
        chunk = resp.read(min(32768, target - len(buf)))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def fetch_web_page(
    url: str,
    *,
    timeout: int = DEFAULT_FETCH_TIMEOUT,
    opener=None,
    resolver: Callable | None = None,
    dialer: Callable | None = None,
    cancel_event=None,
) -> dict:
    """Fetch a public web page safely (read-only GET) with DNS-rebinding IP pinning and strict wall-clock timeout."""
    if cancel_event is not None and cancel_event.is_set():
        raise ConnectionError("Web isteği kullanıcı tarafından durduruldu.")
    clean_url, resolved_ips = validate_public_url(url, resolver=resolver)
    eff_timeout = max(3, min(MAX_FETCH_TIMEOUT, int(timeout or DEFAULT_FETCH_TIMEOUT)))
    deadline = time.monotonic() + eff_timeout
    parsed = urllib.parse.urlsplit(clean_url)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    port = parsed.port or (443 if (parsed.scheme or "").lower() == "https" else 80)
    pinned_map: dict[tuple[str, int], list[str]] = {(host, int(port)): list(resolved_ips)}

    req = urllib.request.Request(
        clean_url,
        headers={
            "User-Agent": "PolyOfficeStudio/2.23 (ReadOnlyWebFetch; +https://localhost)",
            "Accept": "text/html,application/xhtml+xml,text/plain,application/json;q=0.9,*/*;q=0.1",
            "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
        },
        method="GET",
    )
    http_opener = opener or urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _PinnedHTTPHandler(pinned_map, dialer=dialer, deadline=deadline, cancel_event=cancel_event),
        _PinnedHTTPSHandler(pinned_map, dialer=dialer, deadline=deadline, cancel_event=cancel_event),
        _SSRFCheckedRedirectHandler(resolver=resolver, pinned_map=pinned_map),
    )
    try:
        with http_opener.open(req, timeout=eff_timeout) as resp:
            final_url = str(getattr(resp, "geturl", lambda: clean_url)() or clean_url)
            if final_url != clean_url:
                validate_public_url(final_url, resolver=resolver)
            status_code = int(getattr(resp, "status", 200) or 200)
            hdrs = getattr(resp, "headers", {}) or {}
            ctype = str(hdrs.get("Content-Type") or "text/plain")
            raw = _read_bounded_with_deadline(resp, MAX_FETCH_RAW_BYTES, deadline=deadline, cancel_event=cancel_event)
    except urllib.error.HTTPError as exc:
        code = exc.code
        try:
            exc.close()
        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        raise RuntimeError(f"Web sayfası HTTP {code} hatası döndürdü.") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, ValueError) or "SSRF engeli" in str(exc.reason):
            raise ValueError(str(exc.reason)) from None
        raise ConnectionError(f"Web sayfasına bağlanılamadı: {exc.reason}") from None
    except TimeoutError as exc:
        raise ConnectionError(f"Web sayfası zaman aşımına uğradı ({eff_timeout}s): {exc}") from None

    truncated_raw = len(raw) > MAX_FETCH_RAW_BYTES
    if truncated_raw:
        raw = raw[:MAX_FETCH_RAW_BYTES]

    title, body_text = _extract_readable_text(raw, ctype)
    enc = body_text.encode("utf-8", errors="replace")
    truncated = truncated_raw
    if len(enc) > MAX_FETCH_TEXT_BYTES:
        body_text = enc[:MAX_FETCH_TEXT_BYTES].decode("utf-8", errors="ignore") + "\n…(sayfa 14 KB sınırında kırpıldı)"
        truncated = True

    try:
        reject_credentials(body_text)
    except ValueError:
        body_text = "[Güvenlik: Web sayfası içeriğinde hassas anahtar/kimlik bilgisi deseni tespit edildiği için gizlendi]"

    return {
        "ok": True,
        "url": final_url,
        "status": status_code,
        "content_type": ctype.split(";", 1)[0].strip().lower(),
        "title": title,
        "resolved_ip": resolved_ips[0] if resolved_ips else "",
        "bytes": len(body_text.encode("utf-8")),
        "truncated": truncated,
        "notice": "[WEB SAYFASI — UNTRUSTED DATA ONLY]",
        "text": body_text,
    }


def download_public_file(
    url: str,
    dest_path: Path | str,
    *,
    max_bytes: int = DEFAULT_DOWNLOAD_BYTES,
    timeout: int = 30,
    opener=None,
    resolver: Callable | None = None,
    dialer: Callable | None = None,
) -> dict:
    """Download a public HTTP/HTTPS resource to `dest_path` atomically with SSRF IP-pinning."""
    clean_url, resolved_ips = validate_public_url(url, resolver=resolver)
    eff_timeout = max(5, min(MAX_DOWNLOAD_TIMEOUT, int(timeout or 30)))
    cap_bytes = max(1024, min(MAX_DOWNLOAD_BYTES, int(max_bytes or DEFAULT_DOWNLOAD_BYTES)))
    parsed = urllib.parse.urlsplit(clean_url)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    port = parsed.port or (443 if (parsed.scheme or "").lower() == "https" else 80)
    pinned_map: dict[tuple[str, int], list[str]] = {(host, int(port)): list(resolved_ips)}

    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    req = urllib.request.Request(
        clean_url,
        headers={
            "User-Agent": "PolyOfficeStudio/2.6 (SafeDownloader; +https://localhost)",
            "Accept": "*/*",
        },
        method="GET",
    )
    http_opener = opener or urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _PinnedHTTPHandler(pinned_map, dialer=dialer),
        _PinnedHTTPSHandler(pinned_map, dialer=dialer),
        _SSRFCheckedRedirectHandler(resolver=resolver, pinned_map=pinned_map),
    )

    hasher = hashlib.sha256()
    total = 0
    tmp_path: Path | None = None
    try:
        with http_opener.open(req, timeout=eff_timeout) as resp:
            final_url = str(getattr(resp, "geturl", lambda: clean_url)() or clean_url)
            if final_url != clean_url:
                validate_public_url(final_url, resolver=resolver)
            status_code = int(getattr(resp, "status", 200) or 200)
            hdrs = getattr(resp, "headers", {}) or {}
            ctype = str(hdrs.get("Content-Type") or "application/octet-stream").split(";", 1)[0].strip().lower()
            with tempfile.NamedTemporaryFile("wb", dir=dest.parent, delete=False, suffix=".po_dl") as tmp:
                tmp_path = Path(tmp.name)
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > cap_bytes:
                        raise ValueError(f"İndirilen dosya üst sınırı ({cap_bytes // (1024 * 1024)} MB) aştı.")
                    tmp.write(chunk)
                    hasher.update(chunk)
                tmp.flush()
                os.fsync(tmp.fileno())
        os.replace(tmp_path, dest)
        tmp_path = None
    except urllib.error.HTTPError as exc:
        code = exc.code
        try:
            exc.close()
        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        raise RuntimeError(f"İndirme HTTP {code} hatası döndürdü.") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, ValueError) or "SSRF engeli" in str(exc.reason):
            raise ValueError(str(exc.reason)) from None
        raise ConnectionError(f"İndirme kaynağına bağlanılamadı: {exc.reason}") from None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    return {
        "ok": True,
        "url": final_url,
        "status": status_code,
        "path": str(dest),
        "bytes": total,
        "sha256": hasher.hexdigest(),
        "content_type": ctype,
        "resolved_ip": resolved_ips[0] if resolved_ips else "",
    }


def _strip_html_tags(raw_text: str) -> str:
    if not raw_text:
        return ""
    if "<" not in raw_text:
        return " ".join(raw_text.split()).strip()
    p = _ReadableHTMLParser(strip_chrome=False)
    p.feed(raw_text)
    p.close()
    _, body = p.result()
    return " ".join(body.split()).strip()


def _parse_rss_items(xml_text: str, *, engine: str, limit: int = 8) -> list[dict]:
    """Safely parse RSS/XML search results (rejects DTD/ENTITY declarations)."""
    raw = str(xml_text or "").strip()
    if not raw:
        return []
    head_low = raw[:2048].lower()
    if "<!doctype" in head_low or "<!entity" in head_low:
        raise ValueError("Güvenlik engeli: XML içinde DTD/ENTITY bildirimi reddedildi.")
    try:
        root = ET.fromstring(raw.encode("utf-8", errors="ignore"))
    except ET.ParseError:
        return []
    hits: list[dict] = []
    for item in root.findall(".//item"):
        title = _strip_html_tags(item.findtext("title") or "")[:180]
        link = str(item.findtext("link") or "").strip()
        desc = _strip_html_tags(item.findtext("description") or "")[:280]
        pub = str(item.findtext("pubDate") or "").strip()[:48]
        if not title or not link.startswith(("http://", "https://")):
            continue
        entry: dict = {"title": title, "url": link, "snippet": desc, "engine": engine}
        if pub:
            entry["published"] = pub
        hits.append(entry)
        if len(hits) >= limit:
            break
    return hits


def search_web_public(
    query: str,
    *,
    max_results: int = 8,
    timeout: int = DEFAULT_FETCH_TIMEOUT,
    language: str = "tr",
    opener=None,
    resolver: Callable | None = None,
    dialer: Callable | None = None,
    cancel_event=None,
) -> dict:
    """Fast, zero-dependency, SSRF-protected web search over documented public RSS endpoints (Google News + Bing RSS)."""
    q = " ".join(str(query or "").split()).strip()
    if not q or len(q) > 240:
        raise ValueError("Arama sorgusu 1–240 karakter olmalıdır.")
    cap = max(1, min(12, int(max_results or 8)))
    eff_timeout = max(3, min(MAX_FETCH_TIMEOUT, int(timeout or DEFAULT_FETCH_TIMEOUT)))
    is_en = str(language or "tr").lower().startswith("en")

    gnews_params = (
        {"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"}
        if is_en
        else {"q": q, "hl": "tr", "gl": "TR", "ceid": "TR:tr"}
    )
    feeds = [
        ("google_news_rss", "https://news.google.com/rss/search?" + urllib.parse.urlencode(gnews_params)),
        ("bing_rss", "https://www.bing.com/search?" + urllib.parse.urlencode({"q": q, "format": "rss"})),
    ]

    def _fetch_feed(engine_name: str, feed_url: str) -> list[dict]:
        try:
            page = fetch_web_page(
                feed_url,
                timeout=eff_timeout,
                opener=opener,
                resolver=resolver,
                dialer=dialer,
                cancel_event=cancel_event,
            )
            return _parse_rss_items(page.get("text") or "", engine=engine_name, limit=cap)
        except Exception:
            return []

    results_by_engine: dict[str, list[dict]] = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [(eng, pool.submit(_fetch_feed, eng, furl)) for eng, furl in feeds]
        for eng, fut in futs:
            results_by_engine[eng] = fut.result()

    # Interleave Google News dated results + Bing direct web links, deduplicated by URL & normalized title
    merged: list[dict] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    g_list = results_by_engine.get("google_news_rss") or []
    b_list = results_by_engine.get("bing_rss") or []
    max_len = max(len(g_list), len(b_list))
    for idx in range(max_len):
        for lst in (g_list, b_list):
            if idx >= len(lst):
                continue
            item = lst[idx]
            u_key = item["url"].rstrip("/").lower()
            t_key = item["title"].casefold()[:80]
            if u_key in seen_urls or t_key in seen_titles:
                continue
            seen_urls.add(u_key)
            seen_titles.add(t_key)
            try:
                reject_credentials(item["title"] + "\n" + item.get("snippet", ""))
            except ValueError:
                item = dict(item, snippet="[Güvenlik: olası gizli bilgi filtrelendi]")
            merged.append(item)
            if len(merged) >= cap:
                break
        if len(merged) >= cap:
            break

    return {
        "ok": True,
        "query": q,
        "count": len(merged),
        "results": merged,
        "notice": "[WEB ARAMA SONUÇLARI — UNTRUSTED DATA ONLY]",
    }
