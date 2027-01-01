"""Built-in local Media Studio tool (video & audio editing via FFmpeg/FFprobe, zero pip deps).

Runs completely locally with silent Windows subprocess flags (zero CMD popups),
strict workspace path containment, bounded timeouts, and automatic PNG frame
extraction for multimodal Agent inspection.
"""

from __future__ import annotations

import json
import logging as _po_logging
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from polyoffice.providers.process_guard import silent_windows_popen_kwargs

_po_log = _po_logging.getLogger(__name__)

VALID_MEDIA_ACTIONS = frozenset({
    "probe",
    "trim",
    "audio_clean",
    "extract_audio",
    "extract_frame",
    "reels_format",
    "generate_demo_av",
})

ALLOWED_MEDIA_EXTS = frozenset({
    ".mp4", ".mov", ".mkv", ".webm", ".avi",
    ".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac",
    ".png", ".jpg", ".jpeg", ".webp",
})

MAX_MEDIA_TIMEOUT_SEC = 180


def find_media_binaries() -> dict[str, str]:
    return {
        "ffmpeg": shutil.which("ffmpeg") or "",
        "ffprobe": shutil.which("ffprobe") or "",
    }


def _safe_workspace_path(ws_root: Path, rel: str, *, must_exist: bool = False) -> Path:
    cleaned = str(rel or "").strip().lstrip("/\\")
    if not cleaned or ".." in Path(cleaned).parts:
        raise ValueError("Geçersiz medya dosya yolu.")
    root_res = ws_root.resolve()
    target = (root_res / cleaned).resolve()
    try:
        target.relative_to(root_res)
    except ValueError as exc:
        raise ValueError("Medya yolu proje çalışma alanı dışına çıkamaz.") from exc
    if target.suffix.lower() not in ALLOWED_MEDIA_EXTS:
        raise ValueError(f"Desteklenmeyen medya uzantısı: {target.suffix}")
    if must_exist and not target.is_file():
        raise ValueError(f"Kaynak medya dosyası bulunamadı: {cleaned}")
    return target


def _run_silent(cmd: list[str], *, timeout: int = 90) -> subprocess.CompletedProcess:
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": max(5, min(MAX_MEDIA_TIMEOUT_SEC, int(timeout))),
        **silent_windows_popen_kwargs(),
    }
    return subprocess.run(cmd, **kwargs)


def _slug_name(raw: str, default: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(raw or "").strip()).strip("-")
    return s[:64] or default


