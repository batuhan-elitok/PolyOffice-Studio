# PolyOffice Studio (v1.2.0)

Yerel masaüstünde çalışan, **sıfır harici Python bağımlılığıyla** (yalnızca Python 3.11+ standart kütüphanesi + Edge/Chrome App penceresi) birden çok yapay zeka sağlayıcısını tek çatı altında birleştiren, kalıcı **2. Beyin** ve güvenli **Evrensel PC Agent** destekli çok-modelli AI çalışma ortamı.

## Temel Yetenekler

- **Üç Çalışma Modu (Tek Alt Çubuktan Anında Geçiş):**
  - **💬 Doğrudan Sohbet:** Seçtiğin tek modelle (Gemini 4, Codex GPT, Claude 5.5, yerel Ollama veya OpenAI-Uyumlu sunucular) düşük tokenlı, hızlı sohbet.
  - **🤖 Evrensel ReAct Agent (`polyoffice/agent_runtime.py`, `polyoffice/pc_fs_tool.py`):** Modelden bağımsız (lokal Ollama / LM Studio dahil!) araç döngüsü. Yalnızca senin izin verdiğin PC klasörlerinde okuma, arama, düzenleme (CRLF/UTF-8 BOM uyumlu) ve yeni dosya oluşturma; her değişiklikte **otomatik yedek + 1 tıkla Geri Al (Undo)** ve değiştirilemez denetim günlüğü.
  - **⚡ Çoklu Ajan Ekibi (Paralel DAG Orkestratörü — `polyoffice/orchestrator.py`, `polyoffice/auto_planner.py`):** Görev zorluğuna göre model/efor ölçekleme, çapraz-model QA denetimi, tek uzmanlı işlerde gereksiz sentez/QA turlarını atlama ve 256 KB'a kadar aşamalandırılmış dosya diff/yayın akışı.
- **Uygulama Geneli 2. Beyin (`polyoffice/second_brain.py`):**
  - Obsidian uyumlu yerel `.md` PARA kasası (`00_Inbox`, `10_Projects`, `20_Areas`, `30_Resources`, `40_Archives`), SQLite FTS5 BM25 arama, 1-hop `[[wikilink]]` bilgi grafiği ve harici Obsidian/VS Code değişiklikleriyle çift yönlü senkronizasyon.
  - Başka bir yapay zeka modeline veya hesaba geçsen bile ortak proje hafızası ve 2. Beyin bağlamı kesintisiz korunur.
- **Geniş Sağlayıcı Desteği (`polyoffice/providers/`):**
  - **Abonelik / Yerel CLI (0 TL ek API maliyeti):** Antigravity CLI (`agy` — Gemini 4 Neon/Carbon/Hydrogen & Claude 5.5), Codex CLI (`codex`), Gemini CLI (`gemini`), Claude Code CLI (`claude`).
  - **Yerel ve Evrensel Modeller:** Yerel Ollama (`127.0.0.1`), OpenAI-Uyumlu evrensel adaptör (`LM Studio`, `vLLM`, `llama.cpp`, `DeepSeek`, `OpenRouter`, `Groq`, `Mistral` ve özel uç noktalar).
  - **Resmî API'ler (Bütçe & Onay Korumalı):** OpenAI, Anthropic, Gemini API (Windows DPAPI şifreli kasa).
- **Salt-Okunur Proje Danışmanı (Observer):**
  - Sağ panelden istediğin modelle projenin sohbet geçmişini, ekip görevlerini, 2. Beyin notlarını, workspace dosyalarını, izinli PC klasörlerini ve onaylı Skill'leri (tam proje izolasyonuyla) inceleyip soru sorabilirsin.
- **Güvenlik ve Gizlilik Mimarisi:**
  - Yalnızca `127.0.0.1` loopback bağlantısı, tek seferlik oturum belirteci + `HttpOnly; SameSite=Strict` çerez, Origin CSRF doğrulaması, Windows DPAPI sır kasası, hassas bilgi/anahtar sızıntı engelleyici (`data_guard.reject_credentials`), symlink/junction ve kritik sistem klasörü engelleri, Windows Job Object süreç koruması.

## Hızlı Başlangıç (Windows)

1. Python 3.11+ kurulu olduğundan emin olun.
2. Normal kullanım için `BASLAT.bat` dosyasını çalıştırın (Studio otomatik olarak tam ekran masaüstü penceresinde açılır).
   - İzole test / deneme ortamı için `BASLAT_TEST.bat` (veya sıfırdan temiz veri klasörü için `BASLAT_TEST.bat fresh`) kullanın.
3. Sol menüdeki **Model** ekranından yerel CLI'ları (`agy`, `codex`, `gemini`, `claude`) veya yerel Ollama / LM Studio / API sağlayıcılarını tarayıp ekleyin.
4. **Agent** ekranından yalnızca erişmesine izin vermek istediğiniz PC klasörlerini ekleyin.

## Testleri Çalıştırma

Tüm birim ve entegrasyon testleri tamamen çevrimdışı (yerel loopback + mock adaptörlerle) çalışır:

```powershell
python -B -m unittest discover -s tests -p "test_*.py"
```

JavaScript sözdizimi doğrulaması:

```powershell
node --check polyoffice/web_ui/app.js
```

## Tarihsel Sürüm Kayıtları

Önceki sürümlere ait mimari kararlar ve denetim raporları `docs/` klasöründe saklanır.
