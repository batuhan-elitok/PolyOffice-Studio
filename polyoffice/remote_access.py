"""Opt-in Private LAN Remote Companion & Zero-Dependency Pure-Python QR SVG Encoder.

Security invariants:
- OFF by default: desktop server remains strictly bound to 127.0.0.1 unless user explicitly enables LAN mode.
- Uses a separate high-entropy `remote_token` (rotating/disabling immediately revokes all phone sessions without affecting desktop).
- Strictly accepts RFC1918 private LAN / loopback hosts and origins only.
- QR codes are generated 100% locally in pure Python (ISO/IEC 18004 Byte mode, ECC-L, Versions 1-8) so pairing URLs never touch any external service.
"""
from __future__ import annotations

import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import threading
import time
from http.server import ThreadingHTTPServer

from .providers.process_guard import ProcessTreeGuard, silent_windows_popen_kwargs

TUNNEL_MAX_FAILURES = 5
TUNNEL_RATE_WINDOW_SEC = 300.0
TUNNEL_LOCKOUT_SEC = 300.0
_TRYCF_URL_RE = re.compile(r"https://([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.trycloudflare\.com)(?:/|\b)", re.IGNORECASE)


def parse_trycloudflare_url(text: str) -> tuple[str, str]:
    """Extract a strictly validated `(https_url, hostname)` from cloudflared Quick Tunnel output."""
    m = _TRYCF_URL_RE.search(str(text or ""))
    if not m:
        return "", ""
    host = m.group(1).lower()
    return f"https://{host}", host


def find_cloudflared(base_dir: Path | None = None) -> str | None:
    """Locate portable or system `cloudflared` executable without admin privileges."""
    repo_root = Path(__file__).resolve().parent.parent
    cands: list[Path] = []
    exe_name = "cloudflared.exe" if os.name == "nt" else "cloudflared"
    if base_dir is not None:
        bd = Path(base_dir)
        cands.extend([bd / "bin" / exe_name, bd / exe_name])
    cands.extend([repo_root / "bin" / exe_name, repo_root / exe_name])
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            cands.append(Path(local_app) / "PolyOffice" / exe_name)
            cands.append(Path(local_app) / "PolyOfficeDemo" / "bin" / exe_name)
    for c in cands:
        try:
            if c.is_file():
                return str(c.resolve())
        except OSError:
            continue
    which_hit = shutil.which("cloudflared")
    if which_hit and Path(which_hit).is_file():
        return str(Path(which_hit).resolve())
    if os.name == "nt":
        for sys_c in (
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "cloudflared" / "cloudflared.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "cloudflared" / "cloudflared.exe",
        ):
            try:
                if sys_c.is_file():
                    return str(sys_c.resolve())
            except OSError:
                continue
    return None


# ---------------------------------------------------------------------------
# PRIVATE LAN IP DISCOVERY & HOST VALIDATION
# ---------------------------------------------------------------------------

def is_private_lan_host(hostname: str) -> bool:
    """Return True strictly for loopback or private RFC1918 IPv4 LAN addresses."""
    h = (hostname or "").strip().lower()
    if not h:
        return False
    if h in ("127.0.0.1", "localhost", "[::1]", "::1"):
        return True
    try:
        ip = ipaddress.ip_address(h.strip("[]"))
    except ValueError:
        return False
    return bool(ip.version == 4 and ip.is_private and not ip.is_unspecified and not ip.is_multicast)


def detect_lan_ipv4() -> list[str]:
    """Detect the PC's private Wi-Fi/Ethernet IPv4 addresses without sending network traffic."""
    found: list[str] = []
    # 1. Preferred outbound route IP via non-sending UDP connect
    for probe_ip in ("192.0.2.1", "10.255.255.254", "8.8.8.8"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(0.2)
                s.connect((probe_ip, 80))
                cand = s.getsockname()[0]
                if cand and is_private_lan_host(cand) and not cand.startswith("127.") and cand not in found:
                    found.append(cand)
                    break
        except OSError:
            continue
    # 2. Additional local interface IPv4 addresses
    try:
        _, _, addrs = socket.gethostbyname_ex(socket.gethostname())
        for addr in addrs:
            if is_private_lan_host(addr) and not addr.startswith("127.") and addr not in found:
                found.append(addr)
    except OSError:
        pass
    return found


# ---------------------------------------------------------------------------
# PURE-PYTHON ISO/IEC 18004 QR CODE ENCODER (BYTE MODE, ECC LEVEL L, V1..V8)
# ---------------------------------------------------------------------------

# (version, size, total_codewords, ec_per_block, blocks, alignment_centers)
_QR_SPECS: tuple[tuple[int, int, int, int, int, tuple[int, ...]], ...] = (
    (1, 21, 26, 7, 1, ()),
    (2, 25, 44, 10, 1, (6, 18)),
    (3, 29, 70, 15, 1, (6, 22)),
    (4, 33, 100, 20, 1, (6, 26)),
    (5, 37, 134, 26, 1, (6, 30)),
    (6, 41, 172, 18, 2, (6, 34)),
    (7, 45, 196, 20, 2, (6, 22, 38)),
    (8, 49, 242, 24, 2, (6, 24, 42)),
)

# GF(256) tables with primitive polynomial 0x11d
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, factor)
        poly = nxt
    return poly


def _rs_encode(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = rem[i]
        if coef != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], coef)
    return rem[len(data) :]


def _format_bits(mask: int) -> int:
    # ECC Level L = 01 (2 bits) + 3-bit mask -> BCH(15,5) + XOR 0x5412
    data = (0b01 << 3) | (mask & 0x7)
    d = data << 10
    for i in range(4, -1, -1):
        if d & (1 << (i + 10)):
            d ^= 0x537 << i
    return ((data << 10) | d) ^ 0x5412


def _version_bits(version: int) -> int:
    d = version << 12
    for i in range(5, -1, -1):
        if d & (1 << (i + 12)):
            d ^= 0x1F25 << i
    return (version << 12) | d


