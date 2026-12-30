"""Official Event Webhook & Messaging Connector Center (zero external pip deps).

Supports policy-compliant webhook triggers & draft-first AI reply routing for:
- Telegram Bot API (official Bot API)
- WhatsApp Business Cloud API (official Meta Graph API + hub.challenge verification)
- Instagram Graph API (official Meta Graph API + hub.challenge verification)
- GitHub Webhooks (HMAC-SHA256 X-Hub-Signature-256 verified)
- Generic HMAC-SHA256 / Bearer Webhook

Security invariants:
- Connectors start DISABLED and default to `approval_mode="draft_first"` so the AI
  NEVER sends unapproved external replies unless explicitly switched to `auto_reply`.
- Raw external API tokens are NEVER stored in plain JSON here — connectors store
  only an env-var reference (`env:TELEGRAM_BOT_TOKEN`) or generated inbound webhook
  HMAC secret (verified via constant-time `hmac.compare_digest`).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging as _po_logging
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

_po_log = _po_logging.getLogger(__name__)

VALID_CONNECTOR_KINDS = frozenset({
    "telegram_bot",
    "whatsapp_cloud",
    "instagram_graph",
    "github_webhook",
    "generic_webhook",
})
VALID_APPROVAL_MODES = frozenset({"draft_first", "auto_reply"})
MAX_CONNECTORS = 32
MAX_DRAFTS = 100


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{uuid4().hex[:8]}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def extract_inbound_text(kind: str, payload: dict[str, Any]) -> tuple[str, str]:
    """Extract (sender_label, message_text) cleanly from official provider webhook payloads."""
    if not isinstance(payload, dict):
        return "unknown", ""
    if kind == "telegram_bot":
        msg = payload.get("message") or payload.get("edited_message") or {}
        if isinstance(msg, dict):
            frm = msg.get("from") if isinstance(msg.get("from"), dict) else {}
            chat = msg.get("chat") if isinstance(msg.get("chat"), dict) else {}
            sender = str(frm.get("username") or frm.get("first_name") or chat.get("id") or "telegram")
            txt = str(msg.get("text") or msg.get("caption") or "").strip()
            return sender[:80], txt[:4000]
    if kind in ("whatsapp_cloud", "instagram_graph"):
        entries = payload.get("entry") or []
        if isinstance(entries, list) and entries:
            e0 = entries[0] if isinstance(entries[0], dict) else {}
            changes = e0.get("changes") or []
            if isinstance(changes, list) and changes and isinstance(changes[0], dict):
                val = changes[0].get("value") or {}
                msgs = val.get("messages") or []
                if isinstance(msgs, list) and msgs and isinstance(msgs[0], dict):
                    m0 = msgs[0]
                    sender = str(m0.get("from") or "meta_user")
                    txt_obj = m0.get("text") if isinstance(m0.get("text"), dict) else {}
                    txt = str(txt_obj.get("body") or m0.get("message") or "").strip()
                    return sender[:80], txt[:4000]
            messaging = e0.get("messaging") or []
            if isinstance(messaging, list) and messaging and isinstance(messaging[0], dict):
                m0 = messaging[0]
                sender = str((m0.get("sender") or {}).get("id") or "ig_user")
                txt = str((m0.get("message") or {}).get("text") or "").strip()
                return sender[:80], txt[:4000]
    if kind == "github_webhook":
        repo = str((payload.get("repository") or {}).get("full_name") or "github")
        action = str(payload.get("action") or "event")
        issue = payload.get("issue") or payload.get("pull_request") or {}
        comment = payload.get("comment") or {}
        title = str(issue.get("title") or "")
        body = str(comment.get("body") or issue.get("body") or "")
        sender = str((payload.get("sender") or {}).get("login") or repo)
        summary = f"[{repo} · {action}] {title} — {body}".strip(" —")
        return sender[:80], summary[:4000]
    sender = str(payload.get("sender") or payload.get("from") or "webhook")
    txt = str(payload.get("text") or payload.get("message") or payload.get("body") or "").strip()
    return sender[:80], txt[:4000]


class ConnectorManager:
    """Thread-safe persistent manager for official webhooks, messaging bots & draft-first reply queues."""

    def __init__(
        self,
        store_path: Path,
        *,
        reply_generator: Callable[[dict[str, Any], str, str], str],
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ):
        self.store_path = Path(store_path)
        self._reply_gen = reply_generator
        self._on_event = on_event
        self._lock = threading.RLock()
        self._connectors: dict[str, dict[str, Any]] = {}
        self._drafts: list[dict[str, Any]] = []
        self._rate_hits: dict[str, list[float]] = {}
        self._load()

    def _emit(self, ev: str, data: dict[str, Any]) -> None:
        if self._on_event is not None:
            try:
                self._on_event(ev, data)
            except Exception as _po_exc:
                _po_log.debug("connector event emit skipped: %s", _po_exc)

    def _load(self) -> None:
        with self._lock:
            if not self.store_path.exists():
                self._connectors = {}
                self._drafts = []
                return
            try:
                data = json.loads(self.store_path.read_text(encoding="utf-8"))
                items = data.get("connectors") if isinstance(data, dict) else []
                self._connectors = {str(c["id"]): c for c in (items or []) if isinstance(c, dict) and c.get("id")}
                raw_drafts = data.get("drafts") if isinstance(data, dict) else []
                self._drafts = [d for d in (raw_drafts or []) if isinstance(d, dict) and d.get("id")][-MAX_DRAFTS:]
            except Exception as _po_exc:
                _po_log.debug("connectors load reset: %s", _po_exc)
                self._connectors = {}
                self._drafts = []

    def _save(self) -> None:
        with self._lock:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "connectors": list(self._connectors.values()),
                "drafts": self._drafts[-MAX_DRAFTS:],
            }
            _atomic_write_text(self.store_path, json.dumps(payload, ensure_ascii=False, indent=2))

    @staticmethod
    def _public_view(c: dict[str, Any]) -> dict[str, Any]:
        out = dict(c)
        sec = str(out.pop("webhook_secret", "") or "")
        out["webhook_secret_hint"] = (sec[:4] + "…" + sec[-4:]) if len(sec) >= 10 else "***"
        out["webhook_path"] = f"/api/webhooks/{c['id']}"
        return out

    def list_connectors(self) -> list[dict[str, Any]]:
        with self._lock:
            items = sorted(self._connectors.values(), key=lambda x: float(x.get("created_at") or 0), reverse=True)
            return [self._public_view(c) for c in items]

    def list_drafts(self, *, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            out = list(reversed(self._drafts))
            if status:
                out = [d for d in out if d.get("status") == status]
            return out[:50]

    def create_connector(self, body: dict[str, Any]) -> dict[str, Any]:
        name = str(body.get("name") or "").strip()
        if not name or len(name) > 120:
            raise ValueError("Bağlayıcı adı 1–120 karakter olmalıdır.")
        kind = str(body.get("kind") or "generic_webhook").strip().lower()
        if kind not in VALID_CONNECTOR_KINDS:
            raise ValueError(f"Geçersiz bağlayıcı türü: {kind}")
        approval_mode = str(body.get("approval_mode") or "draft_first").strip().lower()
        if approval_mode not in VALID_APPROVAL_MODES:
            raise ValueError(f"Geçersiz onay modu: {approval_mode}")
        prompt = str(body.get("system_prompt") or "").strip()[:4000]
        if not prompt:
            prompt = "Gelen mesajı kısa, doğal ve profesyonel Türkçe ile yanıtla; kesin olmayan konularda teyit iste."
        token_env = str(body.get("outbound_token_env") or "").strip()[:80]
        if token_env and not token_env.replace("_", "").isalnum():
            raise ValueError("Ortam değişkeni adı yalnız harf, rakam ve '_' içerebilir (ör. TELEGRAM_BOT_TOKEN).")
        with self._lock:
            if len(self._connectors) >= MAX_CONNECTORS:
                raise ValueError(f"En fazla {MAX_CONNECTORS} bağlayıcı tanımlanabilir.")
            cid = "conn-" + uuid4().hex[:10]
            secret = secrets.token_urlsafe(24)
            verify_token = secrets.token_urlsafe(16)
            rec = {
                "id": cid,
                "name": name,
                "kind": kind,
                "project": str(body.get("project") or "Workspace").strip()[:120] or "Workspace",
                "approval_mode": approval_mode,
                "system_prompt": prompt,
                "outbound_token_env": token_env,
                "outbound_chat_id": str(body.get("outbound_chat_id") or "").strip()[:120],
                "webhook_secret": secret,
                "verify_token": verify_token,
                "enabled": False,
                "created_at": time.time(),
                "events_received": 0,
                "last_event_at": 0.0,
            }
            self._connectors[cid] = rec
            self._save()
            pub = self._public_view(rec)
            # Return full secret ONCE on creation so user can paste it into Meta/GitHub/Telegram settings
            pub["webhook_secret_once"] = secret
            pub["verify_token_once"] = verify_token
            self._emit("connectors_updated", {"connectors": self.list_connectors()})
            return pub

    def toggle_connector(self, cid: str, *, enabled: bool | None = None) -> dict[str, Any]:
        with self._lock:
            rec = self._connectors.get(cid)
            if not rec:
                raise KeyError("Bağlayıcı bulunamadı.")
            rec["enabled"] = (not bool(rec.get("enabled"))) if enabled is None else bool(enabled)
            self._save()
            pub = self._public_view(rec)
            self._emit("connectors_updated", {"connectors": self.list_connectors()})
            return pub

    def delete_connector(self, cid: str) -> bool:
        with self._lock:
            if cid not in self._connectors:
                raise KeyError("Bağlayıcı bulunamadı.")
            del self._connectors[cid]
            self._save()
            self._emit("connectors_updated", {"connectors": self.list_connectors()})
            return True

    def verify_meta_challenge(self, cid: str, mode: str, verify_token: str, challenge: str) -> tuple[bool, str]:
        with self._lock:
            rec = self._connectors.get(cid)
            if not rec:
                return False, "Bağlayıcı bulunamadı."
            expected = str(rec.get("verify_token") or "")
        if mode == "subscribe" and expected and hmac.compare_digest(verify_token, expected):
            return True, str(challenge or "")
        return False, "Verify token uyuşmadı."

    def _verify_signature(self, rec: dict[str, Any], raw_body: bytes, headers: dict[str, str]) -> bool:
        secret = str(rec.get("webhook_secret") or "")
        if not secret:
            return False
        low_h = {k.lower(): v for k, v in (headers or {}).items()}
        # 1. GitHub / Meta HMAC-SHA256 header (`sha256=<hex>`)
        sig256 = low_h.get("x-hub-signature-256") or low_h.get("x-polyoffice-signature") or ""
        if sig256.startswith("sha256="):
            expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
            return hmac.compare_digest(sig256.strip(), expected)
        # 2. Telegram secret token header
        tg_sec = low_h.get("x-telegram-bot-api-secret-token") or ""
        if tg_sec:
            return hmac.compare_digest(tg_sec.strip(), secret)
        # 3. Bearer token header
        auth = low_h.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            return hmac.compare_digest(auth[7:].strip(), secret)
        return False

    def _check_rate_limit(self, cid: str) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._rate_hits.get(cid, []) if now - t < 60.0]
            if len(hits) >= 30:
                self._rate_hits[cid] = hits
                return False
            hits.append(now)
            self._rate_hits[cid] = hits
            return True

    def handle_inbound_webhook(
        self,
        cid: str,
        raw_body: bytes,
        headers: dict[str, str],
        *,
        bypass_signature_local_test: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            rec = dict(self._connectors.get(cid) or {})
        if not rec:
            raise KeyError("Bağlayıcı bulunamadı.")
        if not bypass_signature_local_test:
            if not rec.get("enabled"):
                raise PermissionError("Bağlayıcı şu an KAPALI; gelen webhook reddedildi.")
            if not self._check_rate_limit(cid):
                raise RuntimeError("Webhook hız sınırı aşıldı (dakikada en fazla 30 olay).")
            if not self._verify_signature(rec, raw_body, headers):
                raise PermissionError("Webhook imza veya gizli anahtar doğrulaması başarısız.")

        try:
            payload = json.loads(raw_body.decode("utf-8") or "{}")
        except ValueError as exc:
            raise ValueError("Geçersiz JSON webhook gövdesi.") from exc

        sender, text = extract_inbound_text(rec["kind"], payload)
        if not text:
            return {"ok": True, "ignored": True, "reason": "empty_message"}

        reply_text = self._reply_gen(rec, sender, text)
        draft_id = "drf-" + uuid4().hex[:10]
        draft = {
            "id": draft_id,
            "connector_id": cid,
            "connector_name": rec["name"],
            "kind": rec["kind"],
            "sender": sender,
            "inbound_text": text[:1000],
            "reply_text": str(reply_text or "")[:2000],
            "status": "pending_approval" if rec.get("approval_mode") != "auto_reply" else "auto_ready",
            "created_at": time.time(),
            "delivery_note": "",
        }
        if draft["status"] == "auto_ready":
            ok_send, note = self._dispatch_outbound(rec, draft)
            draft["status"] = "sent" if ok_send else "send_skipped"
            draft["delivery_note"] = note

        with self._lock:
            if cid in self._connectors:
                self._connectors[cid]["events_received"] = int(self._connectors[cid].get("events_received") or 0) + 1
                self._connectors[cid]["last_event_at"] = time.time()
            self._drafts.append(draft)
            self._drafts = self._drafts[-MAX_DRAFTS:]
            self._save()

        self._emit(
            "automation_alert",
            {
                "source": "connector",
                "title": f"{rec['name']} ({sender})",
                "summary": f"Yeni mesaj: {text[:120]} → Taslak hazır ({draft['status']})",
                "draft_id": draft_id,
                "connector_id": cid,
            },
        )
        return {"ok": True, "draft": draft}

    def decide_draft(self, draft_id: str, *, approve: bool) -> dict[str, Any]:
        with self._lock:
            target = next((d for d in self._drafts if d.get("id") == draft_id), None)
            if not target:
                raise KeyError("Yanıt taslağı bulunamadı.")
            rec = dict(self._connectors.get(target["connector_id"]) or {})
            if not approve:
                target["status"] = "rejected"
                target["delivery_note"] = "Kullanıcı tarafından reddedildi."
                self._save()
                return dict(target)
            ok_send, note = self._dispatch_outbound(rec, target)
            target["status"] = "sent" if ok_send else "approved_local"
            target["delivery_note"] = note
            self._save()
            return dict(target)

    @staticmethod
    def _dispatch_outbound(rec: dict[str, Any], draft: dict[str, Any]) -> tuple[bool, str]:
        """Official API dispatch when outbound token env var is explicitly configured."""
        env_key = str(rec.get("outbound_token_env") or "").strip()
        if not env_key:
            return False, "Çıkış API token ortam değişkeni tanımlı değil (taslak yerelde onaylandı)."
        token = os.environ.get(env_key, "").strip()
        if not token:
            return False, f"Ortam değişkeni boş: {env_key} (taslak yerelde onaylandı)."
        kind = rec.get("kind")
        if kind == "telegram_bot":
            chat_id = str(rec.get("outbound_chat_id") or "").strip()
            if not chat_id:
                return False, "Telegram hedef chat_id tanımlı değil."
            url = f"https://api.telegram.org/bot{token}/sendMessage"
            data = json.dumps({"chat_id": chat_id, "text": draft["reply_text"][:4000]}).encode("utf-8")
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return (200 <= resp.status < 300), f"Telegram API HTTP {resp.status}"
            except Exception as exc:
                return False, f"Telegram gönderim hatası: {exc}"
        return False, f"{kind} resmi API gönderimi için dış webhook/token bağlantısı hazırlandı (yerel onay)."
