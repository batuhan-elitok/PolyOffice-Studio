"""Zero-Friction Intent-to-Capability Auto-Resolver for PolyOffice Studio.

Detects when a user asks to read emails, search Google Drive, check GitHub,
manage Instagram, or generate images/videos, checks whether the matching MCP
server, plugin, or studio capability is enabled, and returns a clean 1-click
activation/setup suggestion card directly inside the chat flow.
"""

from __future__ import annotations

import re
from typing import Any

from .mcp_client import MCP_PRESETS


_CAPABILITY_RULES: tuple[dict[str, Any], ...] = (
    {
        "id": "gmail",
        "kind": "mcp",
        "preset_id": "gmail",
        "title_tr": "Gmail Bağlantısı (E-posta Okuma)",
        "title_en": "Gmail Connection (Read Emails)",
        "desc_tr": "E-postalarını okuyup özetlemek için Gmail MCP sunucusunu tek tıkla kurup açabilirsin.",
        "desc_en": "Install and enable the Gmail MCP server in one click to read and summarize emails.",
        "pattern": re.compile(r"(?:^|\W)(?:gmail|e-?posta(?:lar[ıi]m[ıi]?)?|mailler?(?:im[ıi]?)?|gelen\s+kutusu|inbox)(?:\W|$)", re.I),
        "match_names": ("gmail", "mail", "email"),
    },
    {
        "id": "gdrive",
        "kind": "mcp",
        "preset_id": "gdrive",
        "title_tr": "Google Drive Bağlantısı",
        "title_en": "Google Drive Connection",
        "desc_tr": "Google Drive dosya ve klasörlerini doğrudan aramak için Drive MCP'yi tek tıkla ekle.",
        "desc_en": "Connect Google Drive MCP in one click to search and read your Drive files.",
        "pattern": re.compile(r"(?:^|\W)(?:google\s*drive|gdrive|drive['’]?da(?:ki)?|drive\s+dosya)(?:\W|$)", re.I),
        "match_names": ("gdrive", "google drive", "drive"),
    },
    {
        "id": "gcalendar",
        "kind": "mcp",
        "preset_id": "gcalendar",
        "title_tr": "Google Takvim Bağlantısı",
        "title_en": "Google Calendar Connection",
        "desc_tr": "Toplantı ve takvim etkinliklerini okumak için Google Calendar MCP'yi etkinleştir.",
        "desc_en": "Enable Google Calendar MCP to view and organize your events.",
        "pattern": re.compile(r"(?:^|\W)(?:google\s*takvim|google\s*calendar|takvimim(?:de|i)?|etkinliklerim)(?:\W|$)", re.I),
        "match_names": ("calendar", "gcalendar", "takvim"),
    },
    {
        "id": "github",
        "kind": "mcp",
        "preset_id": "github",
        "title_tr": "GitHub MCP Bağlantısı",
        "title_en": "GitHub MCP Connection",
        "desc_tr": "Repolar, issue ve PR bildirimlerini yönetmek için GitHub MCP'yi tek tıkla aç (PAT DPAPI kasasında şifrelenir).",
        "desc_en": "Enable GitHub MCP in one click to inspect repos, PRs, and issues (PAT stored in DPAPI vault).",
        "pattern": re.compile(r"(?:^|\W)(?:github['’]?(?:ta|da|daki)?\s+(?:bildirim|issue|pr|repo|mesaj)|pr['’]?lar[ıi]m[ıi]?|github\s+kontrol)(?:\W|$)", re.I),
        "match_names": ("github",),
    },
    {
        "id": "notion",
        "kind": "mcp",
        "preset_id": "notion",
        "title_tr": "Notion MCP Bağlantısı",
        "title_en": "Notion MCP Connection",
        "desc_tr": "Notion sayfalarını ve veritabanlarını doğrudan okumak için Notion MCP'yi aç.",
        "desc_en": "Enable Notion MCP to read your Notion pages and databases directly.",
        "pattern": re.compile(r"(?:^|\W)(?:notion['’]?(?:da|daki|a)?\s+(?:sayfa|not|veritaban|g[öo]rev|ara|oku)|notion\s+hesab)(?:\W|$)", re.I),
        "match_names": ("notion",),
    },
    {
        "id": "instagram",
        "kind": "connector",
        "preset_id": "instagram_graph",
        "title_tr": "Instagram Resmi Bağlayıcı (Business/Creator)",
        "title_en": "Instagram Official Connector (Business/Creator)",
        "desc_tr": "Instagram DM/yorum yönetimi için Bot & Webhook ekranından Meta Graph bağlayıcısını tek tıkla aç.",
        "desc_en": "Open the official Meta Graph connector in Bots & Webhooks for Business/Creator Instagram accounts.",
        "pattern": re.compile(r"(?:^|\W)(?:instagram|insta['’]?(?:da|ya|daki)?)\s+(?:dm|yorum|mesaj|hesap|bot|yan[ıi]t)(?:\W|$)", re.I),
        "match_names": ("instagram_graph", "instagram"),
    },
    {
        "id": "creative_studio",
        "kind": "studio_modal",
        "preset_id": "creative_studio",
        "title_tr": "Görsel & Video Üretim Stüdyosu (Nano Banana / ComfyUI / Veo)",
        "title_en": "Image & Video Creative Studio (Nano Banana / ComfyUI / Veo)",
        "desc_tr": "Nano Banana, Imagen, yerel ComfyUI veya video üretim araçlarını tek tıkla aç.",
        "desc_en": "Open Nano Banana, Imagen, local ComfyUI, or video generation tools in one click.",
        "pattern": re.compile(r"(?:^|\W)(?:nano\s*banana|g[öo]rsel\s+[üu]ret|resim\s+[üu]ret|video\s+[üu]ret|veo|kling|comfyui)(?:\W|$)", re.I),
        "match_names": ("creative_studio",),
    },
    {
        "id": "automation_branch",
        "kind": "automation_modal",
        "preset_id": "automation_branch",
        "title_tr": "Proje Sohbet Dalı Otomasyonu Kur",
        "title_en": "Create Project Chat Sub-Branch Automation",
        "desc_tr": "Bu işi PolyOffice içinde tekrarlı çalışan bir proje sohbet otomasyonuna çevirip sohbetten özelleştirebilirsin.",
        "desc_en": "Turn this into a recurring PolyOffice project chat sub-branch automation you can refine right in chat.",
        "pattern": re.compile(r"(?:^|\W)(?:otomatize|otomasyon\w*|her\s+\d+\s*(?:dk|dakika\w*|saat\w*)|her\s+g[üu]n\s+saat|otomatik\s+(?:kontrol|çalış|calis|rapor|gönder|gonder)|zamanlanm[ıi][şs]\s+g[öo]rev|automate|schedule\s+(?:this|every)|every\s+\d+\s*(?:min\w*|hour\w*))(?:\W|$)", re.I),
        "match_names": ("automation_branch",),
    },
)


