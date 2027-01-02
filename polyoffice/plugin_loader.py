"""Extensible Drop-in Tool Plugin Registry for PolyOffice Studio (zero external pip deps).

Allows future AI tools, custom local workflows, or REST microservices to be added
as declarative JSON manifests under `<data_dir>/plugins/*.json` or
`<workspace>/.polyoffice/plugins/*.json` without modifying PolyOffice core.

Security invariants:
- Plugins are DISABLED by default until explicitly enabled in `plugins_enabled.json`.
- `http_json` plugins enforce SSRF protection (`validate_browser_url`).
- `command_template` plugins run strict argv arrays (NEVER `shell=True`) inside
  `silent_windows_popen_kwargs()` with bounded timeout and output size.
"""

from __future__ import annotations

import ipaddress
import json
import logging as _po_logging
import os
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from polyoffice.browser_tool import validate_browser_url
from polyoffice.providers.process_guard import sanitized_cli_env, silent_windows_popen_kwargs

_po_log = _po_logging.getLogger(__name__)

_PLUGIN_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,40}$")
VALID_PLUGIN_RUNNERS = frozenset({"http_json", "command_template"})
MAX_PLUGINS = 48


def _safe_timeout(val: Any, default: int = 20) -> int:
    try:
        return max(3, min(60, int(val if val not in (None, "") else default)))
    except (TypeError, ValueError):
        return default


