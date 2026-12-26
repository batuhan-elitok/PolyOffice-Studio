"""Secure Universal Local Attachment Store for Chat & Agent Uploads (v2.19.0).

Supports:
- Images (PNG, JPEG, WEBP, GIF, BMP) with strict magic-byte validation.
- Office Documents (Word .docx/.odt/.rtf, PowerPoint .pptx/.odp, Excel .xlsx/.ods) with
  pure-Python stdlib text extraction (ZIP-bomb bounded, zero external pip deps).
- PDF (.pdf) with %PDF- magic validation, page count, and built-in stream text extraction.
- Audio (.mp3, .wav, .ogg, .m4a, .flac, .aac, .opus, .weba) with magic validation & inline playback.
- Video (.mp4, .webm, .mov, .mkv, .avi, .m4v) with magic validation & HTTP Range playback.
- Code, Text, Markdown, CSV, JSON, SVG (stored as inert text/plain) & ZIP archives (file manifest).

Security invariants:
- Strictly rejects executable payloads (.exe, .dll, .msi, .scr, .com, .pif, .sys, .hta, .lnk, .vbs).
- Rejects spoofed image extensions when magic bytes do not match.
- All text/code attachments are screened via `reject_credentials()`.
- Extracted text from Office/PDF files scrubs any accidental credential patterns before model injection.
- Stored under `<base_dir>/attachments/` with random UUID filenames (zero path traversal).
"""
from __future__ import annotations

import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
import base64
import hashlib
import io
import json
from pathlib import Path
import re
import threading
import time
from uuid import uuid4
import xml.etree.ElementTree as ET
import zipfile
import zlib

from .data_guard import CHECKS as _CRED_CHECKS, reject_credentials

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_TEXT_FILE_BYTES = 256 * 1024
MAX_DOC_BYTES = 25 * 1024 * 1024
MAX_MEDIA_BYTES = 40 * 1024 * 1024
MAX_ATTACHMENTS_PER_TURN = 5
MAX_PROMPT_TEXT_ATTACH_BYTES = 48 * 1024
_MAX_ZIP_XML_UNPACK_BYTES = 8 * 1024 * 1024
_MAX_EXTRACTED_DOC_CHARS = 32_000

_BLOCKED_EXEC_EXTS = frozenset({
    ".exe", ".dll", ".msi", ".msp", ".scr", ".com", ".pif", ".sys",
    ".cpl", ".hta", ".lnk", ".vbs", ".vbe", ".jse", ".wsf", ".wsh", ".reg",
})

IMAGE_EXT_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}

OFFICE_DOC_EXT_MIME = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".epub": "application/epub+zip",
    ".rtf": "application/rtf",
    ".doc": "application/msword",
    ".ppt": "application/vnd.ms-powerpoint",
    ".xls": "application/vnd.ms-excel",
}

AUDIO_EXT_MIME = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
    ".opus": "audio/opus",
    ".weba": "audio/webm",
}

VIDEO_EXT_MIME = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
}

ARCHIVE_EXT_MIME = {
    ".zip": "application/zip",
    ".tar": "application/x-tar",
    ".gz": "application/gzip",
    ".tgz": "application/gzip",
    ".7z": "application/x-7z-compressed",
    ".rar": "application/vnd.rar",
}