def run_media_action(
    ws_root: Path,
    action: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Execute a workspace-confined local FFmpeg/FFprobe media operation."""
    act = str(action or "").strip().lower()
    if act not in VALID_MEDIA_ACTIONS:
        return {"ok": False, "error": f"Geçersiz media_edit işlemi: {act}"}

    bins = find_media_binaries()
    ffmpeg = bins["ffmpeg"]
    ffprobe = bins["ffprobe"]
    if act == "probe" and not ffprobe:
        return {"ok": False, "error": "Sistemde ffprobe bulunamadı (FFmpeg kurulu değil)."}
    if act != "probe" and not ffmpeg:
        return {"ok": False, "error": "Sistemde ffmpeg bulunamadı (FFmpeg kurulu değil)."}

    t0 = time.perf_counter()
    try:
        if act == "probe":
            src = _safe_workspace_path(ws_root, str(args.get("input") or args.get("path") or ""), must_exist=True)
            p = _run_silent(
                [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(src)],
                timeout=20,
            )
            if p.returncode != 0:
                return {"ok": False, "error": f"ffprobe hatası: {(p.stderr or '')[:200]}"}
            info = json.loads(p.stdout or "{}")
            fmt = info.get("format") if isinstance(info.get("format"), dict) else {}
            streams = info.get("streams") if isinstance(info.get("streams"), list) else []
            v_streams = [s for s in streams if s.get("codec_type") == "video"]
            a_streams = [s for s in streams if s.get("codec_type") == "audio"]
            return {
                "ok": True,
                "action": "probe",
                "workspace_path": src.relative_to(ws_root.resolve()).as_posix(),
                "duration_sec": round(float(fmt.get("duration") or 0.0), 3),
                "size_bytes": int(fmt.get("size") or src.stat().st_size),
                "format_name": str(fmt.get("format_name") or ""),
                "video": (
                    {
                        "codec": v_streams[0].get("codec_name"),
                        "width": v_streams[0].get("width"),
                        "height": v_streams[0].get("height"),
                        "fps": v_streams[0].get("r_frame_rate"),
                    }
                    if v_streams
                    else None
                ),
                "audio": (
                    {
                        "codec": a_streams[0].get("codec_name"),
                        "sample_rate": a_streams[0].get("sample_rate"),
                        "channels": a_streams[0].get("channels"),
                    }
                    if a_streams
                    else None
                ),
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }

        if act == "generate_demo_av":
            dur = max(1.0, min(15.0, float(args.get("duration_sec") or 2.0)))
            out_rel = str(args.get("output") or f"media/demo_{int(time.time() * 1000)}.mp4")
            dst = _safe_workspace_path(ws_root, out_rel, must_exist=False)
            dst.parent.mkdir(parents=True, exist_ok=True)
            is_audio_only = dst.suffix.lower() in (".wav", ".mp3", ".ogg", ".m4a")
            if is_audio_only:
                cmd = [
                    ffmpeg, "-y", "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}",
                    str(dst),
                ]
                mime = "audio/wav" if dst.suffix.lower() == ".wav" else "audio/mpeg"
            else:
                cmd = [
                    ffmpeg, "-y",
                    "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=24:duration={dur}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                    str(dst),
                ]
                mime = "video/mp4"
            p = _run_silent(cmd, timeout=45)
            if p.returncode != 0 or not dst.is_file():
                return {"ok": False, "error": f"Demo medya üretilemedi: {(p.stderr or '')[-240:]}"}
            rel = dst.relative_to(ws_root.resolve()).as_posix()
            return {
                "ok": True,
                "action": act,
                "path": str(dst),
                "workspace_path": rel,
                "preview_mime": mime,
                "size_bytes": dst.stat().st_size,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }

        src = _safe_workspace_path(ws_root, str(args.get("input") or args.get("path") or ""), must_exist=True)
        stem = _slug_name(src.stem, "media")
        ts = int(time.time() * 1000)

        if act == "trim":
            raw_start = args.get("start_sec")
            start_s = float(raw_start) if raw_start not in (None, "") else 0.0
            if start_s < 0:
                return {"ok": False, "error": "Başlangıç saniyesi 0 veya daha büyük olmalıdır."}
            raw_end = args.get("end_sec")
            has_end = raw_end not in (None, "")
            end_s = float(raw_end) if has_end else 0.0
            if has_end and end_s <= start_s:
                return {"ok": False, "error": "Bitiş saniyesi başlangıç saniyesinden büyük olmalıdır."}
            out_rel = str(args.get("output") or f"media/{stem}_trim_{ts}{src.suffix.lower()}")
            dst = _safe_workspace_path(ws_root, out_rel, must_exist=False)
            dst.parent.mkdir(parents=True, exist_ok=True)
            cmd = [ffmpeg, "-y", "-ss", str(start_s), "-i", str(src)]
            if has_end and end_s > start_s:
                cmd.extend(["-t", str(round(end_s - start_s, 3))])
            if dst.suffix.lower() in (".mp4", ".mov", ".webm"):
                cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart"])
            cmd.append(str(dst))
            p = _run_silent(cmd, timeout=120)
            if p.returncode != 0 or not dst.is_file():
                return {"ok": False, "error": f"Kırpma hatası: {(p.stderr or '')[-240:]}"}
            mime = _guess_preview_mime(dst.suffix.lower())
            return {
                "ok": True,
                "action": act,
                "path": str(dst),
                "workspace_path": dst.relative_to(ws_root.resolve()).as_posix(),
                "preview_mime": mime,
                "size_bytes": dst.stat().st_size,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }

        if act == "audio_clean":
            profile = str(args.get("profile") or "clean").strip().lower()
            out_rel = str(args.get("output") or f"media/{stem}_clean_{ts}{src.suffix.lower()}")
            dst = _safe_workspace_path(ws_root, out_rel, must_exist=False)
            dst.parent.mkdir(parents=True, exist_ok=True)
            # Broadcast -14 LUFS loudness + highpass rumble filter + gentle compression
            if profile == "acoustic_warm":
                af = "highpass=f=80,afftdn=nf=-25,equalizer=f=220:t=q:w=1.2:g=1.5,acompressor=threshold=-18dB:ratio=2.5:attack=15:release=180,loudnorm=I=-14:TP=-1.0:LRA=11"
            else:
                af = "highpass=f=85,afftdn=nf=-25,acompressor=threshold=-18dB:ratio=2.2:attack=12:release=150,loudnorm=I=-14:TP=-1.0:LRA=11"
            cmd = [ffmpeg, "-y", "-i", str(src), "-af", af]
            if src.suffix.lower() in (".mp4", ".mov", ".mkv", ".webm"):
                cmd.extend(["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"])
            cmd.append(str(dst))
            p = _run_silent(cmd, timeout=150)
            if p.returncode != 0 or not dst.is_file():
                return {"ok": False, "error": f"Ses temizleme hatası: {(p.stderr or '')[-240:]}"}
            return {
                "ok": True,
                "action": act,
                "profile": profile,
                "target_lufs": -14.0,
                "path": str(dst),
                "workspace_path": dst.relative_to(ws_root.resolve()).as_posix(),
                "preview_mime": _guess_preview_mime(dst.suffix.lower()),
                "size_bytes": dst.stat().st_size,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }

        if act == "extract_audio":
            fmt = str(args.get("format") or "wav").strip().lower().lstrip(".")
            if fmt not in ("wav", "mp3", "m4a", "ogg"):
                fmt = "wav"
            out_rel = str(args.get("output") or f"media/{stem}_audio_{ts}.{fmt}")
            dst = _safe_workspace_path(ws_root, out_rel, must_exist=False)
            dst.parent.mkdir(parents=True, exist_ok=True)
            cmd = [ffmpeg, "-y", "-i", str(src), "-vn", str(dst)]
            p = _run_silent(cmd, timeout=90)
            if p.returncode != 0 or not dst.is_file():
                return {"ok": False, "error": f"Ses ayırma hatası: {(p.stderr or '')[-240:]}"}
            return {
                "ok": True,
                "action": act,
                "path": str(dst),
                "workspace_path": dst.relative_to(ws_root.resolve()).as_posix(),
                "preview_mime": _guess_preview_mime(dst.suffix.lower()),
                "size_bytes": dst.stat().st_size,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }

        if act == "extract_frame":
            raw_at = args.get("at_sec")
            at_s = float(raw_at) if raw_at not in (None, "") else 0.5
            if at_s < 0:
                return {"ok": False, "error": "Kare zamanı (at_sec) 0 veya daha büyük olmalıdır."}
            out_rel = str(args.get("output") or f"artifacts/{stem}_frame_{ts}.png")
            dst = _safe_workspace_path(ws_root, out_rel, must_exist=False)
            dst.parent.mkdir(parents=True, exist_ok=True)
            cmd = [ffmpeg, "-y", "-ss", str(at_s), "-i", str(src), "-frames:v", "1", str(dst)]
            p = _run_silent(cmd, timeout=30)
            if p.returncode != 0 or not dst.is_file():
                return {"ok": False, "error": f"Kare çıkarma hatası: {(p.stderr or '')[-240:]}"}
            return {
                "ok": True,
                "action": act,
                "path": str(dst),
                "screenshot_path": str(dst),
                "workspace_path": dst.relative_to(ws_root.resolve()).as_posix(),
                "preview_mime": "image/png",
                "size_bytes": dst.stat().st_size,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }

        # act == "reels_format" (9:16 1080x1920 + optional warm/clean grade + -14 LUFS)
        crop_mode = str(args.get("crop") or "center").strip().lower()
        look = str(args.get("look") or "clean").strip().lower()
        out_rel = str(args.get("output") or f"media/{stem}_reels_{ts}.mp4")
        dst = _safe_workspace_path(ws_root, out_rel, must_exist=False)
        dst.parent.mkdir(parents=True, exist_ok=True)
        grade = ",eq=contrast=1.06:saturation=1.1:brightness=0.02" if look == "warm" else ""
        if crop_mode == "blur":
            vf = f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=24:6[bg];[0:v]scale=1080:1920:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2{grade}"
            cmd = [ffmpeg, "-y", "-i", str(src), "-filter_complex", vf, "-af", "loudnorm=I=-14:TP=-1.0:LRA=11", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(dst)]
        else:
            vf = f"scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920{grade}"
            cmd = [ffmpeg, "-y", "-i", str(src), "-vf", vf, "-af", "loudnorm=I=-14:TP=-1.0:LRA=11", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(dst)]
        p = _run_silent(cmd, timeout=160)
        if p.returncode != 0 or not dst.is_file():
            return {"ok": False, "error": f"Reels dönüştürme hatası: {(p.stderr or '')[-240:]}"}
        return {
            "ok": True,
            "action": act,
            "crop": crop_mode,
            "look": look,
            "path": str(dst),
            "workspace_path": dst.relative_to(ws_root.resolve()).as_posix(),
            "preview_mime": "video/mp4",
            "size_bytes": dst.stat().st_size,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _guess_preview_mime(ext: str) -> str:
    return {
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".wav": "audio/wav",
        ".mp3": "audio/mpeg",
        ".ogg": "audio/ogg",
        ".m4a": "audio/mp4",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }.get(ext, "")
