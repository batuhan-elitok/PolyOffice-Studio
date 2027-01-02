"""Domain-Aware Team Role Selector & Dynamic Task-Customized Skill Pack Generator.

Makes PolyOffice Multi-Agent Teams consistently select project-appropriate roles,
backfill domain-matched approved Skills, and synthesize a concise task-customized
skill briefing (`task_skill_brief`) tailored to each member's role + active project + goal.
"""

from __future__ import annotations

import re
from typing import Any

_TR_FOLD = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")


def _fold(text: str) -> str:
    return (text or "").replace("İ", "i").replace("I\u0307", "i").lower().translate(_TR_FOLD)


DOMAIN_PROFILES: dict[str, dict[str, Any]] = {
    "hardware_hdl": {
        "label": "Donanım / HDL / ASIC / FPGA",
        "pattern": re.compile(r"\b(verilog|systemverilog|\bsv\b|\brtl\b|fpga|asic|vivado|verilator|icarus|testbench|keccak|kyber|dilithium|pqc|sponge|fsm|sentez|clock|reset)\b|\.(?:v|sv|vhd)\b", re.I),
        "default_roles": ("Developer", "QA", "Critic"),
        "skill_hints": {
            "Developer": ("rtl-designer", "implementation-engineer"),
            "QA": ("testbench-engineer", "qa-bug-hunter"),
            "Critic": ("critical-reviewer", "security-auditor"),
            "Researcher": ("technical-researcher",),
        },
        "role_briefs": {
            "Developer": "Sentezlenebilir Verilog/SV yaz: senkron/tutarlı reset, latch bırakmayan kombinasyonel bloklar, ardışık mantıkta `<=` (non-blocking), parametre tabanlı bit genişliği ve taşma koruması uygula.",
            "QA": "Reset, sınır değerleri (0, max, overflow), ardışık burst, backpressure ve FSM kilitlenme testbench senaryoları yaz; lint ve simülasyon kanıtı iste.",
            "Critic": "Kritik yol (timing), latch riski, alan/LUT maliyeti, saat bölgesi geçişi ve kriptografik sabit-zaman (constant-time) güvenliğini denetle.",
            "Researcher": "Standart referansları (NIST/IEEE), LUT/BRAM/throughput takaslarını ve donanım mimari alternatiflerini karşılaştır.",
        },
    },
    "game_dev": {
        "label": "Oyun / Mod / Grafik Geliştirme",
        "pattern": re.compile(r"\b(unity|unreal|godot|roblox|luau|dst\s+mod|don'?t\s+starve|oyun|game|shader|prefab|platformer|fps|rpg|sprite|tilemap|physics|carpism|karakter|hareket|envanter|mod\s+yap)\b|\.(?:cs|lua|gd|glsl|hlsl)\b", re.I),
        "default_roles": ("Developer", "UX", "QA"),
        "skill_hints": {
            "Developer": ("implementation-engineer", "unity-gameplay-csharp"),
            "UX": ("user-experience-review", "ui-polish-designer"),
            "QA": ("qa-bug-hunter",),
            "Researcher": ("technical-researcher",),
        },
        "role_briefs": {
            "Developer": "Frame-rate bağımsız (`dt`/`FixedUpdate`) oynanış mantığı, ayrıştırılmış veri/durum (state) yapısı, sıfır bellek sızıntısı ve temiz varlık yükleme uygula.",
            "UX": "Oyuncu geri bildirimi (HUD, ses/görsel ipucu, tuş haritası, okunabilirlik, ilk 30 saniye akışı) ve menü ergonomisini tasarla.",
            "QA": "Çarpışma sınırları, hızlı tuş basımı, sahne geçişi/yeniden başlatma, save/load tutarlılığı ve FPS/çökme uç durumlarını test et.",
            "Researcher": "Mevcut mod/motor API kısıtlarını, performans bütçelerini ve benzer oyun mekaniklerini incele.",
        },
    },
    "web_frontend": {
        "label": "Web / Arayüz / UI-UX",
        "pattern": re.compile(r"\b(html|css|javascript|typescript|react|vue|svelte|next\.?js|frontend|arayuz|web\s+sitesi|landing|dashboard|responsive|mobil\s+uyum|dark\s+mode|tema|tailwind|canvas|svg|buton|modal)\b|\.(?:html|css|tsx|jsx|vue|svelte)\b", re.I),
        "default_roles": ("UX", "Developer", "QA"),
        "skill_hints": {
            "UX": ("user-experience-review", "ui-polish-designer"),
            "Developer": ("implementation-engineer", "frontend-web-builder"),
            "QA": ("qa-bug-hunter",),
            "Critic": ("critical-reviewer",),
        },
        "role_briefs": {
            "UX": "Net görsel hiyerarşi, koyu/açık tema kontrastı (WCAG), masaüstü+mobil (`390px`) kırılım düzeni ve klavye/erişilebilirlik akışını tanımla.",
            "Developer": "Temiz, modüler HTML/CSS/JS yaz; yatay taşma (`0px`), XSS korumalı güvenli DOM (`textContent`/`escape`), sıfır konsol hatası ve hızlı ilk boyama sağla.",
            "QA": "Masaüstü ve 390px mobil taşma, kırık görsel/link, boş/uzun metin, koyu/açık tema kontrastı ve buton/form uç durumlarını doğrula.",
            "Critic": "Kod karmaşıklığı, paket boyutu, güvenlik (CSP/XSS) ve uzun vadeli bakım kolaylığını değerlendir.",
        },
    },
    "backend_api": {
        "label": "Backend / API / Sistem & Veritabanı",
        "pattern": re.compile(r"\b(api|backend|endpoint|rest|graphql|fastapi|flask|django|express|node\.?js|sqlite|postgres|mysql|veritabani|database|auth|oauth|jwt|webhook|otomasyon|scheduler|sunucu|server|cli|python|rust|golang|microservice|mcp)\b|\.(?:py|sql|go|rs|java)\b", re.I),
        "default_roles": ("Developer", "QA", "Critic"),
        "skill_hints": {
            "Developer": ("implementation-engineer", "fullstack-api-architect"),
            "QA": ("qa-bug-hunter",),
            "Critic": ("critical-reviewer", "security-auditor"),
            "Researcher": ("technical-researcher",),
        },
        "role_briefs": {
            "Developer": "Girdi doğrulama, atomik dosya/DB yazımı, parametreli SQL, SSRF/path-traversal engeli ve net HTTP/hata kodları ile sağlam uygulama yaz.",
            "QA": "Boş/bozuk/aşırı uzun girdiler, eşzamanlı istekler, yetki sınırları, hata kurtarma ve veri kalıcılığı için otomatik birim/entegrasyon testi yaz.",
            "Critic": "Güvenlik yüzeyi (CSRF, SSRF, enjeksiyon, sır sızıntısı), zaman aşımı/kilit riskleri ve mimari sınırları denetle.",
            "Researcher": "Kütüphane/protokol seçeneklerini, performans sınırlarını ve bağımlılık risklerini analiz et.",
        },
    },
    "media_creative": {
        "label": "Video / Ses / Görsel & İçerik Üretimi",
        "pattern": re.compile(r"\b(video|reels|shorts|tiktok|ffmpeg|ses|audio|lufs|altyazi|subtitle|kurgu|montaj|gorsel|afis|poster|kapak|thumbnail|nano\s*banana|veo|comfyui|renk\s+duzenleme|gitar|vokal)\b", re.I),
        "default_roles": ("UX", "Developer", "QA"),
        "skill_hints": {
            "UX": ("user-experience-review",),
            "Developer": ("implementation-engineer",),
            "QA": ("qa-bug-hunter",),
            "Researcher": ("technical-researcher",),
        },
        "role_briefs": {
            "UX": "9:16/16:9 güvenli çerçeve alanı, altyazı okunabilirliği, renk dengesi ve izleyici tutma ritmini tasarla.",
            "Developer": "FFmpeg/medya hattını kayıpsız/tutarlı parametrelerle (`-14 LUFS`, `yuv420p`, `+faststart`, senkron zaman damgaları) kur.",
            "QA": "Ses seviyesi/clipping, sessiz kare, çözünürlük/oran bozulması ve dosya oynatılabilirliğini (`ffprobe`) doğrula.",
        },
    },
    "security_audit": {
        "label": "Güvenlik Denetimi & Sertleştirme",
        "pattern": re.compile(r"\b(guvenlik|security|audit|pentest|zafiyet|vulnerability|ssrf|csrf|xss|sqli|dpapi|sifreleme|kriptoloji|tehdit|threat|hardening)\b", re.I),
        "default_roles": ("Researcher", "Critic", "QA"),
        "skill_hints": {
            "Critic": ("critical-reviewer", "security-auditor"),
            "QA": ("qa-bug-hunter",),
            "Developer": ("implementation-engineer",),
            "Researcher": ("technical-researcher",),
        },
        "role_briefs": {
            "Critic": "Tehdit modelini çıkar; kimlik doğrulama, yetki ayrımı, SSRF/CSRF/XSS, sır yönetimi ve erişim sınırı açıklarını kanıtla raporla.",
            "QA": "Negatif güvenlik testleri (yetkisiz erişim, yol atlama, kötü niyetli yük) ile her düzeltmenin gerçekten engellediğini doğrula.",
            "Developer": "Geçici yama yerine kök nedenden en düşük yetki (least-privilege) ve fail-closed sertleştirmesi uygula.",
            "Researcher": "OWASP/CWE referansları ve saldırı vektörlerini somut kod konumlarıyla eşleştir.",
        },
    },
    "data_ai": {
        "label": "Yapay Zeka / Veri / ML",
        "pattern": re.compile(r"\b(yapay\s+zeka|\bai\b|llm|rag|embedding|vektor|agent|ajan|prompt|model|gguf|ollama|pytorch|makine\s+ogrenme|veri\s+analiz|benchmark|dataset)\b", re.I),
        "default_roles": ("Researcher", "Developer", "QA"),
        "skill_hints": {
            "Researcher": ("technical-researcher",),
            "Developer": ("implementation-engineer",),
            "QA": ("qa-bug-hunter",),
            "Prompt Architect": ("prompt-architect",),
        },
        "role_briefs": {
            "Researcher": "Model/embedding kalite-maliyet-gecikme dengesini, bağlam bütçesini ve halüsinasyon risklerini karşılaştır.",
            "Developer": "Token bütçeli, deterministik geri dönüşlü, zaman aşımı ve hata yedeklemeli AI/veri boru hattı kur.",
            "QA": "Uç girdiler, boş bağlam, gecikme, token taşması ve yanıt biçimi doğrulamalarını test et.",
        },
    },
    "community_ops": {
        "label": "Topluluk / Etkinlik / İletişim",
        "pattern": re.compile(r"\b(topluluk|etkinlik|seminer|konferans|duyuru|linkedin|sponsor|yarisma|teknofest|tubitak|sunum|rapor|egitim|atolye)\b", re.I),
        "default_roles": ("Researcher", "UX", "Critic"),
        "skill_hints": {
            "Manager": ("project-manager", "community-operations", "event-operations", "community-comms"),
            "Researcher": ("technical-researcher", "partnerships-research"),
            "UX": ("user-experience-review",),
            "Critic": ("critical-reviewer",),
        },
        "role_briefs": {
            "Researcher": "Hedef kitle, güncel veriler, takvim/şartname kuralları ve somut başarı ölçütlerini çıkar.",
            "UX": "Doğal, insan dilinde (yapay klişesiz) net akış, başlık hiyerarşisi ve görsel/metin düzeni oluştur.",
            "Critic": "Netlik, doğruluk, tutarlılık ve eksik bilgi kontrolü yap.",
        },
    },
}


