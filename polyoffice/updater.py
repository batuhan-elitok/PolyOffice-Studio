"""Optional, cached GitHub Release update checker for PolyOffice Studio (zero pip deps).

Never blocks app startup, strictly respects offline/limit network modes, and caches
results locally for 6 hours to avoid unnecessary API traffic.
"""

from __future__ import annotations

import json
import logging as _po_logging
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from polyoffice import __version__

_po_log = _po_logging.getLogger(__name__)

GITHUB_LATEST_RELEASE_URL = "https://api.github.com/repos/batuhan-elitok/PolyOffice-Studio/releases/latest"
CACHE_TTL_SEC = 6 * 3600
_VER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def parse_semver(ver: str) -> tuple[int, int, int]:
    m = _VER_RE.search(str(ver or ""))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def is_newer_version(latest: str, current: str = __version__) -> bool:
    lt = parse_semver(latest)
    ct = parse_semver(current)
    if lt > ct:
        return True
    if lt == ct and "-dev" in str(current) and "-dev" not in str(latest):
        return True
    return False


def check_for_updates(
    cache_path: Path,
    *,
    force: bool = False,
    offline: bool = False,
    release_url: str = GITHUB_LATEST_RELEASE_URL,
    timeout_sec: float = 6.0,
) -> dict[str, Any]:
    """Return update availability info using cached or live GitHub latest release metadata."""
    now = time.time()
    cached: dict[str, Any] = {}
    if cache_path.is_file():
        try:
            raw = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cached = raw
        except Exception as exc:
            _po_log.debug("update cache ignored: %s", exc)

    if not force and cached and (now - float(cached.get("checked_at") or 0)) < CACHE_TTL_SEC:
        latest_tag = str(cached.get("latest_version") or __version__)
        return {
            "ok": True,
            "cached": True,
            "current_version": __version__,
            "latest_version": latest_tag,
            "update_available": is_newer_version(latest_tag, __version__),
            "release_url": str(cached.get("release_url") or "https://github.com/batuhan-elitok/PolyOffice-Studio/releases"),
            "notes": str(cached.get("notes") or "")[:400],
            "checked_at": cached.get("checked_at"),
        }

    if offline:
        return {
            "ok": True,
            "offline": True,
            "current_version": __version__,
            "latest_version": str(cached.get("latest_version") or __version__),
            "update_available": False,
            "release_url": "https://github.com/batuhan-elitok/PolyOffice-Studio/releases",
            "notes": "Çevrimdışı modda sürüm denetimi yapılmadı.",
        }

    try:
        req = urllib.request.Request(
            release_url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"PolyOffice-Studio/{__version__}",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            data = json.loads(resp.read(65536).decode("utf-8", errors="replace"))
        latest_tag = str(data.get("tag_name") or "").lstrip("v").strip() or __version__
        html_url = str(data.get("html_url") or "https://github.com/batuhan-elitok/PolyOffice-Studio/releases")
        notes = str(data.get("body") or "").strip()[:400]
        rec = {
            "latest_version": latest_tag,
            "release_url": html_url,
            "notes": notes,
            "checked_at": now,
        }
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            _po_log.debug("update cache write skipped: %s", exc)
        return {
            "ok": True,
            "cached": False,
            "current_version": __version__,
            "latest_version": latest_tag,
            "update_available": is_newer_version(latest_tag, __version__),
            "release_url": html_url,
            "notes": notes,
            "checked_at": now,
        }
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        _po_log.debug("update check failed: %s", exc)
        return {
            "ok": False,
            "current_version": __version__,
            "latest_version": str(cached.get("latest_version") or __version__),
            "update_available": False,
            "release_url": "https://github.com/batuhan-elitok/PolyOffice-Studio/releases",
            "error": "Sürüm sunucusuna şu an ulaşılamadı (çevrimdışı veya ağ kısıtlı).",
        }
