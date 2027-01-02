"""PolyOffice Studio Self-Awareness Prompt Guard & Native `studio_control` Agent Tool.

Ensures EVERY model (Claude, Antigravity/Gemini, Codex/GPT, Ollama/Local) running inside
PolyOffice Studio knows it is operating inside PolyOffice Studio — never redirecting users
to Antigravity IDE, Codex CLI, or Claude Desktop menus — and empowers the Universal Agent
to directly create chats, create/customize/run project chat-linked automations, inspect
exact settings paths, and manage studio capabilities by natural conversation.
"""

from __future__ import annotations

from typing import Any

POLYOFFICE_HOST_IDENTITY_TR = (
    "ORTAM: PolyOffice Studio (Antigravity IDE/Codex değil). "
    "Ayar, yeni sohbet veya otomasyon dalı için `studio_control` kullan."
)

POLYOFFICE_HOST_IDENTITY_EN = (
    "HOST: PolyOffice Studio (not Antigravity IDE/Codex). "
    "Use `studio_control` for app settings, new chats, or chat-branch automations."
)

STUDIO_SETTINGS_MAP: dict[str, dict[str, str]] = {
    "automations": {
        "path_tr": "Üst çubuk ⋮ menüsü → Otomasyonlar (veya doğrudan sohbetten 'otomasyon oluştur' diyerek proje sohbet dalına bağla)",
        "path_en": "Top-right ⋮ menu → Automations (or ask in chat to bind an automation sub-branch directly to this project)",
    },
    "models_and_accounts": {
        "path_tr": "Sol menü → Model (Gemini/Antigravity/Codex/Claude hesapları, Model Kuralları, Otomatik Yedekleme/Failover)",
        "path_en": "Left rail → Models (accounts, Model Rules, Auto-Failover)",
    },
    "local_models": {
        "path_tr": "Üst çubuk ⋮ menüsü → Yerel AI Model Merkezi (Ollama, LM Studio, llama.cpp .gguf ve görev rolü yönlendirme)",
        "path_en": "Top-right ⋮ menu → Local AI Model Hub (Ollama, LM Studio, .gguf & role routing)",
    },
    "mcp_and_folders": {
        "path_tr": "Sol menü → Agent (İzinli PC Klasörleri, MCP v2 Sunucuları: Gmail/Drive/GitHub/HTTP/Stdio, Google OAuth Sihirbazı, Geri Al Yedekleri)",
        "path_en": "Left rail → Agent (Allowlisted PC Folders, MCP v2 Servers, Google OAuth Wizard, Undo Backups)",
    },
    "plugins_and_secrets": {
        "path_tr": "Üst çubuk ⋮ menüsü → Eklentiler (Drop-in JSON/HTTP/Komut eklentileri ve Windows DPAPI Gizli Anahtar Kasası)",
        "path_en": "Top-right ⋮ menu → Plugins (Drop-in plugins & Windows DPAPI Secret Vault)",
    },
    "creative_studio": {
        "path_tr": "Üst çubuk ⋮ menüsü → Görsel & Video Stüdyosu (Nano Banana, OpenAI, ComfyUI/Forge, Google Veo, FFmpeg klip ve Proje Galerisi)",
        "path_en": "Top-right ⋮ menu → Image & Video Creative Studio (Nano Banana, OpenAI, ComfyUI, Veo & Gallery)",
    },
    "media_studio": {
        "path_tr": "Üst çubuk ⋮ menüsü → Medya Stüdyosu (Yerel FFmpeg kırpma, -14 LUFS ses temizleme, 9:16 Reels dönüştürme)",
        "path_en": "Top-right ⋮ menu → Media Studio (Local FFmpeg trim, -14 LUFS audio cleanup, 9:16 Reels)",
    },
    "second_brain": {
        "path_tr": "Sol menü → 2. Beyin (Obsidian uyumlu PARA notları, hibrit anlamsal arama, sohbetten damıtma)",
        "path_en": "Left rail → 2nd Brain (Obsidian PARA vault, hybrid semantic search, chat distillation)",
    },
    "skills": {
        "path_tr": "Sol menü → Skill (Onaylı Skill setleri, ekip üyelerine göreve özel skill ataması)",
        "path_en": "Left rail → Skills (Approved Skill sets & task-customized team skills)",
    },
    "git_and_worktrees": {
        "path_tr": "Üst çubuk ⋮ menüsü → Git Paneli (Diff, Stage, Commit, Branch ve izole Worktree yönetimi)",
        "path_en": "Top-right ⋮ menu → Git Panel (Diff, Stage, Commit, Branch & isolated Worktrees)",
    },
    "bots_webhooks": {
        "path_tr": "Üst çubuk ⋮ menüsü → Botlar & Webhook (Telegram, WhatsApp Cloud API, Instagram Graph onay kuyruklu yanıtlayıcı)",
        "path_en": "Top-right ⋮ menu → Bots & Webhooks (Telegram, WhatsApp, Instagram Graph connectors)",
    },
    "theme_lang_startup": {
        "path_tr": "Üst çubuk ⋮ menüsü → Tema (Koyu/Açık), Dil (TR/EN), Windows ile Tepside Başlat, Telefon/LAN Erişimi",
        "path_en": "Top-right ⋮ menu → Theme (Dark/Light), Language (TR/EN), Start in Tray on Windows Boot, Phone/LAN Access",
    },
}


