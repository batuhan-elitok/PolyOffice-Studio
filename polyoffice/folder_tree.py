"""Nested Folder Hierarchy & Atomic Folder Lifecycle Helpers for PolyOffice Studio.

Extracted cleanly from `polyoffice.web_server` to keep folder tree nesting, cycle checks,
rename propagation, and safe deletion modular and independently testable.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_GLOBAL_PROJECT_NAME = "Global"


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_folder_parents(
    hierarchy_path: Path,
    known_projects: set[str],
    *,
    global_name: str = DEFAULT_GLOBAL_PROJECT_NAME,
) -> dict[str, str]:
    """Return `{child_folder: parent_folder}` mapping for nested Codex-style folders.

    Filters out unknown/self/Global-child entries and defensively breaks any malformed cycles.
    """
    if not hierarchy_path.is_file():
        return {}
    try:
        raw = json.loads(hierarchy_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, str] = {}
    for k, v in raw.items():
        child = str(k or "").strip()
        parent = str(v or "").strip()
        if (
            not child
            or not parent
            or child == parent
            or child == global_name
            or child not in known_projects
            or parent not in known_projects
        ):
            continue
        cleaned[child] = parent

    safe: dict[str, str] = {}
    for child, parent in cleaned.items():
        seen = {child}
        cur = parent
        cyclic = False
        while cur:
            if cur in seen:
                cyclic = True
                break
            seen.add(cur)
            cur = cleaned.get(cur, "")
        if not cyclic:
            safe[child] = parent
    return safe


def set_folder_parent(
    hierarchy_path: Path,
    known_projects: set[str],
    child: str,
    parent: str | None,
    *,
    global_name: str = DEFAULT_GLOBAL_PROJECT_NAME,
) -> dict[str, str]:
    """Nest `child` folder under `parent` (or move to root if `parent` is empty), preventing cycles."""
    child_clean = str(child or "").strip()
    parent_clean = str(parent or "").strip()
    if not child_clean or child_clean not in known_projects:
        raise ValueError("Klasör bulunamadı.")
    if child_clean == global_name:
        raise ValueError("Global klasörü başka bir klasörün altına taşınamaz.")
    cur_map = load_folder_parents(hierarchy_path, known_projects, global_name=global_name)
    if not parent_clean:
        cur_map.pop(child_clean, None)
    else:
        if parent_clean not in known_projects:
            raise ValueError("Üst klasör bulunamadı.")
        if parent_clean == child_clean:
            raise ValueError("Bir klasör kendi içine taşınamaz.")
        if parent_clean == global_name:
            raise ValueError("Global klasörünün altına başka bir klasör taşınamaz.")
        walk = parent_clean
        while walk:
            if walk == child_clean:
                raise ValueError("Döngüsel klasör ilişkisi oluşturulamaz.")
            walk = cur_map.get(walk, "")
        cur_map[child_clean] = parent_clean
    _atomic_write_json(hierarchy_path, cur_map)
    return dict(cur_map)


def rename_folder_in_hierarchy(
    hierarchy_path: Path,
    old_name: str,
    new_name: str,
    known_projects_after: set[str],
    *,
    global_name: str = DEFAULT_GLOBAL_PROJECT_NAME,
) -> dict[str, str]:
    """Rewrite both child keys and parent values when a folder is renamed."""
    old_clean = str(old_name or "").strip()
    new_clean = str(new_name or "").strip()
    if not old_clean or not new_clean or old_clean == new_clean:
        return load_folder_parents(hierarchy_path, known_projects_after, global_name=global_name)
    known_with_both = set(known_projects_after) | {old_clean, new_clean}
    cur_map = load_folder_parents(hierarchy_path, known_with_both, global_name=global_name)
    updated: dict[str, str] = {}
    for ch, par in cur_map.items():
        next_ch = new_clean if ch == old_clean else ch
        next_par = new_clean if par == old_clean else par
        if (
            next_ch
            and next_par
            and next_ch != next_par
            and next_ch != global_name
            and next_ch in known_projects_after
            and next_par in known_projects_after
        ):
            updated[next_ch] = next_par
    _atomic_write_json(hierarchy_path, updated)
    return dict(updated)


def remove_folder_from_hierarchy(
    hierarchy_path: Path,
    folder_name: str,
    known_projects_after: set[str],
    *,
    global_name: str = DEFAULT_GLOBAL_PROJECT_NAME,
) -> dict[str, str]:
    """Remove `folder_name` and cleanly promote its direct children to its own parent (or root)."""
    target = str(folder_name or "").strip()
    known_with_target = set(known_projects_after) | {target}
    cur_map = load_folder_parents(hierarchy_path, known_with_target, global_name=global_name)
    grandparent = cur_map.pop(target, "")
    if grandparent not in known_projects_after or grandparent == global_name:
        grandparent = ""
    updated: dict[str, str] = {}
    for ch, par in cur_map.items():
        if ch == target or ch not in known_projects_after or ch == global_name:
            continue
        next_par = grandparent if par == target else par
        if next_par and next_par in known_projects_after and next_par != ch and next_par != global_name:
            updated[ch] = next_par
    _atomic_write_json(hierarchy_path, updated)
    return dict(updated)
