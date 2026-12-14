/* PolyOffice Studio — Zero-Dependency Bilingual i18n Engine (TR / EN) */
(() => {
  'use strict';

  const DICT = {
    tr: {
      // Topbar & Navigation
      'topbar.project': 'PROJE',
      'topbar.new_project_title': 'Yeni Proje Oluştur',
      'topbar.link_folder': 'Klasör Bağla',
      'topbar.link_folder_title': 'Projeyi doğrudan yerel bir PC klasörüne bağla',
      'topbar.access_mode_title': 'Masaüstü Erişim Modu (Korumalı / Proje Geliştirme / Tam Yetki)',
      'access.safe': '🛡 Korumalı',
      'access.project': '🛠 Proje Geliştirme',
      'access.full': '⚡ Tam Yetki',
      'topbar.connecting': 'Bağlanıyor…',
      'topbar.help_title': 'Hızlı Başlangıç Rehberi & Kısayollar',
      'topbar.toggle_left': 'Sol Paneli Aç/Kapat',
      'topbar.toggle_obs': 'Sağ Danışman Panelini Aç/Kapat',
      'nav.office': 'Ofis',
      'nav.live': 'Akış',
      'nav.files': 'Dosya',
      'nav.skills': 'Skill',
      'nav.brain': '2. Beyin',
      'nav.agent': 'Agent',
      'nav.models': 'Model',
      'nav.analytics': 'Analiz',

      // Left Sidebar
      'sb.chats': 'Sohbetler',
      'sb.memory': 'Hafıza',
      'sb.files': 'Dosyalar',
      'sb.new_chat': '+ Yeni Sohbet',
      'sb.add_memory': '+ Hafıza Notu Ekle',
      'sb.mem_search': 'Hafızada ara…',
      'sb.mem_shield': '🔒 Model veya hesap değişse de silinmez · Sır/anahtar korumalı',
      'sb.explorer_title': 'GEZGİN',
      'sb.ai_artifacts': 'AI ADAY DOSYALAR',
      'sb.explorer_hint': 'Proje çalışma alanı dosyaları (Agent burayı doğrudan geliştirebilir)',
      'sb.chats_count': '{n} sohbet',
      'sb.msgs_n': '{n} mesaj',
      'sb.planned': 'Planlı',
      'sb.policy_all': 'Hepsi Açık',
      'sb.no_chats': 'Henüz sohbet yok. "+ Yeni Sohbet" ile başla.',
      'sb.folder_empty': 'Klasör boş · "+" ile dosya ekle veya Agent’tan dosya üretmesini iste',
      'sb.live_conn': 'Canlı Bağlantı',
      'sb.reconnecting': 'Yeniden Bağlanıyor…',
      'sb.live_mode': 'CANLI MOD',
      'sb.test_mode': 'İZOLASYON TEST MODU',
      'sb.providers_n': '{n} Sağlayıcı',
      'sb.skills_n': '{n} Onaylı Skill',
      'sb.live_providers_n': '{n} Canlı Sağlayıcı',
      'sb.models_n': '{n} Model',
      'sb.ready_with': 'Hazır · {names}',
      'sb.ready_empty': 'Hazır · Sağlayıcı ekle veya Mock kullan',
      'sb.dag_running': 'Paralel DAG Çalışıyor ({n} aktif)',
      'sb.brain_pill': '2. Beyin ({n})',
      'sb.memory_pill': 'Hafıza ({n})',
      'sb.pc_folders_pill': 'PC Klasörü ({n})',

      // Office / Chat / Welcome Guide
      'office.tab_chat': '💬 Sohbet',
      'office.tab_team': '🧩 Ekip & Mimari',
      'office.rename_chat': 'Sohbet adını düzenle',
      'welcome.title': 'Nasıl yardımcı olayım?',
      'welcome.subtitle': 'Başlamak için bir mod seç veya hemen yaz — başka modele geçsen bile proje hafızası ve 2. Beyin korunur.',
      'welcome.card_chat_t': '💬 Doğrudan Sohbet',
      'welcome.card_chat_d': 'Tek modelle hızlı ve en az tokenlı konuş. Günlük soru, beyin fırtınası ve hızlı kod için ideal.',
      'welcome.card_agent_t': '🤖 Agent (Proje & PC)',
      'welcome.card_agent_d': 'AI doğrudan proje içinde dosya oluşturur/düzenler veya izinli PC klasörlerinde çalışır (1-tık Geri Al).',
      'welcome.card_team_t': '⚡ Çoklu Ajan Ekibi',
      'welcome.card_team_d': 'Büyük mimari, çok dosyalı geliştirme ve çapraz-model QA denetimi için paralel AI ekibi kurar.',
      'welcome.starter_dev': 'Proje İçinde Uygulama Geliştir',
      'welcome.starter_arch': 'Mimari & Güvenlik Tasarla',
      'welcome.starter_chat': 'Hızlı Teknik Özet Al',
      'welcome.starter_ux': 'Modern Arayüz Oluştur',

      // Composer & Work Modes
      'mode.chat': '💬 Sohbet',
      'mode.agent': '🤖 Agent',
      'mode.team': '⚡ Ekip',
      'mode.tip_chat': '💬 Sohbet Modu: Tek modelle hızlı, en düşük tokenlı sohbet. Enter gönderir · Shift+Enter yeni satır.',
      'mode.tip_agent': '🤖 Agent Modu: AI doğrudan aktif proje içinde dosya oluşturup düzenleyebilir (ws_*) veya izinli PC klasörlerinde çalışır — her adım 1-tık Geri Al yedekli.',
      'mode.tip_team': '⚡ Ekip Modu: Birden fazla modeli paralel DAG olarak çalıştırır. Önce "Hızlı Plan" veya "AI Planla" ile ekibi görüp düzenleyebilirsin.',
      'composer.ph_chat': 'Mesajını yaz… (Enter gönder · Shift+Enter alt satır)',
      'composer.ph_agent': 'Proje içinde veya izinli PC klasöründe ne geliştireyim? (örn: "src/app.py oluştur ve testini yaz")',
      'composer.ph_team': 'Ekibin paralel olarak yürüteceği kapsamlı görevi yaz… (Enter AI Planla · Shift+Enter alt satır)',
      'composer.skills': "Skill'ler",
      'composer.steps': 'Derinlik',
      'composer.steps_tip': 'Agent’ın tek görevde yapabileceği otonom dosya/araç işlem sınırı (sonsuz döngü koruması).',
      'composer.depth_fast': '⚡ Hızlı (8)',
      'composer.depth_bal': '⚖ Dengeli (16)',
      'composer.depth_deep': '🚀 Derin (32)',
      'composer.depth_max': '∞ Sınırsız (60)',
      'composer.plan_review': 'Önce Planla',
      'composer.plan_auto': 'Otomatik Başlat',
      'composer.eff_auto': 'Efor: Otomatik',
      'composer.eff_eco': 'Hafif · Ekonomik',
      'composer.eff_bal': 'Orta · Dengeli',
      'composer.eff_deep': 'Derin · Maksimum',
      'composer.files': 'Dosyalar',
      'composer.brain_on': '◈ 2. Beyin',
      'composer.brain_off': '◈ 2. Beyin Kapalı',
      'composer.brain_tip': 'Açıkken karar ve tercihlerin otomatik öğrenilir ve az tokenla dal takibiyle kullanılır. Kapatırsan AI tamamen kendi özgün yapısıyla cevaplar.',
      'composer.api_ok': 'API İzni',
      'composer.quick_plan': 'Hızlı Plan',
      'composer.ai_plan': 'AI Planla',
      'composer.start': 'Başlat',
      'composer.send': 'Gönder',
      'composer.run_agent': 'Çalıştır',
      'composer.pause': '⏸ Duraklat',
      'composer.stop_close': '⏹ Bitir',
      'composer.eff_low': 'Düşük',
      'composer.eff_med': 'Orta',
      'composer.eff_high': 'Yüksek',
      'composer.eff_max': 'Maks',

      // Team Architect Subtab
      'team.title': 'Ekip, Model & Skill Mimarisi',
      'team.back_chat': '← Sohbete Dön',
      'team.policy': '⚙ Model Kuralları',
      'team.load_samples': "Örnek Skill'leri Yükle",
      'team.add_member': '+ Uzman Ekle',
      'team.dag_title': 'Paralel Görev Akışı (DAG)',
      'team.dag_sub': 'Aynı dalgadaki görevler eşzamanlı yürür · Düzenlemek için karta tıkla',
      'team.add_task': '+ Görev Ekle',
      'team.empty_plan': 'Henüz plan yok. Sohbet sekmesinden ⚡ Ekip modunu seçip görev yazarak Hızlı Plan veya AI Planla butonuna tıkla.',
      'team.ai_planning': 'Yönetici AI ekip ve paralel DAG planı üretiyor…',
      'team.cancel': '■ İptal',

      // Chat Turns, Pause/Resume & Actions
      'turn.you': 'Sen',
      'turn.mode_chat': 'Doğrudan Sohbet',
      'turn.mode_agent': '🤖 Evrensel Agent',
      'turn.mode_team': 'Çoklu Ajan Ekibi',
      'turn.distill': "◈ 2. Beyin'e Damıt",
      'turn.pin': '📌 Hafızaya Sabitle',
      'turn.copy': 'Kopyala',
      'turn.copied': 'Kopyalandı ✓',
      'turn.live_flow': 'Canlı Akış →',
      'turn.thinking': 'Düşünce Süreci (Thinking)',
      'turn.thinking_live': 'Düşünüyor…',
      'turn.replying': 'Yanıtlanıyor…',
      'turn.agent_running': '🤖 Agent Çalışıyor…',
      'turn.agent_paused_badge': '⏸ Duraklatıldı',
      'turn.resume_btn': '▶ Kaldığı Yerden Devam Et',
      'turn.close_btn': '⏹ Bitir & Kapat',
      'turn.undo': '↶ Geri Al (Undo)',
      'turn.undone': '✓ Geri Alındı',
      'turn.open_editor': 'Editörde Aç',
      'turn.apply_all_ws': '✓ Tümünü Projeye Uygula',
      'turn.ws_files_title': 'Proje İçinde Oluşturulan / Düzenlenen Dosyalar:',
      'turn.pc_files_title': 'Değiştirilen Dosyalar (Otomatik Geri Al Yedekli):',
      'turn.generated_files': 'Üretilen Dosyalar:',
      'turn.expand_older': 'Önceki uzun yanıtı genişlet',
      'turn.brain_bypassed': '🧠 Özgün Mod (2. Beyin Kapalı)',
      'turn.brain_learned': '◈ +{n} Otomatik Öğrenildi',
      'skills.cat_all': 'Tümü',
      'skills.cat_coding': '💻 Kodlama & Mühendislik',
      'skills.cat_research': '🔬 Araştırma & Analiz',
      'skills.cat_management': '🧭 Yönetim & Koordinasyon',
      'skills.cat_qa_security': '🛡 QA, Test & Güvenlik',
      'skills.cat_design_ux': '🎨 Tasarım, UX & İletişim',
      'skills.cat_custom': '✦ Özel / Diğer',
      'brain.auto_badge': '⚡ Otomatik',
      'turn.paused_agent_desc': 'Agent görevi duraklatıldı. Tamamlanan adımlar kaydedildi — kaldığı yerden devam edebilir veya görevi tamamen kapatabilirsin.',
      'turn.paused_job_desc': 'Ekip (DAG) görevi duraklatıldı. Tamamlanan adımlar korunur — kaldığı yerden devam edebilir veya tamamen kapatabilirsin.',
      'turn.quota_job_desc': 'Ekip görevi kota limiti nedeniyle duraklatıldı — hazır olduğunda devam ettirebilir veya kapatabilirsin.',
      'turn.pausing_toast': 'Duraklatma sinyali gönderildi — mevcut adım bitince güvenle duracak…',
      'turn.resumed_toast': 'Görev kaldığı yerden devam ettirildi.',
      'turn.closed_toast': 'Görev tamamen sonlandırıldı ve kapatıldı.',
      'turn.team_running': '⚡ Ekip çalışıyor ({done}/{total})',
      'turn.team_steps': 'Ekip çalışma aşamaları ({done}/{total} adım · {tok} tok)',
      'turn.agent_steps_lbl': '🤖 Agent Adımları ({n} adım)',
      'turn.agent_live_steps': '🤖 Canlı Agent Adımları ({n})',
      'turn.model_replying': 'Model yanıt üretiyor…',
      'turn.agent_working': 'Agent proje dosyalarını ve araçları yürütüyor…',
      'turn.apply_all_ok': '{n} dosya aktif projeye uygulandı!',
      'turn.mode_team_u': '⚡ Ekip Görevi',
      'turn.mode_agent_u': '🤖 Evrensel Agent',
      'turn.mode_chat_u': '💬 Doğrudan Sohbet',
      'turn.cancel_btn': 'Vazgeç',
      'turn.confirm_btn': 'Onayla',
      'files.apply_one': 'Seçileni Uygula',
      'files.apply_all': 'Tümünü Projeye Uygula',
      'files.empty_t': "Düzenlemek için sol Gezgin'den bir dosya seç",
      'files.empty_btn': '+ Yeni Dosya Oluştur',
      'files.diff_preview': 'Önizleme',
      'files.diff_unified': 'Unified Diff',
      'files.diff_raw': 'Tam İçerik',
      'skills.search_ph': 'Skill ara (örn. qa, security, unity, api…)',
      'skills.f_all': 'Tümü',
      'skills.f_approved': 'Onaylı',
      'skills.f_lab': 'Lab / Taslak',
      'skills.f_archived': 'Arşivli',
      'models.add_detected': 'Bulunanları Ekle',
      'models.policy_title': 'AI Model & Seviye Kullanım Kuralları',
      'models.policy_edit': '⚙ Kuralları Düzenle',
      'models.cli_title': 'Yerel CLI & Ollama Taraması',
      'models.accounts_title': 'Kayıtlı Hesaplar & Canlı Model Kataloğu',
      'analytics.by_model': 'Model Bazlı Kullanım',
      'analytics.by_agent': 'Ajan / Çalışan Bazlı Kullanım',
      'analytics.history': 'Görev Geçmişi',
      'brain.p_all': 'Hepsi',
      'brain.p_inbox': 'Inbox',
      'brain.p_projects': 'Projeler',
      'brain.p_areas': 'Alanlar',
      'brain.p_resources': 'Kaynaklar',
      'brain.p_archives': 'Arşiv',
      'agent.shield_html': '<strong>🛡 Güvenlik Duvarı Aktif:</strong> Sistem klasörleri (<span class="mono">C:\\Windows</span>, <span class="mono">Program Files</span>), sürücü kökleri (<span class="mono">C:\\</span>), <span class="mono">.ssh / .aws / .env / *.key / *.dpapi</span> ve güvenlik kasası <strong>kalıcı olarak yasaklıdır</strong>. Agent aktif proje çalışma alanında ve aşağıda izin verdiğin PC klasörlerinde 1-tık Geri Al yedeğiyle çalışır.',
      'agent.readonly': 'Salt-Okunur',
      'agent.path_ph': 'Tam klasör yolu (ör. D:\\Projeler\\UnityOyunum)',
      'agent.label_ph': 'Etiket (isteğe bağlı)',
      'agent.go_chat': '🤖 Agent →',
      'mp.pick_model': 'Model Seç…',
      'mp.search_ph': 'Model, sağlayıcı veya GPT / Gemini / Claude ara…',
      'mp.effort_title': 'Düşünme Seviyesi',
      'mp.footer_note': 'Abonelik CLI: ek API token faturası 0 TL',
      'mp.no_match': 'Aramanla eşleşen model bulunamadı.',
      'eff.default': 'Standart',
      'eff.none': 'Kapalı',
      'eff.minimal': 'Minimal',
      'eff.low': 'Düşük',
      'eff.medium': 'Orta',
      'eff.high': 'Yüksek',
      'eff.xhigh': 'Maks',
      'eff.max': 'Maks',
      'eff.ultra': 'Ultra',
      'eff.persistent': 'Sürekli',

      // States
      'st.ready': 'Hazır',
      'st.running': 'Çalışıyor',
      'st.completed': 'Tamamlandı',
      'st.paused': 'Duraklatıldı',
      'st.skipped': 'Atlandı',
      'st.quota_paused': 'Kota Bekliyor',
      'st.needs_review': 'İnceleme Gerekli',
      'st.uncertain': 'Belirsiz',
      'st.failed': 'Başarısız',
      'st.cancelled': 'Kapatıldı',
      'st.approved': 'Onaylı',
      'st.lab': 'Lab',
      'st.rejected': 'Reddedildi',

      // Live Flow Screen
      'live.pause': '⏸ Duraklat',
      'live.resume': '▶ Devam Et',
      'live.terminate': '⏹ Bitir & Kapat',
      'live.artifacts': 'Üretilen Dosyalar',
      'live.k_state': 'Durum',
      'live.k_round': 'Revizyon Turu',
      'live.k_nodes': 'Düğümler',
      'live.k_tokens': 'Toplam Token',
      'live.k_artifacts': 'Aday Dosya',

      // Files Screen
      'files.tab_ws': 'Proje Dosyaları',
      'files.tab_art': 'AI Üretilen Dosyalar (Diff)',
      'files.no_file': 'Dosya seçilmedi',
      'files.save': 'Kaydet (Ctrl+S)',
      'files.delete': 'Sil',
      'files.empty': 'Sol Gezgin’den bir dosya seç veya Agent modunda AI’a "bu projede dosya oluştur" de.',
      'files.apply_selected': 'Seçilenleri Projeye Uygula',

      // Skills Screen
      'skills.title': 'Skill Setleri & Güvenlik Laboratuvarı',
      'skills.subtitle': 'Onaylı SKILL.md modülleri her modelde ve sohbette güvenle kullanılabilir.',
      'skills.new': '+ Yeni Skill Oluştur',
      'skills.load_samples': "29 Superpowers & Örnek Skill'i Yükle",
      'models.failover_on': '🔁 Otomatik Hesap Değiş: AÇIK',
      'models.failover_off': '🔁 Otomatik Hesap Değiş: KAPALI',
      'models.failover_tip': 'Bir hesabın kotası dolduğunda (ör. Gemini #1) aynı sağlayıcıdaki yedek hesaba (Gemini #2) otomatik geçip devam eder.',
      'models.add_gemini': '+ Gemini Hesabı',
      'models.add_gpt': '+ GPT / Codex Hesabı',
      'models.add_claude': '+ Claude Hesabı',
      'models.use_account': '⚡ Bu Hesabı Kullan',
      'models.accounts_hub': 'Çoklu Hesap & Otomatik Geçiş (Gemini · GPT · Claude)',
      'mp.accounts_lbl': 'Hızlı Hesap Seç:',
      'mp.all_accounts': 'Tümü',
      'mp.failover_short': '🔁 Kota Dolunca Oto Hesap Değiş',

      // Second Brain Screen
      'brain.title': '2. Beyin — Yol Haritası ve Bilgi Kasası',
      'brain.subtitle': 'Katı yasaklar yerine Yol Haritası & yön pusulası: Obsidian .md kasası, Türkçe köklü FTS5 arama ve [[wikilink]] grafiği.',
      'brain.hygiene': '🩺 Hijyen',
      'brain.harvest': '✦ Sohbetlerden Öğren',
      'brain.sync': '↻ Obsidian Senkron',
      'brain.import_mem': '← Hafızadan Aktar',
      'brain.new_note': '+ Yeni Not',
      'brain.all': 'Tümü',
      'brain.global': '🌐 Global',
      'brain.project': '📁 Proje',
      'brain.list': 'Liste',
      'brain.graph': 'Grafik',
      'brain.search_ph': '2. Beyin notlarında ara…',

      // Agent & PC Screen
      'agent.title': 'Evrensel PC Agent & Güvenlik Kalkanı',
      'agent.subtitle': 'Agent aktif projenin dosyalarını doğrudan geliştirebilir; ayrıca buraya eklediğin harici PC klasörlerinde otomatik yedekli (1-tık Geri Al) düzenleme yapar.',
      'agent.add_folder': '+ PC Klasörü Ekle',
      'agent.browse': '📂 Gözat',
      'agent.refresh': '↻ Yenile',
      'agent.roots_title': 'İzinli Harici PC Klasörleri',
      'agent.backups_title': 'Otomatik Yedekler & 1-Tık Geri Al (Undo)',
      'agent.audit_title': 'Değiştirilemez Denetim Günlüğü (Audit Log)',

      // Models & Analytics
      'models.title': 'Sağlayıcılar, Modeller & Kotalar',
      'models.subtitle': 'Abonelik CLI (0 TL ek API), yerel Ollama / LM Studio, OpenAI-Uyumlu uç noktalar ve bütçe korumalı API hesapları.',
      'models.policy': '⚙ Model Kuralları',
      'models.scan': "Yerel CLI'ları Tara",
      'models.refresh': '↻ Tümünü Yenile',
      'models.add_api': '+ API / Özel Sağlayıcı',
      'models.export_backup': '💾 Profili Yedekle (ZIP)',
      'models.export_backup_tip': 'Sohbetler, projeler, çalışma alanı dosyaları, ekler, onaylı skill\'ler, 2. Beyin notları ve model kurallarını API anahtarı olmadan güvenli ZIP olarak indir.',
      'models.export_backup_ok': 'Güvenli profil yedeği indirildi (API anahtarları hariç).',
      'models.restore_backup': '📥 Yedekten Yükle',
      'models.restore_backup_tip': 'Doğrulanmış bir PolyOffice profil yedeğini mevcut verini ezmeden yeni bir temiz profile geri yükle.',
      'models.restore_backup_ok': 'Profil yedeği yeni izole klasöre doğrulandı ve yüklendi.',
      'composer.tok_lbl': '⚡ Token',
      'composer.tok_tip': 'Token kullanım bütçesi: Limit (en az token), Tasarruf, Varsayılan (dengeli), Ultra (maksimum derinlik).',
      'composer.tok_limit': '🪫 Limit (En Az)',
      'composer.tok_saver': '🌱 Tasarruf',
      'composer.tok_default': '⚖ Varsayılan',
      'composer.tok_ultra': '🚀 Ultra (Maks)',
      'composer.net_lbl': '📶 İnternet',
      'composer.net_tip': 'İnternet kullanımı: Varsayılan (tam), Tasarruf (ufak indirmeler ≤2 MB, arka plan yok), Limit (en az veri, 0 indirme), Çevrimdışı (0 İnternet — yalnız yerel).',
      'composer.net_default': '🌐 Varsayılan',
      'composer.net_saver': '📉 Tasarruf (≤2 MB)',
      'composer.net_limit': '🪫 Limit (0 İndirme)',
      'composer.net_offline': '✈ Çevrimdışı (0 Net)',
      'composer.web_lbl': '🌐 Web',
      'composer.web_tip': 'Açıkken Agent herkese açık web sayfalarını salt-okunur okuyabilir (SSRF korumalı; yerel/özel ağ kapalı).',
      'composer.cmd_lbl': '⌘ Komut İzni',
      'composer.cmd_tip': 'Varsayılan olarak kapalıdır. Açıkken Agent doğrulama/test komutlarını dosya+ağ yalıtımlı işçide çalıştırabilir.',
      'chat.load_older': '↑ Daha eski mesajları yükle ({n} yüklü)',
      'composer.notify_lbl': '🔔 Bildirim',
      'composer.notify_tip': 'Uzun bir görev bittiğinde veya hata verdiğinde hafif ses ve arka plan bildirimi ver.',
      'agent.mcp_title': '🔌 MCP Eklenti Merkezi (Model Context Protocol)',
      'agent.mcp_add': '+ MCP Sunucusu Ekle',
      'agent.mcp_desc': 'Standart stdio MCP sunucularını ekle — Antigravity, Codex, Claude, Gemini veya yerel Ollama fark etmeksizin tüm modeller güvenli izin kapısıyla araçları kullanabilir. Yeni sunucular varsayılan olarak Salt-Okunur başlar.',
      'agent.scope_modal_title': '📁 Bu Görevde İzinli PC Klasörleri',
      'agent.scope_modal_desc': 'Yalnızca işaretli harici klasörler bu sohbetteki Agent görevlerine açılır; işaretlenmeyenler kayıtlı kalır ama bu görevde erişilemez.',
      'agent.scope_all': 'Tümünü Seç',
      'agent.scope_none': 'Hiçbiri (Yalnız Proje)',
      'agent.scope_manage': '⚙ Klasörleri Yönet',
      'agent.scope_save': 'Kapsamı Kaydet',
      'agent.scope_only_proj': 'PC: Yalnız Proje',
      'agent.scope_subset': 'PC Klasörü ({k}/{n})',
      'modal.cancel': 'Vazgeç',
      'ui.status_btn': 'Durum',
      'ui.settings_btn': 'Ayarlar',
      'models.cli_hint': "Abonelik CLI'ları önceliklidir · Ücretli API'ye sessiz geçiş kesinlikle kapalıdır",
      'models.accounts_hint': 'API anahtarları yalnızca Windows DPAPI kasasında şifrelenir',
      'agent.backups_hint': "Agent'ın PC'de yaptığı her değişiklik diff ve atomik yedekle saklanır",
      'analytics.title': 'Maliyet, Token & Performans Analizi',
      'analytics.subtitle': 'Çoklu ajan ekip (DAG) görevlerinin model, çalışan ve hesap bazlı kullanımı.',

      // Observer Sidebar
      'obs.title': 'DANIŞMAN',
      'obs.badge': 'Salt Okunur',
      'obs.files': 'Dosyalar',
      'obs.empty_t': 'Bağımsız Proje Danışmanı',
      'obs.empty_d': 'Bu projenin tüm sohbet geçmişini, ekip görevlerini, 2. Beyin notlarını, proje dosyalarını ve Agent işlemlerini salt-okunur olarak görür. Dosya değiştirmez.',
      'obs.ph': 'Proje hakkında sor… (Enter gönderir)',

      // Help Modal
      'help.title': 'PolyOffice Studio — Hızlı Başlangıç Rehberi',
      'help.close': 'Anladım',
      'help.body': `
        <div class="help-grid">
          <div class="help-card">
            <strong>1. Üç Çalışma Modu</strong>
            <ul>
              <li><b>💬 Sohbet:</b> Tek modelle hızlı, düşük tokenlı konuşma.</li>
              <li><b>🤖 Agent:</b> AI doğrudan <b>aktif proje içinde dosya oluşturup düzenler</b> (<code>ws_*</code>) veya izinli PC klasörlerinde çalışır. Her değişiklikte <b>1-tık Geri Al</b> yedeği alınır.</li>
              <li><b>⚡ Ekip:</b> Karmaşık işler için paralel çok-modelli DAG ekibi kurar.</li>
            </ul>
          </div>
          <div class="help-card">
            <strong>2. Görev Kontrolü (Duraklat / Devam Et / Kapat)</strong>
            <ul>
              <li><b>⏸ Duraklat:</b> Çalışan Ekip veya Agent görevini güvenle duraklatır; tamamlanan adımlar kaybolmaz.</li>
              <li><b>▶ Devam Et:</b> Duraklatılmış görevi tam kaldığı adımdan sürdürür.</li>
              <li><b>⏹ Bitir &amp; Kapat:</b> Görevi tamamen sonlandırır ve o ana kadarki çıktıları sohbete işler.</li>
            </ul>
          </div>
          <div class="help-card">
            <strong>3. Kalıcı Hafıza &amp; 2. Beyin</strong>
            <ul>
              <li>Başka modele veya hesaba geçsen bile sohbet geçmişi, <b>Ortak Hafıza</b> ve Obsidian uyumlu <b>◈ 2. Beyin</b> korunur.</li>
              <li>Sağdaki <b>Danışman</b> projenin tüm geçmişini ve dosyalarını salt-okunur inceler.</li>
            </ul>
          </div>
          <div class="help-card">
            <strong>4. Klavye Kısayolları</strong>
            <ul>
              <li><code>Enter</code> — Sohbet/Agent modunda gönder</li>
              <li><code>Shift + Enter</code> — Alt satıra geç</li>
              <li><code>Ctrl + Enter</code> — Ekip modunda planla / başlat</li>
              <li><code>Ctrl + S</code> — Kod editöründe dosyayı kaydet</li>
              <li><code>Esc</code> — Açık pencere veya menüyü kapat</li>
            </ul>
          </div>
        </div>`,
    },

    en: {
      // Topbar & Navigation
      'topbar.project': 'PROJECT',
      'topbar.new_project_title': 'Create New Project',
      'topbar.link_folder': 'Link Folder',
      'topbar.link_folder_title': 'Bind this project directly to a real local PC folder',
      'topbar.access_mode_title': 'Desktop Access Mode (Safe / Project Dev / Full Access)',
      'access.safe': '🛡 Safe Mode',
      'access.project': '🛠 Project Dev',
      'access.full': '⚡ Full Access',
      'topbar.connecting': 'Connecting…',
      'topbar.help_title': 'Quick Start Guide & Shortcuts',
      'topbar.toggle_left': 'Toggle Left Sidebar',
      'topbar.toggle_obs': 'Toggle Right Observer Sidebar',
      'nav.office': 'Office',
      'nav.live': 'Flow',
      'nav.files': 'Files',
      'nav.skills': 'Skills',
      'nav.brain': '2nd Brain',
      'nav.agent': 'Agent',
      'nav.models': 'Models',
      'nav.analytics': 'Analytics',

      // Left Sidebar
      'sb.chats': 'Chats',
      'sb.memory': 'Memory',
      'sb.files': 'Files',
      'sb.new_chat': '+ New Chat',
      'sb.add_memory': '+ Add Memory Note',
      'sb.mem_search': 'Search memory…',
      'sb.mem_shield': '🔒 Survives model & account switches · Credential-protected',
      'sb.explorer_title': 'EXPLORER',
      'sb.ai_artifacts': 'AI STAGED FILES',
      'sb.explorer_hint': 'Project workspace files (Agent can build & edit directly here)',
      'sb.chats_count': '{n} chats',
      'sb.msgs_n': '{n} msgs',
      'sb.planned': 'Planned',
      'sb.policy_all': 'All Open',
      'sb.no_chats': 'No chats yet. Click "+ New Chat" to begin.',
      'sb.folder_empty': 'Folder empty · Click "+" or ask Agent to create project files',
      'sb.live_conn': 'Live Connected',
      'sb.reconnecting': 'Reconnecting…',
      'sb.live_mode': 'LIVE MODE',
      'sb.test_mode': 'ISOLATED TEST MODE',
      'sb.providers_n': '{n} Providers',
      'sb.skills_n': '{n} Approved Skills',
      'sb.live_providers_n': '{n} Live Providers',
      'sb.models_n': '{n} Models',
      'sb.ready_with': 'Ready · {names}',
      'sb.ready_empty': 'Ready · Add a provider or use Mock',
      'sb.dag_running': 'Parallel DAG Running ({n} active)',
      'sb.brain_pill': '2nd Brain ({n})',
      'sb.memory_pill': 'Memory ({n})',
      'sb.pc_folders_pill': 'PC Folders ({n})',

      // Office / Chat / Welcome Guide
      'office.tab_chat': '💬 Chat',
      'office.tab_team': '🧩 Team & Architecture',
      'office.rename_chat': 'Rename chat',
      'welcome.title': 'How can I help you build?',
      'welcome.subtitle': 'Pick a mode or start typing — your project memory and Second Brain stay intact even when you switch AI models.',
      'welcome.card_chat_t': '💬 Direct Chat',
      'welcome.card_chat_d': 'Fast, lowest-token single-model chat. Best for everyday questions, brainstorming, and quick code.',
      'welcome.card_agent_t': '🤖 Agent (Project & PC)',
      'welcome.card_agent_d': 'AI creates & edits files directly inside this project or allowlisted PC folders — with 1-click Undo.',
      'welcome.card_team_t': '⚡ Multi-Agent Team',
      'welcome.card_team_d': 'Runs parallel specialists across multiple AI models with cross-model QA review for complex work.',
      'welcome.starter_dev': 'Build Files Inside Project',
      'welcome.starter_arch': 'Design Architecture & Security',
      'welcome.starter_chat': 'Quick Technical Summary',
      'welcome.starter_ux': 'Generate Modern UI',

      // Composer & Work Modes
      'mode.chat': '💬 Chat',
      'mode.agent': '🤖 Agent',
      'mode.team': '⚡ Team',
      'mode.tip_chat': '💬 Direct Chat: Fast single-model chat with lowest token cost. Enter to send · Shift+Enter for new line.',
      'mode.tip_agent': '🤖 Agent Mode: AI can directly create/edit files inside this project (ws_*) or allowlisted PC folders — every edit has 1-click Undo.',
      'mode.tip_team': '⚡ Team Mode: Parallel multi-model DAG pipeline. Click "Quick Plan" or "AI Plan" to review & edit the team before running.',
      'composer.ph_chat': 'Type your message… (Enter to send · Shift+Enter for newline)',
      'composer.ph_agent': 'What should the Agent build or edit in this project or PC folder? (e.g. "Create src/app.py and tests")',
      'composer.ph_team': 'Describe a multi-step engineering goal for the AI team… (Ctrl+Enter to plan/start)',
      'composer.skills': 'Skills',
      'composer.steps': 'Depth',
      'composer.steps_tip': 'Autonomous tool/file operation guard per Agent task (prevents infinite loops).',
      'composer.depth_fast': '⚡ Fast (8)',
      'composer.depth_bal': '⚖ Balanced (16)',
      'composer.depth_deep': '🚀 Deep (32)',
      'composer.depth_max': '∞ Unlimited (60)',
      'composer.plan_review': 'Plan First',
      'composer.plan_auto': 'Auto Start',
      'composer.eff_auto': 'Effort: Auto',
      'composer.eff_eco': 'Light · Economy',
      'composer.eff_bal': 'Medium · Balanced',
      'composer.eff_deep': 'Deep · Maximum',
      'composer.files': 'Files',
      'composer.brain_on': '◈ 2nd Brain',
      'composer.brain_off': '◈ 2nd Brain Off',
      'composer.brain_tip': 'When ON, decisions & preferences are auto-learned and recalled via lean branch traversal. Turn OFF for pure native model responses.',
      'composer.api_ok': 'API Consent',
      'composer.quick_plan': 'Quick Plan',
      'composer.ai_plan': 'AI Plan',
      'composer.start': 'Start',
      'composer.send': 'Send',
      'composer.run_agent': 'Run',
      'composer.pause': '⏸ Pause',
      'composer.stop_close': '⏹ Finish',
      'composer.eff_low': 'Low',
      'composer.eff_med': 'Medium',
      'composer.eff_high': 'High',
      'composer.eff_max': 'Max',

      // Team Architect Subtab
      'team.title': 'Team, Model & Skill Architecture',
      'team.back_chat': '← Back to Chat',
      'team.policy': '⚙ Model Rules',
      'team.load_samples': 'Load Sample Skills',
      'team.add_member': '+ Add Specialist',
      'team.dag_title': 'Parallel Task Flow (DAG)',
      'team.dag_sub': 'Tasks in the same wave run concurrently · Click any card to edit',
      'team.add_task': '+ Add Task',
      'team.empty_plan': 'No plan yet. Select ⚡ Team mode in Chat, describe your goal, and click Quick Plan or AI Plan.',
      'team.ai_planning': 'Manager AI is composing the team and parallel DAG plan…',
      'team.cancel': '■ Cancel',

      // Chat Turns, Pause/Resume & Actions
      'turn.you': 'You',
      'turn.mode_chat': 'Direct Chat',
      'turn.mode_agent': '🤖 Universal Agent',
      'turn.mode_team': 'Multi-Agent Team',
      'turn.distill': '◈ Distill to 2nd Brain',
      'turn.pin': '📌 Pin to Memory',
      'turn.copy': 'Copy',
      'turn.copied': 'Copied ✓',
      'turn.live_flow': 'Live Flow →',
      'turn.thinking': 'Thinking Process',
      'turn.thinking_live': 'Thinking…',
      'turn.replying': 'Replying…',
      'turn.agent_running': '🤖 Agent Running…',
      'turn.agent_paused_badge': '⏸ Paused',
      'turn.resume_btn': '▶ Resume from Here',
      'turn.close_btn': '⏹ Finish & Close',
      'turn.undo': '↶ Undo',
      'turn.undone': '✓ Undone',
      'turn.open_editor': 'Open in Editor',
      'turn.apply_all_ws': '✓ Apply All to Project',
      'turn.ws_files_title': 'Project Files Created / Edited:',
      'turn.pc_files_title': 'Modified Files (Automatic Undo Backup):',
      'turn.generated_files': 'Generated Files:',
      'turn.expand_older': 'Expand earlier long reply',
      'turn.brain_bypassed': '🧠 Native Mode (2nd Brain Off)',
      'turn.brain_learned': '◈ +{n} Auto-Learned',
      'skills.cat_all': 'All',
      'skills.cat_coding': '💻 Coding & Engineering',
      'skills.cat_research': '🔬 Research & Analysis',
      'skills.cat_management': '🧭 Management & Coordination',
      'skills.cat_qa_security': '🛡 QA, Testing & Security',
      'skills.cat_design_ux': '🎨 Design, UX & Comms',
      'skills.cat_custom': '✦ Custom & Other',
      'brain.auto_badge': '⚡ Auto',
      'turn.paused_agent_desc': 'Agent task is paused. Completed steps are saved — resume right where it left off or finish and close.',
      'turn.paused_job_desc': 'Team (DAG) task is paused. Completed nodes are preserved — resume from here or finish and close.',
      'turn.quota_job_desc': 'Team task is paused due to quota limit — resume when ready or finish and close.',
      'turn.pausing_toast': 'Pause signal sent — task will safely pause after the active step…',
      'turn.resumed_toast': 'Task resumed from checkpoint.',
      'turn.closed_toast': 'Task finished and closed.',
      'turn.team_running': '⚡ Team working ({done}/{total})',
      'turn.team_steps': 'Team execution steps ({done}/{total} steps · {tok} tok)',
      'turn.agent_steps_lbl': '🤖 Agent Steps ({n} steps)',
      'turn.agent_live_steps': '🤖 Live Agent Steps ({n})',
      'turn.model_replying': 'Model is generating a response…',
      'turn.agent_working': 'Agent is inspecting & running tools…',
      'turn.apply_all_ok': 'Applied {n} files to active project!',
      'turn.mode_team_u': '⚡ Team Task',
      'turn.mode_agent_u': '🤖 Universal Agent',
      'turn.mode_chat_u': '💬 Direct Chat',
      'turn.cancel_btn': 'Cancel',
      'turn.confirm_btn': 'Confirm',
      'files.apply_one': 'Apply Selected',
      'files.apply_all': 'Apply All to Project',
      'files.empty_t': 'Pick a file from the left Explorer to edit',
      'files.empty_btn': '+ Create New File',
      'files.diff_preview': 'Preview',
      'files.diff_unified': 'Unified Diff',
      'files.diff_raw': 'Full Content',
      'skills.search_ph': 'Search skills (e.g. qa, security, unity, api…)',
      'skills.f_all': 'All',
      'skills.f_approved': 'Approved',
      'skills.f_lab': 'Lab / Draft',
      'skills.f_archived': 'Archived',
      'models.add_detected': 'Add Detected',
      'models.policy_title': 'AI Model & Effort Policy Rules',
      'models.policy_edit': '⚙ Edit Rules',
      'models.cli_title': 'Local CLI & Ollama Discovery',
      'models.accounts_title': 'Registered Accounts & Live Model Catalog',
      'analytics.by_model': 'Usage by Model',
      'analytics.by_agent': 'Usage by Agent / Role',
      'analytics.history': 'Task History',
      'brain.p_all': 'All',
      'brain.p_inbox': 'Inbox',
      'brain.p_projects': 'Projects',
      'brain.p_areas': 'Areas',
      'brain.p_resources': 'Resources',
      'brain.p_archives': 'Archive',
      'agent.shield_html': '<strong>🛡 Security Shield Active:</strong> System folders (<span class="mono">C:\\Windows</span>, <span class="mono">Program Files</span>), drive roots (<span class="mono">C:\\</span>), <span class="mono">.ssh / .aws / .env / *.key / *.dpapi</span>, and the security vault are <strong>permanently blocked</strong>. Agent works inside the active project workspace and external folders allowlisted below with 1-click Undo backups.',
      'agent.readonly': 'Read-Only',
      'agent.path_ph': 'Full folder path (e.g. D:\\Projects\\MyApp)',
      'agent.label_ph': 'Label (optional)',
      'agent.go_chat': '🤖 Open Agent →',
      'mp.pick_model': 'Select Model…',
      'mp.search_ph': 'Search model, provider, or GPT / Gemini / Claude…',
      'mp.effort_title': 'Reasoning Effort',
      'mp.footer_note': 'Subscription CLIs: $0 extra API billing',
      'mp.no_match': 'No models matched your search.',
      'eff.default': 'Standard',
      'eff.none': 'Off',
      'eff.minimal': 'Minimal',
      'eff.low': 'Low',
      'eff.medium': 'Medium',
      'eff.high': 'High',
      'eff.xhigh': 'Max',
      'eff.max': 'Max',
      'eff.ultra': 'Ultra',
      'eff.persistent': 'Persistent',

      // States
      'st.ready': 'Ready',
      'st.running': 'Running',
      'st.completed': 'Completed',
      'st.paused': 'Paused',
      'st.skipped': 'Skipped',
      'st.quota_paused': 'Quota Paused',
      'st.needs_review': 'Needs Review',
      'st.uncertain': 'Uncertain',
      'st.failed': 'Failed',
      'st.cancelled': 'Closed',
      'st.approved': 'Approved',
      'st.lab': 'Lab',
      'st.rejected': 'Rejected',

      // Live Flow Screen
      'live.pause': '⏸ Pause',
      'live.resume': '▶ Resume',
      'live.terminate': '⏹ Finish & Close',
      'live.artifacts': 'Generated Files',
      'live.k_state': 'Status',
      'live.k_round': 'Revision Round',
      'live.k_nodes': 'Nodes',
      'live.k_tokens': 'Total Tokens',
      'live.k_artifacts': 'Staged Files',

      // Files Screen
      'files.tab_ws': 'Project Files',
      'files.tab_art': 'AI Staged Files (Diff)',
      'files.no_file': 'No file selected',
      'files.save': 'Save (Ctrl+S)',
      'files.delete': 'Delete',
      'files.empty': 'Pick a file from the left explorer or ask the Agent to create files directly inside this project.',
      'files.apply_selected': 'Apply Selected to Project',

      // Skills Screen
      'skills.title': 'Skill Sets & Security Lab',
      'skills.subtitle': 'Approved SKILL.md modules work safely across every model and chat.',
      'skills.new': '+ New Skill',
      'skills.load_samples': 'Load 29 Superpowers & Sample Skills',
      'models.failover_on': '🔁 Auto-Switch Account: ON',
      'models.failover_off': '🔁 Auto-Switch Account: OFF',
      'models.failover_tip': 'When an account hits quota (e.g. Gemini #1), automatically continues on your backup account (Gemini #2).',
      'models.add_gemini': '+ Gemini Account',
      'models.add_gpt': '+ GPT / Codex Account',
      'models.add_claude': '+ Claude Account',
      'models.use_account': '⚡ Use This Account',
      'models.accounts_hub': 'Multi-Account & Auto-Failover (Gemini · GPT · Claude)',
      'mp.accounts_lbl': 'Quick Account:',
      'mp.all_accounts': 'All',
      'mp.failover_short': '🔁 Auto-Switch on Quota',

      // Second Brain Screen
      'brain.title': 'Second Brain — Roadmap & Knowledge Vault',
      'brain.subtitle': 'Direction & Roadmap over rigid bans: Obsidian .md vault, stemmed FTS5 passages, and [[wikilink]] graph across all models.',
      'brain.hygiene': '🩺 Hygiene',
      'brain.harvest': '✦ Learn from Chats',
      'brain.sync': '↻ Sync Obsidian',
      'brain.import_mem': '← Import Memory',
      'brain.new_note': '+ New Note',
      'brain.all': 'All',
      'brain.global': '🌐 Global',
      'brain.project': '📁 Project',
      'brain.list': 'List',
      'brain.graph': 'Graph',
      'brain.search_ph': 'Search Second Brain notes…',

      // Agent & PC Screen
      'agent.title': 'Universal PC Agent & Safety Shield',
      'agent.subtitle': 'Agent can build directly inside the active project workspace, plus read/edit external PC folders you allowlist here (with 1-click Undo).',
      'agent.add_folder': '+ Add PC Folder',
      'agent.browse': '📂 Browse',
      'agent.refresh': '↻ Refresh',
      'agent.roots_title': 'Allowlisted External PC Folders',
      'agent.backups_title': 'Automatic Backups & 1-Click Undo',
      'agent.audit_title': 'Immutable Audit Log',

      // Models & Analytics
      'models.title': 'Providers, Models & Quotas',
      'models.subtitle': 'Subscription CLIs (zero extra API cost), local Ollama / LM Studio, OpenAI-Compatible endpoints, and budget-guarded APIs.',
      'models.policy': '⚙ Model Rules',
      'models.scan': 'Scan Local CLIs',
      'models.refresh': '↻ Refresh All',
      'models.add_api': '+ API / Custom Provider',
      'models.export_backup': '💾 Backup Profile (ZIP)',
      'models.export_backup_tip': 'Download chats, projects, workspace files, attachments, approved skills, Second Brain notes, and model policies as a safe credential-free ZIP.',
      'models.export_backup_ok': 'Safe profile backup downloaded (API keys excluded).',
      'models.restore_backup': '📥 Restore Backup',
      'models.restore_backup_tip': 'Verify and restore a PolyOffice profile backup ZIP into a fresh isolated profile without overwriting your current profile.',
      'models.restore_backup_ok': 'Profile backup verified and restored into a fresh isolated folder.',
      'composer.tok_lbl': '⚡ Tokens',
      'composer.tok_tip': 'Token budget: Limit (minimal tokens), Saver, Default (balanced), Ultra (maximum depth).',
      'composer.tok_limit': '🪫 Limit (Min)',
      'composer.tok_saver': '🌱 Saver',
      'composer.tok_default': '⚖ Default',
      'composer.tok_ultra': '🚀 Ultra (Max)',
      'composer.net_lbl': '📶 Network',
      'composer.net_tip': 'Internet usage: Default (full), Saver (small downloads ≤2 MB, no background probes), Limit (minimal data, 0 downloads), Offline (0 Internet — local only).',
      'composer.net_default': '🌐 Default',
      'composer.net_saver': '📉 Saver (≤2 MB)',
      'composer.net_limit': '🪫 Limit (0 Downloads)',
      'composer.net_offline': '✈ Offline (0 Net)',
      'composer.web_lbl': '🌐 Web',
      'composer.web_tip': 'When enabled, Agent can read public web pages read-only (SSRF-protected; local/private LAN blocked).',
      'composer.cmd_lbl': '⌘ Run Cmds',
      'composer.cmd_tip': 'Off by default. When enabled, Agent may run allowlisted verification/test commands inside an OS-isolated (filesystem+network restricted) worker.',
      'chat.load_older': '↑ Load older messages ({n} loaded)',
      'composer.notify_lbl': '🔔 Alerts',
      'composer.notify_tip': 'Play a subtle chime and browser notification when a long task completes or fails.',
      'agent.mcp_title': '🔌 MCP Plugin Center (Model Context Protocol)',
      'agent.mcp_add': '+ Add MCP Server',
      'agent.mcp_desc': 'Attach standard stdio MCP servers — every model (Antigravity, Codex, Claude, Gemini, or local Ollama) uses tools through the same safety gate. New servers start Read-Only by default.',
      'agent.scope_modal_title': '📁 External PC Folder Scope for This Chat',
      'agent.scope_modal_desc': 'Only checked folders are reachable by Agent runs in this chat; unchecked folders stay registered but hidden from this task.',
      'agent.scope_all': 'Select All',
      'agent.scope_none': 'None (Project Only)',
      'agent.scope_manage': '⚙ Manage Folders',
      'agent.scope_save': 'Save Scope',
      'agent.scope_only_proj': 'PC: Project Only',
      'agent.scope_subset': 'PC Folders ({k}/{n})',
      'modal.cancel': 'Cancel',
      'ui.status_btn': 'Status',
      'ui.settings_btn': 'Settings',
      'models.cli_hint': 'Subscription CLIs come first · Silent fallback to paid APIs is strictly disabled',
      'models.accounts_hint': 'API keys are encrypted exclusively inside Windows DPAPI vault',
      'agent.backups_hint': 'Every PC file edit by Agent is stored with a unified diff and atomic Undo backup',
      'analytics.title': 'Cost, Token & Performance Analytics',
      'analytics.subtitle': 'Usage breakdown across Multi-Agent Team (DAG) jobs by model, specialist, and account.',

      // Observer Sidebar
      'obs.title': 'OBSERVER',
      'obs.badge': 'Read-Only',
      'obs.files': 'Files',
      'obs.empty_t': 'Independent Project Observer',
      'obs.empty_d': 'Has full read-only visibility into this project’s chats, team jobs, Second Brain notes, project files, and Agent edits. Never modifies files.',
      'obs.ph': 'Ask about this project… (Enter to send)',

      // Help Modal
      'help.title': 'PolyOffice Studio — Quick Start Guide',
      'help.close': 'Got it',
      'help.body': `
        <div class="help-grid">
          <div class="help-card">
            <strong>1. Three Work Modes</strong>
            <ul>
              <li><b>💬 Chat:</b> Fast, lowest-token single-model conversation.</li>
              <li><b>🤖 Agent:</b> AI <b>directly creates &amp; edits files inside this project</b> (<code>ws_*</code>) or allowlisted PC folders. Every edit has a <b>1-click Undo</b> backup.</li>
              <li><b>⚡ Team:</b> Parallel multi-model DAG pipeline for complex architecture &amp; code.</li>
            </ul>
          </div>
          <div class="help-card">
            <strong>2. Task Control (Pause / Resume / Close)</strong>
            <ul>
              <li><b>⏸ Pause:</b> Safely pauses a running Team or Agent task while preserving completed steps.</li>
              <li><b>▶ Resume:</b> Continues right from the paused step without redoing finished work.</li>
              <li><b>⏹ Finish &amp; Close:</b> Cleanly closes the task and delivers partial results to chat.</li>
            </ul>
          </div>
          <div class="help-card">
            <strong>3. Persistent Memory &amp; Second Brain</strong>
            <ul>
              <li>Chat history, <b>Shared Memory</b>, and your Obsidian-compatible <b>◈ Second Brain</b> stay intact even when switching AI models or accounts.</li>
              <li>The right-side <b>Observer</b> inspects project history &amp; files read-only.</li>
            </ul>
          </div>
          <div class="help-card">
            <strong>4. Keyboard Shortcuts</strong>
            <ul>
              <li><code>Enter</code> — Send in Chat / Agent mode</li>
              <li><code>Shift + Enter</code> — Insert newline</li>
              <li><code>Ctrl + Enter</code> — Plan / Start in Team mode</li>
              <li><code>Ctrl + S</code> — Save active file in code editor</li>
              <li><code>Esc</code> — Close open modal or menu</li>
            </ul>
          </div>
        </div>`,
    },
  };

  let currentLang = 'tr';
  try {
    const saved = window.localStorage.getItem('po_lang');
    if (saved === 'en' || saved === 'tr') currentLang = saved;
  } catch {}

  const listeners = new Set();

  function getLang() {
    return currentLang;
  }

  function t(key, vars) {
    const table = DICT[currentLang] || DICT.tr;
    let str = table[key] ?? DICT.tr[key] ?? key;
    if (vars && typeof vars === 'object') {
      for (const [k, v] of Object.entries(vars)) {
        str = str.replaceAll(`{${k}}`, String(v));
      }
    }
    return str;
  }

  function applyDomTranslations(root = document) {
    root.querySelectorAll('[data-i18n]').forEach((el) => {
      const k = el.getAttribute('data-i18n');
      if (k) el.textContent = t(k);
    });
    root.querySelectorAll('[data-i18n-html]').forEach((el) => {
      const k = el.getAttribute('data-i18n-html');
      if (k) el.innerHTML = t(k);
    });
    root.querySelectorAll('[data-i18n-placeholder]').forEach((el) => {
      const k = el.getAttribute('data-i18n-placeholder');
      if (k) el.setAttribute('placeholder', t(k));
    });
    root.querySelectorAll('[data-i18n-title]').forEach((el) => {
      const k = el.getAttribute('data-i18n-title');
      if (k) el.setAttribute('title', t(k));
    });
    document.documentElement.lang = currentLang;
    document.querySelectorAll('#langToggle [data-lang]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.lang === currentLang);
    });
  }

  function setLang(lang) {
    const next = lang === 'en' ? 'en' : 'tr';
    currentLang = next;
    try {
      window.localStorage.setItem('po_lang', next);
    } catch {}
    applyDomTranslations(document);
    listeners.forEach((fn) => {
      try {
        fn(next);
      } catch {}
    });
  }

  function onChange(fn) {
    listeners.add(fn);
    return () => listeners.delete(fn);
  }

  window.PO_I18N = { getLang, setLang, t, applyDomTranslations, onChange, DICT };
})();