def host_identity_block(*, lang: str = "tr") -> str:
    return POLYOFFICE_HOST_IDENTITY_EN if str(lang or "tr").lower().startswith("en") else POLYOFFICE_HOST_IDENTITY_TR


def execute_studio_control(
    backend,
    args: dict[str, Any],
    *,
    project: str,
    chat_id: str = "",
    read_only_tools: bool = False,
) -> tuple[bool, dict[str, Any], str]:
    """Safely execute in-app PolyOffice Studio management actions requested by the user via AI."""
    if backend is None:
        return False, {"error": "PolyOffice kontrol köprüsü bağlı değil."}, "Kontrol köprüsü yok"

    action = str((args or {}).get("action") or "list_settings_map").strip().lower()
    proj = str((args or {}).get("project") or project or "Workspace").strip() or "Workspace"

    if action == "list_settings_map":
        pol = backend.policy_store.load().to_dict() if hasattr(backend, "policy_store") else {}
        return True, {
            "app": "PolyOffice Studio",
            "settings_map": STUDIO_SETTINGS_MAP,
            "current_policy": {
                "auto_failover": pol.get("auto_failover", True),
                "network_mode": pol.get("network_mode", "online"),
                "max_effort": pol.get("max_effort", "xhigh"),
            },
        }, "PolyOffice Studio ayar haritası okundu"

    if action == "list_capabilities":
        return True, {
            "mcp_servers": [{"id": s["id"], "name": s["name"], "enabled": s.get("enabled", True), "transport": s.get("transport", "stdio")} for s in backend.mcp.list_servers()],
            "plugins": [{"id": p["id"], "name": p["name"], "enabled": p.get("enabled", False)} for p in backend.plugins.discover()],
            "automations": [{"id": j["id"], "name": j["name"], "project": j.get("project"), "chat_id": j.get("chat_id", ""), "enabled": j.get("enabled", False), "schedule_type": j.get("schedule_type"), "interval_min": j.get("interval_min")} for j in backend.scheduler.list_jobs()],
            "local_models": backend.model_hub.snapshot().get("models", []),
            "secrets_saved": [s["name"] for s in backend.secrets.list_names()],
        }, "PolyOffice yetenek ve otomasyon durumu okundu"

    if action == "list_automations":
        jobs = backend.scheduler.list_jobs()
        if args.get("project_only"):
            jobs = [j for j in jobs if j.get("project") == proj]
        return True, {"automations": jobs, "count": len(jobs)}, f"{len(jobs)} otomasyon listelendi"

    # Mutating actions below require write access
    if read_only_tools:
        return False, {"error": "Salt-okunur modda uygulama değişikliği yapılamaz."}, "Engellendi: Salt-okunur mod"

    if action == "create_chat":
        proj_ok = backend._ensure_project_exists(proj)
        title = str(args.get("title") or "Yeni Sohbet").strip()[:80] or "Yeni Sohbet"
        mode = str(args.get("mode") or "agent").strip().lower()
        if mode not in ("chat", "agent", "team"):
            mode = "agent"
        parent_cid = str(args.get("parent_chat_id") or "").strip() or ""
        if parent_cid and not title.startswith("↳"):
            title = f"↳ {title}"[:80]
        ch = backend.memory.create_chat(proj_ok, title=title, mode=mode)
        backend.sse.publish("chats_updated", {"project": proj_ok, "chat_id": ch["id"]})
        return True, {"chat": ch, "project": proj_ok}, f"Yeni sohbet açıldı: {title} ({proj_ok})"

    if action == "create_automation":
        proj_ok = backend._ensure_project_exists(proj)
        name = str(args.get("name") or "Proje Otomasyonu").strip()[:100]
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return False, {"error": "Otomasyon için çalışacak talimat (`prompt`) gerekli."}, "Eksik prompt"
        # Create or link a dedicated sub-branch chat under the project/parent chat so user can customize it in chat!
        linked_chat_id = str(args.get("chat_id") or "").strip()
        parent_cid = str(args.get("parent_chat_id") or chat_id or "").strip()
        created_subchat = None
        if not linked_chat_id:
            prefix = "↳ ⏱ " if parent_cid else "⏱ "
            created_subchat = backend.memory.create_chat(
                proj_ok,
                title=f"{prefix}{name[:52]}",
                mode=str(args.get("mode") or "agent").strip().lower() if str(args.get("mode") or "agent").strip().lower() in ("chat", "agent") else "agent",
            )
            linked_chat_id = created_subchat["id"]
            backend.sse.publish("chats_updated", {"project": proj_ok, "chat_id": linked_chat_id})

        job_payload = {
            "name": name,
            "prompt": prompt,
            "project": proj_ok,
            "chat_id": linked_chat_id,
            "parent_chat_id": parent_cid or "",
            "schedule_type": str(args.get("schedule_type") or "interval_min").strip().lower(),
            "interval_min": int(args.get("interval_min") or 60),
            "hhmm": str(args.get("hhmm") or "09:00"),
            "mode": str(args.get("mode") or "agent").strip().lower() if str(args.get("mode") or "agent").strip().lower() in ("chat", "agent", "brain_sync") else "agent",
            "account_id": str(args.get("account_id") or "mock-local"),
            "model": str(args.get("model") or "mock-coder"),
            "use_brain": bool(args.get("use_brain", True)),
            "enabled": bool(args.get("enabled", True)),
        }
        job = backend.scheduler.create_job(job_payload)
        backend.sse.publish("automations_updated", {"job_id": job["id"], "project": proj_ok, "chat_id": linked_chat_id})
        return True, {
            "automation": job,
            "linked_chat": created_subchat or {"id": linked_chat_id, "project": proj_ok},
            "note": "Otomasyon proje alt sohbet dalına bağlandı; bu daldan konuşarak otomasyonu özelleştirebilirsin.",
        }, f"Otomasyon kuruldu ve sohbet dalına bağlandı: {name}"

    if action == "update_automation":
        jid = str(args.get("job_id") or "").strip()
        if not jid:
            return False, {"error": "Güncellenecek `job_id` belirtilmeli."}, "Eksik job_id"
        patch = {k: v for k, v in args.items() if k in ("name", "prompt", "schedule_type", "interval_min", "hhmm", "mode", "enabled", "chat_id", "use_brain")}
        job = backend.scheduler.update_job(jid, patch)
        backend.sse.publish("automations_updated", {"job_id": jid})
        return True, {"automation": job}, f"Otomasyon güncellendi: {job.get('name', jid)}"

    if action == "run_automation":
        jid = str(args.get("job_id") or "").strip()
        if not jid:
            return False, {"error": "Çalıştırılacak `job_id` belirtilmeli."}, "Eksik job_id"
        res = backend.scheduler.run_now(jid)
        return bool(res.get("ok")), res, f"Otomasyon tetiklendi: {jid}"

    if action == "update_setting":
        pol = backend.policy_store.load()
        changed: dict[str, Any] = {}
        if "auto_failover" in args:
            pol.auto_failover = bool(args["auto_failover"])
            changed["auto_failover"] = pol.auto_failover
        if "network_mode" in args and str(args["network_mode"]) in ("online", "saver", "limit", "offline"):
            pol.network_mode = str(args["network_mode"])
            changed["network_mode"] = pol.network_mode
        if "max_effort" in args and str(args["max_effort"]) in ("low", "medium", "high", "xhigh"):
            pol.max_effort = str(args["max_effort"])
            changed["max_effort"] = pol.max_effort
        if not changed:
            return False, {"error": "Değiştirilebilir güvenli ayar belirtilmedi (auto_failover, network_mode, max_effort)."}, "Geçersiz ayar"
        backend.policy_store.save(pol)
        backend.sse.publish("policy_updated", pol.to_dict())
        return True, {"updated": changed, "policy": pol.to_dict()}, f"PolyOffice ayarları güncellendi: {', '.join(changed.keys())}"

    return False, {"error": f"Bilinmeyen studio_control eylemi: {action}"}, f"Bilinmeyen eylem: {action}"