def qr_matrix(text: str) -> list[list[bool]]:
    """Build a standard ISO/IEC 18004 QR boolean matrix (ECC-L, Byte mode, up to 192 UTF-8 bytes)."""
    payload = (text or "").encode("utf-8")
    spec = None
    for cand in _QR_SPECS:
        ver, size, total_cw, ec_per_blk, n_blks, aligns = cand
        data_cw = total_cw - ec_per_blk * n_blks
        # Byte mode header: 4 bits mode + 8 bits count (v1..v9) = 12 bits + 4 terminator bits = 2 bytes overhead
        if len(payload) <= data_cw - 2:
            spec = cand
            break
    if spec is None:
        raise ValueError("QR kod verisi desteklenen uzunluğu aşıyor (maks 192 bayt).")

    ver, size, total_cw, ec_per_blk, n_blks, aligns = spec
    data_cw = total_cw - ec_per_blk * n_blks

    # Encode bitstream: Byte mode (0100), 8-bit length, payload bytes, terminator, byte-align, pad bytes
    bits: list[int] = []

    def push_bits(val: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push_bits(0b0100, 4)
    push_bits(len(payload), 8)
    for b in payload:
        push_bits(b, 8)
    cap_bits = data_cw * 8
    push_bits(0, min(4, cap_bits - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)
    codewords = [int("".join(str(x) for x in bits[i : i + 8]), 2) for i in range(0, len(bits), 8)]
    pad_seq = (0xEC, 0x11)
    pi = 0
    while len(codewords) < data_cw:
        codewords.append(pad_seq[pi & 1])
        pi += 1

    # Split into blocks and interleave data + Reed-Solomon ECC codewords
    short_len = data_cw // n_blks
    long_blocks = data_cw % n_blks
    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    pos = 0
    for b_idx in range(n_blks):
        blen = short_len + (1 if b_idx >= n_blks - long_blocks else 0)
        blk = codewords[pos : pos + blen]
        pos += blen
        data_blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_per_blk))

    final_cw: list[int] = []
    max_d = max(len(b) for b in data_blocks)
    for i in range(max_d):
        for blk in data_blocks:
            if i < len(blk):
                final_cw.append(blk[i])
    for i in range(ec_per_blk):
        for eblk in ec_blocks:
            final_cw.append(eblk[i])

    # Place function patterns
    modules = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            modules[r][c] = val
            is_func[r][c] = True

    def place_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                rr, cc = r0 + dr, c0 + dc
                if 0 <= rr < size and 0 <= cc < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_core = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_func(rr, cc, in_outer and (on_border or in_core))

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        val = (i % 2) == 0
        set_func(6, i, val)
        set_func(i, 6, val)

    # Alignment patterns
    for r in aligns:
        for c in aligns:
            if is_func[r][c]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    set_func(r + dr, c + dc, max(abs(dr), abs(dc)) != 1)

    # Reserve format info strips + dark module
    for i in range(9):
        if i != 6:
            set_func(8, i, False)
            set_func(i, 8, False)
    for i in range(8):
        set_func(8, size - 1 - i, False)
        set_func(size - 1 - i, 8, False)
    set_func(size - 8, 8, True)

    # Version info for v >= 7
    if ver >= 7:
        vbits = _version_bits(ver)
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            a, b = size - 11 + (i % 3), i // 3
            set_func(a, b, bit)
            set_func(b, a, bit)

    # Zig-zag data placement
    bit_stream = [(cw >> s) & 1 for cw in final_cw for s in range(7, -1, -1)]
    bi = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                cc = col + dc
                if not is_func[r][cc]:
                    modules[r][cc] = bool(bit_stream[bi]) if bi < len(bit_stream) else False
                    bi += 1
        upward = not upward
        col -= 2

    # Choose lowest-penalty mask among 0..7
    def apply_format(mat: list[list[bool]], mask: int) -> None:
        fb = _format_bits(mask)
        for i in range(6):
            mat[8][i] = bool((fb >> (14 - i)) & 1)
        mat[8][7] = bool((fb >> 8) & 1)
        mat[8][8] = bool((fb >> 7) & 1)
        mat[7][8] = bool((fb >> 6) & 1)
        for i in range(6):
            mat[5 - i][8] = bool((fb >> (5 - i)) & 1)
        for i in range(8):
            mat[8][size - 1 - i] = bool((fb >> i) & 1)
        for i in range(7):
            mat[size - 7 + i][8] = bool((fb >> (14 - i)) & 1)

    mask_fns = (
        lambda r, c: (r + c) % 2 == 0,
        lambda r, c: r % 2 == 0,
        lambda r, c: c % 3 == 0,
        lambda r, c: (r + c) % 3 == 0,
        lambda r, c: (r // 2 + c // 3) % 2 == 0,
        lambda r, c: ((r * c) % 2 + (r * c) % 3) == 0,
        lambda r, c: (((r * c) % 2) + ((r * c) % 3)) % 2 == 0,
        lambda r, c: (((r + c) % 2) + ((r * c) % 3)) % 2 == 0,
    )

    best_mat = None
    best_pen = 10**9
    for m_idx, mfn in enumerate(mask_fns):
        cand = [
            [(not modules[r][c]) if (not is_func[r][c] and mfn(r, c)) else modules[r][c] for c in range(size)]
            for r in range(size)
        ]
        apply_format(cand, m_idx)
        pen = 0
        for r in range(size):
            run = 1
            for c in range(1, size):
                if cand[r][c] == cand[r][c - 1]:
                    run += 1
                    if run == 5:
                        pen += 3
                    elif run > 5:
                        pen += 1
                else:
                    run = 1
        for c in range(size):
            run = 1
            for r in range(1, size):
                if cand[r][c] == cand[r - 1][c]:
                    run += 1
                    if run == 5:
                        pen += 3
                    elif run > 5:
                        pen += 1
                else:
                    run = 1
        for r in range(size - 1):
            for c in range(size - 1):
                v = cand[r][c]
                if v == cand[r][c + 1] == cand[r + 1][c] == cand[r + 1][c + 1]:
                    pen += 3
        if pen < best_pen:
            best_pen = pen
            best_mat = cand
    assert best_mat is not None
    return best_mat


def qr_svg(text: str, *, border: int = 3) -> str:
    """Render a crisp, scannable QR code as a compact standalone SVG string."""
    mat = qr_matrix(text)
    n = len(mat)
    full = n + border * 2
    rects = []
    for r in range(n):
        c = 0
        while c < n:
            if mat[r][c]:
                start = c
                while c < n and mat[r][c]:
                    c += 1
                rects.append(f'<rect x="{start + border}" y="{r + border}" width="{c - start}" height="1"/>')
            else:
                c += 1
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {full} {full}" '
        f'width="208" height="208" shape-rendering="crispEdges" role="img" aria-label="QR Code">'
        f'<rect width="{full}" height="{full}" fill="#ffffff" rx="2"/>'
        f'<g fill="#090d16">{"".join(rects)}</g></svg>'
    )


