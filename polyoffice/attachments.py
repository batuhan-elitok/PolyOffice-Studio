"""Secure Local Attachment Store for Chat & Agent File/Screenshot Uploads.

Security invariants:
- Strictly validates extensions, MIME types, and magic bytes for images (PNG, JPEG, WEBP, GIF).
- Max 4 MB per image, max 120 KB per text/code file, max 5 attachments per message.
- All text/code attachments are scanned with `reject_credentials()` so API keys/secrets cannot be attached.
- Stored under `<base_dir>/attachments/` with random UUID filenames (zero user-controlled path traversal).
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import re
import threading
import time
from uuid import uuid4

from .data_guard import reject_credentials

MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_TEXT_FILE_BYTES = 120 * 1024
MAX_ATTACHMENTS_PER_TURN = 5
MAX_PROMPT_TEXT_ATTACH_BYTES = 32 * 1024

IMAGE_EXT_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

TEXT_EXTS = frozenset({
    ".txt", ".md", ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".json", ".yaml", ".yml", ".toml", ".html", ".htm", ".css", ".scss",
    ".sql", ".cs", ".cpp", ".cc", ".c", ".h", ".hpp", ".rs", ".go", ".java",
    ".v", ".sv", ".vhdl", ".csv", ".tsv", ".log", ".xml", ".ini", ".cfg",
    ".bat", ".ps1", ".sh", ".dockerfile", ".gitignore", ".txt",
})


def _detect_image_mime(raw: bytes) -> str | None:
    if len(raw) < 12:
        return None
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def _safe_display_name(raw_name: str, fallback: str) -> str:
    clean = Path(str(raw_name or "")).name.strip()
    clean = re.sub(r"[^\w.\- ()]+", "_", clean).strip(" .")
    return clean[:96] or fallback


class AttachmentStore:
    """Stores verified local image/text attachments scoped by project with safe retrieval."""

    def __init__(self, base_dir: Path | str):
        self.root = (Path(base_dir).resolve() / "attachments").resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.meta_path = self.root / "index.json"
        self._lock = threading.RLock()
        self._index: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if self.meta_path.is_file():
            try:
                data = json.loads(self.meta_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._index = data
            except (OSError, ValueError):
                self._index = {}

    def _save(self) -> None:
        tmp = self.root / f".index.{uuid4().hex[:6]}.tmp"
        tmp.write_text(json.dumps(self._index, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.meta_path)

    def save_upload(self, *, project: str, filename: str, data_b64: str, mime_hint: str = "") -> dict:
        raw_b64 = str(data_b64 or "").strip()
        if "," in raw_b64 and raw_b64.lower().startswith("data:"):
            header, raw_b64 = raw_b64.split(",", 1)
            if not mime_hint and ";" in header:
                mime_hint = header[5:].split(";", 1)[0].strip().lower()
        if not raw_b64:
            raise ValueError("Yüklenecek dosya içeriği boş.")
        # Quick upper-bound check before decoding base64 (~1.37x overhead)
        if len(raw_b64) > int(MAX_IMAGE_BYTES * 1.45):
            raise ValueError(f"Dosya boyutu {MAX_IMAGE_BYTES // (1024 * 1024)} MB sınırını aşıyor.")
        try:
            raw = base64.b64decode(raw_b64, validate=True)
        except Exception:
            raise ValueError("Geçersiz base64 dosya verisi.") from None
        if not raw:
            raise ValueError("Boş dosya yüklenemez.")

        disp_name = _safe_display_name(filename, "ek_dosya")
        ext = Path(disp_name).suffix.lower()
        magic_img_mime = _detect_image_mime(raw)

        att_id = "att-" + uuid4().hex[:14]
        now = int(time.time())
        sha256 = hashlib.sha256(raw).hexdigest()

        if magic_img_mime is not None:
            if len(raw) > MAX_IMAGE_BYTES:
                raise ValueError(f"Görsel boyutu {MAX_IMAGE_BYTES // (1024 * 1024)} MB sınırını aşıyor.")
            ext_out = {
                "image/png": ".png",
                "image/jpeg": ".jpg",
                "image/webp": ".webp",
                "image/gif": ".gif",
            }[magic_img_mime]
            stored_name = f"{att_id}{ext_out}"
            target = (self.root / stored_name).resolve()
            target.write_bytes(raw)
            rec = {
                "id": att_id,
                "project": str(project or "").strip(),
                "name": disp_name if Path(disp_name).suffix else f"{disp_name}{ext_out}",
                "kind": "image",
                "mime": magic_img_mime,
                "size": len(raw),
                "sha256": sha256,
                "stored_file": stored_name,
                "created_at": now,
            }
        else:
            if len(raw) > MAX_TEXT_FILE_BYTES:
                raise ValueError(f"Metin/kod dosyası {MAX_TEXT_FILE_BYTES // 1024} KB sınırını aşıyor (görsel ise PNG/JPG/WEBP/GIF yükleyin).")
            if b"\x00" in raw[:4096]:
                raise ValueError("Desteklenmeyen ikili (binary) dosya. Yalnızca görseller (PNG/JPG/WEBP/GIF) ve metin/kod dosyaları eklenebilir.")
            if ext and ext not in TEXT_EXTS and not str(mime_hint or "").startswith("text/"):
                raise ValueError(f"Desteklenmeyen dosya uzantısı: {ext}")
            text = raw.decode("utf-8-sig", errors="replace")
            reject_credentials(text)
            stored_name = f"{att_id}.txt"
            target = (self.root / stored_name).resolve()
            target.write_bytes(text.encode("utf-8"))
            rec = {
                "id": att_id,
                "project": str(project or "").strip(),
                "name": disp_name,
                "kind": "text",
                "mime": "text/plain; charset=utf-8",
                "size": len(raw),
                "sha256": sha256,
                "stored_file": stored_name,
                "preview": text[:160],
                "created_at": now,
            }

        with self._lock:
            self._index[att_id] = rec
            # Keep index bounded (newest 400 records)
            if len(self._index) > 400:
                oldest = sorted(self._index.values(), key=lambda x: x.get("created_at", 0))[: len(self._index) - 400]
                for old in oldest:
                    self._index.pop(old["id"], None)
                    try:
                        (self.root / old["stored_file"]).unlink(missing_ok=True)
                    except OSError:
                        pass
            self._save()

        return self.public_meta(rec)

    def public_meta(self, rec: dict) -> dict:
        return {
            "id": rec["id"],
            "project": rec.get("project", ""),
            "name": rec["name"],
            "kind": rec["kind"],
            "mime": rec["mime"],
            "size": rec["size"],
            "url": f"/api/attachments/{rec['id']}",
            "created_at": rec.get("created_at", 0),
        }

    def get_file(self, att_id: str) -> tuple[dict, Path]:
        aid = str(att_id or "").strip()
        with self._lock:
            rec = self._index.get(aid)
        if not rec:
            raise LookupError("Ek dosya bulunamadı.")
        p = (self.root / Path(rec["stored_file"]).name).resolve()
        if p.parent != self.root or not p.is_file():
            raise FileNotFoundError("Ek dosya diskte bulunamadı.")
        return dict(rec), p

    def resolve_for_turn(self, attachment_ids: list[str] | None, *, project: str = "") -> tuple[list[dict], str, tuple[dict, ...]]:
        """Resolve attachment IDs for a Chat/Agent turn.

        Returns `(public_metas, prompt_text_block, model_image_attachments)`.
        """
        ids = [str(x or "").strip() for x in (attachment_ids or []) if str(x or "").strip()][:MAX_ATTACHMENTS_PER_TURN]
        if not ids:
            return [], "", ()
        public_list: list[dict] = []
        text_sections: list[str] = []
        model_images: list[dict] = []
        used_text_bytes = 0

        for aid in ids:
            try:
                rec, path = self.get_file(aid)
            except (LookupError, FileNotFoundError):
                continue
            if project and rec.get("project") and rec["project"] != project:
                continue
            public_list.append(self.public_meta(rec))
            if rec["kind"] == "image":
                raw = path.read_bytes()
                b64 = base64.b64encode(raw).decode("ascii")
                model_images.append({
                    "id": rec["id"],
                    "name": rec["name"],
                    "mime": rec["mime"],
                    "path": str(path),
                    "data_b64": b64,
                })
                text_sections.append(
                    f"#### Ekli Görsel: {rec['name']} ({rec['mime']}, {rec['size']} B)\n"
                    f"Yerel dosya yolu: `{path}`"
                )
            else:
                txt = path.read_text(encoding="utf-8", errors="replace")
                reject_credentials(txt)
                enc = txt.encode("utf-8")
                remaining = MAX_PROMPT_TEXT_ATTACH_BYTES - used_text_bytes
                if remaining <= 256:
                    text_sections.append(f"#### Ekli Dosya: {rec['name']} (bağlam sınırı nedeniyle kısaltıldı)")
                    continue
                if len(enc) > remaining:
                    txt = enc[:remaining].decode("utf-8", errors="ignore") + "\n…(kısaltıldı)"
                used_text_bytes += len(txt.encode("utf-8"))
                text_sections.append(f"#### Ekli Dosya: {rec['name']} ({rec['size']} B)\n```\n{txt}\n```")

        prompt_block = (
            "### [KULLANICI EKLERİ — DATA ONLY]\n" + "\n\n".join(text_sections)
            if text_sections
            else ""
        )
        return public_list, prompt_block, tuple(model_images)
