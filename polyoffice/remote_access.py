"""Opt-in Private LAN Remote Companion & Zero-Dependency Pure-Python QR SVG Encoder.

Security invariants:
- OFF by default: desktop server remains strictly bound to 127.0.0.1 unless user explicitly enables LAN mode.
- Uses a separate high-entropy `remote_token` (rotating/disabling immediately revokes all phone sessions without affecting desktop).
- Strictly accepts RFC1918 private LAN / loopback hosts and origins only.
- QR codes are generated 100% locally in pure Python (ISO/IEC 18004 Byte mode, ECC-L, Versions 1-8) so pairing URLs never touch any external service.
"""
from __future__ import annotations

import ipaddress
import secrets
import socket
import threading
import time
from http.server import ThreadingHTTPServer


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

class RemoteAccessController:
    """Manages an opt-in private Wi-Fi/LAN HTTP listener with independent revocable token."""

    def __init__(self, backend, handler_factory):
        self._backend = backend
        self._handler_factory = handler_factory
        self._lock = threading.RLock()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int = 0
        self._started_at: int = 0
        self.auth_guard = LanAuthGuard()
        self._pairing_codes: dict[str, float] = {}  # code -> expires_monotonic
        self._device_sessions: dict[str, dict] = {}  # session_token -> device record

    def create_pairing_code(self, *, ttl_sec: int = 180) -> tuple[str, int]:
        """Mint a short-lived, single-use pairing code for onboarding one phone/browser."""
        now = time.monotonic()
        with self._lock:
            self._pairing_codes = {c: exp for c, exp in self._pairing_codes.items() if exp > now}
            code = secrets.token_urlsafe(12)
            self._pairing_codes[code] = now + max(15, int(ttl_sec))
            return code, max(15, int(ttl_sec))

    def redeem_pairing_code(self, code: str, ip: str, user_agent: str = "", *, session_ttl_sec: int = 43_200) -> dict | None:
        """Atomically consume a single-use pairing code and issue a per-device revocable session."""
        raw = str(code or "").strip()
        if not raw:
            return None
        now_m = time.monotonic()
        wall = int(time.time())
        with self._lock:
            exp = self._pairing_codes.pop(raw, None)
            if exp is None or exp <= now_m:
                return None
            sess_tok = "dev-" + secrets.token_urlsafe(24)
            sess_id = "d-" + secrets.token_hex(4)
            rec = {
                "id": sess_id,
                "token": sess_tok,
                "ip": str(ip or "unknown"),
                "device": _short_ua(user_agent),
                "created_at": wall,
                "last_seen": wall,
                "expires_at": wall + max(300, int(session_ttl_sec)),
            }
            self._device_sessions[sess_tok] = rec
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

    @property
    def active(self) -> bool:
        with self._lock:
            return self._httpd is not None

    def enable(self, *, port: int = 0) -> dict:
        with self._lock:
            if self._httpd is not None:
                return self.status()
            token = secrets.token_urlsafe(24)
            self._backend.remote_token = token
            handler_cls = self._handler_factory(self._backend, lan_mode=True)
            httpd = None
            if port > 0:
                httpd = ThreadingHTTPServer(("0.0.0.0", int(port)), handler_cls)
            else:
                try:
                    httpd = ThreadingHTTPServer(("0.0.0.0", 18766), handler_cls)
                except OSError:
                    httpd = ThreadingHTTPServer(("0.0.0.0", 0), handler_cls)
            httpd.daemon_threads = True
            self._httpd = httpd
            self._port = int(httpd.server_address[1])
            self._started_at = int(time.time())
            self._thread = threading.Thread(target=httpd.serve_forever, daemon=True, name="polyoffice-lan-http")
            self._thread.start()
            self.create_pairing_code(ttl_sec=180)
            return self.status()

    def rotate_token(self) -> dict:
        with self._lock:
            if self._httpd is None:
                raise ValueError("Önce Telefon / Uzak Erişim modunu açın.")
            self._backend.remote_token = secrets.token_urlsafe(24)
            self._pairing_codes.clear()
            self._device_sessions.clear()
            self.auth_guard.clear_clients()
            self.create_pairing_code(ttl_sec=180)
        sse = getattr(self._backend, "sse", None)
        if sse is not None and hasattr(sse, "revoke_lan"):
            sse.revoke_lan()
        return self.status()

    def disable(self) -> dict:
        with self._lock:
            httpd = self._httpd
            self._httpd = None
            self._port = 0
            self._started_at = 0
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
            except Exception:
                pass
        return self.status()

    def status(self) -> dict:
        ips = detect_lan_ipv4()
        primary_ip = ips[0] if ips else "127.0.0.1"
        now_m = time.monotonic()
        with self._lock:
            enabled = self._httpd is not None
            port = self._port
            started_at = self._started_at
            tok = str(getattr(self._backend, "remote_token", "") or "")
            self._pairing_codes = {c: exp for c, exp in self._pairing_codes.items() if exp > now_m}
            active_pair_code = next(iter(self._pairing_codes.keys()), "")
            pair_rem = int(max(0, self._pairing_codes[active_pair_code] - now_m)) if active_pair_code else 0
        if not enabled or not port or not tok:
            return {
                "enabled": False,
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
            }
        if not active_pair_code:
            active_pair_code, pair_rem = self.create_pairing_code(ttl_sec=180)
        url = f"http://{primary_ip}:{port}/?token={tok}"
        pairing_url = f"http://{primary_ip}:{port}/?pair={active_pair_code}"
        svg = qr_svg(pairing_url)
        return {
            "enabled": True,
            "ip": primary_ip,
            "ips": ips,
            "port": port,
            "url": url,
            "pairing_url": pairing_url,
            "pairing_expires_in": pair_rem,
            "base_url": f"http://{primary_ip}:{port}",
            "qr_svg": svg,
            "started_at": started_at,
            "clients": self.auth_guard.list_clients(),
            "sessions": self.list_device_sessions(),
            "blocked_ips": self.auth_guard.blocked_count(),
        }