# ---------------------------------------------------------------------------
# LAN AUTH BRUTE-FORCE RATE LIMITER & ACTIVE CLIENT SESSION TRACKER
# ---------------------------------------------------------------------------

LAN_RATE_WINDOW_SEC = 60.0
LAN_MAX_FAILURES = 8
LAN_LOCKOUT_SEC = 120.0
LAN_CLIENT_TTL_SEC = 900.0


def _short_ua(ua: str) -> str:
    raw = str(ua or "").strip()
    low = raw.lower()
    if "iphone" in low:
        return "iPhone"
    if "ipad" in low:
        return "iPad"
    if "android" in low:
        return "Android"
    if "windows" in low:
        return "Windows Tarayıcı"
    if "macintosh" in low or "mac os" in low:
        return "Mac Tarayıcı"
    return raw[:36] or "Bilinmeyen Cihaz"


class LanAuthGuard:
    """Thread-safe IP-based brute-force limiter & active LAN phone session tracker."""

    def __init__(
        self,
        *,
        max_failures: int = LAN_MAX_FAILURES,
        window_sec: float = LAN_RATE_WINDOW_SEC,
        lockout_sec: float = LAN_LOCKOUT_SEC,
    ):
        self._lock = threading.Lock()
        self._max_failures = max(2, int(max_failures))
        self._window_sec = float(window_sec)
        self._lockout_sec = float(lockout_sec)
        self._failures: dict[str, list[float]] = {}
        self._locked_until: dict[str, float] = {}
        self._clients: dict[str, dict] = {}
        self._max_tracked_ips = 4096

    def _prune_locked(self, now: float) -> None:
        """Evict expired IP records so random tunnel probes cannot grow memory unboundedly."""
        if len(self._locked_until) > 64:
            for ip_k in [k for k, u in self._locked_until.items() if u <= now]:
                self._locked_until.pop(ip_k, None)
        if len(self._failures) > 64:
            win = self._window_sec
            for ip_k in list(self._failures.keys()):
                fresh = [ts for ts in self._failures[ip_k] if (now - ts) <= win]
                if fresh:
                    self._failures[ip_k] = fresh
                else:
                    self._failures.pop(ip_k, None)
        if len(self._failures) > self._max_tracked_ips:
            drop_n = len(self._failures) - (self._max_tracked_ips // 2)
            for ip_k in list(self._failures.keys())[:drop_n]:
                self._failures.pop(ip_k, None)
        if len(self._locked_until) > self._max_tracked_ips:
            drop_n = len(self._locked_until) - (self._max_tracked_ips // 2)
            for ip_k in list(self._locked_until.keys())[:drop_n]:
                self._locked_until.pop(ip_k, None)

    def is_locked(self, ip: str, *, now: float | None = None) -> tuple[bool, int]:
        t = time.monotonic() if now is None else float(now)
        key = str(ip or "unknown")
        with self._lock:
            until = self._locked_until.get(key, 0.0)
            if until > t:
                return True, max(1, int(until - t))
            if until:
                self._locked_until.pop(key, None)
            return False, 0

    def record_failure(self, ip: str, *, now: float | None = None) -> tuple[bool, int]:
        t = time.monotonic() if now is None else float(now)
        key = str(ip or "unknown")
        with self._lock:
            self._prune_locked(t)
            hist = [ts for ts in self._failures.get(key, []) if (t - ts) <= self._window_sec]
            hist.append(t)
            self._failures[key] = hist
            if len(hist) >= self._max_failures:
                until = t + self._lockout_sec
                self._locked_until[key] = until
                self._failures.pop(key, None)
                return True, int(self._lockout_sec)
            return False, 0

    def record_success(self, ip: str, user_agent: str = "") -> None:
        key = str(ip or "unknown")
        wall = int(time.time())
        with self._lock:
            self._failures.pop(key, None)
            self._locked_until.pop(key, None)
            cur = self._clients.get(key)
            if cur:
                cur["last_seen"] = wall
                cur["requests"] = int(cur.get("requests") or 0) + 1
                if user_agent:
                    cur["device"] = _short_ua(user_agent)
            else:
                self._clients[key] = {
                    "ip": key,
                    "device": _short_ua(user_agent),
                    "first_seen": wall,
                    "last_seen": wall,
                    "requests": 1,
                }

    def list_clients(self) -> list[dict]:
        cutoff = int(time.time() - LAN_CLIENT_TTL_SEC)
        with self._lock:
            stale = [k for k, v in self._clients.items() if int(v.get("last_seen") or 0) < cutoff]
            for k in stale:
                self._clients.pop(k, None)
            out = [dict(v) for v in self._clients.values()]
        out.sort(key=lambda x: x.get("last_seen", 0), reverse=True)
        return out

    def blocked_count(self) -> int:
        t = time.monotonic()
        with self._lock:
            return sum(1 for until in self._locked_until.values() if until > t)

    def clear_clients(self) -> None:
        with self._lock:
            self._clients.clear()


# ---------------------------------------------------------------------------
# OPT-IN LAN REMOTE COMPANION CONTROLLER
# ---------------------------------------------------------------------------

def _find_openssl() -> str | None:
    found = shutil.which("openssl")
    if found:
        return found
    if os.name == "nt":
        for cand in (
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "usr" / "bin" / "openssl.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "mingw64" / "bin" / "openssl.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Git" / "usr" / "bin" / "openssl.exe",
        ):
            if cand.is_file():
                return str(cand)
    return None


def _cert_sha256_fingerprint(cert_path: Path) -> str:
    try:
        pem = cert_path.read_text(encoding="utf-8", errors="ignore")
        der = ssl.PEM_cert_to_DER_cert(pem)
        raw = hashlib.sha256(der).hexdigest().upper()
        return ":".join(raw[i : i + 2] for i in range(0, min(len(raw), 32), 2))
    except Exception:
        return ""


def ensure_local_tls_cert(tls_dir: Path, ips: list[str] | None = None) -> tuple[Path, Path, str]:
    """Ensure a local SAN-equipped TLS cert+key exists for optional HTTPS LAN mode.

    Automatically regenerates when the host's LAN IP set changes or the cert approaches expiry (330d).
    """
    tls_dir.mkdir(parents=True, exist_ok=True)
    cert_path = tls_dir / "lan_cert.pem"
    key_path = tls_dir / "lan_key.pem"
    meta_path = tls_dir / "lan_cert.meta.json"
    norm_ips = sorted({str(ip or "").strip() for ip in (ips or []) if str(ip or "").strip()})
    if cert_path.is_file() and key_path.is_file():
        reuse = True
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                saved_ips = sorted({str(x).strip() for x in (meta.get("ips") or []) if str(x).strip()})
                created_at = int(meta.get("created_at") or 0)
                age_sec = int(time.time()) - created_at if created_at > 0 else 0
                if (norm_ips and saved_ips != norm_ips) or age_sec > 330 * 86400:
                    reuse = False
            except (OSError, ValueError):
                reuse = not bool(norm_ips)
        if reuse:
            return cert_path, key_path, _cert_sha256_fingerprint(cert_path)
    openssl_bin = _find_openssl()
    if not openssl_bin:
        if cert_path.is_file() and key_path.is_file():
            return cert_path, key_path, _cert_sha256_fingerprint(cert_path)
        raise FileNotFoundError(
            "HTTPS sertifikası üretmek için `openssl` bulunamadı. "
            "Harici bir sertifika (`tls_cert`/`tls_key`), `mkcert` veya Tailscale HTTPS kullanabilirsiniz."
        )
    san_entries = ["DNS:localhost", "IP:127.0.0.1"]
    for clean_ip in norm_ips:
        if f"IP:{clean_ip}" not in san_entries:
            san_entries.append(f"IP:{clean_ip}")
    cmd = [
        openssl_bin,
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        str(key_path),
        "-out",
        str(cert_path),
        "-days",
        "365",
        "-subj",
        "/CN=PolyOffice Studio Local LAN",
        "-addext",
        f"subjectAltName={','.join(san_entries)}",
    ]
    res = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=20,
        **(silent_windows_popen_kwargs() if os.name == "nt" else {}),
    )
    if res.returncode != 0 or not cert_path.is_file() or not key_path.is_file():
        raise RuntimeError(f"Yerel TLS sertifikası oluşturulamadı: {(res.stderr or res.stdout or '')[:240]}")
    try:
        if os.name != "nt":
            os.chmod(key_path, 0o600)
    except OSError:
        pass
    try:
        meta_path.write_text(
            json.dumps({"ips": norm_ips, "created_at": int(time.time())}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass
    return cert_path, key_path, _cert_sha256_fingerprint(cert_path)


class _QuietRemoteHTTPServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address) -> None:
        import sys
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, TimeoutError)):
            _po_log.debug("remote client closed (%s): %s", client_address, exc)
            return
        super().handle_error(request, client_address)