def _preset_by_id(pid: str) -> dict[str, Any] | None:
    for p in MCP_PRESETS:
        if p.get("id") == pid:
            return dict(p)
    return None


def resolve_capabilities_for_prompt(
    prompt: str,
    *,
    mcp_servers: list[dict[str, Any]] | None = None,
    plugins: list[dict[str, Any]] | None = None,
    connectors: list[dict[str, Any]] | None = None,
    secret_names: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Return missing or disabled capabilities relevant to `prompt` for 1-click chat activation."""
    text = str(prompt or "").strip()
    if len(text) < 4:
        return []
    servers = list(mcp_servers or [])
    conns = list(connectors or [])
    secrets = {str(s) for s in (secret_names or set())}
    suggestions: list[dict[str, Any]] = []

    for rule in _CAPABILITY_RULES:
        if not rule["pattern"].search(text):
            continue
        kind = rule["kind"]
        if kind == "mcp":
            preset = _preset_by_id(rule["preset_id"]) or {}
            names = rule["match_names"]
            existing = next(
                (
                    s for s in servers
                    if any(
                        tok in f"{s.get('name', '')} {' '.join(s.get('args') or [])} {s.get('url', '')}".lower()
                        for tok in names
                    )
                ),
                None,
            )
            if existing and existing.get("enabled", True):
                continue  # Already installed & active!
            req_env = list(preset.get("required_env") or [])
            missing_secrets = [k for k in req_env if k not in secrets]
            suggestions.append({
                "id": rule["id"],
                "kind": "mcp",
                "status": "disabled" if existing else "missing",
                "server_id": existing.get("id", "") if existing else "",
                "preset": preset,
                "title_tr": rule["title_tr"],
                "title_en": rule["title_en"],
                "desc_tr": rule["desc_tr"],
                "desc_en": rule["desc_en"],
                "required_env": req_env,
                "missing_secrets": missing_secrets,
            })
        elif kind == "connector":
            active_c = next(
                (c for c in conns if c.get("kind") == rule["preset_id"] and c.get("enabled")),
                None,
            )
            if active_c:
                continue
            suggestions.append({
                "id": rule["id"],
                "kind": "connector",
                "status": "missing",
                "preset_id": rule["preset_id"],
                "title_tr": rule["title_tr"],
                "title_en": rule["title_en"],
                "desc_tr": rule["desc_tr"],
                "desc_en": rule["desc_en"],
            })
        elif kind in ("studio_modal", "automation_modal"):
            suggestions.append({
                "id": rule["id"],
                "kind": kind,
                "status": "ready",
                "preset_id": rule["preset_id"],
                "title_tr": rule["title_tr"],
                "title_en": rule["title_en"],
                "desc_tr": rule["desc_tr"],
                "desc_en": rule["desc_en"],
            })
        if len(suggestions) >= 2:
            break
    return suggestions
