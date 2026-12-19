"""Portable Profile Backup Restore & Redacted Diagnostic Bundle Builder.

Extracted cleanly from `polyoffice.web_server` to isolate ZIP verification, SQLite integrity
checks, and credential-free runtime diagnostics into a focused, testable module.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import sqlite3
import sys
import tempfile
import time
import zipfile

from . import __version__
from .data_guard import reject_credentials
from .safe_cmd_tool import probe_cmd_isolation

STUDIO_PROFILE_BACKUP_FORMAT = "polyoffice.studio.profile.v1"
STUDIO_PROFILE_SCHEMA_VERSION = 1
_STUDIO_PROFILE_MAX_FILES = 2_000
_STUDIO_PROFILE_MAX_TOTAL_BYTES = 256 * 1024 * 1024
_STUDIO_PROFILE_MAX_MEMBER_BYTES = 128 * 1024 * 1024
_STUDIO_PROFILE_MAX_MANIFEST_BYTES = 2 * 1024 * 1024
_STUDIO_PROFILE_ALLOWED_ROOT_FILES = frozenset(
    {
        "demo.sqlite",
        "studio-memory.sqlite",
        "multimodel-office.sqlite",
        "model_policy.json",
        "project_links.json",
        "folder_hierarchy.json",
    }
)
_STUDIO_PROFILE_ALLOWED_DIRS = frozenset({"second_brain", "workspaces", "attachments"})


def _validate_profile_arcname(name: str) -> tuple[str, ...]:
    from .pc_fs_tool import _is_sensitive_name

    raw = str(name or "")
    if not raw or "\\" in raw or raw.startswith("/") or "\x00" in raw or ":" in raw:
        raise ValueError(f"Güvensiz arşiv yolu: {raw!r}")
    parts = tuple(raw.split("/"))
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"Geçersiz arşiv yolu: {raw!r}")
    if any(_is_sensitive_name(p) for p in parts):
        raise ValueError(f"Güvenlik gereği hassas dosya yedekten geri yüklenemez: {raw}")
    if len(parts) == 1:
        if parts[0] not in _STUDIO_PROFILE_ALLOWED_ROOT_FILES:
            raise ValueError(f"Desteklenmeyen kök dosya: {raw}")
    else:
        if parts[0] not in _STUDIO_PROFILE_ALLOWED_DIRS:
            raise ValueError(f"Desteklenmeyen klasör kapsamı: {raw}")
    return parts


def _read_bounded_zip_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, max_bytes: int) -> bytes:
    with zf.open(info, "r") as fp:
        data = fp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"Arşiv üyesi izin verilen boyutu aşıyor: {info.filename}")
    return data


def _sqlite_quick_check(db_file: Path) -> tuple[bool, str]:
    """Run read-only SQLite `PRAGMA quick_check` safely using percent-encoded `Path.as_uri()`."""
    try:
        conn = sqlite3.connect(f"{db_file.resolve().as_uri()}?mode=ro", uri=True)
        try:
            row = conn.execute("PRAGMA quick_check").fetchone()
            ok = bool(row and str(row[0]).lower() == "ok")
            return ok, str(row[0]) if row else "empty"
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return False, str(exc)


def restore_safe_profile_zip(archive: bytes | Path, destination_dir: Path) -> dict:
    """Verify and atomically restore a Studio profile backup ZIP into a fresh profile folder.

    Guarantees:
    - Refuses to overwrite an existing non-empty profile folder.
    - Enforces `format == 'polyoffice.studio.profile.v1'` and `schema_version == 1`.
    - Verifies exact member list, path safety, symlink/traversal/secret rejection, and SHA-256 checksums.
    - Stages into a sibling temp folder and verifies every restored `.sqlite` database via `PRAGMA quick_check`
      before moving into `destination_dir`.
    """
    dest = Path(destination_dir).resolve()
    if dest.exists():
        if not dest.is_dir() or any(dest.iterdir()):
            raise ValueError(
                f"Hedef profil klasörü zaten mevcut ve dolu ({dest}). "
                "Mevcut profili korumak için yalnızca boş veya yeni bir klasöre geri yükleme yapılır."
            )
    dest.parent.mkdir(parents=True, exist_ok=True)

    src = io.BytesIO(archive) if isinstance(archive, (bytes, bytearray)) else Path(archive)
    try:
        zf_ctx = zipfile.ZipFile(src, "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError(f"Geçersiz veya bozuk ZIP arşivi: {exc}") from None

    with zf_ctx as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if not infos or len(infos) > _STUDIO_PROFILE_MAX_FILES + 1:
            raise ValueError("Arşivdeki dosya sayısı geçersiz veya sınırı aşıyor.")
        seen_fold: set[str] = set()
        info_by_name: dict[str, zipfile.ZipInfo] = {}
        for info in infos:
            # Reject symlinks / special Unix file types embedded in ZIP
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode and unix_mode not in (0o100000,):
                raise ValueError(f"Arşivde desteklenmeyen özel dosya/bağlantı türü bulundu: {info.filename}")
            fk = info.filename.casefold()
            if fk in seen_fold:
                raise ValueError(f"Arşivde yinelenen dosya adı: {info.filename}")
            seen_fold.add(fk)
            info_by_name[info.filename] = info

        if "manifest.json" not in info_by_name:
            raise ValueError("Profil yedeğinde `manifest.json` bulunamadı.")
        raw_manifest = _read_bounded_zip_member(zf, info_by_name["manifest.json"], _STUDIO_PROFILE_MAX_MANIFEST_BYTES)
        try:
            manifest = json.loads(raw_manifest.decode("utf-8"))
        except (ValueError, UnicodeError) as exc:
            raise ValueError(f"Manifest JSON okunamadı: {exc}") from None

        if not isinstance(manifest, dict):
            raise ValueError("Manifest biçimi geçersiz.")
        fmt = str(manifest.get("format") or "").strip()
        sv = manifest.get("schema_version")
        if fmt != STUDIO_PROFILE_BACKUP_FORMAT or sv != STUDIO_PROFILE_SCHEMA_VERSION:
            raise ValueError(
                f"Uyumsuz yedek sürümü/biçimi (beklenen: {STUDIO_PROFILE_BACKUP_FORMAT} v{STUDIO_PROFILE_SCHEMA_VERSION}, "
                f"gelen: {fmt or 'yok'} v{sv}). Mevcut profil korunarak işlem iptal edildi."
            )
        m_files = manifest.get("files")
        if not isinstance(m_files, list) or not m_files:
            raise ValueError("Manifest dosya listesi geçersiz veya boş.")

        expected_map: dict[str, dict] = {}
        for item in m_files:
            if not isinstance(item, dict):
                raise ValueError("Manifest dosya kaydı geçersiz.")
            p = str(item.get("path") or "")
            _validate_profile_arcname(p)
            if p in expected_map:
                raise ValueError(f"Manifestte yinelenen kayıt: {p}")
            if type(item.get("bytes")) is not int or not isinstance(item.get("sha256"), str):
                raise ValueError(f"Manifest boyut/SHA-256 alanı geçersiz: {p}")
            expected_map[p] = item

        actual_members = set(info_by_name.keys()) - {"manifest.json"}
        if actual_members != set(expected_map.keys()):
            raise ValueError("Arşiv içeriği ile manifest dosya listesi uyuşmuyor.")
        if "demo.sqlite" not in expected_map or "studio-memory.sqlite" not in expected_map:
            raise ValueError("Eksik temel profil veritabanı (`demo.sqlite` / `studio-memory.sqlite`).")

        with tempfile.TemporaryDirectory(prefix=".po-restore-", dir=dest.parent) as tmp_stage:
            staged = Path(tmp_stage) / "profile"
            staged.mkdir(parents=True, exist_ok=True)
            total_bytes = 0
            files_restored = 0
            pending_links_raw: dict[str, str] = {}
            pending_access_mode = ""

            # Stream every member directly to disk in 64 KB chunks (constant RAM, exact SHA-256 & byte-cap checks!)
            for rel_path, spec in expected_map.items():
                info = info_by_name[rel_path]
                hasher = hashlib.sha256()
                member_bytes = 0

                if rel_path == "project_links.json":
                    # Never silently auto-mount external PC folders on restored profile!
                    raw = _read_bounded_zip_member(zf, info, _STUDIO_PROFILE_MAX_MANIFEST_BYTES)
                    member_bytes = len(raw)
                    total_bytes += member_bytes
                    if total_bytes > _STUDIO_PROFILE_MAX_TOTAL_BYTES:
                        raise ValueError("Açılmış yedek toplam boyut sınırını aşıyor.")
                    if member_bytes != spec["bytes"] or hashlib.sha256(raw).hexdigest() != spec["sha256"]:
                        raise ValueError(f"SHA-256 veya boyut doğrulaması başarısız (bozuk arşiv): {rel_path}")
                    try:
                        parsed_links = json.loads(raw.decode("utf-8"))
                        if isinstance(parsed_links, dict):
                            pending_links_raw = {str(k): str(v) for k, v in parsed_links.items() if str(k).strip() and str(v).strip()}
                    except (ValueError, UnicodeError):
                        pending_links_raw = {}
                    (staged / "pending_project_links.json").write_text(
                        json.dumps(pending_links_raw, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                    files_restored += 1
                    continue

                if rel_path == "model_policy.json":
                    # Preserve user preferences, but clamp elevated access_mode ('project'/'full') back to 'safe'
                    # until explicitly re-approved on the restored profile!
                    raw = _read_bounded_zip_member(zf, info, _STUDIO_PROFILE_MAX_MANIFEST_BYTES)
                    member_bytes = len(raw)
                    total_bytes += member_bytes
                    if total_bytes > _STUDIO_PROFILE_MAX_TOTAL_BYTES:
                        raise ValueError("Açılmış yedek toplam boyut sınırını aşıyor.")
                    if member_bytes != spec["bytes"] or hashlib.sha256(raw).hexdigest() != spec["sha256"]:
                        raise ValueError(f"SHA-256 veya boyut doğrulaması başarısız (bozuk arşiv): {rel_path}")
                    try:
                        pol_obj = json.loads(raw.decode("utf-8"))
                        if isinstance(pol_obj, dict):
                            orig_am = str(pol_obj.get("access_mode") or "safe").strip().lower()
                            if orig_am in ("project", "full"):
                                pending_access_mode = orig_am
                                pol_obj["access_mode"] = "safe"
                                raw = json.dumps(pol_obj, ensure_ascii=False, indent=2).encode("utf-8")
                    except (ValueError, UnicodeError):
                        pass
                    (staged / "model_policy.json").write_bytes(raw)
                    files_restored += 1
                    continue

                out_path = staged / Path(*rel_path.split("/"))
                out_path.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src_fp, open(out_path, "wb") as dst_fp:
                    while True:
                        chunk = src_fp.read(65536)
                        if not chunk:
                            break
                        member_bytes += len(chunk)
                        if member_bytes > _STUDIO_PROFILE_MAX_MEMBER_BYTES:
                            raise ValueError(f"Arşiv üyesi izin verilen boyutu aşıyor: {rel_path}")
                        total_bytes += len(chunk)
                        if total_bytes > _STUDIO_PROFILE_MAX_TOTAL_BYTES:
                            raise ValueError("Açılmış yedek toplam boyut sınırını aşıyor.")
                        hasher.update(chunk)
                        dst_fp.write(chunk)
                if member_bytes != spec["bytes"] or hasher.hexdigest() != spec["sha256"]:
                    raise ValueError(f"SHA-256 veya boyut doğrulaması başarısız (bozuk arşiv): {rel_path}")
                files_restored += 1

            for k, v in (manifest.get("linked_external_folders") or {}).items():
                sk, sv = str(k).strip(), str(v).strip()
                if sk and sv and sk not in pending_links_raw:
                    pending_links_raw[sk] = sv

            pending_review: dict | None = None
            if pending_links_raw or pending_access_mode:
                links_status = {}
                for proj_k, path_v in pending_links_raw.items():
                    try:
                        ex = Path(path_v).is_dir()
                    except OSError:
                        ex = False
                    links_status[proj_k] = {"path": path_v, "exists": ex}
                pending_review = {
                    "reviewed": False,
                    "restored_at": int(time.time()),
                    "pending_access_mode": pending_access_mode,
                    "pending_project_links": links_status,
                }
                (staged / "pending_restore_review.json").write_text(
                    json.dumps(pending_review, ensure_ascii=False, indent=2), encoding="utf-8"
                )

            # Verify SQLite structural integrity on every restored database before committing destination
            for db_name in ("demo.sqlite", "studio-memory.sqlite", "multimodel-office.sqlite"):
                db_file = staged / db_name
                if db_file.is_file():
                    ok_db, msg_db = _sqlite_quick_check(db_file)
                    if not ok_db:
                        raise ValueError(f"Bozuk SQLite veritabanı / bütünlük kontrolü başarısız ({db_name}): {msg_db}")

            if dest.exists():
                dest.rmdir()
            staged.rename(dest)

    return {
        "ok": True,
        "destination": str(dest),
        "format": STUDIO_PROFILE_BACKUP_FORMAT,
        "schema_version": STUDIO_PROFILE_SCHEMA_VERSION,
        "app_version": str(manifest.get("version") or ""),
        "included_sections": list(manifest.get("included_sections") or []),
        "excluded_for_security": list(manifest.get("excluded_for_security") or []),
        "linked_external_folders": dict(manifest.get("linked_external_folders") or {}),
        "external_linked_files_included": bool(manifest.get("external_linked_files_included", False)),
        "excluded_scope_notes": list(manifest.get("excluded_scope_notes") or []),
        "pending_restore_review": pending_review,
        "files_restored": files_restored,
        "bytes_restored": total_bytes,
    }


def build_diagnostic_report(backend) -> dict:
    """Build a strictly credential-free, shareable diagnostic report for support & troubleshooting.

    Guarantees:
    - ZERO API keys, OAuth tokens, emails, chat messages, note contents, or host filesystem paths.
    - Runs read-only SQLite `PRAGMA quick_check` on all profile databases and verifies output via `reject_credentials()`.
    """
    base_dir = Path(backend.base_dir).resolve()
    db_candidates = (
        ("demo.sqlite", base_dir / "demo.sqlite"),
        ("studio-memory.sqlite", base_dir / "studio-memory.sqlite"),
        ("multimodel-office.sqlite", base_dir / "multimodel-office.sqlite"),
        ("multimodel-budget.sqlite", base_dir / "multimodel-budget.sqlite"),
        ("agent-fs.sqlite", base_dir / "agent-fs.sqlite"),
        ("second_brain/index.sqlite", base_dir / "second_brain" / "index.sqlite"),
    )
    db_health: dict[str, dict] = {}
    all_dbs_ok = True
    for name, path in db_candidates:
        if not path.is_file():
            db_health[name] = {"exists": False, "ok": True, "bytes": 0}
            continue
        try:
            sz = int(path.stat().st_size)
        except OSError:
            sz = 0
        ok_db, detail = _sqlite_quick_check(path)
        if not ok_db:
            all_dbs_ok = False
        db_health[name] = {"exists": True, "ok": ok_db, "bytes": sz, "check": detail[:120]}

    iso = probe_cmd_isolation()
    iso_safe = {
        "available": bool(iso.get("available", False)),
        "backend": str(iso.get("backend") or "unavailable"),
        "restricted_token_available": bool(iso.get("restricted_token_available", False)),
    }

    pol = backend.policy_store.load().to_dict()
    policy_safe = {
        "mode": pol.get("mode"),
        "access_mode": pol.get("access_mode"),
        "network_mode": pol.get("network_mode"),
        "max_effort": pol.get("max_effort"),
        "auto_scale_complexity": bool(pol.get("auto_scale_complexity", True)),
        "auto_failover": bool(pol.get("auto_failover", True)),
        "require_tool_approval": bool(pol.get("require_tool_approval", False)),
    }

    accounts_by_kind: dict[str, int] = {}
    for acc in backend.all_accounts():
        k = acc.kind.value
        accounts_by_kind[k] = accounts_by_kind.get(k, 0) + 1

    hygiene = backend.brain.hygiene_report()
    hygiene_counts = {
        "total_notes": int(hygiene.get("total_notes", 0)),
        "stale": len(hygiene.get("stale") or []),
        "superseded": len(hygiene.get("superseded") or []),
        "rejected": len(hygiene.get("rejected") or []),
        "quarantined": len(hygiene.get("quarantined") or []),
        "cycles": len(hygiene.get("cycles") or []),
    }

    audit_rows = backend.pc_fs.list_audit(limit=100)
    audit_status_counts: dict[str, int] = {}
    for r in audit_rows:
        st = str(r.get("status") or "unknown")
        audit_status_counts[st] = audit_status_counts.get(st, 0) + 1

    report = {
        "format": "polyoffice.diagnostics.v1",
        "generated_at": int(time.time()),
        "app_version": __version__,
        "python": platform.python_version(),
        "os": f"{platform.system()} {platform.release()}",
        "all_databases_ok": all_dbs_ok,
        "databases": db_health,
        "cmd_isolation": iso_safe,
        "policy": policy_safe,
        "accounts_by_kind": accounts_by_kind,
        "brain_hygiene": hygiene_counts,
        "mcp_servers_count": len(backend.mcp.list_servers()),
        "pending_approvals_count": len(backend.approvals.list_pending()),
        "recent_audit_statuses": audit_status_counts,
    }
    # Final defensive verification: ensure zero credentials ever enter diagnostic JSON
    reject_credentials(json.dumps(report, ensure_ascii=False))
    return report


def export_studio_profile_zip(
    backend,
    *,
    max_member_bytes: int | None = None,
    max_total_bytes: int | None = None,
) -> tuple[bytes, str]:
    """Build a hot-consistent, credential-free portable backup ZIP of the user's PolyOffice profile.

    Includes:
    - `demo.sqlite` (projects, skills, team jobs — hot SQLite `.backup()`)
    - `studio-memory.sqlite` (chats, messages, shared memories — hot SQLite `.backup()`)
    - `second_brain/` (all `.md` notes, credential-screened)
    - `model_policy.json` (model/effort/token/internet policy)
    - `manifest.json` (version, UTC timestamp, SHA-256 checksums, security exclusions)

    Security invariant:
    - NEVER exports DPAPI vault keys, OAuth tokens, remote LAN PINs, `.env`, `*.key`, `*.pem`, or secrets.
    """
    from .pc_fs_tool import _is_sensitive_name

    member_cap = _STUDIO_PROFILE_MAX_MEMBER_BYTES if max_member_bytes is None else int(max_member_bytes)
    total_cap = _STUDIO_PROFILE_MAX_TOTAL_BYTES if max_total_bytes is None else int(max_total_bytes)

    buf = io.BytesIO()
    manifest_files: list[dict] = []
    total_unpacked = 0

    def _add_bytes(zf: zipfile.ZipFile, arcname: str, data: bytes) -> None:
        nonlocal total_unpacked
        sz = len(data)
        if sz > member_cap:
            raise ValueError(
                f"Yedeklenecek tek dosya ({arcname}: {sz // (1024 * 1024)} MiB) geri yüklenebilir üst sınırı "
                f"({member_cap // (1024 * 1024)} MiB) aştığı için yedekleme durduruldu."
            )
        if total_unpacked + sz > total_cap:
            raise ValueError(
                f"Toplam açılmış profil boyutu geri yüklenebilir üst sınırı "
                f"({total_cap // (1024 * 1024)} MiB) aştığı için yedekleme durduruldu."
            )
        total_unpacked += sz
        zf.writestr(arcname, data)
        manifest_files.append({
            "path": arcname,
            "bytes": sz,
            "sha256": hashlib.sha256(data).hexdigest(),
        })

    def _sqlite_hot_bytes(src_conn: sqlite3.Connection) -> bytes:
        fd, tmp_name = tempfile.mkstemp(prefix="po-bak-", suffix=".sqlite")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            dst = sqlite3.connect(str(tmp_path))
            try:
                src_conn.backup(dst)
            finally:
                dst.close()
            return tmp_path.read_bytes()
        finally:
            tmp_path.unlink(missing_ok=True)

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 1) Hot-consistent SQLite snapshots (projects/skills, chats/memory, and Team DAG jobs)
        demo_bytes = backend.office_actor.call(lambda o: _sqlite_hot_bytes(o.db))
        _add_bytes(zf, "demo.sqlite", demo_bytes)

        with backend.memory._lock:
            mem_bytes = _sqlite_hot_bytes(backend.memory.db)
        _add_bytes(zf, "studio-memory.sqlite", mem_bytes)

        orch_db_path = backend.base_dir / "multimodel-office.sqlite"
        if orch_db_path.is_file():
            try:
                src_o = sqlite3.connect(str(orch_db_path))
                try:
                    orch_bytes = _sqlite_hot_bytes(src_o)
                finally:
                    src_o.close()
            except (sqlite3.Error, OSError) as exc:
                raise ValueError(f"Ekip görev veritabanı (multimodel-office.sqlite) yedeklenemedi: {exc}") from None
            # NEVER swallow size-cap errors from _add_bytes: fail loudly instead of emitting a partial ZIP!
            _add_bytes(zf, "multimodel-office.sqlite", orch_bytes)

        # 2) Model / Token / Internet policy & project folder link metadata (zero credentials)
        pol_path = backend.base_dir / "model_policy.json"
        if pol_path.is_file():
            pol_raw = pol_path.read_bytes()
            try:
                reject_credentials(pol_raw.decode("utf-8", errors="replace"))
                _add_bytes(zf, "model_policy.json", pol_raw)
            except ValueError:
                pass
        linked_folders = backend.workspace.list_links()
        links_path = backend.base_dir / "project_links.json"
        if links_path.is_file():
            links_raw = links_path.read_bytes()
            try:
                reject_credentials(links_raw.decode("utf-8", errors="replace"))
                _add_bytes(zf, "project_links.json", links_raw)
            except ValueError:
                pass
        hier_path = backend.folder_hierarchy_path
        if hier_path.is_file():
            hier_raw = hier_path.read_bytes()
            try:
                reject_credentials(hier_raw.decode("utf-8", errors="replace"))
                _add_bytes(zf, "folder_hierarchy.json", hier_raw)
            except ValueError:
                pass

        # 3) Second Brain Markdown vault (credential-screened)
        brain_root = backend.base_dir / "second_brain"
        if brain_root.is_dir():
            for fpath in sorted(brain_root.rglob("*.md")):
                if not fpath.is_file() or fpath.is_symlink():
                    continue
                rel = fpath.relative_to(brain_root)
                if any(_is_sensitive_name(part) for part in rel.parts):
                    continue
                try:
                    raw = fpath.read_bytes()
                    if b"\x00" in raw[:4096] or len(raw) > 512_000:
                        continue
                    reject_credentials(raw.decode("utf-8", errors="replace"))
                    _add_bytes(zf, f"second_brain/{rel.as_posix()}", raw)
                except (OSError, ValueError):
                    continue

        # 4) Project workspace files (credential-screened text/source files, bounded at 15 MB)
        ws_root = backend.workspace.base
        ws_budget = 15 * 1024 * 1024
        ws_used = 0
        skip_ws_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "library", "temp"}
        if ws_root.is_dir():
            for fpath in sorted(ws_root.rglob("*")):
                if ws_used >= ws_budget:
                    break
                if not fpath.is_file() or fpath.is_symlink():
                    continue
                rel = fpath.relative_to(ws_root)
                if any(p.lower() in skip_ws_dirs or _is_sensitive_name(p) for p in rel.parts):
                    continue
                try:
                    sz = fpath.stat().st_size
                    if sz > 512_000 or ws_used + sz > ws_budget:
                        continue
                    raw = fpath.read_bytes()
                    if b"\x00" in raw[:4096]:
                        continue
                    reject_credentials(raw.decode("utf-8", errors="replace"))
                    _add_bytes(zf, f"workspaces/{rel.as_posix()}", raw)
                    ws_used += len(raw)
                except (OSError, ValueError):
                    continue

        # 5) Safe user attachments (bounded at 10 MB; text attachments credential-screened)
        att_root = backend.base_dir / "attachments"
        att_budget = 10 * 1024 * 1024
        att_used = 0
        if att_root.is_dir():
            for fpath in sorted(att_root.rglob("*")):
                if att_used >= att_budget:
                    break
                if not fpath.is_file() or fpath.is_symlink():
                    continue
                rel = fpath.relative_to(att_root)
                if any(_is_sensitive_name(p) for p in rel.parts):
                    continue
                try:
                    sz = fpath.stat().st_size
                    if sz > 2 * 1024 * 1024 or att_used + sz > att_budget:
                        continue
                    raw = fpath.read_bytes()
                    if b"\x00" not in raw[:4096]:
                        reject_credentials(raw.decode("utf-8", errors="replace"))
                    _add_bytes(zf, f"attachments/{rel.as_posix()}", raw)
                    att_used += len(raw)
                except (OSError, ValueError):
                    continue

        # 6) Signed-style SHA-256 manifest declaring exact format, schema version & included/excluded sections
        manifest = {
            "app": "PolyOffice Studio",
            "format": STUDIO_PROFILE_BACKUP_FORMAT,
            "schema_version": STUDIO_PROFILE_SCHEMA_VERSION,
            "version": __version__,
            "exported_at_epoch": int(time.time()),
            "exported_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "file_count": len(manifest_files),
            "included_sections": [
                "demo.sqlite",
                "studio-memory.sqlite",
                "multimodel-office.sqlite",
                "model_policy.json",
                "project_links.json",
                "second_brain",
                "workspaces",
                "attachments",
            ],
            "linked_external_folders": linked_folders,
            "external_linked_files_included": False,
            "excluded_scope_notes": [
                "Uygulama içi yönetilen proje çalışma alanları (workspaces/) arşive dahildir.",
                "Bağlı harici PC klasörlerinin (project_links.json) yalnızca yol bağlantıları kaydedilir; klasör içindeki harici dosyalar diskte kalır ve profil ZIP'ine kopyalanmaz.",
            ],
            "excluded_for_security": [
                "provider_vault_dpapi_secrets",
                "oauth_tokens",
                "remote_lan_pin",
                "env_and_key_files",
                "agent_backups",
                "linked_external_pc_folder_contents",
            ],
            "files": manifest_files,
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))

    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    fname = f"polyoffice-profile-backup-{stamp}.zip"
    return buf.getvalue(), fname

def restore_studio_profile_zip_b64(backend, data_b64: str, *, profile_name: str = "") -> dict:
    """Verify and restore a PolyOffice Studio profile ZIP into a brand-new sibling profile folder.

    Never overwrites the active profile directory.
    """
    raw_b64 = str(data_b64 or "").strip()
    if not raw_b64:
        raise ValueError("Yedek ZIP verisi boş.")
    if "," in raw_b64[:80] and raw_b64.lower().startswith("data:"):
        raw_b64 = raw_b64.split(",", 1)[1]
    try:
        zip_bytes = base64.b64decode(raw_b64, validate=True)
    except Exception:
        raise ValueError("Geçersiz base64 ZIP verisi.") from None
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", str(profile_name or "").strip()).strip("_")[:36]
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
    folder_name = f"PolyOfficeRestored_{slug}_{stamp}" if slug else f"PolyOfficeRestored_{stamp}"
    dest = backend.base_dir.parent / folder_name
    return restore_safe_profile_zip(zip_bytes, dest)

