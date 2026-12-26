r"""Allowlisted PC Filesystem Tool with Atomic Undo Backups and Audit Log.

Security invariants:
- Agents can ONLY read/search/edit/write strictly inside user-approved PC folders
  (`allowed_root`). Bare drive roots (C:\, D:\), bare HOME dirs, OS system dirs
  (Windows, Program Files, ProgramData), browser profile dirs, PolyOffice vault/data
  dirs, and sensitive secret files (.ssh, .aws, .env, *.pem, *.key, *.dpapi) are
  PERMANENTLY blocked even if nested inside an allowed folder.
- Symlinks and Windows NTFS reparse points/junctions are blocked to defeat escape attacks.
- Every write/edit atomically snapshots the prior file state into `agent_backups/` and
  records a unified diff + `fs_backup` row so ANY edit can be reversed in 1 click (Undo).
- Every tool call (allowed or blocked) is recorded in an immutable SQLite `fs_audit` log.
"""
from __future__ import annotations
import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)

from contextlib import contextmanager
import difflib
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import threading
import time
from uuid import uuid4

from .data_guard import reject_credentials
from .providers.process_guard import silent_windows_popen_kwargs

MAX_READ_BYTES = 768_000
MAX_WRITE_BYTES = 768_000
MAX_LIST_ENTRIES = 120
MAX_SEARCH_HITS = 50
MAX_SEARCH_FILES = 1500
MAX_DIFF_CHARS = 12_000
MAX_ALLOWED_ROOTS = 24

