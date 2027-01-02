"""Lightweight built-in background automation scheduler (zero external pip deps).

Persists scheduled tasks in JSON, runs an ultra-low-overhead background thread
waking every 20 seconds, keeps new automations DISABLED until explicitly enabled,
and records bounded execution history.
"""

from __future__ import annotations

import json
import logging as _po_logging
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

_po_log = _po_logging.getLogger(__name__)


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{uuid4().hex[:8]}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)

_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
MAX_AUTOMATIONS = 64
MAX_HISTORY_PER_JOB = 20
VALID_SCHEDULE_TYPES = frozenset({"interval_min", "daily_hhmm", "weekly", "on_webhook", "on_file_change"})
VALID_MODES = frozenset({"chat", "agent", "brain_sync"})


def _now_ts() -> float:
    return time.time()


def _validate_job_payload(body: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not partial or "name" in body:
        name = str(body.get("name") or "").strip()
        if not name or len(name) > 120:
            raise ValueError("Otomasyon adı 1–120 karakter arasında olmalıdır.")
        out["name"] = name

    if not partial or "prompt" in body:
        prompt = str(body.get("prompt") or "").strip()
        mode_check = str(body.get("mode") or "chat").strip().lower()
        if mode_check != "brain_sync" and (not prompt or len(prompt) > 8000):
            raise ValueError("Otomasyon talimatı (prompt) 1–8000 karakter arasında olmalıdır.")
        out["prompt"] = prompt[:8000]

    if not partial or "schedule_type" in body:
        st = str(body.get("schedule_type") or "interval_min").strip().lower()
        if st not in VALID_SCHEDULE_TYPES:
            raise ValueError(f"Geçersiz zamanlama tipi: {st}")
        out["schedule_type"] = st

    st_eff = out.get("schedule_type") or str(body.get("schedule_type") or "interval_min").strip().lower()
    has_iv = "interval_min" in body or "interval_minutes" in body
    if not partial or has_iv or st_eff == "interval_min":
        if st_eff == "interval_min" or has_iv:
            raw_iv = body.get("interval_min") if "interval_min" in body else body.get("interval_minutes")
            if raw_iv is None or raw_iv == "":
                raw_iv = 60
            try:
                iv = int(raw_iv)
            except (TypeError, ValueError) as exc:
                raise ValueError("Aralık (dakika) tamsayı olmalıdır.") from exc
            if iv < 5 or iv > 10080:
                raise ValueError("Aralık 5 ile 10080 dakika (7 gün) arasında olmalıdır.")
            out["interval_min"] = iv

    if not partial or "hhmm" in body or st_eff in ("daily_hhmm", "weekly"):
        if st_eff in ("daily_hhmm", "weekly") or "hhmm" in body:
            hhmm = str(body.get("hhmm") or "09:00").strip()
            if not _HHMM_RE.match(hhmm):
                raise ValueError("Saat biçimi HH:MM olmalıdır (ör. 09:00 veya 11:45).")
            out["hhmm"] = hhmm

    if not partial or "weekdays" in body or st_eff == "weekly":
        if st_eff == "weekly" or "weekdays" in body:
            raw_days = body.get("weekdays")
            if raw_days is None:
                days = [0, 1, 2, 3, 4]
            elif isinstance(raw_days, list):
                days = sorted({int(d) for d in raw_days if isinstance(d, (int, str)) and str(d).isdigit() and 0 <= int(d) <= 6})
            else:
                raise ValueError("Haftanın günleri 0 (Pzt) – 6 (Paz) listesi olmalıdır.")
            if st_eff == "weekly" and not days:
                raise ValueError("Haftalık zamanlamada en az 1 gün seçilmelidir.")
            out["weekdays"] = days

    if not partial or "event_filter" in body or st_eff in ("on_webhook", "on_file_change"):
        if st_eff in ("on_webhook", "on_file_change") or "event_filter" in body:
            ef = str(body.get("event_filter") or "").strip()[:200]
            if ".." in ef:
                raise ValueError("Olay filtresi '..' içeremez.")
            out["event_filter"] = ef

    if not partial or "mode" in body:
        mode = str(body.get("mode") or "chat").strip().lower()
        if mode not in VALID_MODES:
            raise ValueError(f"Geçersiz otomasyon modu: {mode}")
        out["mode"] = mode

    if not partial or "project" in body:
        out["project"] = str(body.get("project") or "Workspace").strip()[:120] or "Workspace"
    if not partial or "chat_id" in body:
        out["chat_id"] = str(body.get("chat_id") or "").strip()[:80]
    if not partial or "parent_chat_id" in body:
        out["parent_chat_id"] = str(body.get("parent_chat_id") or "").strip()[:80]
    if not partial or "account_id" in body:
        out["account_id"] = str(body.get("account_id") or "mock-local").strip()[:120] or "mock-local"
    if not partial or "model" in body:
        out["model"] = str(body.get("model") or "mock-coder").strip()[:120] or "mock-coder"
    if not partial or "use_brain" in body:
        out["use_brain"] = bool(body.get("use_brain", True))
    if "enabled" in body:
        out["enabled"] = bool(body["enabled"])
    elif not partial:
        # Safety default: newly created automations start DISABLED until user opts in.
        out["enabled"] = False
    return out


class AutomationScheduler:
    """Thread-safe local JSON-backed recurring automation runner."""

    def __init__(
        self,
        store_path: Path,
        executor: Callable[[dict[str, Any]], dict[str, Any]],
        *,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        tick_sec: float = 20.0,
    ) -> None:
        self.store_path = Path(store_path)
        self._executor = executor
        self._on_event = on_event
        self._tick_sec = max(1.0, float(tick_sec))
        self._lock = threading.RLock()
        self._stop_ev = threading.Event()
        self._running_ids: set[str] = set()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._thread: threading.Thread | None = None
        self._load()

    def _load(self) -> None:
        with self._lock:
            if not self.store_path.exists():
                self._jobs = {}
                return
            try:
                data = json.loads(self.store_path.read_text(encoding="utf-8"))
                items = data.get("automations") if isinstance(data, dict) else []
                self._jobs = {str(j["id"]): j for j in (items or []) if isinstance(j, dict) and j.get("id")}
            except Exception as _po_exc:
                _po_log.debug("automations load reset: %s", _po_exc)
                self._jobs = {}

    def _save(self) -> None:
        with self._lock:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"version": 1, "automations": list(self._jobs.values())}
            _atomic_write_text(self.store_path, json.dumps(payload, ensure_ascii=False, indent=2))

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_ev.clear()
            self._thread = threading.Thread(target=self._loop, name="PolyOfficeScheduler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop_ev.set()
        th = self._thread
        if th is not None and th.is_alive():
            th.join(timeout=2.0)

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            out = []
            for j in sorted(self._jobs.values(), key=lambda x: float(x.get("created_at") or 0), reverse=True):
                copy = dict(j)
                copy["is_running"] = j["id"] in self._running_ids
                out.append(copy)
            return out

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            j = self._jobs.get(str(job_id))
            if not j:
                return None
            copy = dict(j)
            copy["is_running"] = j["id"] in self._running_ids
            return copy

    def create_job(self, body: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if len(self._jobs) >= MAX_AUTOMATIONS:
                raise ValueError(f"En fazla {MAX_AUTOMATIONS} zamanlanmış otomasyon tanımlanabilir.")
            clean = _validate_job_payload(body, partial=False)
            now = _now_ts()
            job_id = "auto-" + uuid4().hex[:10]
            job = {
                "id": job_id,
                **clean,
                "created_at": now,
                "updated_at": now,
                "last_run_at": 0.0,
                "last_run_day": "",
                "last_status": "idle",
                "last_summary": "",
                "run_history": [],
            }
            self._jobs[job_id] = job
            self._save()
            return dict(job, is_running=False)

    def update_job(self, job_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            j = self._jobs.get(str(job_id))
            if not j:
                raise LookupError("Otomasyon bulunamadı.")
            clean = _validate_job_payload(patch, partial=True)
            j.update(clean)
            j["updated_at"] = _now_ts()
            self._save()
            return dict(j, is_running=job_id in self._running_ids)

    def toggle_job(self, job_id: str, enabled: bool | None = None) -> dict[str, Any]:
        with self._lock:
            j = self._jobs.get(str(job_id))
            if not j:
                raise LookupError("Otomasyon bulunamadı.")
            j["enabled"] = (not bool(j.get("enabled"))) if enabled is None else bool(enabled)
            j["updated_at"] = _now_ts()
            self._save()
            return dict(j, is_running=j["id"] in self._running_ids)

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            if str(job_id) not in self._jobs:
                raise LookupError("Otomasyon bulunamadı.")
            del self._jobs[str(job_id)]
            self._save()
            return True

    def is_due(self, job: dict[str, Any], now_dt: datetime | None = None) -> bool:
        if not job.get("enabled"):
            return False
        now_dt = now_dt or datetime.now()
        now_ts = now_dt.timestamp()
        last_ts = float(job.get("last_run_at") or 0.0)
        st = str(job.get("schedule_type") or "interval_min")
        if st == "on_webhook":
            return False
        if st == "on_file_change":
            return self._check_file_change_due(job)
        if st == "interval_min":
            iv = max(5, int(job.get("interval_min") or 60)) * 60.0
            return (now_ts - last_ts) >= iv
        hhmm = str(job.get("hhmm") or "09:00")
        today_key = now_dt.strftime("%Y-%m-%d")
        if job.get("last_run_day") == today_key:
            return False
        if st == "weekly":
            days = job.get("weekdays") or []
            if now_dt.weekday() not in days:
                return False
        target_h, target_m = int(hhmm[:2]), int(hhmm[3:5])
        return (now_dt.hour, now_dt.minute) >= (target_h, target_m)

    def _check_file_change_due(self, job: dict[str, Any]) -> bool:
        """Detect file mtime advance for `on_file_change` automations on the existing tick loop."""
        ws_resolver = getattr(self, "_workspace_resolver", None)
        if not callable(ws_resolver):
            return False
        ws_root = ws_resolver(str(job.get("project") or "Workspace"))
        if not ws_root or not Path(ws_root).is_dir():
            return False
        flt = str(job.get("event_filter") or "").strip()
        target = (Path(ws_root) / flt).resolve() if flt else Path(ws_root).resolve()
        try:
            target.relative_to(Path(ws_root).resolve())
        except ValueError:
            return False
        max_mtime = 0.0
        if target.is_file():
            max_mtime = target.stat().st_mtime
        elif target.is_dir():
            for p in list(target.glob("*"))[:120]:
                if p.is_file():
                    try:
                        max_mtime = max(max_mtime, p.stat().st_mtime)
                    except OSError as exc:
                        _po_log.debug("file watcher stat skipped: %s", exc)
        last_seen = float(job.get("last_watch_mtime") or 0.0)
        if last_seen <= 0.0:
            job["last_watch_mtime"] = max_mtime
            return False
        if max_mtime > last_seen:
            job["last_watch_mtime"] = max_mtime
            return True
        return False

    def trigger_event(self, event_kind: str, payload: dict[str, Any] | None = None, *, async_run: bool = True) -> list[str]:
        """Fire enabled event-driven automations (`on_webhook`) matching `event_kind`/`payload`."""
        kind = str(event_kind or "").strip().lower()
        data = payload or {}
        hay = json.dumps(data, ensure_ascii=False).lower()
        fired: list[str] = []
        to_run: list[dict[str, Any]] = []
        with self._lock:
            for j in self._jobs.values():
                if not j.get("enabled") or j["id"] in self._running_ids:
                    continue
                if str(j.get("schedule_type") or "") != "on_webhook":
                    continue
                flt = str(j.get("event_filter") or "").strip().lower()
                if flt and flt not in hay and flt != kind:
                    continue
                self._running_ids.add(j["id"])
                snap = dict(j)
                snap["event_payload"] = data
                to_run.append(snap)
                fired.append(j["id"])
        for snap in to_run:
            if async_run:
                threading.Thread(target=self._execute_one, args=(snap,), daemon=True).start()
            else:
                self._execute_one(snap)
        return fired

    def run_now(self, job_id: str, *, async_run: bool = False) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(str(job_id))
            if not job:
                raise LookupError("Otomasyon bulunamadı.")
            if job_id in self._running_ids:
                raise ValueError("Bu otomasyon zaten çalışıyor.")
            self._running_ids.add(job_id)
            snapshot = dict(job)
        if async_run:
            threading.Thread(target=self._execute_one, args=(snapshot,), daemon=True).start()
            return {"ok": True, "started": True, "id": job_id}
        return self._execute_one(snapshot)

    def _execute_one(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        job_id = str(snapshot["id"])
        started = _now_ts()
        today_key = datetime.now().strftime("%Y-%m-%d")
        try:
            res = self._executor(snapshot) or {}
            ok = bool(res.get("ok", True))
            summary = str(res.get("summary") or res.get("text") or ("Tamamlandı" if ok else res.get("error") or "Hata"))[:400]
            status = "ok" if ok else "error"
        except Exception as exc:
            ok = False
            status = "error"
            summary = str(exc)[:400]
            res = {"ok": False, "error": summary}
        elapsed_ms = round((_now_ts() - started) * 1000.0, 1)
        entry = {
            "at": started,
            "status": status,
            "elapsed_ms": elapsed_ms,
            "summary": summary,
        }
        with self._lock:
            self._running_ids.discard(job_id)
            j = self._jobs.get(job_id)
            if j is not None:
                j["last_run_at"] = started
                j["last_run_day"] = today_key
                j["last_status"] = status
                j["last_summary"] = summary
                hist = list(j.get("run_history") or [])
                hist.insert(0, entry)
                j["run_history"] = hist[:MAX_HISTORY_PER_JOB]
                self._save()
        if self._on_event:
            try:
                self._on_event("automation_run", {"id": job_id, "name": snapshot.get("name"), **entry})
            except Exception as _po_exc:
                _po_log.debug("automation event publish failed: %s", _po_exc)
        return {
            "ok": ok,
            "id": job_id,
            "status": status,
            "summary": summary,
            "elapsed_ms": elapsed_ms,
            "chat_id": str(res.get("chat_id") or snapshot.get("chat_id") or ""),
        }

    def _loop(self) -> None:
        while not self._stop_ev.wait(self._tick_sec):
            now_dt = datetime.now()
            due: list[dict[str, Any]] = []
            with self._lock:
                for j in self._jobs.values():
                    if j["id"] in self._running_ids:
                        continue
                    if self.is_due(j, now_dt):
                        self._running_ids.add(j["id"])
                        due.append(dict(j))
            for snap in due:
                threading.Thread(target=self._execute_one, args=(snap,), daemon=True).start()