def detect_project_domain(project: str, goal: str, reference: str = "") -> dict[str, Any]:
    """Infer the primary engineering/work domain from project name, goal, and workspace files."""
    combined = _fold(f"{project} {goal}")
    ref_sample = _fold((reference or "")[:3000])
    scores: list[tuple[int, str]] = []
    for dom_id, cfg in DOMAIN_PROFILES.items():
        pat = cfg["pattern"]
        g_hits = len(pat.findall(combined))
        r_hits = min(3, len(pat.findall(ref_sample)))
        total = g_hits * 3 + r_hits
        if total > 0:
            scores.append((total, dom_id))
    scores.sort(key=lambda x: (-x[0], x[1]))
    if not scores:
        return {"id": "general", "label": "Genel Proje", "confidence": 0, "default_roles": ("Developer", "QA")}
    top_score, top_id = scores[0]
    cfg = DOMAIN_PROFILES[top_id]
    return {
        "id": top_id,
        "label": cfg["label"],
        "confidence": min(100, top_score * 15),
        "default_roles": cfg["default_roles"],
    }


def domain_skill_suggestions(role: str, domain_id: str, catalog_names: set[str]) -> list[str]:
    """Return approved skill names from `catalog_names` best matched to `(role, domain_id)`."""
    cfg = DOMAIN_PROFILES.get(domain_id) or {}
    hints = list((cfg.get("skill_hints") or {}).get(role, ()))
    return [h for h in hints if h in catalog_names]