class RemoteAccessController:
    """Manages opt-in private Wi-Fi/LAN AND Cloudflare Quick Tunnel (anywhere) listeners with revocable per-device sessions."""

    def __init__(self, backend, handler_factory):
        self._backend = backend
        self._handler_factory = handler_factory
        self._lock = threading.RLock()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int = 0
        self._started_at: int = 0
        self._tls_enabled: bool = False
        self._tls_mode: str = "http"
        self._tls_fingerprint: str = ""
        self.auth_guard = LanAuthGuard()
        # Dedicated loopback-only Cloudflare Quick Tunnel state (completely isolated from desktop port!)
        self._tunnel_httpd: ThreadingHTTPServer | None = None
        self._tunnel_thread: threading.Thread | None = None
        self._tunnel_port: int = 0
        self._tunnel_proc: subprocess.Popen | None = None
        self._tunnel_guard: ProcessTreeGuard | None = None
        self._tunnel_url: str = ""
        self._tunnel_host: str = ""
        self._tunnel_started_at: int = 0
        self._tunnel_pin: str = ""
        self._tunnel_last_error: str = ""
        self.tunnel_auth_guard = LanAuthGuard(
            max_failures=TUNNEL_MAX_FAILURES,
            window_sec=TUNNEL_RATE_WINDOW_SEC,
            lockout_sec=TUNNEL_LOCKOUT_SEC,
        )
        self._pairing_codes: dict[str, dict] = {}  # code -> {expires: float, allowed_projects: list[str] | None}
        self._device_sessions: dict[str, dict] = {}  # session_token -> device record

    @property
    def tls_enabled(self) -> bool:
        with self._lock:
            return bool(self._tls_enabled)

    @property
    def tunnel_active(self) -> bool:
        with self._lock:
            return bool(self._tunnel_httpd is not None and self._tunnel_host)

    @property
    def active_tunnel_host(self) -> str:
        with self._lock:
            return self._tunnel_host if self._tunnel_httpd is not None else ""

    @property
    def tunnel_port(self) -> int:
        with self._lock:
            return int(self._tunnel_port) if self._tunnel_httpd is not None else 0

    def create_pairing_code(
        self,
        *,
        ttl_sec: int = 180,
        allowed_projects: list[str] | None = None,
    ) -> tuple[str, int]:
        """Mint a short-lived, single-use pairing code for onboarding one phone/browser."""
        now = time.monotonic()
        clean_projs = (
            [str(p).strip() for p in allowed_projects if str(p).strip()]
            if isinstance(allowed_projects, (list, tuple, set, frozenset))
            else None
        )
        with self._lock:
            self._pairing_codes = {
                c: info
                for c, info in self._pairing_codes.items()
                if (info["expires"] if isinstance(info, dict) else float(info)) > now
            }
            code = secrets.token_urlsafe(12)
            self._pairing_codes[code] = {
                "expires": now + max(15, int(ttl_sec)),
                "allowed_projects": clean_projs,
            }
            return code, max(15, int(ttl_sec))

    def redeem_pairing_code(
        self,
        code: str,
        ip: str,
        user_agent: str = "",
        *,
        session_ttl_sec: int = 43_200,
        via: str = "lan",
    ) -> dict | None:
        """Atomically consume a single-use pairing code and issue a per-device revocable session."""
        raw = str(code or "").strip()
        if not raw:
            return None
        via_norm = "tunnel" if str(via or "").strip().lower() == "tunnel" else "lan"
        now_m = time.monotonic()
        wall = int(time.time())
        with self._lock:
            entry = self._pairing_codes.pop(raw, None)
            if entry is None:
                return None
            exp = entry["expires"] if isinstance(entry, dict) else float(entry)
            allowed_projs = entry.get("allowed_projects") if isinstance(entry, dict) else None
            if exp <= now_m:
                return None
            tok_prefix = "tun-" if via_norm == "tunnel" else "dev-"
            id_prefix = "t-" if via_norm == "tunnel" else "d-"
            sess_tok = tok_prefix + secrets.token_urlsafe(24)
            sess_id = id_prefix + secrets.token_hex(4)
            rec = {
                "id": sess_id,
                "token": sess_tok,
                "ip": str(ip or "unknown"),
                "device": _short_ua(user_agent),
                "via": via_norm,
                "allowed_projects": list(allowed_projs) if allowed_projs is not None else None,
                "created_at": wall,
                "last_seen": wall,
                "expires_at": wall + max(300, int(session_ttl_sec)),
            }
            self._device_sessions[sess_tok] = rec
            if via_norm == "tunnel":
                self.tunnel_auth_guard.record_success(ip, user_agent)
            else:
                self.auth_guard.record_success(ip, user_agent)
            return dict(rec)

    def validate_device_session(self, token: str, ip: str = "", user_agent: str = "") -> dict | None:
        raw = str(token or "").strip()
        if not raw:
            return None
        wall = int(time.time())
        with self._lock:
            rec = self._device_sessions.get(raw)
            if not rec:
                return None
            if int(rec.get("expires_at") or 0) <= wall:
                self._device_sessions.pop(raw, None)
                return None
            rec["last_seen"] = wall
            if ip:
                rec["ip"] = str(ip)
            if user_agent:
                new_dev = _short_ua(user_agent)
                if not rec.get("device") or rec["device"] == "Bilinmeyen Cihaz" or new_dev in ("iPhone", "iPad", "Android", "Windows Tarayıcı", "Mac Tarayıcı"):
                    rec["device"] = new_dev
            return dict(rec)

    def list_device_sessions(self) -> list[dict]:
        wall = int(time.time())
        with self._lock:
            expired = [k for k, v in self._device_sessions.items() if int(v.get("expires_at") or 0) <= wall]
            for k in expired:
                self._device_sessions.pop(k, None)
            return [
                {
                    "id": v["id"],
                    "ip": v["ip"],
                    "device": v["device"],
                    "via": v.get("via", "lan"),
                    "created_at": v["created_at"],
                    "last_seen": v["last_seen"],
                    "expires_at": v["expires_at"],
                }
                for v in sorted(self._device_sessions.values(), key=lambda x: x["last_seen"], reverse=True)
            ]

    def revoke_device_session(self, session_id: str) -> bool:
        sid = str(session_id or "").strip()
        removed_tok = ""
        with self._lock:
            for tok, rec in list(self._device_sessions.items()):
                if rec.get("id") == sid or tok == sid:
                    self._device_sessions.pop(tok, None)
                    removed_tok = tok
                    break
        if removed_tok:
            sse = getattr(self._backend, "sse", None)
            if sse is not None and hasattr(sse, "revoke_lan"):
                sse.revoke_lan(session_token=removed_tok)
            return True
        return False

    def verify_tunnel_pin(
        self,
        pin: str,
        ip: str,
        user_agent: str = "",
        *,
        session_ttl_sec: int = 43_200,
    ) -> dict | None:
        """Verify the 6-digit Cloudflare Tunnel PIN with constant-time compare & 5-attempt lockout."""
        locked, _ = self.tunnel_auth_guard.is_locked(ip)
        if locked:
            return None
        clean_pin = re.sub(r"[\s-]+", "", str(pin or "").strip())
        wall = int(time.time())
        with self._lock:
            expected = self._tunnel_pin
            tunnel_up = self._tunnel_httpd is not None and bool(self._tunnel_host)
            if not tunnel_up or not expected or len(clean_pin) != 6 or not secrets.compare_digest(clean_pin, expected):
                self.tunnel_auth_guard.record_failure(ip)
                return None
            sess_tok = "tun-" + secrets.token_urlsafe(24)
            sess_id = "t-" + secrets.token_hex(4)
            rec = {
                "id": sess_id,
                "token": sess_tok,
                "ip": str(ip or "unknown"),
                "device": _short_ua(user_agent),
                "via": "tunnel",
                "allowed_projects": None,
                "created_at": wall,
                "last_seen": wall,
                "expires_at": wall + max(300, int(session_ttl_sec)),
            }
            self._device_sessions[sess_tok] = rec
            self.tunnel_auth_guard.record_success(ip, user_agent)
            return dict(rec)

    @property
    def active(self) -> bool:
        with self._lock:
            return self._httpd is not None or self._tunnel_httpd is not None

    def enable_with_default_policy(
        self,
        *,
        port: int = 0,
        tls: bool | None = None,
        insecure_http: bool = False,
        tls_cert: str | Path | None = None,
        tls_key: str | Path | None = None,
    ) -> dict:
        """Unified LAN transport policy shared by UI, HTTP API, and CLI `--lan`.

        - Defaults to HTTPS (TLS 1.2+) unless caller explicitly opts into plaintext HTTP
          (`tls=False` or `insecure_http=True`).
        - Never silently downgrades to plaintext HTTP when OpenSSL is missing.
        """
        explicit_http = bool(insecure_http) or (tls is False)
        use_tls = not explicit_http
        if use_tls and not (tls_cert and tls_key) and not _find_openssl():
            raise RuntimeError(
                "Yerel HTTPS (TLS 1.2+) için OpenSSL bulunamadı. Güvenlik gereği şifresiz HTTP otomatik açılmadı; "
                "şifresiz yerel Wi-Fi HTTP kullanmak istiyorsanız açıkça `--lan-insecure-http` (veya API'de `tls: false`) belirtin."
            )
        return self.enable(port=port, tls=use_tls, tls_cert=tls_cert, tls_key=tls_key)

    def enable(
        self,
        *,
        port: int = 0,
        tls: bool = False,
        tls_cert: str | Path | None = None,
        tls_key: str | Path | None = None,
    ) -> dict:
        with self._lock:
            if self._httpd is not None:
                return self.status()
            token = secrets.token_urlsafe(24)
            self._backend.remote_token = token
            use_tls = bool(tls or (tls_cert and tls_key))
            tls_mode = "http"
            tls_fp = ""
            ssl_ctx: ssl.SSLContext | None = None
            if use_tls:
                if tls_cert and tls_key:
                    c_path = Path(tls_cert)
                    k_path = Path(tls_key)
                    if not c_path.is_file() or not k_path.is_file():
                        raise FileNotFoundError("Belirtilen TLS sertifika veya anahtar dosyası bulunamadı.")
                    tls_fp = _cert_sha256_fingerprint(c_path)
                    tls_mode = "https_custom"
                else:
                    base_dir = Path(getattr(self._backend, "base_dir", Path(".")))
                    c_path, k_path, tls_fp = ensure_local_tls_cert(base_dir / "tls", detect_lan_ipv4())
                    tls_mode = "https_self_signed"
                ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ssl_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
                ssl_ctx.load_cert_chain(certfile=str(c_path), keyfile=str(k_path))

            handler_cls = self._handler_factory(self._backend, lan_mode=True)
            httpd = None
            if port > 0:
                httpd = _QuietRemoteHTTPServer(("0.0.0.0", int(port)), handler_cls)
            else:
                try:
                    httpd = _QuietRemoteHTTPServer(("0.0.0.0", 18766), handler_cls)
                except OSError:
                    httpd = _QuietRemoteHTTPServer(("0.0.0.0", 0), handler_cls)
            if ssl_ctx is not None:
                try:
                    httpd.socket = ssl_ctx.wrap_socket(httpd.socket, server_side=True)
                except Exception:
                    httpd.server_close()
                    raise
            httpd.daemon_threads = True
            self._httpd = httpd
            self._port = int(httpd.server_address[1])
            self._started_at = int(time.time())
            self._tls_enabled = bool(ssl_ctx is not None)
            self._tls_mode = tls_mode
            self._tls_fingerprint = tls_fp
            self._thread = threading.Thread(target=httpd.serve_forever, daemon=True, name="polyoffice-lan-http")
            self._thread.start()
            self.create_pairing_code(ttl_sec=180)
            return self.status()

    def enable_tunnel(
        self,
        *,
        port: int = 0,
        cloudflared_bin: str | None = None,
        startup_timeout: float = 20.0,
        tunnel_runner=None,
    ) -> dict:
        """Start an isolated loopback-only `lan_mode=True, tunnel_mode=True` server behind a
        Cloudflare Quick Tunnel (`https://<random>.trycloudflare.com`) guarded by ProcessTreeGuard + 6-digit PIN."""
        with self._lock:
            if self._tunnel_httpd is not None and self._tunnel_host:
                return self.status()

        # Respect Offline (0-internet) mode strictly
        net_fn = getattr(self._backend, "_network_mode", None)
        if callable(net_fn) and str(net_fn() or "").lower() == "offline":
            raise ValueError(
                "✈ Çevrimdışı Mod (0 İnternet) aktif — Ev Dışı Cloudflare Tüneli açılamaz. "
                "Önce Ayarlar'dan İnternet modunu değiştirin."
            )

        base_dir = Path(getattr(self._backend, "base_dir", Path(".")))
        cf_bin = str(cloudflared_bin).strip() if cloudflared_bin else (find_cloudflared(base_dir) or "")
        if not cf_bin and tunnel_runner is None:
            raise FileNotFoundError(
                "cloudflared.exe bulunamadı. Taşınabilir cloudflared.exe dosyasını "
                f"'{base_dir / 'bin' / 'cloudflared.exe'}' içine koyabilir veya `winget install Cloudflare.cloudflared` ile kurabilirsiniz."
            )

        # 1. Start dedicated loopback-only remote listener (NEVER touches desktop 127.0.0.1:18765!)
        try:
            handler_cls = self._handler_factory(self._backend, lan_mode=True, tunnel_mode=True)
        except TypeError:
            handler_cls = self._handler_factory(self._backend, lan_mode=True)
        t_httpd = ThreadingHTTPServer(("127.0.0.1", int(port or 0)), handler_cls)
        t_httpd.daemon_threads = True
        t_port = int(t_httpd.server_address[1])
        t_thread = threading.Thread(target=t_httpd.serve_forever, daemon=True, name="polyoffice-tunnel-http")
        t_thread.start()

        proc: subprocess.Popen | None = None
        guard: ProcessTreeGuard | None = None
        found_url = ""
        found_host = ""
        err_tail: list[str] = []
        ready_ev = threading.Event()

        def _cleanup_failed() -> None:
            if proc is not None and guard is not None:
                try:
                    guard.terminate(proc)
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
                try:
                    guard.close()
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            elif proc is not None:
                try:
                    proc.terminate()
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            try:
                t_httpd.shutdown()
                t_httpd.server_close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

        try:
            if tunnel_runner is not None:
                # Deterministic test hook: returns (url, proc_or_none, guard_or_none)
                raw_u, proc, guard = tunnel_runner(t_port)
                found_url, found_host = parse_trycloudflare_url(raw_u)
                if not found_host:
                    raise RuntimeError(f"Geçersiz tünel adresi döndürüldü: {raw_u}")
            else:
                cmd = [
                    cf_bin,
                    "tunnel",
                    "--url",
                    f"http://127.0.0.1:{t_port}",
                    "--no-autoupdate",
                ]
                guard = ProcessTreeGuard()
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    **silent_windows_popen_kwargs(),
                )
                guard.assign(proc)

                def _watch_tunnel_output() -> None:
                    nonlocal found_url, found_host
                    stream = proc.stdout if proc is not None else None
                    if stream is None:
                        ready_ev.set()
                        return
                    try:
                        for raw_line in iter(stream.readline, b""):
                            if not raw_line:
                                break
                            line = raw_line.decode("utf-8", errors="replace").strip()
                            if line:
                                err_tail.append(line[:200])
                                if len(err_tail) > 20:
                                    del err_tail[:-20]
                                if not found_host:
                                    u, h = parse_trycloudflare_url(line)
                                    if h:
                                        found_url, found_host = u, h
                                        ready_ev.set()
                    except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
                    finally:
                        ready_ev.set()

                threading.Thread(target=_watch_tunnel_output, daemon=True, name="polyoffice-cloudflared-log").start()
                ready_ev.wait(timeout=max(3.0, float(startup_timeout or 20.0)))
                if not found_host:
                    tail_txt = " | ".join(err_tail[-4:])[:260]
                    raise RuntimeError(
                        "Cloudflare Quick Tunnel adresi alınamadı (internet bağlantısını kontrol edin)."
                        + (f" Detay: {tail_txt}" if tail_txt else "")
                    )
        except Exception:
            _cleanup_failed()
            raise

        with self._lock:
            if not getattr(self._backend, "remote_token", ""):
                self._backend.remote_token = secrets.token_urlsafe(24)
            self._tunnel_httpd = t_httpd
            self._tunnel_thread = t_thread
            self._tunnel_port = t_port
            self._tunnel_proc = proc
            self._tunnel_guard = guard
            self._tunnel_url = found_url
            self._tunnel_host = found_host
            self._tunnel_started_at = int(time.time())
            self._tunnel_pin = f"{secrets.randbelow(1_000_000):06d}"
            self._tunnel_last_error = ""
            self.create_pairing_code(ttl_sec=180)
        return self.status()

    def disable_tunnel(self) -> dict:
        """Stop the Cloudflare Quick Tunnel immediately and revoke all tunnel device sessions."""
        removed_tokens: list[str] = []
        with self._lock:
            t_httpd = self._tunnel_httpd
            proc = self._tunnel_proc
            guard = self._tunnel_guard
            self._tunnel_httpd = None
            self._tunnel_thread = None
            self._tunnel_port = 0
            self._tunnel_proc = None
            self._tunnel_guard = None
            self._tunnel_url = ""
            self._tunnel_host = ""
            self._tunnel_started_at = 0
            self._tunnel_pin = ""
            self.tunnel_auth_guard.clear_clients()
            for tok, rec in list(self._device_sessions.items()):
                if rec.get("via") == "tunnel" or tok.startswith("tun-"):
                    self._device_sessions.pop(tok, None)
                    removed_tokens.append(tok)
            if self._httpd is None:
                self._backend.remote_token = ""
                self._pairing_codes.clear()
                self._device_sessions.clear()
        sse = getattr(self._backend, "sse", None)
        if sse is not None and hasattr(sse, "revoke_lan"):
            if self._httpd is None:
                sse.revoke_lan()
            else:
                for tok in removed_tokens:
                    sse.revoke_lan(session_token=tok)
        if proc is not None and guard is not None:
            try:
                guard.terminate(proc)
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            try:
                guard.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        elif proc is not None:
            try:
                proc.terminate()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        elif guard is not None:
            try:
                guard.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        if t_httpd is not None:
            try:
                t_httpd.shutdown()
                t_httpd.server_close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        return self.status()

    def rotate_token(self) -> dict:
        with self._lock:
            if self._httpd is None and self._tunnel_httpd is None:
                raise ValueError("Önce Telefon / Uzak Erişim modunu açın.")
            self._backend.remote_token = secrets.token_urlsafe(24)
            if self._tunnel_httpd is not None:
                self._tunnel_pin = f"{secrets.randbelow(1_000_000):06d}"
            self._pairing_codes.clear()
            self._device_sessions.clear()
            self.auth_guard.clear_clients()
            self.tunnel_auth_guard.clear_clients()
            self.create_pairing_code(ttl_sec=180)
        sse = getattr(self._backend, "sse", None)
        if sse is not None and hasattr(sse, "revoke_lan"):
            sse.revoke_lan()
        return self.status()

    def disable_lan(self) -> dict:
        """Stop ONLY the local Wi-Fi/LAN listener while keeping an active Cloudflare Tunnel intact."""
        removed_tokens: list[str] = []
        with self._lock:
            httpd = self._httpd
            self._httpd = None
            self._port = 0
            self._started_at = 0
            self._tls_enabled = False
            self._tls_mode = "http"
            self._tls_fingerprint = ""
            self.auth_guard.clear_clients()
            for tok, rec in list(self._device_sessions.items()):
                if rec.get("via", "lan") != "tunnel" and not tok.startswith("tun-"):
                    self._device_sessions.pop(tok, None)
                    removed_tokens.append(tok)
            if self._tunnel_httpd is None:
                self._backend.remote_token = ""
                self._pairing_codes.clear()
                self._device_sessions.clear()
        sse = getattr(self._backend, "sse", None)
        if sse is not None and hasattr(sse, "revoke_lan"):
            if self._tunnel_httpd is None:
                sse.revoke_lan()
            else:
                for tok in removed_tokens:
                    sse.revoke_lan(session_token=tok)
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        return self.status()

    def disable(self) -> dict:
        # Always stop Cloudflare Tunnel + child process tree first
        self.disable_tunnel()
        with self._lock:
            httpd = self._httpd
            self._httpd = None
            self._port = 0
            self._started_at = 0
            self._tls_enabled = False
            self._tls_mode = "http"
            self._tls_fingerprint = ""
            self._backend.remote_token = ""
            self._pairing_codes.clear()
            self._device_sessions.clear()
            self.auth_guard.clear_clients()
        sse = getattr(self._backend, "sse", None)
        if sse is not None and hasattr(sse, "revoke_lan"):
            sse.revoke_lan()
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        return self.status()

    def status(self) -> dict:
        ips = detect_lan_ipv4()
        primary_ip = ips[0] if ips else "127.0.0.1"
        base_dir = Path(getattr(self._backend, "base_dir", Path(".")))
        cf_path = find_cloudflared(base_dir) or ""
        now_m = time.monotonic()
        with self._lock:
            lan_enabled = self._httpd is not None
            port = self._port
            started_at = self._started_at
            tls_enabled = self._tls_enabled
            tls_mode = self._tls_mode
            tls_fp = self._tls_fingerprint
            tun_enabled = self._tunnel_httpd is not None and bool(self._tunnel_host)
            tun_url = self._tunnel_url if tun_enabled else ""
            tun_host = self._tunnel_host if tun_enabled else ""
            tun_port = self._tunnel_port if tun_enabled else 0
            tun_started_at = self._tunnel_started_at if tun_enabled else 0
            tun_pin = self._tunnel_pin if tun_enabled else ""
            tok = str(getattr(self._backend, "remote_token", "") or "")
            self._pairing_codes = {
                c: info
                for c, info in self._pairing_codes.items()
                if (info["expires"] if isinstance(info, dict) else float(info)) > now_m
            }
            active_pair_code = next(iter(self._pairing_codes.keys()), "")
            if active_pair_code:
                pinfo = self._pairing_codes[active_pair_code]
                exp_v = pinfo["expires"] if isinstance(pinfo, dict) else float(pinfo)
                pair_rem = int(max(0, exp_v - now_m))
            else:
                pair_rem = 0

        any_active = (lan_enabled and port and tok) or (tun_enabled and tun_url and tok)
        if not any_active:
            return {
                "enabled": False,
                "lan_enabled": False,
                "any_remote_enabled": False,
                "scheme": "http",
                "tls_enabled": False,
                "tls_mode": "http",
                "tls_fingerprint": "",
                "tls_available": bool(_find_openssl()),
                "ip": primary_ip,
                "ips": ips,
                "port": 0,
                "url": "",
                "pairing_url": "",
                "pairing_expires_in": 0,
                "qr_svg": "",
                "started_at": 0,
                "clients": [],
                "sessions": [],
                "blocked_ips": 0,
                "cloudflared_available": bool(cf_path),
                "cloudflared_path": cf_path,
                "tunnel_enabled": False,
                "tunnel_url": "",
                "tunnel_host": "",
                "tunnel_port": 0,
                "tunnel_started_at": 0,
                "tunnel_pin": "",
                "tunnel_pairing_url": "",
                "tunnel_qr_svg": "",
                "tunnel_blocked_ips": 0,
            }
        if not active_pair_code:
            active_pair_code, pair_rem = self.create_pairing_code(ttl_sec=180)
        scheme = "https" if tls_enabled else "http"
        url = f"{scheme}://{primary_ip}:{port}/?token={tok}" if (lan_enabled and port) else ""
        pairing_url = f"{scheme}://{primary_ip}:{port}/?pair={active_pair_code}" if (lan_enabled and port) else ""
        svg = qr_svg(pairing_url) if pairing_url else ""
        tun_pairing_url = f"{tun_url}/?pair={active_pair_code}" if tun_enabled else ""
        tun_qr_svg = qr_svg(tun_pairing_url) if tun_pairing_url else ""
        return {
            "enabled": bool(lan_enabled),
            "lan_enabled": bool(lan_enabled),
            "any_remote_enabled": bool(lan_enabled or tun_enabled),
            "scheme": scheme,
            "tls_enabled": tls_enabled,
            "tls_mode": tls_mode,
            "tls_fingerprint": tls_fp,
            "tls_available": bool(_find_openssl()),
            "ip": primary_ip,
            "ips": ips,
            "port": port,
            "url": url,
            "pairing_url": pairing_url,
            "pairing_expires_in": pair_rem,
            "base_url": f"{scheme}://{primary_ip}:{port}" if (lan_enabled and port) else tun_url,
            "qr_svg": svg,
            "started_at": started_at or tun_started_at,
            "clients": self.auth_guard.list_clients() + self.tunnel_auth_guard.list_clients(),
            "sessions": self.list_device_sessions(),
            "blocked_ips": self.auth_guard.blocked_count() + self.tunnel_auth_guard.blocked_count(),
            "cloudflared_available": bool(cf_path),
            "cloudflared_path": cf_path,
            "tunnel_enabled": bool(tun_enabled),
            "tunnel_url": tun_url,
            "tunnel_host": tun_host,
            "tunnel_port": tun_port,
            "tunnel_started_at": tun_started_at,
            "tunnel_pin": tun_pin,
            "tunnel_pairing_url": tun_pairing_url,
            "tunnel_qr_svg": tun_qr_svg,
            "tunnel_blocked_ips": self.tunnel_auth_guard.blocked_count(),
        }
