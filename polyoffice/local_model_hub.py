"""Local AI Model Hub & Task Role Router for PolyOffice Studio (zero pip deps).

Detects local AI engines (Ollama, LM Studio, llama-server, ComfyUI, Whisper),
registers user-downloaded custom `.gguf` or local HTTP specialist models,
and stores task-role routing (`general`, `coding`, `translation`, `vision_image`, `audio_stt`).
"""

from __future__ import annotations

import json
import logging as _po_logging
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from uuid import uuid4

from .providers.process_guard import silent_windows_popen_kwargs
from .vault_v2 import validate_loopback_url

_po_log = _po_logging.getLogger(__name__)

VALID_TASK_ROLES = frozenset({"general", "coding", "translation", "vision_image", "audio_stt", "embeddings"})
VALID_ENGINE_KINDS = frozenset({"ollama", "openai_local", "comfyui", "gguf_file", "whisper_cli"})
_OLLAMA_MODEL_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{1,79}$")
MAX_CUSTOM_MODELS = 48


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{uuid4().hex[:8]}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _port_open(port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def detect_local_engines() -> dict[str, Any]:
    """Quick, parallel non-blocking probe of installed local AI runtimes & loopback servers."""
    import concurrent.futures
    ollama_bin = shutil.which("ollama") or ""
    llama_bin = shutil.which("llama-server") or shutil.which("llama-cli") or ""
    whisper_bin = shutil.which("whisper-cli") or shutil.which("whisper") or ""
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        f_ol = ex.submit(_port_open, 11434, 0.18)
        f_lm = ex.submit(_port_open, 1234, 0.18)
        f_cf = ex.submit(_port_open, 8188, 0.18)
        f_a1 = ex.submit(_port_open, 7860, 0.18)
        ollama_up, lmstudio_up, comfy_up, a1111_up = f_ol.result(), f_lm.result(), f_cf.result(), f_a1.result()

    ollama_models: list[str] = []
    if ollama_up:
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open("http://127.0.0.1:11434/api/tags", timeout=1.0) as resp:
                data = json.loads(resp.read(131072).decode("utf-8", errors="replace"))
            ollama_models = [str(m.get("name") or "") for m in (data.get("models") or []) if isinstance(m, dict) and m.get("name")]
        except Exception as exc:
            _po_log.debug("ollama tags probe skipped: %s", exc)

    return {
        "ollama": {"installed": bool(ollama_bin), "running": ollama_up, "port": 11434, "models": ollama_models[:50]},
        "lm_studio": {"running": lmstudio_up, "port": 1234},
        "llama_server": {"installed": bool(llama_bin), "binary": llama_bin},
        "comfyui": {"running": comfy_up, "port": 8188},
        "a1111_forge": {"running": a1111_up, "port": 7860},
        "whisper": {"installed": bool(whisper_bin), "binary": whisper_bin},
    }


class LocalModelHub:
    """Persistent registry of custom specialist local AI models & task-role routing."""

    def __init__(self, store_path: Path):
        self.store_path = Path(store_path)
        self._lock = threading.RLock()
        self._models: dict[str, dict[str, Any]] = {}
        self._routing: dict[str, str] = {}
        self._gguf_procs: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        with self._lock:
            if not self.store_path.is_file():
                return
            try:
                data = json.loads(self.store_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._models = {str(m["id"]): m for m in (data.get("models") or []) if isinstance(m, dict) and m.get("id")}
                    self._routing = {str(k): str(v) for k, v in (data.get("routing") or {}).items() if k in VALID_TASK_ROLES}
            except Exception as exc:
                _po_log.debug("local model hub load reset: %s", exc)

    def _save(self) -> None:
        with self._lock:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"version": 1, "models": list(self._models.values()), "routing": self._routing}
            _atomic_write_text(self.store_path, json.dumps(payload, ensure_ascii=False, indent=2))

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            models = sorted(self._models.values(), key=lambda x: str(x.get("name") or "").lower())
            routing = dict(self._routing)
        return {
            "engines": detect_local_engines(),
            "models": models,
            "routing": routing,
            "roles": sorted(VALID_TASK_ROLES),
        }

    def register_model(self, body: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ValueError("Model verisi JSON nesnesi olmalıdır.")
        name = " ".join(str(body.get("name") or "").split()).strip()[:80]
        if not name:
            raise ValueError("Model adı boş olamaz.")
        engine = str(body.get("engine") or "openai_local").strip().lower()
        if engine not in VALID_ENGINE_KINDS:
            raise ValueError(f"Geçersiz yerel motor tipi: {engine}")
        role = str(body.get("role") or "general").strip().lower()
        if role not in VALID_TASK_ROLES:
            raise ValueError(f"Geçersiz görev rolü: {role}")

        model_id = str(body.get("model_id") or "").strip()[:120]
        endpoint = str(body.get("endpoint") or "").strip()
        gguf_path = str(body.get("gguf_path") or "").strip()

        if engine in ("ollama", "openai_local", "comfyui"):
            default_url = (
                "http://127.0.0.1:11434"
                if engine == "ollama"
                else "http://127.0.0.1:8188"
                if engine == "comfyui"
                else "http://127.0.0.1:1234"
            )
            endpoint = validate_loopback_url(endpoint or default_url)
        elif engine == "gguf_file":
            if not gguf_path or not gguf_path.lower().endswith(".gguf"):
                raise ValueError("GGUF modeli için `.gguf` uzantılı dosya yolu girin.")
            if ".." in Path(gguf_path).parts:
                raise ValueError("Geçersiz GGUF dosya yolu.")

        with self._lock:
            if len(self._models) >= MAX_CUSTOM_MODELS:
                raise ValueError(f"En fazla {MAX_CUSTOM_MODELS} özel yerel model kaydedilebilir.")
            mid = "lmod-" + uuid4().hex[:10]
            rec = {
                "id": mid,
                "name": name,
                "engine": engine,
                "model_id": model_id or name,
                "endpoint": endpoint,
                "gguf_path": gguf_path,
                "role": role,
                "notes": str(body.get("notes") or "").strip()[:240],
                "created_at": int(time.time()),
            }
            self._models[mid] = rec
            if body.get("set_default_for_role"):
                self._routing[role] = mid
            self._save()
            return dict(rec)

    def set_role_routing(self, role: str, model_entry_id: str) -> dict[str, str]:
        r = str(role or "").strip().lower()
        if r not in VALID_TASK_ROLES:
            raise ValueError(f"Geçersiz görev rolü: {r}")
        with self._lock:
            if not model_entry_id:
                self._routing.pop(r, None)
            else:
                if model_entry_id not in self._models:
                    raise LookupError("Özel yerel model bulunamadı.")
                self._routing[r] = model_entry_id
            self._save()
            return dict(self._routing)

    def delete_model(self, model_entry_id: str) -> str:
        self.stop_gguf_server(model_entry_id)
        with self._lock:
            if model_entry_id not in self._models:
                raise LookupError("Özel yerel model bulunamadı.")
            del self._models[model_entry_id]
            for rk, rv in list(self._routing.items()):
                if rv == model_entry_id:
                    del self._routing[rk]
            self._save()
            return model_entry_id

    def get_model(self, model_entry_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._models.get(model_entry_id)
            return dict(rec) if rec else None

    def resolve_for_role(self, role: str) -> dict[str, Any] | None:
        """Return the active default local model entry assigned to `role`, if any."""
        r = str(role or "").strip().lower()
        with self._lock:
            mid = self._routing.get(r)
            if mid and mid in self._models:
                return dict(self._models[mid])
            return None

    def start_gguf_server(self, model_entry_id: str) -> dict[str, Any]:
        """Launch loopback `llama-server` for a registered `.gguf` model on an ephemeral local port."""
        rec = self.get_model(model_entry_id)
        if not rec:
            raise LookupError("Özel yerel model bulunamadı.")
        if rec.get("engine") != "gguf_file":
            return {"ok": True, "endpoint": rec.get("endpoint", ""), "already_http": True}
        gguf = Path(str(rec.get("gguf_path") or "")).expanduser()
        if not gguf.is_file():
            raise ValueError(f"GGUF dosyası diskte bulunamadı: {gguf}")
        exe = shutil.which("llama-server")
        if not exe:
            raise ValueError("Sistemde `llama-server` (llama.cpp) kurulu değil. Ollama/LM Studio veya llama.cpp kurabilirsin.")
        with self._lock:
            cur = self._gguf_procs.get(model_entry_id)
            if cur and cur["proc"].poll() is None:
                return {"ok": True, "endpoint": cur["endpoint"], "pid": cur["proc"].pid, "running": True}
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            proc = subprocess.Popen(
                [exe, "-m", str(gguf), "--host", "127.0.0.1", "--port", str(port)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **silent_windows_popen_kwargs(),
            )
            endpoint = f"http://127.0.0.1:{port}"
            self._gguf_procs[model_entry_id] = {"proc": proc, "endpoint": endpoint, "port": port}
            self._models[model_entry_id]["endpoint"] = endpoint
            self._save()
            return {"ok": True, "endpoint": endpoint, "pid": proc.pid, "running": True}

    def stop_gguf_server(self, model_entry_id: str) -> bool:
        with self._lock:
            cur = self._gguf_procs.pop(model_entry_id, None)
        if not cur:
            return False
        proc = cur.get("proc")
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception as exc:
                _po_log.debug("gguf terminate fallback to kill: %s", exc)
                try:
                    proc.kill()
                except Exception as kexc:
                    _po_log.debug("gguf kill ignored: %s", kexc)
        return True

    def shutdown_all(self) -> None:
        with self._lock:
            ids = list(self._gguf_procs.keys())
        for mid in ids:
            self.stop_gguf_server(mid)

    def activate_in_vault(self, model_entry_id: str, vault) -> dict[str, Any]:
        """Sync a registered local model into ProviderVault so Chat / Agent / Team can run it directly."""
        from .budget_guard import AccountProfile, ProviderKind, default_billing_mode
        rec = self.get_model(model_entry_id)
        if not rec:
            raise LookupError("Özel yerel model bulunamadı.")
        eng = rec.get("engine")
        endpoint = str(rec.get("endpoint") or "").strip()
        if eng == "gguf_file":
            st = self.start_gguf_server(model_entry_id)
            endpoint = st["endpoint"]
        if eng == "ollama":
            kind = ProviderKind.OLLAMA_LOCAL
            base_url = validate_loopback_url(endpoint or "http://127.0.0.1:11434")
        elif eng in ("openai_local", "gguf_file"):
            kind = ProviderKind.OPENAI_COMPAT
            base_url = validate_loopback_url(endpoint or "http://127.0.0.1:1234").rstrip("/")
            if not base_url.endswith("/v1"):
                base_url = f"{base_url}/v1"
        else:
            raise ValueError(f"{eng} motoru sohbet modeli değil (görsel/ses motorudur).")

        marker = f"hub:{rec['id']}"
        existing = next((a for a in vault.list_accounts() if a.notes == marker), None)
        if existing:
            acc = vault.update_account(
                existing.id,
                label=f"Yerel · {rec['name']}",
                default_model=rec["model_id"],
                base_url=base_url,
                enabled=True,
            )
        else:
            acc = vault.add_account(
                f"Yerel · {rec['name']}",
                kind,
                billing_mode=default_billing_mode(kind),
                secret="local-no-key" if kind is ProviderKind.OPENAI_COMPAT else None,
                base_url=base_url,
                default_model=rec["model_id"],
                default_effort="default",
                max_concurrency=1,
                enabled=True,
                notes=marker,
            )
        return {"account_id": acc.id, "model": rec["model_id"], "label": acc.label, "endpoint": base_url}

    @staticmethod
    def pull_ollama_model(model_tag: str, *, timeout_sec: int = 300) -> dict[str, Any]:
        tag = str(model_tag or "").strip()
        if not _OLLAMA_MODEL_RE.match(tag):
            raise ValueError("Geçersiz Ollama model adı (ör. qwen2.5-coder:7b veya nomic-embed-text).")
        exe = shutil.which("ollama")
        if not exe:
            return {"ok": False, "error": "Sistemde `ollama` kurulu değil. https://ollama.com adresinden kurabilirsin."}
        try:
            r = subprocess.run(
                [exe, "pull", tag],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(10, min(600, int(timeout_sec))),
                **silent_windows_popen_kwargs(),
            )
            ok = r.returncode == 0
            return {
                "ok": ok,
                "model": tag,
                "output": ((r.stdout or "") + "\n" + (r.stderr or "")).strip()[-600:],
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "model": tag, "error": "Ollama model indirme zaman aşımına uğradı."}