def build_task_skill_brief(
    *,
    role: str,
    domain: dict[str, Any],
    project: str,
    goal: str,
    matched_skills: list[str] | None = None,
) -> str:
    """Generate a compact, task-customized operational skill pack for this exact member & goal."""
    dom_id = str(domain.get("id") or "general")
    dom_lbl = str(domain.get("label") or "Genel Proje")
    cfg = DOMAIN_PROFILES.get(dom_id) or {}
    role_guideline = (cfg.get("role_briefs") or {}).get(role) or {
        "Manager": "Görevi net alt parçalara böl, çakışan dosya yazımlarını önle ve somut kabul ölçütleriyle çıktıyı sentezle.",
        "Prompt Architect": "Kapsam, kısıt, dosya hedefleri ve ölçülebilir doğrulama kriterlerini kısa ve eksiksiz çıkar.",
        "Developer": "Modüler, temiz, güvenli ve doğrudan test edilebilir kod/çıktı üret; gereksiz karmaşıklıktan kaçın.",
        "Researcher": "Doğrulanabilir veriler, somut karşılaştırmalar ve uygulanabilir öneriler sun.",
        "UX": "Kullanıcı akışını sade, net, okunabilir ve erişilebilir biçimde kurgula.",
        "QA": "Normal akışın yanında boş/sınır/hatalı girdileri ve regresyon risklerini denetleyip net JSON karar ver.",
        "Critic": "Mimari sağlamlık, güvenlik, performans ve bakım kolaylığı açısından kök-neden odaklı eleştiri sun.",
    }.get(role, "Rolünün uzmanlığına uygun somut ve doğrulanabilir çıktı üret.")

    goal_focus = " ".join(str(goal or "").split())[:180]
    skills_txt = ", ".join(matched_skills) if matched_skills else "dinamik görev profili"
    return (
        f"[Göreve Özel Skill Paketi · {dom_lbl} · Rol: {role}]\n"
        f"- Proje: {project or 'Workspace'} | Aktif Beceriler: {skills_txt}\n"
        f"- Odak: {goal_focus}\n"
        f"- Uzmanlık Kuralı: {role_guideline}"
    )
