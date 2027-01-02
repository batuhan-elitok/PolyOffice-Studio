"""Built-in image & technical diagram generator (AI API when configured + clean local SVG studio).

Zero external pip dependencies:
- Uses OpenAI Images API or Google Gemini Imagen API when an API key is available
  and paid API usage is explicitly permitted.
- Falls back cleanly and honestly to a deterministic, dark-themed local SVG
  renderer for diagrams, concept cards, icons, and architecture visuals.
"""

from __future__ import annotations

import base64
import html
import json
import logging as _po_logging
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

_po_log = _po_logging.getLogger(__name__)

MAX_PROMPT_LEN = 2000


def _safe_slug(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", (text or "visual").strip().lower()).strip("-")
    return (s[:48] or "visual") + "-" + str(int(time.time()))[-5:]


def _wrap_lines(text: str, width: int = 44, max_lines: int = 5) -> list[str]:
    words = (text or "").split()
    lines: list[str] = []
    cur = ""
    for w in words:
        if len(cur) + len(w) + (1 if cur else 0) <= width:
            cur = f"{cur} {w}".strip()
        else:
            if cur:
                lines.append(cur)
            cur = w[:width]
            if len(lines) >= max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines or ["PolyOffice Visual"]


def _render_local_svg(prompt: str, *, title: str = "", style: str = "diagram", width: int = 960, height: int = 540) -> str:
    w = max(320, min(1920, int(width or 960)))
    h = max(240, min(1200, int(height or 540)))
    clean_title = html.escape((title or prompt[:52]).strip() or "PolyOffice Visual")
    style_lbl = html.escape((style or "diagram").strip().upper()[:24])
    lines = _wrap_lines(prompt, width=max(28, w // 18), max_lines=6)

    # Extract node-like tokens (arrow-separated or comma-separated) for diagram boxes
    nodes: list[str] = []
    for sep in ("->", "→", "=>", ","):
        if sep in prompt:
            parts = [p.strip() for p in prompt.split(sep) if p.strip()]
            if 2 <= len(parts) <= 6:
                nodes = [html.escape(p[:26]) for p in parts]
                break

    node_svg = ""
    if nodes:
        n = len(nodes)
        gap = 26
        box_w = min(170, max(100, (w - 120 - gap * (n - 1)) // n))
        total_w = n * box_w + (n - 1) * gap
        start_x = (w - total_w) // 2
        cy = int(h * 0.62)
        parts_svg = []
        for idx, label in enumerate(nodes):
            bx = start_x + idx * (box_w + gap)
            parts_svg.append(
                f'<rect x="{bx}" y="{cy - 34}" width="{box_w}" height="68" rx="10" '
                f'fill="#111827" stroke="#60A5FA" stroke-width="1.6"/>'
                f'<text x="{bx + box_w // 2}" y="{cy + 5}" text-anchor="middle" '
                f'fill="#F8FAFC" font-family="Segoe UI, Arial, sans-serif" font-size="13" font-weight="600">{label}</text>'
            )
            if idx < n - 1:
                x1 = bx + box_w
                x2 = bx + box_w + gap
                parts_svg.append(
                    f'<line x1="{x1}" y1="{cy}" x2="{x2 - 4}" y2="{cy}" stroke="#2DD4BF" stroke-width="2"/>'
                    f'<polygon points="{x2},{cy} {x2 - 8},{cy - 5} {x2 - 8},{cy + 5}" fill="#2DD4BF"/>'
                )
        node_svg = "\n  ".join(parts_svg)
    else:
        # Clean abstract geometric centerpiece
        cx, cy = w // 2, int(h * 0.63)
        node_svg = (
            f'<circle cx="{cx - 48}" cy="{cy}" r="54" fill="none" stroke="#38BDF8" stroke-width="4" opacity="0.85"/>'
            f'<circle cx="{cx + 48}" cy="{cy}" r="54" fill="none" stroke="#A78BFA" stroke-width="4" opacity="0.85"/>'
            f'<circle cx="{cx}" cy="{cy - 44}" r="54" fill="none" stroke="#2DD4BF" stroke-width="4" opacity="0.85"/>'
        )

    body_lines_svg = "\n  ".join(
        f'<text x="48" y="{134 + idx * 24}" fill="#CBD5E1" font-family="Segoe UI, Arial, sans-serif" font-size="15">{html.escape(ln)}</text>'
        for idx, ln in enumerate(lines)
    )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" fill="none">
  <defs>
    <linearGradient id="poGenBg" x1="0" y1="0" x2="{w}" y2="{h}" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#0B1020"/>
      <stop offset="100%" stop-color="#131B32"/>
    </linearGradient>
  </defs>
  <rect width="{w}" height="{h}" rx="16" fill="url(#poGenBg)"/>
  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="15" stroke="#243047" stroke-width="2"/>
  <rect x="48" y="34" width="142" height="26" rx="13" fill="#172554" stroke="#3B82F6" stroke-width="1"/>
  <text x="119" y="51" text-anchor="middle" fill="#93C5FD" font-family="Consolas, monospace" font-size="11" font-weight="700">{style_lbl}</text>
  <text x="48" y="96" fill="#F8FAFC" font-family="Segoe UI, Arial, sans-serif" font-size="24" font-weight="700">{clean_title}</text>
  {body_lines_svg}
  {node_svg}
  <text x="{w - 40}" y="{h - 24}" text-anchor="end" fill="#64748B" font-family="Consolas, monospace" font-size="11">PolyOffice Local SVG Studio</text>
</svg>
"""


def generate_image_asset(
    prompt: str,
    out_dir: Path,
    *,
    title: str = "",
    style: str = "diagram",
    width: int = 960,
    height: int = 540,
    provider_preference: str = "auto",
    openai_api_key: str = "",
    gemini_api_key: str = "",
    comfyui_url: str = "",
    allow_paid_api: bool = False,
) -> dict[str, Any]:
    """Generate an image via Nano Banana (Gemini Native Image), Imagen, OpenAI, local ComfyUI/A1111, or clean local SVG."""
    clean_prompt = str(prompt or "").strip()
    if not clean_prompt:
        return {"ok": False, "error": "Görsel açıklaması (prompt) boş olamaz."}
    if len(clean_prompt) > MAX_PROMPT_LEN:
        return {"ok": False, "error": f"Görsel açıklaması en fazla {MAX_PROMPT_LEN} karakter olabilir."}

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = _safe_slug(title or clean_prompt)
    pref = str(provider_preference or "auto").strip().lower()

    # 0a. Optional Local ComfyUI loopback workflow execution (:8188, 0 API cost)
    if pref in ("comfyui", "local_gpu") and style.lower() not in ("svg", "diagram"):
        base_cf = (comfyui_url or "http://127.0.0.1:8188").rstrip("/")
        if base_cf.startswith(("http://127.0.0.1:", "http://localhost:")) and (pref == "comfyui" or ":8188" in base_cf or not comfyui_url):
            try:
                opener_c = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                wf = {
                    "3": {"class_type": "KSampler", "inputs": {"seed": int(time.time()) % 2147483647, "steps": 20, "cfg": 7.0, "sampler_name": "euler", "scheduler": "normal", "denoise": 1.0, "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0]}},
                    "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "v1-5-pruned-emaonly.safetensors"}},
                    "5": {"class_type": "EmptyLatentImage", "inputs": {"width": max(512, min(1024, int(width or 768))), "height": max(512, min(1024, int(height or 768))), "batch_size": 1}},
                    "6": {"class_type": "CLIPTextEncode", "inputs": {"text": clean_prompt, "clip": ["4", 1]}},
                    "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "blurry, watermark, low quality", "clip": ["4", 1]}},
                    "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
                    "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "polyoffice", "images": ["8", 0]}},
                }
                req_c = urllib.request.Request(
                    f"{base_cf}/prompt",
                    data=json.dumps({"prompt": wf}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener_c.open(req_c, timeout=8) as resp:
                    queued = json.loads(resp.read(65536).decode("utf-8", errors="replace"))
                pid = str(queued.get("prompt_id") or "")
                if pid:
                    deadline = time.time() + 75.0
                    while time.time() < deadline:
                        time.sleep(0.5)
                        with opener_c.open(f"{base_cf}/history/{pid}", timeout=6) as hr:
                            hist = json.loads(hr.read(262144).decode("utf-8", errors="replace"))
                        entry = hist.get(pid) if isinstance(hist, dict) else None
                        if isinstance(entry, dict) and entry.get("outputs"):
                            for out_node in entry["outputs"].values():
                                imgs = out_node.get("images") or []
                                if imgs:
                                    im = imgs[0]
                                    qs = f"filename={im['filename']}&subfolder={im.get('subfolder','')}&type={im.get('type','output')}"
                                    with opener_c.open(f"{base_cf}/view?{qs}", timeout=15) as vr:
                                        png_bytes = vr.read(16 * 1024 * 1024)
                                    dest = out_dir / f"{slug}.png"
                                    dest.write_bytes(png_bytes)
                                    return {
                                        "ok": True,
                                        "provider": "local_comfyui",
                                        "path": str(dest),
                                        "filename": dest.name,
                                        "mime": "image/png",
                                        "bytes": len(png_bytes),
                                    }
                            break
            except Exception as exc:
                _po_log.debug("local ComfyUI image gen skipped: %s", exc)

    # 0b. Optional Local Automatic1111 / Forge loopback GPU generation (:7860, 0 API cost)
    if pref in ("a1111", "local_gpu") and style.lower() not in ("svg", "diagram"):
        base_local = (comfyui_url or "http://127.0.0.1:7860").rstrip("/")
        if base_local.startswith(("http://127.0.0.1:", "http://localhost:")):
            try:
                body_l = json.dumps({
                    "prompt": clean_prompt,
                    "width": max(512, min(1024, int(width or 768))),
                    "height": max(512, min(1024, int(height or 768))),
                    "steps": 20,
                }).encode("utf-8")
                req_l = urllib.request.Request(
                    f"{base_local}/sdapi/v1/txt2img",
                    data=body_l,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                opener_l = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener_l.open(req_l, timeout=90) as resp:
                    dl = json.loads(resp.read().decode("utf-8", errors="replace"))
                imgs = dl.get("images") or []
                if imgs:
                    png_bytes = base64.b64decode(imgs[0].split(",", 1)[-1])
                    dest = out_dir / f"{slug}.png"
                    dest.write_bytes(png_bytes)
                    return {
                        "ok": True,
                        "provider": "local_sd_webui",
                        "path": str(dest),
                        "filename": dest.name,
                        "mime": "image/png",
                        "bytes": len(png_bytes),
                    }
            except Exception as exc:
                _po_log.debug("local SD WebUI image gen skipped: %s", exc)

    # 1. Nano Banana (Gemini Native Image: gemini-2.5-flash-image / gemini-3-pro-image-preview)
    if (
        allow_paid_api
        and gemini_api_key.strip()
        and style.lower() not in ("svg", "diagram")
        and pref in ("auto", "nano_banana", "gemini_native", "gemini")
    ):
        nb_model = "gemini-2.5-flash-image"
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{nb_model}:generateContent?key={gemini_api_key.strip()}"
            body = json.dumps({
                "contents": [{"parts": [{"text": clean_prompt}]}],
                "generationConfig": {"responseModalities": ["IMAGE", "TEXT"]},
            }).encode("utf-8")
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            for cand in (data.get("candidates") or []):
                parts = ((cand.get("content") or {}).get("parts") or [])
                for part in parts:
                    inline = part.get("inlineData") or part.get("inline_data") or {}
                    b64 = inline.get("data") or ""
                    mime = str(inline.get("mimeType") or inline.get("mime_type") or "image/png")
                    if b64:
                        raw_img = base64.b64decode(b64)
                        ext = ".jpg" if "jpeg" in mime else ".webp" if "webp" in mime else ".png"
                        dest = out_dir / f"{slug}{ext}"
                        dest.write_bytes(raw_img)
                        return {
                            "ok": True,
                            "provider": "nano_banana_gemini",
                            "model": nb_model,
                            "path": str(dest),
                            "filename": dest.name,
                            "mime": mime,
                            "bytes": len(raw_img),
                        }
        except Exception as exc:
            _po_log.debug("nano banana image gen fallback: %s", exc)

    # 2. Optional live OpenAI Images API when key + explicit paid permission are enabled
    if allow_paid_api and openai_api_key.strip() and style.lower() not in ("svg", "diagram") and pref in ("auto", "openai"):
        try:
            body = json.dumps({
                "model": "gpt-image-1",
                "prompt": clean_prompt,
                "size": "1024x1024",
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://api.openai.com/v1/images/generations",
                data=body,
                headers={
                    "Authorization": f"Bearer {openai_api_key.strip()}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            b64 = ((data.get("data") or [{}])[0]).get("b64_json") or ""
            if b64:
                png_bytes = base64.b64decode(b64)
                dest = out_dir / f"{slug}.png"
                dest.write_bytes(png_bytes)
                return {
                    "ok": True,
                    "provider": "openai_images",
                    "path": str(dest),
                    "filename": dest.name,
                    "mime": "image/png",
                    "bytes": len(png_bytes),
                }
        except Exception as exc:
            _po_log.debug("openai image gen fallback to local svg: %s", exc)

    # 2. Optional live Gemini Imagen API when key + explicit paid permission are enabled
    if allow_paid_api and gemini_api_key.strip() and style.lower() not in ("svg", "diagram"):
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/imagen-3.0-generate-002:predict?key={gemini_api_key.strip()}"
            body = json.dumps({
                "instances": [{"prompt": clean_prompt}],
                "parameters": {"sampleCount": 1},
            }).encode("utf-8")
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            b64 = ((data.get("predictions") or [{}])[0]).get("bytesBase64Encoded") or ""
            if b64:
                png_bytes = base64.b64decode(b64)
                dest = out_dir / f"{slug}.png"
                dest.write_bytes(png_bytes)
                return {
                    "ok": True,
                    "provider": "gemini_imagen",
                    "path": str(dest),
                    "filename": dest.name,
                    "mime": "image/png",
                    "bytes": len(png_bytes),
                }
        except Exception as exc:
            _po_log.debug("gemini imagen fallback to local svg: %s", exc)

    # 3. Clean zero-dependency local SVG studio renderer (honest provider label)
    svg = _render_local_svg(clean_prompt, title=title, style=style, width=width, height=height)
    dest = out_dir / f"{slug}.svg"
    raw = svg.encode("utf-8")
    dest.write_bytes(raw)
    return {
        "ok": True,
        "provider": "local_svg_studio",
        "note": "Harici ücretli görsel API anahtarı/izni olmadığı için yerel vektör SVG üretildi.",
        "path": str(dest),
        "filename": dest.name,
        "mime": "image/svg+xml",
        "bytes": len(raw),
    }