_FORBIDDEN_DIR_NAMES = frozenset(
    {
        ".ssh", ".aws", ".gnupg", ".gpg", ".kube", ".docker", ".git",
        ".azure", ".gcloud", ".config", "$recycle.bin", "system volume information",
        "windows", "program files", "program files (x86)", "programdata",
        "recovery", "perflogs",
    }
)
_FORBIDDEN_FILE_PATTERNS = (
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore",
    "*.dpapi", "id_rsa", "id_rsa.*", "id_ed25519", "id_ed25519.*", "credentials",
    "credentials.*", "ntuser.dat*", "login data", "cookies", "local state",
    "providers-vault.sqlite*", "vault.key",
)
_SKIP_WALK_DIRS = frozenset(
    {
        ".git", "node_modules", "__pycache__", ".venv", "venv", "library",
        "temp", "obj", "bin", ".vs", ".idea", "dist", "build", ".next",
    }
)

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS allowed_root(
        id TEXT PRIMARY KEY,
        path TEXT NOT NULL UNIQUE,
        label TEXT NOT NULL,
        read_only INTEGER NOT NULL DEFAULT 0,
        created_at INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS fs_backup(
        id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL DEFAULT '',
        path TEXT NOT NULL,
        op TEXT NOT NULL,
        existed_before INTEGER NOT NULL,
        backup_file TEXT NOT NULL DEFAULT '',
        old_sha256 TEXT NOT NULL DEFAULT '',
        new_sha256 TEXT NOT NULL DEFAULT '',
        diff_text TEXT NOT NULL DEFAULT '',
        undone INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'applied',
        model TEXT NOT NULL DEFAULT '',
        account_label TEXT NOT NULL DEFAULT '',
        project TEXT NOT NULL DEFAULT '',
        created_at INTEGER NOT NULL,
        undone_at INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE INDEX IF NOT EXISTS idx_fs_backup_created
       ON fs_backup(created_at DESC)""",
    """CREATE TABLE IF NOT EXISTS fs_audit(
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL DEFAULT '',
        tool TEXT NOT NULL,
        target_path TEXT NOT NULL,
        status TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        model TEXT NOT NULL DEFAULT '',
        created_at INTEGER NOT NULL
    )""",
)


def _sha_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _norm_case(path: Path) -> str:
    s = str(path.resolve())
    return s.casefold() if os.name == "nt" else s


def _is_reparse_or_symlink(p: Path) -> bool:
    try:
        st = p.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    if attrs & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
        # On Windows 11, OneDrive Known Folder Move (Desktop/Documents) sets cloud reparse tags
        # (IO_REPARSE_TAG_CLOUD*). Block actual symlink/junction/app-exec reparse points only.
        tag = getattr(st, "st_reparse_tag", 0)
        if tag == 0 or tag in (0xA000000C, 0xA0000003):  # SYMLINK, MOUNT_POINT (Junction)
            return True
        return False
    return False


def _is_sensitive_name(name: str) -> bool:
    low = (name or "").strip().lower()
    if not low:
        return False
    if low in _FORBIDDEN_DIR_NAMES:
        return True
    return any(fnmatch.fnmatch(low, pat) for pat in _FORBIDDEN_FILE_PATTERNS)


def _path_within(child: Path, parent: Path) -> bool:
    c = _norm_case(child)
    p = _norm_case(parent)
    if c == p:
        return True
    sep = os.sep
    return c.startswith(p.rstrip(sep) + sep)


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("wb", dir=target.parent, delete=False, suffix=".po_tmp") as tmp:
        tmp_path = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            tmp_path.unlink(missing_ok=True)
            raise
    try:
        last_err: OSError | None = None
        for attempt in range(4):
            try:
                os.replace(tmp_path, target)
                last_err = None
                break
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.04 * (attempt + 1))
        if last_err is not None:
            raise last_err
    finally:
        tmp_path.unlink(missing_ok=True)


def _css_braces_balanced(text: str) -> bool:
    """Fast O(n) brace balance checker for CSS ignoring /* comments */ and quoted strings."""
    depth = 0
    i = 0
    n = len(text)
    in_comment = False
    quote: str | None = None
    while i < n:
        ch = text[i]
        if in_comment:
            if ch == "*" and i + 1 < n and text[i + 1] == "/":
                in_comment = False
                i += 2
                continue
            i += 1
            continue
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote or ch == "\n":
                quote = None
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            in_comment = True
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return depth == 0 and not in_comment


def _verify_selfdev_integrity(target: Path, new_text: str) -> None:
    """Prevent AI self-development edits from bricking PolyOffice source or Web UI files.

    Active whenever writing inside a `polyoffice/` source tree:
    - `.py`: Python AST/bytecode syntax check (`compile`)
    - `.js`: `node --check` syntax verification (hidden subprocess, zero CMD flash)
    - `.json`: strict `json.loads` validation
    - `.css` (under `web_ui/`): balanced `{` / `}` validation
    - `web_ui/index.html`: ensures core HTML shell (`</html>` and `app.js`) stays intact
    """
    parts_low = [p.lower() for p in target.parts]
    if "polyoffice" not in parts_low:
        return
    suf = target.suffix.lower()
    name_low = target.name.lower()

    if suf == ".py":
        try:
            compile(new_text, str(target), "exec")
        except SyntaxError as syn_exc:
            raise ValueError(
                f"PolyOffice Öz-Koruma: '{target.name}' dosyasında Python sözdizimi hatası var "
                f"(satır {syn_exc.lineno}: {syn_exc.msg}). Uygulamanın bozulmaması için yazma engellendi; "
                "kodu düzeltip tekrar deneyin."
            ) from None
        return

    if suf == ".js":
        if not new_text.strip():
            raise ValueError(f"PolyOffice Öz-Koruma: '{target.name}' dosyası boş yazılamaz.")
        node_exe = shutil.which("node.exe" if os.name == "nt" else "node")
        if node_exe:
            fd, tmp_js = tempfile.mkstemp(prefix=".po-jschk-", suffix=".js")
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(new_text)
                proc = subprocess.run(
                    [node_exe, "--check", tmp_js],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=8,
                    **silent_windows_popen_kwargs(),
                )
                if proc.returncode != 0:
                    err_lines = [ln.strip() for ln in (proc.stderr or proc.stdout or "").splitlines() if ln.strip()]
                    detail = next((ln for ln in err_lines if "SyntaxError" in ln), err_lines[-1] if err_lines else "SyntaxError")
                    raise ValueError(
                        f"PolyOffice Öz-Koruma: '{target.name}' dosyasında JavaScript sözdizimi hatası var "
                        f"({detail[:180]}). Arayüzün çökmemesi için yazma engellendi; kodu düzeltip tekrar deneyin."
                    )
            except subprocess.TimeoutExpired:
                pass
            finally:
                try:
                    Path(tmp_js).unlink(missing_ok=True)
                except OSError:
                    pass
        return

    if suf == ".json":
        try:
            json.loads(new_text)
        except json.JSONDecodeError as jexc:
            raise ValueError(
                f"PolyOffice Öz-Koruma: '{target.name}' dosyasında geçersiz JSON var "
                f"(satır {jexc.lineno}: {jexc.msg}). Yazma engellendi."
            ) from None
        return

    if suf == ".css" and "web_ui" in parts_low:
        if not new_text.strip() or not _css_braces_balanced(new_text):
            raise ValueError(
                f"PolyOffice Öz-Koruma: '{target.name}' dosyasında dengesiz CSS süslü parantezi ({{ / }}) veya boş içerik var. "
                "Arayüzün bozulmaması için yazma engellendi."
            )
        return

    if name_low == "index.html" and "web_ui" in parts_low:
        low_html = new_text.lower()
        if "</html>" not in low_html or "app.js" not in low_html:
            raise ValueError(
                "PolyOffice Öz-Koruma: 'index.html' ana kabuğu eksik (`</html>` veya `app.js` bağlantısı yok). "
                "Arayüzün kilitlenmemesi için yazma engellendi."
            )


class UndoConflictError(Exception):
    """Raised when undoing a backup would overwrite newer user edits or unexpected file state."""

    def __init__(self, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.details = dict(details or {})


class PCFilesystemGuard:
    """Allowlisted PC file access with automatic Undo backups and immutable Audit Log."""

    def __init__(
        self,
        base_dir: Path | str,
        *,
        extra_forbidden: tuple[Path, ...] = (),
        workspace_base: Path | str | None = None,
    ):
        self.base_dir = Path(base_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.backup_dir = self.base_dir / "agent_backups"
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.workspace_base = Path(workspace_base).resolve() if workspace_base is not None else None
        self.db_path = self.base_dir / "agent-fs.sqlite"
        self._lock = threading.RLock()
        self._path_locks: dict[str, threading.RLock] = {}
        self.db = sqlite3.connect(self.db_path, timeout=10.0, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self._lock:
            self.db.execute("PRAGMA busy_timeout=5000")

        # Permanently protected directories that must NEVER be exposed to any AI agent
        protected: list[Path] = [self.base_dir]
        for p in extra_forbidden:
            try:
                protected.append(Path(p).resolve())
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        if os.name == "nt":
            for env_key in ("WINDIR", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
                val = os.environ.get(env_key)
                if val:
                    protected.append(Path(val).resolve())
            local_app = os.environ.get("LOCALAPPDATA")
            if local_app:
                la = Path(local_app)
                for sub in (
                    "PolyOffice",
                    "PolyOfficeDemo",
                    Path("Google") / "Chrome" / "User Data",
                    Path("Microsoft") / "Edge" / "User Data",
                    Path("BraveSoftware") / "Brave-Browser" / "User Data",
                    Path("Microsoft") / "Credentials",
                    Path("Microsoft") / "Vault",
                ):
                    protected.append((la / sub).resolve())
            roam_app = os.environ.get("APPDATA")
            if roam_app:
                ra = Path(roam_app)
                for sub in (
                    Path("Microsoft") / "Credentials",
                    Path("Microsoft") / "Protect",
                    Path("Microsoft") / "Crypto",
                    Path("Mozilla") / "Firefox" / "Profiles",
                    Path("Opera Software"),
                ):
                    protected.append((ra / sub).resolve())
        else:
            for sys_dir in ("/etc", "/usr", "/bin", "/sbin", "/var", "/proc", "/sys", "/root"):
                protected.append(Path(sys_dir))
        self._protected_dirs = tuple(dict.fromkeys(protected))

        with self._lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
            for stmt in SCHEMA:
                self.db.execute(stmt)
            cols = {r[1] for r in self.db.execute("PRAGMA table_info(fs_backup)").fetchall()}
            if "status" not in cols:
                self.db.execute("ALTER TABLE fs_backup ADD COLUMN status TEXT NOT NULL DEFAULT 'applied'")
            if "project" not in cols:
                self.db.execute("ALTER TABLE fs_backup ADD COLUMN project TEXT NOT NULL DEFAULT ''")
            self.db.commit()
        self._reconcile_pending_backups()

    def _path_lock(self, target: Path) -> threading.RLock:
        key = _norm_case(target)
        with self._lock:
            lk = self._path_locks.get(key)
            if lk is None:
                lk = threading.RLock()
                self._path_locks[key] = lk
            return lk

    def _reconcile_pending_backups(self) -> None:
        """Resolve any crash-interrupted 'pending' fs_backup rows against the current file on disk."""
        with self._lock:
            rows = self.db.execute("SELECT * FROM fs_backup WHERE status='pending'").fetchall()
        if not rows:
            return
        updates: list[tuple[str, str]] = []
        for r in rows:
            p = Path(r["path"])
            is_delete = "delete" in str(r["op"] or "") and not str(r["new_sha256"] or "")
            try:
                exists = p.exists() and p.is_file()
                cur_sha = _sha_bytes(p.read_bytes()) if exists else ""
            except OSError:
                updates.append(("uncertain", r["id"]))
                continue
            if is_delete:
                if not exists:
                    updates.append(("applied", r["id"]))
                elif r["old_sha256"] and cur_sha == r["old_sha256"]:
                    updates.append(("aborted", r["id"]))
                else:
                    updates.append(("uncertain", r["id"]))
            else:
                if exists and r["new_sha256"] and cur_sha == r["new_sha256"]:
                    updates.append(("applied", r["id"]))
                elif (not r["existed_before"] and not exists) or (r["existed_before"] and exists and r["old_sha256"] and cur_sha == r["old_sha256"]):
                    updates.append(("aborted", r["id"]))
                else:
                    updates.append(("uncertain", r["id"]))
        if updates:
            with self._tx() as conn:
                conn.executemany("UPDATE fs_backup SET status=? WHERE id=?", updates)

    def close(self) -> None:
        with self._lock:
            try:
                self.db.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    @contextmanager
    def _tx(self):
        with self._lock:
            try:
                yield self.db
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

    def _log_audit(self, tool: str, target_path: str, status: str, detail: str = "", *, run_id: str = "", model: str = "") -> None:
        try:
            with self._tx() as conn:
                conn.execute(
                    """INSERT INTO fs_audit(run_id, tool, target_path, status, detail, model, created_at)
                       VALUES(?,?,?,?,?,?,?)""",
                    (run_id[:60], tool[:40], str(target_path)[:400], status[:24], str(detail)[:400], str(model)[:120], int(time.time())),
                )
        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    def _validate_root_candidate(self, raw_path: str) -> Path:
        raw = str(raw_path or "").strip().strip('"').strip("'")
        if not raw or any(ord(c) < 32 for c in raw):
            raise ValueError("Geçerli bir klasör yolu girin.")
        p = Path(raw).expanduser()
        if not p.is_absolute():
            raise ValueError("Tam (mutlak) bir klasör yolu gerekli (ör. D:\\Projeler\\Oyunum).")
        if not p.exists() or not p.is_dir():
            raise ValueError("Belirtilen klasör bulunamadı veya bir klasör değil.")
        if _is_reparse_or_symlink(p):
            raise ValueError("Sembolik bağlantı (symlink/junction) klasörlere izin verilmez.")
        resolved = p.resolve()

        # Block bare drive roots (C:\, D:\, /) and bare user home directory
        if resolved == resolved.parent:
            raise ValueError("Sürücü kök dizini (ör. C:\\) doğrudan eklenemez; daha spesifik bir çalışma klasörü seçin.")
        home = Path.home().resolve()
        if _norm_case(resolved) == _norm_case(home):
            raise ValueError("Ana kullanıcı klasörünün tamamı eklenemez; içindeki bir alt klasörü seçin.")
        if os.name == "nt":
            for bare_env in ("APPDATA", "LOCALAPPDATA"):
                bv = os.environ.get(bare_env)
                if bv and _norm_case(resolved) == _norm_case(Path(bv)):
                    raise ValueError("AppData kök dizini doğrudan eklenemez.")
            if _norm_case(resolved) == _norm_case(home / "AppData"):
                raise ValueError("AppData kök dizini doğrudan eklenemez.")

        # Block protected OS/vault dirs (neither inside them nor containing them!)
        for prot in self._protected_dirs:
            if _path_within(resolved, prot) or _path_within(prot, resolved):
                raise ValueError(f"Sistem veya güvenlik kasası klasörü izinli listeye eklenemez: {resolved}")

        for part in resolved.parts[1:]:
            if _is_sensitive_name(part):
                raise ValueError(f"Hassas sistem/kimlik klasörü izinli listeye eklenemez: {part}")
        return resolved

    # ------------------------------------------------------------------
    # ALLOWED ROOT MANAGEMENT
    # ------------------------------------------------------------------
    def list_roots(self, *, allowed_root_ids: list[str] | set[str] | tuple[str, ...] | None = None) -> list[dict]:
        allow_set = {str(x).strip() for x in allowed_root_ids if str(x).strip()} if allowed_root_ids is not None else None
        with self._lock:
            rows = self.db.execute("SELECT * FROM allowed_root ORDER BY created_at DESC, label ASC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                if allow_set is not None and d["id"] not in allow_set:
                    continue
                p = Path(d["path"])
                out.append(
                    {
                        "id": d["id"],
                        "path": d["path"],
                        "label": d["label"],
                        "read_only": bool(d["read_only"]),
                        "exists": p.is_dir(),
                        "created_at": d["created_at"],
                    }
                )
            return out

    def add_root(self, raw_path: str, *, label: str = "", read_only: bool = True) -> dict:
        resolved = self._validate_root_candidate(raw_path)
        raw_lbl = " ".join(str(label or "").split()).strip()[:80]
        lbl = raw_lbl or resolved.name
        rid = "root-" + str(uuid4())[:10]
        now = int(time.time())
        with self._tx() as conn:
            count = conn.execute("SELECT COUNT(*) FROM allowed_root").fetchone()[0]
            if count >= MAX_ALLOWED_ROOTS:
                raise ValueError(f"En fazla {MAX_ALLOWED_ROOTS} izinli klasör eklenebilir.")
            norm_str = str(resolved)
            existing = conn.execute("SELECT * FROM allowed_root").fetchall()
            for ex in existing:
                if _norm_case(Path(ex["path"])) == _norm_case(resolved):
                    # Preserve existing permission on re-add; never silently escalate read-only to read-write.
                    new_lbl = raw_lbl or ex["label"]
                    conn.execute(
                        "UPDATE allowed_root SET label=? WHERE id=?",
                        (new_lbl, ex["id"]),
                    )
                    row = conn.execute("SELECT * FROM allowed_root WHERE id=?", (ex["id"],)).fetchone()
                    return {**dict(row), "read_only": bool(row["read_only"]), "exists": True}
            conn.execute(
                "INSERT INTO allowed_root(id, path, label, read_only, created_at) VALUES(?,?,?,?,?)",
                (rid, norm_str, lbl, int(bool(read_only)), now),
            )
            row = conn.execute("SELECT * FROM allowed_root WHERE id=?", (rid,)).fetchone()
        self._log_audit("root_add", str(resolved), "ok", f"read_only={bool(read_only)}")
        return {**dict(row), "read_only": bool(row["read_only"]), "exists": True}

    def update_root(self, root_id: str, *, label: str | None = None, read_only: bool | None = None) -> dict:
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM allowed_root WHERE id=?", (root_id,)).fetchone()
            if not row:
                raise LookupError("İzinli klasör kaydı bulunamadı.")
            new_lbl = " ".join(str(label).split()).strip()[:80] if label is not None else row["label"]
            new_ro = int(bool(read_only)) if read_only is not None else row["read_only"]
            conn.execute("UPDATE allowed_root SET label=?, read_only=? WHERE id=?", (new_lbl or row["label"], new_ro, root_id))
            updated = conn.execute("SELECT * FROM allowed_root WHERE id=?", (root_id,)).fetchone()
        return {**dict(updated), "read_only": bool(updated["read_only"]), "exists": Path(updated["path"]).is_dir()}

    def remove_root(self, root_id: str) -> bool:
        with self._tx() as conn:
            row = conn.execute("SELECT path FROM allowed_root WHERE id=?", (root_id,)).fetchone()
            if not row:
                return False
            conn.execute("DELETE FROM allowed_root WHERE id=?", (root_id,))
        self._log_audit("root_remove", row["path"], "ok")
        return True

    # ------------------------------------------------------------------
    # PATH CONTAINMENT & SECURITY CHECK
    # ------------------------------------------------------------------
    def resolve_allowed_path(
        self,
        raw_path: str,
        *,
        write: bool = False,
        allowed_root_ids: list[str] | set[str] | tuple[str, ...] | None = None,
        full_access: bool = False,
    ) -> tuple[Path, dict]:
        raw = str(raw_path or "").strip().strip('"').strip("'")
        if not raw or any(ord(c) < 32 for c in raw):
            raise ValueError("Geçersiz dosya yolu.")
        roots = self.list_roots(allowed_root_ids=allowed_root_ids)
        if not full_access and not roots:
            if allowed_root_ids is not None:
                raise PermissionError("Bu Agent görevi için harici PC klasörü seçilmedi (yalnız aktif proje çalışma alanı erişilebilir).")
            raise PermissionError("Agent için henüz hiç izinli PC klasörü eklenmedi. Önce 'Agent & PC' ekranından bir klasör ekleyin.")

        cand = Path(raw).expanduser()
        if not cand.is_absolute():
            if len(roots) == 1:
                cand = Path(roots[0]["path"]) / cand
            elif roots:
                # Try matching first allowed root where the relative path already exists
                matched_rel = None
                for r in roots:
                    probe = Path(r["path"]) / cand
                    if probe.exists():
                        matched_rel = probe
                        break
                cand = matched_rel or (Path(roots[0]["path"]) / cand)
            else:
                raise ValueError("Tam Yetki modunda harici yol için tam dosya/klasör yolu (ör. C:\\Projeler\\...) verilmelidir.")

        # Check every existing ancestor + target for symlinks/reparse points BEFORE resolving
        for ancestor in (cand, *cand.parents):
            if ancestor.exists() and _is_reparse_or_symlink(ancestor):
                raise PermissionError("Sembolik bağlantı (symlink/junction) güvenlik gereği engellendi.")

        resolved = cand.resolve()

        if full_access:
            # Even in Full Dev Mode: permanently block drive roots, OS system dirs, DPAPI vault, browser profiles, and secret files!
            if resolved == resolved.parent or len(resolved.parts) <= 1:
                raise PermissionError("Kök disk sürücüsüne (C:\\ vb.) doğrudan erişim güvenlik gereği yasaktır.")
            for prot in self._protected_dirs:
                if _path_within(resolved, prot):
                    raise PermissionError("Sistem veya güvenlik kasası yoluna erişim Tam Yetki modunda bile kalıcı olarak yasaklıdır.")
            for part in resolved.parts[1:]:
                if _is_sensitive_name(part):
                    raise PermissionError(f"Hassas dosya/klasör adı güvenlik gereği engellendi: {part}")
            matched_root = {
                "id": "full-pc",
                "path": str(resolved if resolved.is_dir() else resolved.parent),
                "label": "Tam Yetki (PC)",
                "read_only": False,
                "exists": True,
            }
            return resolved, matched_root

        # Find containing allowed root
        matched_root = None
        for r in roots:
            rp = Path(r["path"]).resolve()
            if _path_within(resolved, rp):
                matched_root = r
                break
        if matched_root is None:
            raise PermissionError(f"Erişim reddedildi: '{resolved}' izinli PC klasörlerinin dışında.")
        if write and matched_root["read_only"]:
            raise PermissionError(f"Yazma reddedildi: '{matched_root['label']}' klasörü salt-okunur (read-only) modda.")

        # Re-verify against permanently forbidden OS/vault/secret paths
        for prot in self._protected_dirs:
            if _path_within(resolved, prot):
                raise PermissionError("Sistem veya güvenlik kasası yoluna erişim kalıcı olarak yasaklıdır.")

        root_path = Path(matched_root["path"]).resolve()
        rel_parts = resolved.relative_to(root_path).parts
        for part in rel_parts:
            if _is_sensitive_name(part):
                raise PermissionError(f"Hassas dosya/klasör adı güvenlik gereği engellendi: {part}")

        return resolved, matched_root

    # ------------------------------------------------------------------
    # PC FILESYSTEM TOOLS FOR UNIVERSAL AGENT
    # ------------------------------------------------------------------
    def list_dir(
        self,
        raw_path: str,
        *,
        max_entries: int = 80,
        run_id: str = "",
        model: str = "",
        allowed_root_ids: list[str] | set[str] | tuple[str, ...] | None = None,
        full_access: bool = False,
    ) -> dict:
        try:
            target, root = self.resolve_allowed_path(
                raw_path, write=False, allowed_root_ids=allowed_root_ids, full_access=full_access
            )
            if not target.exists() or not target.is_dir():
                raise FileNotFoundError(f"Klasör bulunamadı: {target}")
            cap = max(1, min(MAX_LIST_ENTRIES, int(max_entries or 80)))
            entries = []
            truncated = False
            for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
                if _is_sensitive_name(child.name) or _is_reparse_or_symlink(child):
                    continue
                if len(entries) >= cap:
                    truncated = True
                    break
                is_dir = child.is_dir()
                size = 0
                if not is_dir:
                    try:
                        size = child.stat().st_size
                    except OSError:
                        size = 0
                entries.append({"name": child.name, "path": str(child), "is_dir": is_dir, "bytes": size})
            self._log_audit("fs_list", str(target), "ok", f"{len(entries)} öğe", run_id=run_id, model=model)
            return {"path": str(target), "root": root["label"], "entries": entries, "truncated": truncated}
        except Exception as exc:
            self._log_audit("fs_list", raw_path, "blocked", str(exc), run_id=run_id, model=model)
            raise

    def search_files(
        self,
        raw_path: str,
        query: str,
        *,
        glob_pattern: str = "*",
        max_hits: int = 35,
        run_id: str = "",
        model: str = "",
        allowed_root_ids: list[str] | set[str] | tuple[str, ...] | None = None,
        full_access: bool = False,
    ) -> dict:
        try:
            target, root = self.resolve_allowed_path(
                raw_path, write=False, allowed_root_ids=allowed_root_ids, full_access=full_access
            )
            if not target.exists() or not target.is_dir():
                raise FileNotFoundError(f"Arama klasörü bulunamadı: {target}")
            q = str(query or "").strip()
            if not q:
                raise ValueError("Arama metni boş olamaz.")
            q_low = q.lower()
            pat = str(glob_pattern or "*").strip() or "*"
            cap = max(1, min(MAX_SEARCH_HITS, int(max_hits or 35)))
            hits = []
            scanned = 0

            for dirpath, dirnames, filenames in os.walk(target):
                # Prune forbidden & heavy build folders in-place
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
                    if q_low in fname.lower():
                        hits.append({"path": str(fpath), "line": 0, "match": f"[dosya adı] {fname}"})
                        if len(hits) >= cap:
                            break
                    try:
                        st = fpath.stat()
                        if st.st_size > MAX_READ_BYTES:
                            continue
                        raw = fpath.read_bytes()
                        if b"\x00" in raw[:4096]:
                            continue
                        text = raw.decode("utf-8", errors="ignore")
                    except OSError:
                        continue
                    for idx, line in enumerate(text.splitlines(), 1):
                        if q_low in line.lower():
                            snippet = line.strip()[:200]
                            try:
                                reject_credentials(snippet)
                            except ValueError:
                                snippet = "[hassas satır gizlendi]"
                            hits.append({"path": str(fpath), "line": idx, "match": snippet})
                            if len(hits) >= cap:
                                break
                    if len(hits) >= cap:
                        break
                if len(hits) >= cap or scanned > MAX_SEARCH_FILES:
                    break

            self._log_audit("fs_search", str(target), "ok", f"q={q[:40]} hits={len(hits)}", run_id=run_id, model=model)
            return {"path": str(target), "query": q, "scanned_files": scanned, "hits": hits}
        except Exception as exc:
            self._log_audit("fs_search", raw_path, "blocked", str(exc), run_id=run_id, model=model)
            raise

    def read_file(
        self,
        raw_path: str,
        *,
        start_line: int = 1,
        end_line: int = 220,
        run_id: str = "",
        model: str = "",
        allowed_root_ids: list[str] | set[str] | tuple[str, ...] | None = None,
        full_access: bool = False,
    ) -> dict:
        try:
            target, root = self.resolve_allowed_path(
                raw_path, write=False, allowed_root_ids=allowed_root_ids, full_access=full_access
            )
            if not target.exists() or not target.is_file():
                raise FileNotFoundError(f"Dosya bulunamadı: {target}")
            st = target.stat()
            if st.st_size > MAX_READ_BYTES:
                raise ValueError(f"Dosya tek seferde okuma sınırını ({MAX_READ_BYTES // 1000} KB) aşıyor.")
            raw = target.read_bytes()
            if b"\x00" in raw[:4096]:
                raise ValueError("İkili (binary) dosya okunamaz; yalnızca UTF-8 metin dosyaları desteklenir.")
            text = raw.decode("utf-8-sig", errors="replace")
            all_lines = text.splitlines()
            total = len(all_lines)
            s_ln = max(1, int(start_line or 1))
            e_ln = min(total, max(s_ln, int(end_line or (s_ln + 249))))
            if e_ln - s_ln > 400:
                e_ln = s_ln + 400
            excerpt = "\n".join(f"{i}: {all_lines[i - 1]}" for i in range(s_ln, e_ln + 1)) if total else ""
            if excerpt:
                reject_credentials(excerpt)
            self._log_audit("fs_read", str(target), "ok", f"lines {s_ln}-{e_ln}/{total}", run_id=run_id, model=model)
            return {
                "path": str(target),
                "root": root["label"],
                "total_lines": total,
                "start_line": s_ln,
                "end_line": e_ln,
                "truncated": e_ln < total,
                "sha256": _sha_bytes(raw)[:12],
                "content": excerpt,
            }
        except Exception as exc:
            self._log_audit("fs_read", raw_path, "blocked", str(exc), run_id=run_id, model=model)
            raise

    def _record_backup_and_write(
        self,
        target: Path,
        new_text: str,
        *,
        op: str,
        run_id: str = "",
        model: str = "",
        account_label: str = "",
        project: str = "",
    ) -> dict:
        if "\x00" in new_text:
            raise ValueError("İkili NUL karakteri yazılamaz.")
        new_bytes = new_text.encode("utf-8")
        if len(new_bytes) > MAX_WRITE_BYTES:
            raise ValueError(f"Yazılacak içerik {MAX_WRITE_BYTES // 1000} KB sınırını aşıyor.")
        reject_credentials(new_text)

        # Self-Development Integrity Shield: protect PolyOffice's own source/UI files
        # (.py, .js, .json, .css, index.html) so AI self-development can NEVER brick the running app!
        _verify_selfdev_integrity(target, new_text)

        with self._path_lock(target):
            existed = target.exists() and target.is_file()
            old_bytes = b""
            old_text = ""
            backup_name = ""
            bid = "bak-" + str(uuid4())[:12]

            if existed:
                if target.stat().st_size > MAX_WRITE_BYTES * 2:
                    raise ValueError("Hedef dosya yedekleme sınırını aşıyor.")
                old_bytes = target.read_bytes()
                if b"\x00" in old_bytes[:4096]:
                    raise ValueError("İkili (binary) dosya düzenlenemez.")
                old_text = old_bytes.decode("utf-8", errors="replace")
                backup_name = f"{bid}.bak"
                _atomic_write_bytes(self.backup_dir / backup_name, old_bytes)

            diff_lines = list(
                difflib.unified_diff(
                    old_text.splitlines(),
                    new_text.splitlines(),
                    fromfile=f"a/{target.name}" if existed else "/dev/null",
                    tofile=f"b/{target.name}",
                    lineterm="",
                    n=2,
                )
            )
            diff_text = "\n".join(diff_lines)[:MAX_DIFF_CHARS]
            old_sha = _sha_bytes(old_bytes) if existed else ""
            new_sha = _sha_bytes(new_bytes)
            now = int(time.time())

            # Persist pending backup intent BEFORE modifying target so a crash never hides recovery data.
            with self._tx() as conn:
                conn.execute(
                    """INSERT INTO fs_backup(
                           id, run_id, path, op, existed_before, backup_file, old_sha256, new_sha256,
                           diff_text, undone, status, model, account_label, project, created_at, undone_at
                       ) VALUES(?,?,?,?,?,?,?,?,?,0,'pending',?,?,?,?,0)""",
                    (
                        bid,
                        run_id[:60],
                        str(target),
                        op,
                        int(existed),
                        backup_name,
                        old_sha,
                        new_sha,
                        diff_text,
                        str(model)[:120],
                        str(account_label)[:120],
                        str(project)[:120],
                        now,
                    ),
                )
            try:
                _atomic_write_bytes(target, new_bytes)
            except Exception:
                with self._tx() as conn:
                    conn.execute("UPDATE fs_backup SET status='failed' WHERE id=?", (bid,))
                raise
            with self._tx() as conn:
                conn.execute("UPDATE fs_backup SET status='applied' WHERE id=?", (bid,))

        self._log_audit(op, str(target), "ok", f"backup={bid} bytes={len(new_bytes)}", run_id=run_id, model=model)
        return {
            "backup_id": bid,
            "path": str(target),
            "op": op,
            "existed_before": existed,
            "bytes": len(new_bytes),
            "diff": diff_text,
            "can_undo": True,
        }

    def _record_backup_and_delete(
        self,
        target: Path,
        *,
        op: str = "ws_delete",
        run_id: str = "",
        model: str = "",
        account_label: str = "",
        project: str = "",
    ) -> dict:
        with self._path_lock(target):
            if not target.exists() or not target.is_file():
                raise FileNotFoundError(f"Silinecek dosya bulunamadı: {target}")
            if target.stat().st_size > MAX_WRITE_BYTES * 2:
                raise ValueError("Silinecek dosya yedekleme sınırını aşıyor.")
            old_bytes = target.read_bytes()
            if b"\x00" in old_bytes[:4096]:
                raise ValueError("İkili (binary) dosya bu araçla silinemez.")
            old_text = old_bytes.decode("utf-8", errors="replace")
            bid = "bak-" + str(uuid4())[:12]
            backup_name = f"{bid}.bak"
            _atomic_write_bytes(self.backup_dir / backup_name, old_bytes)

            diff_lines = list(
                difflib.unified_diff(
                    old_text.splitlines(),
                    [],
                    fromfile=f"a/{target.name}",
                    tofile="/dev/null",
                    lineterm="",
                    n=2,
                )
            )
            diff_text = "\n".join(diff_lines)[:MAX_DIFF_CHARS]
            old_sha = _sha_bytes(old_bytes)
            now = int(time.time())
            with self._tx() as conn:
                conn.execute(
                    """INSERT INTO fs_backup(
                           id, run_id, path, op, existed_before, backup_file, old_sha256, new_sha256,
                           diff_text, undone, status, model, account_label, project, created_at, undone_at
                       ) VALUES(?,?,?,?,1,?,?,?,?,0,'pending',?,?,?,?,0)""",
                    (
                        bid,
                        run_id[:60],
                        str(target),
                        op,
                        backup_name,
                        old_sha,
                        "",
                        diff_text,
                        str(model)[:120],
                        str(account_label)[:120],
                        str(project)[:120],
                        now,
                    ),
                )
            try:
                target.unlink()
            except Exception:
                with self._tx() as conn:
                    conn.execute("UPDATE fs_backup SET status='failed' WHERE id=?", (bid,))
                raise
            with self._tx() as conn:
                conn.execute("UPDATE fs_backup SET status='applied' WHERE id=?", (bid,))
        self._log_audit(op, str(target), "ok", f"backup={bid} deleted", run_id=run_id, model=model)
        return {
            "backup_id": bid,
            "path": str(target),
            "op": op,
            "existed_before": True,
            "deleted": True,
            "diff": diff_text,
            "can_undo": True,
        }

    def edit_file(
        self,
        raw_path: str,
        target_text: str,
        replacement: str,
        *,
        replace_all: bool = False,
        run_id: str = "",
        model: str = "",
        account_label: str = "",
        project: str = "",
        allowed_root_ids: list[str] | set[str] | tuple[str, ...] | None = None,
        full_access: bool = False,
    ) -> dict:
        try:
            target, _ = self.resolve_allowed_path(
                raw_path, write=True, allowed_root_ids=allowed_root_ids, full_access=full_access
            )
            if not target.exists() or not target.is_file():
                raise FileNotFoundError(f"Düzenlenecek dosya bulunamadı: {target}")
            if not target_text:
                raise ValueError("Değiştirilecek hedef metin (target) boş olamaz.")
            raw = target.read_bytes()
            if b"\x00" in raw[:4096]:
                raise ValueError("İkili dosya düzenlenemez.")
            has_bom = raw.startswith(b"\xef\xbb\xbf")
            raw_body = raw[3:] if has_bom else raw
            original_raw = raw_body.decode("utf-8", errors="replace")
            uses_crlf = "\r\n" in original_raw
            # Normalize CRLF -> LF for matching so LLM multi-line edits work on Windows CRLF & BOM files
            norm_orig = original_raw.replace("\r\n", "\n")
            norm_target = target_text.replace("\r\n", "\n")
            norm_repl = replacement.replace("\r\n", "\n")
            count = norm_orig.count(norm_target)
            if count == 0:
                raise ValueError("Hedef metin dosyada bulunamadı; önce fs_read ile güncel satırları okuyun.")
            if count > 1 and not replace_all:
                raise ValueError(
                    f"Hedef metin dosyada {count} kez geçiyor; benzersiz daha geniş bağlam verin veya replace_all=true kullanın."
                )
            updated_norm = norm_orig.replace(norm_target, norm_repl) if replace_all else norm_orig.replace(norm_target, norm_repl, 1)
            updated = updated_norm.replace("\n", "\r\n") if uses_crlf else updated_norm
            if has_bom:
                updated = "\ufeff" + updated
            res = self._record_backup_and_write(
                target, updated, op="fs_edit", run_id=run_id, model=model, account_label=account_label, project=project
            )
            res["replacements"] = count if replace_all else 1
            return res
        except Exception as exc:
            self._log_audit("fs_edit", raw_path, "blocked", str(exc), run_id=run_id, model=model)
            raise

    def write_file(
        self,
        raw_path: str,
        content: str,
        *,
        run_id: str = "",
        model: str = "",
        account_label: str = "",
        project: str = "",
        allowed_root_ids: list[str] | set[str] | tuple[str, ...] | None = None,
        full_access: bool = False,
    ) -> dict:
        try:
            target, _ = self.resolve_allowed_path(
                raw_path, write=True, allowed_root_ids=allowed_root_ids, full_access=full_access
            )
            return self._record_backup_and_write(
                target, str(content or ""), op="fs_write", run_id=run_id, model=model, account_label=account_label, project=project
            )
        except Exception as exc:
            self._log_audit("fs_write", raw_path, "blocked", str(exc), run_id=run_id, model=model)
            raise

    def make_dir(
        self,
        raw_path: str,
        *,
        run_id: str = "",
        model: str = "",
        allowed_root_ids: list[str] | set[str] | tuple[str, ...] | None = None,
        full_access: bool = False,
    ) -> dict:
        try:
            target, _ = self.resolve_allowed_path(
                raw_path, write=True, allowed_root_ids=allowed_root_ids, full_access=full_access
            )
            target.mkdir(parents=True, exist_ok=True)
            self._log_audit("fs_mkdir", str(target), "ok", "", run_id=run_id, model=model)
            return {"path": str(target), "created": True}
        except Exception as exc:
            self._log_audit("fs_mkdir", raw_path, "blocked", str(exc), run_id=run_id, model=model)
            raise

    # ------------------------------------------------------------------
    # 1-CLICK UNDO & AUDIT HISTORY
    # ------------------------------------------------------------------
    def list_backups(self, *, limit: int = 60, run_id: str = "") -> list[dict]:
        with self._lock:
            if run_id:
                rows = self.db.execute(
                    "SELECT * FROM fs_backup WHERE run_id=? AND status NOT IN ('failed','aborted') ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (run_id, max(1, min(200, int(limit)))),
                ).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT * FROM fs_backup WHERE status NOT IN ('failed','aborted') ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (max(1, min(200, int(limit))),),
                ).fetchall()
            return [
                {
                    "id": r["id"],
                    "run_id": r["run_id"],
                    "path": r["path"],
                    "op": r["op"],
                    "existed_before": bool(r["existed_before"]),
                    "diff_text": r["diff_text"],
                    "undone": bool(r["undone"]),
                    "status": r["status"] if "status" in r.keys() else "applied",
                    "model": r["model"],
                    "account_label": r["account_label"],
                    "project": r["project"] if "project" in r.keys() else "",
                    "created_at": r["created_at"],
                    "undone_at": r["undone_at"],
                }
                for r in rows
            ]

    def undo_backup(self, backup_id: str, *, force: bool = False, save_copy: bool = False) -> dict:
        bid = str(backup_id or "").strip()
        with self._lock:
            row = self.db.execute("SELECT * FROM fs_backup WHERE id=?", (bid,)).fetchone()
            if not row:
                raise LookupError("Yedek kaydı bulunamadı.")
            if row["undone"]:
                raise ValueError("Bu değişiklik zaten geri alındı.")
            row_status = row["status"] if "status" in row.keys() else "applied"
            if row_status in ("failed", "aborted"):
                raise ValueError("Bu işlem dosya üzerinde tamamlanmadığı için geri alınacak değişiklik yok.")

        raw_p = str(row["path"] or "")
        op_name = str(row["op"] or "")
        if op_name.startswith("ws_") and self.workspace_base is not None:
            cand = Path(raw_p).resolve()
            if _path_within(cand, self.workspace_base):
                if _is_reparse_or_symlink(cand):
                    raise PermissionError("Proje çalışma alanı yedeği güvenli dizin dışında.")
                target = cand
            else:
                # Linked PC project folder backup: validate via full_access guard (still blocks OS/vault/symlinks/secrets)
                target, _ = self.resolve_allowed_path(raw_p, write=True, full_access=True)
        else:
            roots = self.list_roots()
            cand_res = Path(raw_p).resolve()
            in_registered = any(_path_within(cand_res, Path(r["path"]).resolve()) for r in roots)
            if in_registered:
                target, _ = self.resolve_allowed_path(raw_p, write=True, full_access=False)
            else:
                target, _ = self.resolve_allowed_path(raw_p, write=True, full_access=True)

        with self._path_lock(target):
            # Re-verify undone inside per-path lock against concurrent Undo calls
            with self._lock:
                fresh = self.db.execute("SELECT undone FROM fs_backup WHERE id=?", (bid,)).fetchone()
                if fresh and fresh["undone"]:
                    raise ValueError("Bu değişiklik zaten geri alındı.")

            orig_bytes: bytes | None = None
            if row["existed_before"]:
                bak_path = (self.backup_dir / Path(row["backup_file"]).name).resolve()
                if self.backup_dir not in bak_path.parents or not bak_path.is_file():
                    raise FileNotFoundError("Yedek dosyası diskte bulunamadı.")
                orig_bytes = bak_path.read_bytes()
                if row["old_sha256"] and _sha_bytes(orig_bytes) != row["old_sha256"]:
                    raise ValueError("Yedek dosyası bütünlük doğrulamasından geçmedi.")

            if save_copy:
                if not row["existed_before"] or orig_bytes is None:
                    raise ValueError("Bu işlemde dosya daha önce mevcut olmadığı için ayrı kaydedilecek yedek içeriği yok.")
                short = re.sub(r"[^a-zA-Z0-9_-]", "", bid)[-8:] or "bak"
                copy_path = target.with_name(f"{target.stem}.backup_{short}{target.suffix}")
                counter = 1
                while copy_path.exists():
                    copy_path = target.with_name(f"{target.stem}.backup_{short}_{counter}{target.suffix}")
                    counter += 1
                _atomic_write_bytes(copy_path, orig_bytes)
                self._log_audit("fs_undo_copy", str(copy_path), "ok", f"backup={bid}", run_id=row["run_id"])
                return {
                    "backup_id": bid,
                    "path": str(target),
                    "copy_path": str(copy_path),
                    "action": "saved_copy",
                    "undone": False,
                }

            # Verify target has not been modified since this Agent edit before overwriting or deleting!
            if not force:
                is_delete_op = ("delete" in str(row["op"] or "")) and not str(row["new_sha256"] or "")
                exists_now = target.exists() and target.is_file()
                cur_sha = _sha_bytes(target.read_bytes()) if exists_now else ""
                conflict_reason = ""
                if is_delete_op:
                    if exists_now:
                        conflict_reason = "recreated_after_delete"
                else:
                    expected_sha = str(row["new_sha256"] or "")
                    if not exists_now:
                        conflict_reason = "target_missing"
                    elif expected_sha and cur_sha != expected_sha:
                        conflict_reason = "modified_since_agent"
                if conflict_reason:
                    msg = (
                        "Hedef dosya bu Agent işleminden sonra değiştirilmiş (veya yeniden oluşturulmuş). "
                        "Güncel değişikliklerini kaybetmemek için Geri Al durduruldu."
                    )
                    self._log_audit(
                        "fs_undo",
                        str(target),
                        "conflict",
                        f"backup={bid} reason={conflict_reason}",
                        run_id=row["run_id"],
                    )
                    raise UndoConflictError(
                        msg,
                        details={
                            "backup_id": bid,
                            "path": str(target),
                            "op": row["op"],
                            "reason": conflict_reason,
                            "existed_before": bool(row["existed_before"]),
                            "expected_sha256": str(row["new_sha256"] or "")[:16],
                            "current_sha256": cur_sha[:16],
                        },
                    )

            if row["existed_before"]:
                assert orig_bytes is not None
                _atomic_write_bytes(target, orig_bytes)
                action = "restored"
            else:
                if target.exists() and target.is_file():
                    target.unlink()
                action = "deleted_new_file"

            now = int(time.time())
            with self._tx() as conn:
                conn.execute("UPDATE fs_backup SET undone=1, undone_at=? WHERE id=?", (now, bid))
        self._log_audit("fs_undo", str(target), "ok", f"backup={bid} action={action} force={bool(force)}", run_id=row["run_id"])
        return {"backup_id": bid, "path": str(target), "action": action, "undone": True}

    def list_audit(self, *, limit: int = 80) -> list[dict]:
        with self._lock:
            rows = self.db.execute(
                "SELECT * FROM fs_audit ORDER BY seq DESC LIMIT ?",
                (max(1, min(300, int(limit))),),
            ).fetchall()
            return [dict(r) for r in rows]