TEXT_EXTS = frozenset({
    ".txt", ".md", ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".json", ".yaml", ".yml", ".toml", ".html", ".htm", ".css", ".scss",
    ".sql", ".cs", ".cpp", ".cc", ".c", ".h", ".hpp", ".rs", ".go", ".java",
    ".v", ".sv", ".vhdl", ".csv", ".tsv", ".log", ".xml", ".ini", ".cfg",
    ".bat", ".ps1", ".sh", ".dockerfile", ".gitignore", ".svg", ".tex",
    ".bib", ".r", ".m", ".ipynb", ".graphql", ".proto", ".cmake", ".gradle",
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
    if raw[:2] == b"BM" and len(raw) >= 26:
        return "image/bmp"
    return None


def _is_valid_audio_magic(ext: str, raw: bytes) -> bool:
    if len(raw) < 4:
        return False
    if ext == ".mp3":
        return raw.startswith(b"ID3") or (raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0)
    if ext == ".wav":
        return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE"
    if ext in (".ogg", ".opus"):
        return raw.startswith(b"OggS")
    if ext == ".flac":
        return raw.startswith(b"fLaC")
    if ext == ".m4a":
        return len(raw) >= 12 and raw[4:8] == b"ftyp"
    if ext == ".aac":
        return raw.startswith(b"ID3") or (raw[0] == 0xFF and (raw[1] & 0xF0) == 0xF0)
    if ext == ".weba":
        return raw.startswith(b"\x1a\x45\xdf\xa3")
    return True


def _is_valid_video_magic(ext: str, raw: bytes) -> bool:
    if len(raw) < 8:
        return False
    if ext in (".mp4", ".m4v", ".mov"):
        return (len(raw) >= 12 and raw[4:8] == b"ftyp") or raw[4:8] in (b"moov", b"mdat", b"wide", b"free")
    if ext in (".webm", ".mkv"):
        return raw.startswith(b"\x1a\x45\xdf\xa3")
    if ext == ".avi":
        return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"AVI "
    return True


def _scrub_extracted_text(text: str) -> str:
    """Mask any accidental credential-like patterns inside extracted PDF/Office text."""
    out = str(text or "")
    for pat in _CRED_CHECKS:
        out = pat.sub("[GİZLİ-ANAHTAR-MASKELENDİ]", out)
    return out[:_MAX_EXTRACTED_DOC_CHARS].strip()


def _read_zip_xml_bounded(zf: zipfile.ZipFile, name: str, budget: list[int]) -> bytes:
    with zf.open(name, "r") as fp:
        data = fp.read(min(budget[0] + 1, 2 * 1024 * 1024))
    budget[0] -= len(data)
    if budget[0] < 0:
        raise ValueError("Sıkıştırılmış belge boyutu güvenlik sınırını aşıyor.")
    return data


def _extract_docx_text(raw: bytes) -> tuple[str, dict]:
    budget = [_MAX_ZIP_XML_UNPACK_BYTES]
    parts: list[str] = []
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        targets = [n for n in ("word/document.xml", "word/header1.xml", "word/footer1.xml") if n in zf.namelist()]
        for name in targets:
            root = ET.fromstring(_read_zip_xml_bounded(zf, name, budget))
            for para in root.iter():
                if para.tag.endswith("}p") or para.tag == "p":
                    runs = [el.text for el in para.iter() if (el.tag.endswith("}t") or el.tag == "t") and el.text]
                    line = "".join(runs).strip()
                    if line:
                        parts.append(line)
    return _scrub_extracted_text("\n".join(parts)), {"paragraphs": len(parts)}


def _extract_pptx_text(raw: bytes) -> tuple[str, dict]:
    budget = [_MAX_ZIP_XML_UNPACK_BYTES]
    slides_out: list[str] = []
    slide_re = re.compile(r"^ppt/slides/slide(\d+)\.xml$")
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        slide_files = []
        for n in zf.namelist():
            m = slide_re.match(n)
            if m:
                slide_files.append((int(m.group(1)), n))
        slide_files.sort(key=lambda x: x[0])
        for num, name in slide_files[:120]:
            root = ET.fromstring(_read_zip_xml_bounded(zf, name, budget))
            texts = [el.text.strip() for el in root.iter() if (el.tag.endswith("}t") or el.tag == "t") and el.text and el.text.strip()]
            if texts:
                slides_out.append(f"--- Slayt {num} ---\n" + "\n".join(texts))
    return _scrub_extracted_text("\n\n".join(slides_out)), {"slides": len(slide_files)}


def _extract_xlsx_text(raw: bytes) -> tuple[str, dict]:
    budget = [_MAX_ZIP_XML_UNPACK_BYTES]
    sheets_out: list[str] = []
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        names = set(zf.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(_read_zip_xml_bounded(zf, "xl/sharedStrings.xml", budget))
            for si in ss_root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    txt = "".join(t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t")
                    shared.append(txt)
        sheet_files = sorted(n for n in names if re.match(r"^xl/worksheets/sheet\d+\.xml$", n))
        for idx, sname in enumerate(sheet_files[:12], 1):
            sroot = ET.fromstring(_read_zip_xml_bounded(zf, sname, budget))
            rows_txt: list[str] = []
            for row_el in sroot.iter():
                if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                    continue
                vals: list[str] = []
                for c in row_el:
                    if not (c.tag.endswith("}c") or c.tag == "c"):
                        continue
                    ctype = c.attrib.get("t", "")
                    val_txt = ""
                    if ctype == "inlineStr":
                        val_txt = "".join(t.text or "" for t in c.iter() if t.tag.endswith("}t") or t.tag == "t")
                    else:
                        v_el = next((ch for ch in c if ch.tag.endswith("}v") or ch.tag == "v"), None)
                        if v_el is not None and v_el.text is not None:
                            if ctype == "s":
                                try:
                                    val_txt = shared[int(v_el.text)]
                                except (ValueError, IndexError):
                                    val_txt = v_el.text
                            else:
                                val_txt = v_el.text
                    vals.append(val_txt.replace("\t", " ").replace("\n", " ").strip())
                if any(vals):
                    rows_txt.append(" | ".join(vals))
                if len(rows_txt) >= 150:
                    break
            if rows_txt:
                sheets_out.append(f"--- Sayfa {idx} ---\n" + "\n".join(rows_txt))
    return _scrub_extracted_text("\n\n".join(sheets_out)), {"sheets": len(sheet_files)}


def _extract_odf_text(raw: bytes) -> tuple[str, dict]:
    budget = [_MAX_ZIP_XML_UNPACK_BYTES]
    lines: list[str] = []
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        if "content.xml" in zf.namelist():
            root = ET.fromstring(_read_zip_xml_bounded(zf, "content.xml", budget))
            for el in root.iter():
                if el.tag.endswith("}p") or el.tag.endswith("}h"):
                    txt = "".join(el.itertext()).strip()
                    if txt:
                        lines.append(txt)
    return _scrub_extracted_text("\n".join(lines)), {"blocks": len(lines)}


def _extract_rtf_text(raw: bytes) -> tuple[str, dict]:
    txt = raw.decode("latin-1", errors="ignore")
    txt = re.sub(r"\\par[d]?\b", "\n", txt)
    txt = re.sub(r"\\[a-z]+-?\d*\s?", "", txt)
    txt = txt.replace("{", "").replace("}", "")
    cleaned = "\n".join(ln.strip() for ln in txt.splitlines() if ln.strip())
    return _scrub_extracted_text(cleaned), {}


def _extract_pdf_text(raw: bytes) -> tuple[str, dict]:
    # 1) Prefer pypdf if installed on host, else fall back cleanly to built-in stdlib PDF stream parser
    pages_est = max(1, len(re.findall(rb"/Type\s*/Page\b", raw)))
    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(io.BytesIO(raw))
        pages_est = len(reader.pages)
        chunks = []
        for idx, page in enumerate(reader.pages[:80], 1):
            t = (page.extract_text() or "").strip()
            if t:
                chunks.append(f"--- Sayfa {idx} ---\n{t}")
        if chunks:
            return _scrub_extracted_text("\n\n".join(chunks)), {"pages": pages_est, "extractor": "pypdf"}
    except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    # Built-in stdlib PDF stream + FlateDecode text extractor (handles standard uncompressed & zlib streams)
    extracted: list[str] = []
    stream_blobs: list[bytes] = [raw]
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.DOTALL):
        blob = m.group(1)
        if len(blob) > 4 * 1024 * 1024:
            continue
        try:
            dec = zlib.decompress(blob)
            if len(dec) <= 4 * 1024 * 1024:
                stream_blobs.append(dec)
        except zlib.error:
            stream_blobs.append(blob)

    def _unescape_pdf_str(bs: bytes) -> str:
        if bs.startswith(b"\xfe\xff"):
            return bs[2:].decode("utf-16-be", errors="ignore")
        out = bs.replace(rb"\(", b"(").replace(rb"\)", b")").replace(rb"\\", b"\\").replace(rb"\n", b"\n").replace(rb"\r", b"\r").replace(rb"\t", b"\t")
        try:
            return out.decode("utf-8")
        except UnicodeDecodeError:
            return out.decode("latin-1", errors="ignore")

    for blob in stream_blobs:
        for bt in re.finditer(rb"BT\b(.*?)\bET", blob, re.DOTALL):
            seg = bt.group(1)
            toks: list[str] = []
            for sm in re.finditer(rb"\((?:\\.|[^\\)])*\)", seg):
                val = _unescape_pdf_str(sm.group(0)[1:-1]).strip()
                if val:
                    toks.append(val)
            if toks:
                extracted.append(" ".join(toks))
        if sum(len(x) for x in extracted) >= _MAX_EXTRACTED_DOC_CHARS:
            break

    return _scrub_extracted_text("\n".join(extracted)), {"pages": pages_est, "extractor": "stdlib"}


def _extract_zip_manifest(raw: bytes) -> tuple[str, dict]:
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        names = [i.filename for i in zf.infolist() if not i.is_dir()]
    head = "\n".join(f"- {n}" for n in names[:40])
    if len(names) > 40:
        head += f"\n… (+{len(names) - 40} dosya daha)"
    return head, {"entries": len(names)}


def _safe_display_name(raw_name: str, fallback: str) -> str:
    clean = Path(str(raw_name or "")).name.strip()
    clean = re.sub(r"[^\w.\- ()]+", "_", clean).strip(" .")
    return clean[:96] or fallback


class AttachmentStore:
    """Stores verified local image, document, audio, video & text attachments scoped by project."""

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
        if len(raw_b64) > int(MAX_MEDIA_BYTES * 1.42):
            raise ValueError(f"Dosya boyutu {MAX_MEDIA_BYTES // (1024 * 1024)} MB sınırını aşıyor.")
        try:
            raw = base64.b64decode(raw_b64, validate=True)
        except Exception:
            raise ValueError("Geçersiz base64 dosya verisi.") from None
        if not raw:
            raise ValueError("Boş dosya yüklenemez.")

        disp_name = _safe_display_name(filename, "ek_dosya")
        ext = Path(disp_name).suffix.lower()
        if ext in _BLOCKED_EXEC_EXTS:
            raise ValueError(f"Güvenlik engeli: '{ext}' gibi çalıştırılabilir sistem dosyaları yüklenemez.")

        magic_img_mime = _detect_image_mime(raw)
        if ext in IMAGE_EXT_MIME and magic_img_mime is None:
            raise ValueError(f"Geçersiz veya bozuk görsel dosyası ({ext}); dosya imzası doğrulanamadı.")

        att_id = "att-" + uuid4().hex[:14]
        now = int(time.time())
        sha256 = hashlib.sha256(raw).hexdigest()
        extracted_text = ""
        extra_meta: dict = {}

        if magic_img_mime is not None:
            if len(raw) > MAX_IMAGE_BYTES:
                raise ValueError(f"Görsel boyutu {MAX_IMAGE_BYTES // (1024 * 1024)} MB sınırını aşıyor.")
            ext_out = {
                "image/png": ".png",
                "image/jpeg": ".jpg",
                "image/webp": ".webp",
                "image/gif": ".gif",
                "image/bmp": ".bmp",
            }[magic_img_mime]
            stored_name = f"{att_id}{ext_out}"
            (self.root / stored_name).resolve().write_bytes(raw)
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
        elif ext == ".pdf" or raw.startswith(b"%PDF-"):
            if not raw.startswith(b"%PDF-"):
                raise ValueError("Geçersiz PDF dosyası (%PDF- başlığı bulunamadı).")
            if len(raw) > MAX_DOC_BYTES:
                raise ValueError(f"PDF boyutu {MAX_DOC_BYTES // (1024 * 1024)} MB sınırını aşıyor.")
            try:
                extracted_text, extra_meta = _extract_pdf_text(raw)
            except Exception:
                extracted_text, extra_meta = "", {}
            stored_name = f"{att_id}.pdf"
            (self.root / stored_name).resolve().write_bytes(raw)
            if extracted_text:
                (self.root / f"{att_id}.extracted.txt").resolve().write_text(extracted_text, encoding="utf-8")
            rec = {
                "id": att_id,
                "project": str(project or "").strip(),
                "name": disp_name if ext == ".pdf" else f"{disp_name}.pdf",
                "kind": "document",
                "doc_type": "pdf",
                "mime": "application/pdf",
                "size": len(raw),
                "sha256": sha256,
                "stored_file": stored_name,
                "extracted_file": f"{att_id}.extracted.txt" if extracted_text else "",
                "extracted_chars": len(extracted_text),
                "meta": extra_meta,
                "created_at": now,
            }
        elif ext in OFFICE_DOC_EXT_MIME:
            if len(raw) > MAX_DOC_BYTES:
                raise ValueError(f"Belge boyutu {MAX_DOC_BYTES // (1024 * 1024)} MB sınırını aşıyor.")
            try:
                if ext == ".docx":
                    extracted_text, extra_meta = _extract_docx_text(raw)
                elif ext == ".pptx":
                    extracted_text, extra_meta = _extract_pptx_text(raw)
                elif ext == ".xlsx":
                    extracted_text, extra_meta = _extract_xlsx_text(raw)
                elif ext in (".odt", ".odp", ".ods"):
                    extracted_text, extra_meta = _extract_odf_text(raw)
                elif ext == ".rtf":
                    extracted_text, extra_meta = _extract_rtf_text(raw)
                elif ext == ".epub":
                    extracted_text, extra_meta = _extract_zip_manifest(raw)
            except zipfile.BadZipFile:
                raise ValueError(f"Geçersiz veya bozuk Office belgesi ({ext}).") from None
            except ValueError:
                raise
            except Exception:
                extracted_text, extra_meta = "", {}
            stored_name = f"{att_id}{ext}"
            (self.root / stored_name).resolve().write_bytes(raw)
            if extracted_text:
                (self.root / f"{att_id}.extracted.txt").resolve().write_text(extracted_text, encoding="utf-8")
            rec = {
                "id": att_id,
                "project": str(project or "").strip(),
                "name": disp_name,
                "kind": "document",
                "doc_type": ext.lstrip("."),
                "mime": OFFICE_DOC_EXT_MIME[ext],
                "size": len(raw),
                "sha256": sha256,
                "stored_file": stored_name,
                "extracted_file": f"{att_id}.extracted.txt" if extracted_text else "",
                "extracted_chars": len(extracted_text),
                "meta": extra_meta,
                "created_at": now,
            }
        elif ext in AUDIO_EXT_MIME or str(mime_hint or "").startswith("audio/"):
            aud_ext = ext if ext in AUDIO_EXT_MIME else ".mp3"
            if len(raw) > MAX_MEDIA_BYTES:
                raise ValueError(f"Ses dosyası {MAX_MEDIA_BYTES // (1024 * 1024)} MB sınırını aşıyor.")
            if ext in AUDIO_EXT_MIME and not _is_valid_audio_magic(ext, raw):
                raise ValueError(f"Geçersiz veya bozuk ses dosyası ({ext}).")
            stored_name = f"{att_id}{aud_ext}"
            (self.root / stored_name).resolve().write_bytes(raw)
            rec = {
                "id": att_id,
                "project": str(project or "").strip(),
                "name": disp_name,
                "kind": "audio",
                "mime": AUDIO_EXT_MIME.get(aud_ext, "audio/mpeg"),
                "size": len(raw),
                "sha256": sha256,
                "stored_file": stored_name,
                "created_at": now,
            }
        elif ext in VIDEO_EXT_MIME or str(mime_hint or "").startswith("video/"):
            vid_ext = ext if ext in VIDEO_EXT_MIME else ".mp4"
            if len(raw) > MAX_MEDIA_BYTES:
                raise ValueError(f"Video dosyası {MAX_MEDIA_BYTES // (1024 * 1024)} MB sınırını aşıyor.")
            if ext in VIDEO_EXT_MIME and not _is_valid_video_magic(ext, raw):
                raise ValueError(f"Geçersiz veya bozuk video dosyası ({ext}).")
            stored_name = f"{att_id}{vid_ext}"
            (self.root / stored_name).resolve().write_bytes(raw)
            rec = {
                "id": att_id,
                "project": str(project or "").strip(),
                "name": disp_name,
                "kind": "video",
                "mime": VIDEO_EXT_MIME.get(vid_ext, "video/mp4"),
                "size": len(raw),
                "sha256": sha256,
                "stored_file": stored_name,
                "created_at": now,
            }
        elif ext in ARCHIVE_EXT_MIME:
            if len(raw) > MAX_DOC_BYTES:
                raise ValueError(f"Arşiv dosyası {MAX_DOC_BYTES // (1024 * 1024)} MB sınırını aşıyor.")
            if ext == ".zip":
                try:
                    extracted_text, extra_meta = _extract_zip_manifest(raw)
                except zipfile.BadZipFile:
                    raise ValueError("Geçersiz veya bozuk ZIP arşivi.") from None
            stored_name = f"{att_id}{ext}"
            (self.root / stored_name).resolve().write_bytes(raw)
            if extracted_text:
                (self.root / f"{att_id}.extracted.txt").resolve().write_text(extracted_text, encoding="utf-8")
            rec = {
                "id": att_id,
                "project": str(project or "").strip(),
                "name": disp_name,
                "kind": "archive",
                "mime": ARCHIVE_EXT_MIME[ext],
                "size": len(raw),
                "sha256": sha256,
                "stored_file": stored_name,
                "extracted_file": f"{att_id}.extracted.txt" if extracted_text else "",
                "extracted_chars": len(extracted_text),
                "meta": extra_meta,
                "created_at": now,
            }
        else:
            if len(raw) > MAX_TEXT_FILE_BYTES:
                raise ValueError(
                    f"Metin/kod dosyası {MAX_TEXT_FILE_BYTES // 1024} KB sınırını aşıyor "
                    "(belge/medya için PDF, DOCX, PPTX, XLSX, PNG/JPG, MP3/WAV veya MP4/WEBM yükleyin)."
                )
            if b"\x00" in raw[:4096]:
                raise ValueError(
                    "Desteklenmeyen ikili (binary) dosya. Desteklenenler: Görseller, PDF, Word/PPTX/Excel, Ses (MP3/WAV/OGG/M4A), Video (MP4/WEBM/MOV), ZIP ve kod/metin dosyaları."
                )
            if ext and ext not in TEXT_EXTS and not str(mime_hint or "").startswith("text/"):
                raise ValueError(f"Desteklenmeyen dosya uzantısı: {ext}")
            text = raw.decode("utf-8-sig", errors="replace")
            reject_credentials(text)
            stored_name = f"{att_id}.txt"
            (self.root / stored_name).resolve().write_bytes(text.encode("utf-8"))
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
            if len(self._index) > 400:
                oldest = sorted(self._index.values(), key=lambda x: x.get("created_at", 0))[: len(self._index) - 400]
                for old in oldest:
                    self._index.pop(old["id"], None)
                    for fn in (old.get("stored_file"), old.get("extracted_file")):
                        if fn:
                            try:
                                (self.root / Path(fn).name).unlink(missing_ok=True)
                            except OSError:
                                pass
            self._save()

        return self.public_meta(rec)

    def public_meta(self, rec: dict) -> dict:
        out = {
            "id": rec["id"],
            "project": rec.get("project", ""),
            "name": rec["name"],
            "kind": rec["kind"],
            "mime": rec["mime"],
            "size": rec["size"],
            "url": f"/api/attachments/{rec['id']}",
            "created_at": rec.get("created_at", 0),
        }
        if rec.get("doc_type"):
            out["doc_type"] = rec["doc_type"]
        if rec.get("extracted_chars"):
            out["extracted_chars"] = int(rec["extracted_chars"])
        if rec.get("meta"):
            out["meta"] = dict(rec["meta"])
        return out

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
            kind = rec["kind"]
            if kind == "image":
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
            elif kind in ("document", "archive"):
                ext_fn = rec.get("extracted_file") or ""
                extracted = ""
                if ext_fn:
                    ep = (self.root / Path(ext_fn).name).resolve()
                    if ep.parent == self.root and ep.is_file():
                        extracted = ep.read_text(encoding="utf-8", errors="replace")
                label = "Ekli Belge" if kind == "document" else "Ekli Arşiv"
                meta_bits = []
                if rec.get("doc_type"):
                    meta_bits.append(rec["doc_type"].upper())
                if isinstance(rec.get("meta"), dict):
                    for mk, mv in rec["meta"].items():
                        if mk != "extractor":
                            meta_bits.append(f"{mk}={mv}")
                meta_str = f" ({', '.join(meta_bits)}, {rec['size']} B)" if meta_bits else f" ({rec['size']} B)"
                if extracted:
                    enc = extracted.encode("utf-8")
                    remaining = MAX_PROMPT_TEXT_ATTACH_BYTES - used_text_bytes
                    if remaining <= 256:
                        text_sections.append(f"#### {label}: {rec['name']}{meta_str}\nYerel dosya yolu: `{path}` (metin bağlam sınırı nedeniyle kısaltıldı)")
                        continue
                    if len(enc) > remaining:
                        extracted = enc[:remaining].decode("utf-8", errors="ignore") + "\n…(kısaltıldı)"
                    used_text_bytes += len(extracted.encode("utf-8"))
                    text_sections.append(
                        f"#### {label}: {rec['name']}{meta_str}\n"
                        f"Yerel dosya yolu: `{path}`\n```\n{extracted}\n```"
                    )
                else:
                    text_sections.append(
                        f"#### {label}: {rec['name']}{meta_str}\n"
                        f"Yerel dosya yolu: `{path}` (metin katmanı çıkarılamadı; görsel/taranmış dosya olabilir)"
                    )
            elif kind in ("audio", "video"):
                lbl = "Ekli Ses Dosyası" if kind == "audio" else "Ekli Video Dosyası"
                text_sections.append(
                    f"#### {lbl}: {rec['name']} ({rec['mime']}, {rec['size']} B)\n"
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
