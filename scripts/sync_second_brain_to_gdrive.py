"""Incremental, privacy-safe sync from PolyOffice Second Brain to Google Drive.

Uploads ONLY active, model-visible Markdown notes (plus a single-file digest
``01_Aktif_Hafiza_Paketi.md`` and ``00_Yol_Haritasi.md``) into the user's
``PolyOffice-Second-Brain`` Google Drive folder via the official ``gdrive`` CLI.

- Never uploads ``index.sqlite*``, WAL/SHM files, ``40_Archives``, or
  private/archived/rejected/stale notes.
- Tracks SHA-256 hashes in ``%LOCALAPPDATA%\\PolyOfficeDemo\\second_brain_gdrive_sync_state.json``
  so repeat runs only update changed files in-place (preserving Drive file IDs).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from polyoffice.second_brain import SecondBrain  # noqa: E402

DEFAULT_VAULT = Path(os.environ.get("LOCALAPPDATA", "")) / "PolyOfficeDemo" / "second_brain"
DEFAULT_EXPORT = Path(os.environ.get("LOCALAPPDATA", "")) / "PolyOfficeDemo" / "second_brain_cloud_export"
DEFAULT_STATE = Path(os.environ.get("LOCALAPPDATA", "")) / "PolyOfficeDemo" / "second_brain_gdrive_sync_state.json"
DEFAULT_FOLDER_NAME = "PolyOffice-Second-Brain"

_CREATED_ID_RE = re.compile(r"\(ID:\s*([A-Za-z0-9_-]+)\)")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _run_gdrive(args: list[str]) -> str:
    cmd = ["gdrive", *args]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"gdrive {' '.join(args)} failed (rc={proc.returncode}): {err}")
    return proc.stdout.strip()


def _extract_id(output: str) -> str:
    raw = output.strip()
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and obj.get("id"):
                return str(obj["id"])
        except Exception:
            pass
    m = _CREATED_ID_RE.search(raw)
    if m:
        return m.group(1)
    raise RuntimeError(f"Could not parse Google Drive ID from output: {raw!r}")


def _list_folder_children(folder_id: str) -> dict[str, dict]:
    out = _run_gdrive(["readonly", "ls", folder_id, "--json"])
    items = json.loads(out) if out else []
    if isinstance(items, dict):
        items = items.get("files") or items.get("items") or []
    by_name: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if name and name not in by_name:
            by_name[name] = item
    return by_name


def _ensure_root_folder(folder_name: str, cached_id: str = "") -> str:
    if cached_id:
        try:
            out = _run_gdrive(["readonly", "info", cached_id, "--json"])
            info = json.loads(out) if out else {}
            if info.get("id") and not info.get("trashed"):
                return str(info["id"])
        except Exception:
            pass
    out = _run_gdrive(["readonly", "search", "--name-exact", folder_name, "--json"])
    items = json.loads(out) if out else []
    if isinstance(items, dict):
        items = items.get("files") or items.get("items") or []
    for item in items:
        if (
            isinstance(item, dict)
            and item.get("mimeType") == "application/vnd.google-apps.folder"
            and not item.get("trashed")
        ):
            return str(item["id"])
    created = _run_gdrive(["mutate", "mkdir", folder_name, "--json"])
    return _extract_id(created)


def _ensure_subfolder(parent_id: str, name: str, existing: dict[str, dict]) -> str:
    hit = existing.get(name)
    if hit and hit.get("mimeType") == "application/vnd.google-apps.folder":
        return str(hit["id"])
    created = _run_gdrive(["mutate", "mkdir", name, "--parent", parent_id, "--json"])
    return _extract_id(created)


def _build_export_tree(vault_dir: Path, export_dir: Path) -> tuple[list[tuple[str, Path]], int]:
    sb = SecondBrain(vault_dir)
    all_notes = sb.list_notes(all_projects=True, include_archives=True, limit=500)
    visible_notes: list[dict] = []
    for meta in all_notes:
        if str(meta.get("status") or "active").lower() != "active":
            continue
        if str(meta.get("visibility") or "internal").lower() == "private":
            continue
        full = sb.get_note(meta["slug"], project=meta.get("project") or None)
        if not full:
            continue
        if str(full.get("status") or "active").lower() != "active":
            continue
        if str(full.get("visibility") or "internal").lower() == "private":
            continue
        visible_notes.append(full)

    export_dir.mkdir(parents=True, exist_ok=True)
    para_map = {
        "inbox": "00_Inbox",
        "projects": "10_Projects",
        "areas": "20_Areas",
        "resources": "30_Resources",
    }

    staged: list[tuple[str, Path]] = []
    global_sections: list[str] = []
    project_groups: dict[str, list[str]] = {}
    roadmap_lines = [
        "# PolyOffice 2. Beyin — Bulut Yol Haritası",
        "",
        f"- Toplam aktif not: **{len(visible_notes)}**",
        f"- Son eşitleme (UTC): `{time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}`",
        "- Kapsam: Yalnız aktif ve model-görünür Markdown notları (arşiv, özel notlar ve SQLite hariç).",
        "",
        "## Hızlı Kullanım",
        "- Tek dosyada tüm güncel profil, tercih ve proje kararlarını okumak için `01_Aktif_Hafiza_Paketi.md` dosyasını aç.",
        "- Tekil notlara inmek için `10_Projects/`, `20_Areas/`, `30_Resources/` alt klasörlerini kullan.",
        "",
        "## Aktif Not Dizini",
    ]

    for note in sorted(visible_notes, key=lambda n: (0 if n.get("scope") == "global" else 1, n.get("project") or "", n.get("slug") or "")):
        slug = str(note["slug"])
        title = str(note.get("title") or slug)
        scope = str(note.get("scope") or "global")
        project = str(note.get("project") or "")
        para_folder = para_map.get(str(note.get("para") or "areas").lower(), "20_Areas")
        use_when = str(note.get("use_when") or "").strip()
        tags = note.get("tags") or []
        content = str(note.get("content") or "").strip()

        rel_path = f"{para_folder}/{slug}.md"
        local_file = export_dir / para_folder / f"{slug}.md"
        local_file.parent.mkdir(parents=True, exist_ok=True)

        header_lines = [
            "---",
            f"slug: {slug}",
            f"title: {title}",
            f"scope: {scope}",
            f"project: {project}",
            f"para: {note.get('para') or 'areas'}",
            f"tags: [{', '.join(str(t) for t in tags)}]",
            f"use_when: {use_when}",
            "---",
            "",
            f"# {title}",
            "",
            content,
            "",
        ]
        local_file.write_text("\n".join(header_lines), encoding="utf-8")
        staged.append((rel_path, local_file))

        scope_badge = "Global" if scope == "global" else f"Proje: {project}"
        roadmap_lines.append(f"- [{scope_badge}] **{title}** (`{rel_path}`) — {use_when or 'Aktif not'}")

        block = f"### {title} (`{slug}`)\n"
        if use_when:
            block += f"_Kullanım bağlamı: {use_when}_\n\n"
        block += content + "\n"
        if scope == "global":
            global_sections.append(block)
        else:
            project_groups.setdefault(project or "Diğer", []).append(block)

    roadmap_path = export_dir / "00_Yol_Haritasi.md"
    roadmap_path.write_text("\n".join(roadmap_lines) + "\n", encoding="utf-8")
    staged.insert(0, ("00_Yol_Haritasi.md", roadmap_path))

    digest_lines = [
        "# PolyOffice 2. Beyin — Aktif Hafıza Paketi (Tek Dosya Özet)",
        "",
        "> Bu dosya PC'deki canlı 2. Beyin kasasından otomatik üretilmiştir. Katı kural listesi değil, "
        "esnek yol haritası / pusula olarak değerlendirilir.",
        "",
        "## 1. Global Profil, Tercihler ve Çalışma Pusulaları",
        "",
        *global_sections,
        "## 2. Proje Bazlı Kararlar ve Bilgi Hafızası",
        "",
    ]
    for proj_name in sorted(project_groups):
        digest_lines.append(f"## Proje: {proj_name}\n")
        digest_lines.extend(project_groups[proj_name])

    digest_path = export_dir / "01_Aktif_Hafiza_Paketi.md"
    digest_path.write_text("\n".join(digest_lines), encoding="utf-8")
    staged.insert(1, ("01_Aktif_Hafiza_Paketi.md", digest_path))

    global_only_lines = [
        "# PolyOffice 2. Beyin — Global Profil, Tercihler ve Pusulalar",
        "",
        f"- Son eşitleme (UTC): `{time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}`",
        "- Kapsam: Yalnız aktif Global notlar (profil, hedefler, çalışma tarzı, zevk pusulası, standartlar).",
        "",
        *global_sections,
    ]
    global_path = export_dir / "02_Global_Profil_ve_Tercihler.md"
    global_path.write_text("\n".join(global_only_lines), encoding="utf-8")
    staged.insert(2, ("02_Global_Profil_ve_Tercihler.md", global_path))

    return staged, len(visible_notes)


def sync_to_gdrive(
    vault_dir: Path = DEFAULT_VAULT,
    export_dir: Path = DEFAULT_EXPORT,
    state_file: Path = DEFAULT_STATE,
    folder_name: str = DEFAULT_FOLDER_NAME,
    force: bool = False,
) -> dict:
    state: dict = {}
    if state_file.exists():
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            state = {}
    files_state: dict[str, dict] = state.setdefault("files", {})
    subfolders_state: dict[str, str] = state.setdefault("subfolders", {})

    staged, active_count = _build_export_tree(vault_dir, export_dir)
    root_id = _ensure_root_folder(folder_name, str(state.get("root_folder_id") or ""))
    state["root_folder_id"] = root_id
    state["folder_name"] = folder_name

    root_children = _list_folder_children(root_id)
    folder_children_cache: dict[str, dict[str, dict]] = {"": root_children}

    uploaded: list[str] = []
    updated: list[str] = []
    skipped: list[str] = []

    for rel_path, local_path in staged:
        data = local_path.read_bytes()
        digest = _sha256_bytes(data)
        prev = files_state.get(rel_path) or {}
        if not force and prev.get("sha256") == digest and prev.get("file_id"):
            skipped.append(rel_path)
            continue

        if "/" in rel_path:
            sub_name, file_name = rel_path.split("/", 1)
            sub_id = subfolders_state.get(sub_name)
            if not sub_id or sub_name not in root_children:
                sub_id = _ensure_subfolder(root_id, sub_name, root_children)
                subfolders_state[sub_name] = sub_id
            parent_id = sub_id
            if sub_name not in folder_children_cache:
                folder_children_cache[sub_name] = _list_folder_children(sub_id)
            siblings = folder_children_cache[sub_name]
        else:
            file_name = rel_path
            parent_id = root_id
            siblings = root_children

        existing_id = str(prev.get("file_id") or "")
        if not existing_id and file_name in siblings:
            existing_id = str(siblings[file_name].get("id") or "")

        if existing_id:
            _run_gdrive(["mutate", "update", existing_id, str(local_path), "--mime-type", "text/markdown"])
            file_id = existing_id
            updated.append(rel_path)
        else:
            out = _run_gdrive([
                "mutate",
                "upload",
                str(local_path),
                "--parent",
                parent_id,
                "--mime-type",
                "text/markdown",
                "--json",
            ])
            file_id = _extract_id(out)
            uploaded.append(rel_path)

        files_state[rel_path] = {
            "file_id": file_id,
            "sha256": digest,
            "synced_at": int(time.time()),
        }

    state["last_sync_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    state["active_notes"] = active_count
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "root_folder_id": root_id,
        "root_url": f"https://drive.google.com/drive/folders/{root_id}",
        "digest_file_id": (files_state.get("01_Aktif_Hafiza_Paketi.md") or {}).get("file_id", ""),
        "roadmap_file_id": (files_state.get("00_Yol_Haritasi.md") or {}).get("file_id", ""),
        "active_notes": active_count,
        "uploaded": len(uploaded),
        "updated": len(updated),
        "skipped": len(skipped),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync active PolyOffice Second Brain Markdown notes to Google Drive.")
    parser.add_argument("--vault", type=Path, default=DEFAULT_VAULT)
    parser.add_argument("--export-dir", type=Path, default=DEFAULT_EXPORT)
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--folder", default=DEFAULT_FOLDER_NAME)
    parser.add_argument("--force", action="store_true", help="Re-upload even if SHA-256 hash matches.")
    parser.add_argument(
        "--export-only",
        action="store_true",
        help="Build clean active-only Markdown export tree locally without calling gdrive.",
    )
    args = parser.parse_args()

    if args.export_only:
        staged, active_count = _build_export_tree(args.vault, args.export_dir)
        manifest = {
            "export_dir": str(args.export_dir),
            "active_notes": active_count,
            "files": [
                {
                    "rel_path": rel,
                    "local_path": str(lp),
                    "sha256": _sha256_bytes(lp.read_bytes()),
                }
                for rel, lp in staged
            ],
        }
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 0

    result = sync_to_gdrive(
        vault_dir=args.vault,
        export_dir=args.export_dir,
        state_file=args.state,
        folder_name=args.folder,
        force=args.force,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
