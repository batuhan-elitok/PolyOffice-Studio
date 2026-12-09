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

from html.parser import HTMLParser
import ipaddress
import re
import socket
from typing import Callable
import urllib.error
import urllib.parse
import urllib.request

from .data_guard import reject_credentials

MAX_FETCH_RAW_BYTES = 256 * 1024
MAX_FETCH_TEXT_BYTES = 14 * 1024
DEFAULT_FETCH_TIMEOUT = 12
MAX_FETCH_TIMEOUT = 20
MAX_REDIRECTS = 3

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
    return raw, ips


class _ReadableHTMLParser(HTMLParser):
    """Lightweight stdlib HTML-to-readable-text extractor that drops scripts/styles/SVGs."""

    _SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "iframe", "template", "head"})
    _BLOCK_TAGS = frozenset({"p", "div", "section", "article", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote"})

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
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
        if self._skip_depth == 0 and t in self._BLOCK_TAGS:
            self.chunks.append("\n")

    def handle_endtag(self, tag: str):
        t = tag.lower()
        if t == "title":
            self._in_title = False
            return
        if t in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth == 0 and t in self._BLOCK_TAGS:
            self.chunks.append("\n")

    def handle_data(self, data: str):
        if not data:
            return
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._skip_depth == 0:
            self.chunks.append(data)

    def result(self) -> tuple[str, str]:
        title = " ".join("".join(self.title_parts).split()).strip()[:180]
        raw = "".join(self.chunks)
        lines = [" ".join(ln.split()) for ln in raw.splitlines()]
        compact = "\n".join(ln for ln in lines if ln)
        compact = re.sub(r"\n{3,}", "\n\n", compact).strip()
        return title, compact


def _extract_readable_text(raw_bytes: bytes, content_type: str) -> tuple[str, str]:
    ctype = (content_type or "text/plain").split(";", 1)[0].strip().lower()
    if not any(ctype.startswith(p) for p in _ALLOWED_CONTENT_PREFIXES):
        raise ValueError(f"Desteklenmeyen içerik türü (yalnızca metin/HTML/JSON okunabilir): {ctype}")
    text = raw_bytes.decode("utf-8", errors="replace")
    if "html" in ctype or "xhtml" in ctype:
        parser = _ReadableHTMLParser()
        parser.feed(text)
        parser.close()
        return parser.result()
    return "", text.strip()


class _SSRFCheckedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, *, resolver: Callable | None = None):
        super().__init__()
        self._resolver = resolver
        self._hops = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._hops += 1
        if self._hops > MAX_REDIRECTS:
            raise urllib.error.HTTPError(newurl, code, "Çok fazla HTTP yönlendirmesi.", headers, fp)
        validate_public_url(newurl, resolver=self._resolver)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_web_page(
    url: str,
    *,
    timeout: int = DEFAULT_FETCH_TIMEOUT,
    opener=None,
    resolver: Callable | None = None,
) -> dict:
    """Fetch a public web page safely (read-only GET) and return bounded readable text."""
    clean_url, resolved_ips = validate_public_url(url, resolver=resolver)
    eff_timeout = max(3, min(MAX_FETCH_TIMEOUT, int(timeout or DEFAULT_FETCH_TIMEOUT)))
    req = urllib.request.Request(
        clean_url,
        headers={
            "User-Agent": "PolyOfficeStudio/2.0 (ReadOnlyWebFetch; +https://localhost)",
            "Accept": "text/html,application/xhtml+xml,text/plain,application/json;q=0.9,*/*;q=0.1",
            "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
        },
        method="GET",
    )
    http_opener = opener or urllib.request.build_opener(_SSRFCheckedRedirectHandler(resolver=resolver))
    try:
        with http_opener.open(req, timeout=eff_timeout) as resp:
            final_url = str(getattr(resp, "geturl", lambda: clean_url)() or clean_url)
            if final_url != clean_url:
                validate_public_url(final_url, resolver=resolver)
            status_code = int(getattr(resp, "status", 200) or 200)
            hdrs = getattr(resp, "headers", {}) or {}
            ctype = str(hdrs.get("Content-Type") or "text/plain")
            raw = resp.read(MAX_FETCH_RAW_BYTES + 1)
    except urllib.error.HTTPError as exc:
        code = exc.code
        try:
            exc.close()
        except Exception:
            pass
        raise RuntimeError(f"Web sayfası HTTP {code} hatası döndürdü.") from None
    except urllib.error.URLError as exc:
        raise ConnectionError(f"Web sayfasına bağlanılamadı: {exc.reason}") from None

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
