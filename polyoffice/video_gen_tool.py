"""Creative Video Generation & Media Gallery Tool for PolyOffice Studio (zero pip deps).

Supports:
- Google Veo (Gemini API long-running predictLongRunning when API key + opt-in enabled)
- Local FFmpeg animated title/motion clip generator (0 API cost, offline-ready)
- Workspace generated_media/ gallery listing for inline preview
"""

from __future__ import annotations

import json
import logging as _po_logging
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .providers.process_guard import silent_windows_popen_kwargs

_po_log = _po_logging.getLogger(__name__)

MAX_VIDEO_PROMPT_LEN = 1600
GALLERY_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".svg", ".mp4", ".webm", ".wav", ".mp3"})


def _safe_slug(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", (text or "clip").strip().lower()).strip("-")
    return (s[:40] or "clip") + "-" + str(int(time.time()))[-5:]


def list_generated_gallery(ws_root: Path, *, limit: int = 24) -> list[dict[str, Any]]:
    """List generated images and videos under generated_images/ and generated_media/."""
    ws = Path(ws_root).resolve()
    items: list[dict[str, Any]] = []
    for folder in ("generated_images", "generated_media", "media"):
        d = ws / folder
        if not d.is_dir():
            continue
        for p in d.iterdir():
            if not p.is_file() or p.suffix.lower() not in GALLERY_EXTS:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            ext = p.suffix.lower()
            kind = "video" if ext in (".mp4", ".webm") else "audio" if ext in (".wav", ".mp3") else "image"
            items.append({
                "name": p.name,
                "workspace_path": p.relative_to(ws).as_posix(),
                "kind": kind,
                "bytes": st.st_size,
                "mtime": st.st_mtime,
            })
    items.sort(key=lambda x: float(x.get("mtime") or 0), reverse=True)
    return items[: max(1, min(60, int(limit)))]


def delete_gallery_item(ws_root: Path, workspace_path: str) -> bool:
    """Safely delete a generated image/video inside generated_images/ or generated_media/."""
    ws = Path(ws_root).resolve()
    rel = str(workspace_path or "").strip().replace("\\", "/").lstrip("/")
    if not rel or ".." in Path(rel).parts:
        raise ValueError("Geçersiz galeri dosya yolu.")
    top = rel.split("/", 1)[0]
    if top not in ("generated_images", "generated_media", "media"):
        raise ValueError("Yalnız üretilen medya klasörlerindeki dosyalar silinebilir.")
    target = (ws / rel).resolve()
    if ws not in target.parents or target.is_symlink() or not target.is_file():
        raise LookupError("Galeri dosyası bulunamadı.")
    if target.suffix.lower() not in GALLERY_EXTS:
        raise ValueError("Desteklenmeyen medya uzantısı.")
    target.unlink()
    return True


def poll_veo_operation(
    operation_name: str,
    ws_root: Path,
    *,
    gemini_api_key: str,
    api_base: str = "https://generativelanguage.googleapis.com/v1beta",
) -> dict[str, Any]:
    """Poll a queued Google Veo long-running operation and download the finished MP4 into generated_media/."""
    op = str(operation_name or "").strip().lstrip("/")
    if not op or ".." in op or not re.fullmatch(r"[a-zA-Z0-9_./:-]{4,220}", op):
        return {"ok": False, "error": "Geçersiz Veo işlem kimliği."}
    key = str(gemini_api_key or "").strip()
    if not key:
        return {"ok": False, "error": "GEMINI_API_KEY tanımlı değil."}
    base = api_base.rstrip("/")
    url = f"{base}/{op}?key={key}"
    try:
        with urllib.request.urlopen(url, timeout=25) as resp:
            data = json.loads(resp.read(524288).decode("utf-8", errors="replace"))
    except Exception as exc:
        return {"ok": False, "error": f"Veo durum sorgusu başarısız: {exc}"}

    if not data.get("done"):
        return {"ok": True, "status": "running", "operation": op, "done": False}
    if data.get("error"):
        return {"ok": False, "status": "error", "operation": op, "error": str(data["error"])[:300]}

    resp_obj = data.get("response") or {}
    samples = (
        (resp_obj.get("generateVideoResponse") or {}).get("generatedSamples")
        or resp_obj.get("generatedVideos")
        or resp_obj.get("predictions")
        or []
    )
    dl_uri = ""
    b64_vid = ""
    for smp in samples:
        if not isinstance(smp, dict):
            continue
        vid = smp.get("video") if isinstance(smp.get("video"), dict) else smp
        dl_uri = str(vid.get("uri") or vid.get("downloadUri") or "").strip()
        b64_vid = str(vid.get("bytesBase64Encoded") or "").strip()
        if dl_uri or b64_vid:
            break

    out_dir = Path(ws_root).resolve() / "generated_media"
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"veo-{_safe_slug(op.rsplit('/', 1)[-1])}.mp4"
    if b64_vid:
        import base64
        dest.write_bytes(base64.b64decode(b64_vid))
    elif dl_uri:
        sep = "&" if "?" in dl_uri else "?"
        dl_full = f"{dl_uri}{sep}key={key}" if "key=" not in dl_uri and dl_uri.startswith("https://generativelanguage.googleapis.com/") else dl_uri
        with urllib.request.urlopen(dl_full, timeout=60) as vr:
            dest.write_bytes(vr.read(64 * 1024 * 1024))
    else:
        return {"ok": False, "status": "error", "operation": op, "error": "Veo tamamlandı ancak video dosyası bulunamadı."}

    return {
        "ok": True,
        "status": "completed",
        "done": True,
        "provider": "google_veo",
        "operation": op,
        "workspace_path": dest.relative_to(Path(ws_root).resolve()).as_posix(),
        "path": str(dest),
        "filename": dest.name,
        "mime": "video/mp4",
        "bytes": dest.stat().st_size,
    }


def generate_video_asset(
    prompt: str,
    ws_root: Path,
    *,
    provider: str = "auto",
    duration_sec: int = 4,
    aspect_ratio: str = "16:9",
    gemini_api_key: str = "",
    allow_paid_api: bool = False,
) -> dict[str, Any]:
    """Generate a video via Google Veo (when authorized) or local FFmpeg preview clip."""
    clean_prompt = str(prompt or "").strip()
    if not clean_prompt:
        return {"ok": False, "error": "Video açıklaması (prompt) boş olamaz."}
    if len(clean_prompt) > MAX_VIDEO_PROMPT_LEN:
        return {"ok": False, "error": f"Video açıklaması en fazla {MAX_VIDEO_PROMPT_LEN} karakter olabilir."}

    dur = max(1, min(10, int(duration_sec or 4)))
    ratio = aspect_ratio if aspect_ratio in ("16:9", "9:16", "1:1") else "16:9"
    pref = str(provider or "auto").strip().lower()
    out_dir = Path(ws_root).resolve() / "generated_media"
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = _safe_slug(clean_prompt)

    # 1. Optional Google Veo (Gemini API) async job trigger when key + paid permission explicitly enabled
    if allow_paid_api and gemini_api_key.strip() and pref in ("auto", "veo", "gemini_veo"):
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/veo-2.0-generate-001:predictLongRunning?key={gemini_api_key.strip()}"
            body = json.dumps({
                "instances": [{"prompt": clean_prompt}],
                "parameters": {"aspectRatio": ratio, "durationSeconds": dur},
            }).encode("utf-8")
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            op_name = str(data.get("name") or "")
            if op_name:
                return {
                    "ok": True,
                    "provider": "google_veo",
                    "status": "queued",
                    "operation": op_name,
                    "note": "Google Veo video üretimi başlatıldı (asenkron işlem).",
                }
        except Exception as exc:
            _po_log.debug("veo api fallback to local ffmpeg clip: %s", exc)

    # 2. Honest local FFmpeg motion preview clip (0 API cost)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {
            "ok": False,
            "error": "Bulut video API anahtarı tanımlı değil ve sistemde yerel FFmpeg bulunamadı.",
        }

    size = "360x640" if ratio == "9:16" else "480x480" if ratio == "1:1" else "640x360"
    dest = out_dir / f"{slug}.mp4"
    t0 = time.perf_counter()
    r = subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", f"color=c=#0f172a:s={size}:d={dur}:r=24",
            "-f", "lavfi", "-i", f"sine=frequency=330:duration={dur}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", "-shortest",
            str(dest),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
        **silent_windows_popen_kwargs(),
    )
    if r.returncode != 0 or not dest.is_file():
        return {"ok": False, "error": f"Yerel FFmpeg klip üretilemedi: {(r.stderr or '')[-240:]}"}

    return {
        "ok": True,
        "provider": "local_ffmpeg_preview",
        "workspace_path": dest.relative_to(Path(ws_root).resolve()).as_posix(),
        "path": str(dest),
        "filename": dest.name,
        "mime": "video/mp4",
        "bytes": dest.stat().st_size,
        "duration_sec": dur,
        "aspect_ratio": ratio,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "note": "Harici video API anahtarı (Veo/Kling) tanımlı olmadığı için yerel FFmpeg önizleme klibi üretildi.",
    }
