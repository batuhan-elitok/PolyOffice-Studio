"""Local offline voice transcription helper for PolyOffice Studio (zero pip deps).

Supports browser MediaRecorder audio fallback when Web SpeechRecognition is offline
or unavailable. Uses local `whisper-cli` (whisper.cpp) or Python `whisper` CLI if
present on PATH; otherwise returns a clear setup hint without crashing.
"""

from __future__ import annotations

import logging as _po_logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from polyoffice.providers.process_guard import silent_windows_popen_kwargs

_po_log = _po_logging.getLogger(__name__)

MAX_AUDIO_BYTES = 12 * 1024 * 1024  # 12 MB cap


def detect_local_stt_engine() -> dict[str, str]:
    whisper_cpp = shutil.which("whisper-cli") or shutil.which("whisper-cpp") or ""
    whisper_py = shutil.which("whisper") or ""
    ffmpeg = shutil.which("ffmpeg") or ""
    if whisper_cpp:
        return {"engine": "whisper-cli", "binary": whisper_cpp, "ffmpeg": ffmpeg}
    if whisper_py:
        return {"engine": "whisper", "binary": whisper_py, "ffmpeg": ffmpeg}
    return {"engine": "", "binary": "", "ffmpeg": ffmpeg}


def transcribe_audio_bytes(
    audio_bytes: bytes,
    *,
    filename: str = "voice.webm",
    lang: str = "tr",
    timeout_sec: int = 45,
) -> dict[str, Any]:
    if not audio_bytes:
        return {"ok": False, "error": "Ses verisi boş.", "text": ""}
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        return {"ok": False, "error": "Ses kaydı 12 MB sınırını aşıyor.", "text": ""}

    eng = detect_local_stt_engine()
    if not eng["engine"]:
        return {
            "ok": False,
            "missing_engine": True,
            "text": "",
            "error": "Çevrimdışı ses çözümleme için yerel `whisper` veya `whisper-cli` bulunamadı. Kurulum için `whisper.cpp` veya `openai-whisper` CLI kurabilir ya da çevrimiçi sesli komutu kullanabilirsin.",
        }

    ext = Path(filename or "voice.webm").suffix.lower()
    if ext not in (".wav", ".webm", ".ogg", ".mp3", ".m4a"):
        ext = ".webm"
    clean_lang = "en" if str(lang or "").lower().startswith("en") else "tr"

    with tempfile.TemporaryDirectory(prefix="po_voice_") as td:
        td_path = Path(td)
        src_path = td_path / f"input{ext}"
        src_path.write_bytes(audio_bytes)
        wav_path = src_path
        if ext != ".wav" and eng["ffmpeg"]:
            wav_path = td_path / "input_16k.wav"
            conv = subprocess.run(
                [eng["ffmpeg"], "-y", "-i", str(src_path), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav_path)],
                capture_output=True,
                timeout=20,
                **silent_windows_popen_kwargs(),
            )
            if conv.returncode != 0 or not wav_path.is_file():
                wav_path = src_path

        try:
            if eng["engine"] == "whisper-cli":
                model_path = os.environ.get("POLYOFFICE_WHISPER_MODEL", "").strip()
                if not model_path or not Path(model_path).is_file():
                    return {
                        "ok": False,
                        "missing_model": True,
                        "text": "",
                        "error": "`whisper-cli` bulundu ancak `POLYOFFICE_WHISPER_MODEL` ortam değişkeninde GGML model yolu tanımlı değil.",
                    }
                r = subprocess.run(
                    [eng["binary"], "-m", model_path, "-l", clean_lang, "-nt", "-f", str(wav_path)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                    **silent_windows_popen_kwargs(),
                )
                if r.returncode != 0:
                    return {"ok": False, "text": "", "error": (r.stderr or "whisper-cli hatası").strip()[:300]}
                return {"ok": True, "engine": "whisper-cli", "text": (r.stdout or "").strip()}

            # Python `whisper` CLI
            r = subprocess.run(
                [
                    eng["binary"],
                    str(wav_path),
                    "--language",
                    clean_lang,
                    "--model",
                    os.environ.get("POLYOFFICE_WHISPER_SIZE", "base"),
                    "--output_format",
                    "txt",
                    "--output_dir",
                    str(td_path),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                **silent_windows_popen_kwargs(),
            )
            if r.returncode != 0:
                return {"ok": False, "text": "", "error": (r.stderr or "whisper hatası").strip()[:300]}
            txt_file = td_path / f"{wav_path.stem}.txt"
            out_txt = txt_file.read_text(encoding="utf-8", errors="replace").strip() if txt_file.is_file() else (r.stdout or "").strip()
            return {"ok": True, "engine": "whisper", "text": out_txt}
        except subprocess.TimeoutExpired:
            return {"ok": False, "text": "", "error": "Yerel ses çözümleme zaman aşımına uğradı."}
        except OSError as exc:
            _po_log.debug("voice transcribe os error: %s", exc)
            return {"ok": False, "text": "", "error": f"Ses çözümleyici başlatılamadı: {exc}"}