def _is_loopback_url(url: str) -> bool:
    host = (urllib.parse.urlparse(str(url or "")).hostname or "").strip().lower().strip("[]")
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class _PluginSSRFRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-validates every HTTP redirect target against SSRF guards (max 3 hops)."""

    max_redirections = 3

    def __init__(self, initial_url: str = "") -> None:
        super().__init__()
        self._allow_loopback = _is_loopback_url(initial_url)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        ok_u, why = validate_browser_url(newurl)
        if not ok_u:
            raise ValueError(f"Eklenti yönlendirmesi reddedildi (SSRF): {why}")
        if not self._allow_loopback and _is_loopback_url(newurl):
            raise ValueError("Eklenti yönlendirmesi yerel loopback adresine dönemez (SSRF).")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{uuid4().hex[:8]}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


PLUGIN_PRESETS = (
    {
        "id": "github_cli_status",
        "name": "GitHub CLI (Repo & Bildirim Özeti)",
        "description": "Mevcut `gh` CLI oturumunla açık PR ve bildirimleri okur (ek token gerekmez).",
        "runner": "command_template",
        "argv": ["gh", "api", "notifications", "--jq", ".[0:8] | map({repo: .repository.full_name, title: .subject.title, type: .subject.type})"],
    },
    {
        "id": "github_rest_api",
        "name": "GitHub REST API (DPAPI Token)",
        "description": "Kasandaki `GITHUB_PERSONAL_ACCESS_TOKEN` ile GitHub kullanıcı ve repo bilgilerini okur.",
        "runner": "http_json",
        "method": "GET",
        "url": "https://api.github.com/user/repos?per_page=10&sort=updated",
        "headers": {"Authorization": "Bearer {{secret:GITHUB_PERSONAL_ACCESS_TOKEN}}", "Accept": "application/vnd.github+json"},
    },
)


class DropInPluginRegistry:
    """Discovers, validates, gates, and executes declarative drop-in Agent tool plugins."""

    def __init__(self, base_dir: Path, *, secret_resolver: Callable[[str], str | None] | None = None):
        self.base_dir = Path(base_dir)
        self.plugins_dir = self.base_dir / "plugins"
        self.state_path = self.base_dir / "plugins_enabled.json"
        self._secret_resolver = secret_resolver
        self._lock = threading.RLock()
        self._enabled: dict[str, bool] = {}
        self._load_state()

    def _load_state(self) -> None:
        with self._lock:
            if not self.state_path.exists():
                self._enabled = {}
                return
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                self._enabled = {str(k): bool(v) for k, v in (raw.get("enabled") or {}).items()} if isinstance(raw, dict) else {}
            except Exception as _po_exc:
                _po_log.debug("plugin state load reset: %s", _po_exc)
                self._enabled = {}

    def _save_state(self) -> None:
        with self._lock:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(self.state_path, json.dumps({"version": 1, "enabled": self._enabled}, ensure_ascii=False, indent=2))

    def discover(self, workspace_root: Path | None = None) -> list[dict[str, Any]]:
        """Scan global and optional workspace `.polyoffice/plugins/*.json` manifests."""
        dirs: list[tuple[str, Path]] = [("global", self.plugins_dir)]
        if workspace_root is not None:
            dirs.append(("workspace", Path(workspace_root) / ".polyoffice" / "plugins"))
        found: dict[str, dict[str, Any]] = {}
        with self._lock:
            enabled_map = dict(self._enabled)
        for scope, d in dirs:
            if not d.is_dir():
                continue
            for p in sorted(d.glob("*.json"))[:MAX_PLUGINS]:
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                except Exception as _po_exc:
                    _po_log.debug("skip invalid plugin json %s: %s", p.name, _po_exc)
                    continue
                if not isinstance(data, dict):
                    continue
                pid = str(data.get("id") or p.stem).strip().lower()
                if not _PLUGIN_ID_RE.match(pid):
                    continue
                runner = str(data.get("runner") or "").strip().lower()
                if runner not in VALID_PLUGIN_RUNNERS:
                    continue
                found[pid] = {
                    "id": pid,
                    "tool_name": f"plugin_{pid}",
                    "name": str(data.get("name") or pid)[:80],
                    "description": str(data.get("description") or "Custom drop-in plugin")[:220],
                    "runner": runner,
                    "scope": scope,
                    "manifest_path": str(p),
                    "enabled": bool(enabled_map.get(pid, False)),
                    "parameters": data.get("parameters") if isinstance(data.get("parameters"), dict) else {"type": "object", "properties": {}},
                    "url": str(data.get("url") or "").strip(),
                    "method": str(data.get("method") or "POST").strip().upper(),
                    "headers": data.get("headers") if isinstance(data.get("headers"), dict) else {},
                    "argv": data.get("argv") if isinstance(data.get("argv"), list) else [],
                    "env_refs": data.get("env_refs") if isinstance(data.get("env_refs"), dict) else {},
                    "timeout_sec": _safe_timeout(data.get("timeout_sec"), 20),
                }
        return list(found.values())

    def set_enabled(self, plugin_id: str, enabled: bool) -> dict[str, Any]:
        pid = str(plugin_id or "").strip().lower()
        if not _PLUGIN_ID_RE.match(pid):
            raise ValueError("Geçersiz eklenti kimliği.")
        with self._lock:
            self._enabled[pid] = bool(enabled)
            self._save_state()
        return {"id": pid, "enabled": bool(enabled)}

    def create_plugin(self, body: dict[str, Any]) -> dict[str, Any]:
        """Create a new declarative global drop-in JSON plugin (starts DISABLED by default)."""
        if not isinstance(body, dict):
            raise ValueError("Eklenti verisi JSON nesnesi olmalıdır.")
        pid = str(body.get("id") or "").strip().lower()
        if not _PLUGIN_ID_RE.match(pid):
            raise ValueError("Eklenti kimliği küçük harfle başlamalı ve 2–41 [a-z0-9_-] karakter olmalıdır.")
        runner = str(body.get("runner") or "http_json").strip().lower()
        if runner not in VALID_PLUGIN_RUNNERS:
            raise ValueError("Runner yalnızca `http_json` veya `command_template` olabilir.")
        name = str(body.get("name") or pid).strip()[:80] or pid
        desc = str(body.get("description") or "Özel eklenti").strip()[:220]
        manifest: dict[str, Any] = {
            "id": pid,
            "name": name,
            "description": desc,
            "runner": runner,
            "timeout_sec": max(3, min(60, int(body.get("timeout_sec") or 20))),
            "parameters": body.get("parameters") if isinstance(body.get("parameters"), dict) else {"type": "object", "properties": {}},
        }
        if runner == "http_json":
            url = str(body.get("url") or "").strip()
            ok_u, why = validate_browser_url(url)
            if not ok_u:
                raise ValueError(f"Eklenti URL geçersiz: {why}")
            manifest["url"] = url
            manifest["method"] = "GET" if str(body.get("method") or "POST").upper() == "GET" else "POST"
            raw_hdrs = body.get("headers")
            if isinstance(raw_hdrs, dict):
                clean_hdrs: dict[str, str] = {}
                for hk, hv in list(raw_hdrs.items())[:16]:
                    k = str(hk or "").strip()
                    v = str(hv or "").strip()
                    if k and v and "\n" not in k and "\r" not in k and "\n" not in v and "\r" not in v:
                        clean_hdrs[k[:64]] = v[:512]
                if clean_hdrs:
                    manifest["headers"] = clean_hdrs
        else:
            raw_argv = body.get("argv")
            if not isinstance(raw_argv, list) or not raw_argv or not all(isinstance(x, str) and x.strip() for x in raw_argv):
                raise ValueError("`command_template` için geçerli `argv` dizisi gereklidir.")
            manifest["argv"] = [str(x)[:300] for x in raw_argv[:32]]
            raw_env = body.get("env_refs")
            if isinstance(raw_env, dict):
                manifest["env_refs"] = {
                    str(k).strip(): str(v).strip()[:80]
                    for k, v in list(raw_env.items())[:16]
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", str(k or "").strip()) and str(v or "").strip()
                }

        self.plugins_dir.mkdir(parents=True, exist_ok=True)
        out_path = self.plugins_dir / f"{pid}.json"
        _atomic_write_text(out_path, json.dumps(manifest, ensure_ascii=False, indent=2))
        with self._lock:
            self._enabled.setdefault(pid, False)
            self._save_state()
        return {**manifest, "tool_name": f"plugin_{pid}", "scope": "global", "enabled": bool(self._enabled.get(pid, False))}

    def delete_plugin(self, plugin_id: str) -> str:
        pid = str(plugin_id or "").strip().lower()
        if not _PLUGIN_ID_RE.match(pid):
            raise ValueError("Geçersiz eklenti kimliği.")
        target = self.plugins_dir / f"{pid}.json"
        if not target.is_file():
            raise LookupError(f"Global eklenti bulunamadı: {pid}")
        target.unlink()
        with self._lock:
            self._enabled.pop(pid, None)
            self._save_state()
        return pid

    def native_schemas(self, workspace_root: Path | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for pl in self.discover(workspace_root):
            if not pl["enabled"]:
                continue
            out.append({
                "type": "function",
                "function": {
                    "name": pl["tool_name"],
                    "description": f"[Plugin] {pl['description']}",
                    "parameters": pl["parameters"],
                },
            })
        return out

    def execute(self, tool_name: str, args: dict[str, Any], *, workspace_root: Path | None = None) -> tuple[bool, dict[str, Any], str]:
        t = str(tool_name or "").strip().lower()
        if not t.startswith("plugin_"):
            return False, {"error": "Geçersiz eklenti aracı."}, "Geçersiz eklenti"
        pid = t[len("plugin_"):]
        plugins = {p["id"]: p for p in self.discover(workspace_root)}
        pl = plugins.get(pid)
        if not pl:
            return False, {"error": f"Eklenti bulunamadı: {pid}"}, f"Eklenti yok: {pid}"
        if not pl["enabled"]:
            return False, {"error": f"Eklenti kapalı: {pid} (masaüstünden etkinleştirin)."}, f"Eklenti kapalı: {pid}"

        t0 = time.perf_counter()
        if pl["runner"] == "http_json":
            url = pl["url"]
            ok_u, why = validate_browser_url(url)
            if not ok_u:
                return False, {"error": f"Eklenti URL reddedildi: {why}"}, "SSRF engeli"
            method = pl["method"] if pl["method"] in ("GET", "POST") else "POST"
            body = json.dumps(args or {}, ensure_ascii=False).encode("utf-8") if method == "POST" else None
            hdrs = {"Content-Type": "application/json", "Accept": "application/json"}
            for hk, hv in (pl.get("headers") or {}).items():
                val_str = str(hv or "")
                if "{{secret:" in val_str:
                    if self._secret_resolver is None:
                        return False, {"error": "Gizli anahtar kasası yapılandırılmamış."}, "Kasa eksik"
                    def _sub_sec(m: re.Match) -> str:
                        found = self._secret_resolver(m.group(1))
                        if found is None:
                            raise ValueError(f"Kasada '{m.group(1)}' gizli anahtarı bulunamadı.")
                        return found
                    try:
                        val_str = re.sub(r"\{\{secret:([A-Za-z][A-Za-z0-9_.-]{1,63})\}\}", _sub_sec, val_str)
                    except ValueError as exc:
                        return False, {"error": str(exc)}, "Gizli anahtar eksik"
                if hk and val_str and "\n" not in val_str and "\r" not in val_str:
                    hdrs[str(hk)] = val_str
            req = urllib.request.Request(
                url,
                data=body,
                headers=hdrs,
                method=method,
            )
            opener = urllib.request.build_opener(_PluginSSRFRedirectHandler(initial_url=url))
            try:
                with opener.open(req, timeout=pl["timeout_sec"]) as resp:
                    final_url = resp.geturl() or url
                    ok_f, why_f = validate_browser_url(final_url)
                    if not ok_f or (not _is_loopback_url(url) and _is_loopback_url(final_url)):
                        return False, {"error": f"Eklenti yönlendirmesi reddedildi: {why_f or 'loopback SSRF'}"}, "SSRF engeli"
                    raw = resp.read(256 * 1024).decode("utf-8", errors="replace")
                    try:
                        parsed = json.loads(raw)
                    except ValueError:
                        parsed = {"text": raw[:4000]}
                    return True, {"plugin": pid, "status": resp.status, "output": parsed, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1)}, f"Eklenti çalıştı: {pl['name']}"
            except Exception as exc:
                return False, {"error": str(exc)}, f"Eklenti hatası: {pid}"

        # runner == "command_template" (strict argv list, never shell=True)
        raw_argv = pl["argv"]
        if not raw_argv or not all(isinstance(x, str) for x in raw_argv):
            return False, {"error": "Eklenti argv listesi geçersiz."}, "Geçersiz argv"
        rendered: list[str] = []
        safe_args = {str(k): str(v)[:500] for k, v in (args or {}).items()}
        for tok in raw_argv[:32]:
            def _sub(m: re.Match) -> str:
                return safe_args.get(m.group(1), "")
            rendered.append(re.sub(r"\{\{([a-zA-Z0-9_]+)\}\}", _sub, tok))
        env = sanitized_cli_env(strip_api_keys=True)
        for ek, ref in (pl.get("env_refs") or {}).items():
            if self._secret_resolver is not None:
                val = self._secret_resolver(ref)
                if val is not None:
                    env[ek] = val
        kwargs: dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": pl["timeout_sec"],
            "cwd": str(workspace_root) if workspace_root and Path(workspace_root).is_dir() else None,
            "env": env,
            **silent_windows_popen_kwargs(),
        }
        try:
            proc = subprocess.run(rendered, **kwargs)
            ok = proc.returncode == 0
            return ok, {
                "plugin": pid,
                "returncode": proc.returncode,
                "stdout": (proc.stdout or "")[:6000],
                "stderr": (proc.stderr or "")[:2000],
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }, f"Eklenti ({pl['name']}) rc={proc.returncode}"
        except Exception as exc:
            return False, {"error": str(exc)}, f"Eklenti hatası: {pid}"
