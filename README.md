# PolyOffice Studio

> **Local-first, multi-provider AI workspace for Windows** — uniting subscription CLIs, local LLMs, and budget-guarded APIs with a persistent **Second Brain**, an allowlisted **Universal PC Agent (with 1-click Undo)**, and a **Parallel Multi-Agent DAG Engine**.

**[🇬🇧 English](#-english) · [🇹🇷 Türkçe](#-türkçe)**

---

<a id="-english"></a>
## 🇬🇧 English

### What is PolyOffice Studio?

PolyOffice Studio is a desktop AI workstation that runs **100% locally on `127.0.0.1`** using **only the Python 3.11+ standard library** (zero required `pip` dependencies) and opens in a clean native Edge/Chrome app window.

Instead of locking you into a single AI vendor or losing context whenever you switch models or accounts, PolyOffice Studio keeps your **project chats, shared memory, and Obsidian-compatible Second Brain** locally on your machine and lets any model pick up seamlessly right where another left off.

### Key Features

1. **Three Seamless Work Modes (One Bottom Composer)**
   - **💬 Direct Chat (`Sohbet`)**: Fast, low-token single-model chat with any connected provider (Gemini 4, Codex GPT, Claude 5.5, local Ollama, LM Studio, DeepSeek, OpenRouter, etc.). Switch models mid-thread without losing memory.
   - **🤖 Universal PC Agent (`Agent`)**: A model-agnostic ReAct tool loop (`polyoffice/agent_runtime.py`, `polyoffice/pc_fs_tool.py`) that works even with local Ollama / LM Studio models. Reads, searches, creates, and edits files **only inside PC folders you explicitly allowlist** — with CRLF / UTF-8 BOM preservation, **automatic pre-edit backups, 1-click Undo**, and an append-only audit log.
   - **⚡ Multi-Agent Team (`Ekip` — Parallel DAG)**: Automatic complexity-scaled planner + full manual team/task editor (`polyoffice/auto_planner.py`, `polyoffice/orchestrator.py`). Runs independent specialists in parallel across different AI providers, supports cross-model QA review, skips redundant synthesis on single-worker tasks, and stages multi-file outputs (up to 256 KB per file) with unified diffs before publishing.

2. **App-Wide Second Brain (`2. Beyin`)**
   - Stores notes as clean, portable **Obsidian-compatible Markdown (`.md`)** files organized in PARA folders (`00_Inbox`, `10_Projects`, `20_Areas`, `30_Resources`, `40_Archives`) with YAML frontmatter and `[[wikilink]]` support (`polyoffice/second_brain.py`).
   - Powered by a local **SQLite FTS5 (BM25)** search index + 1-hop knowledge graph — requiring zero internet and zero extra API calls for retrieval.
   - Supports strict `Global` vs `Project` scope isolation and two-way sync with external edits/moves/deletes made in Obsidian or VS Code.

3. **Multi-Provider Engine (Subscriptions · Local · API)**
   - **Local Subscription CLIs (No extra API billing)**: Antigravity CLI (`agy` — Gemini 4 Neon/Carbon/Hydrogen & partner Claude 5.5), Codex CLI (`codex`), Gemini CLI (`gemini`), Claude Code CLI (`claude`).
   - **Local & Universal OpenAI-Compatible Servers**: Local **Ollama** (`127.0.0.1`, 5-minute VRAM keep-alive), **LM Studio**, **vLLM**, **llama.cpp**, **DeepSeek**, **OpenRouter**, **Groq**, **Mistral**, or any custom OpenAI-compatible `/v1` endpoint.
   - **Official Budget-Guarded APIs**: OpenAI, Anthropic, and Gemini REST/SSE APIs with explicit user confirmation and daily USD spending limits.
   - **Model & Effort Policy Rules**: Block or allow specific model families, individual models, or reasoning effort tiers (`low`, `medium`, `high`, `xhigh`).

4. **Read-Only Project Observer (`Danışman`)**
   - Always-available right sidebar where you can ask any model about your current project's chat history, past DAG jobs, 2. Beyin catalog, workspace files, allowed PC folders, recent Agent edits, and approved Skills — strictly read-only and strictly isolated per project.

5. **Security & Privacy First**
   - Strict `127.0.0.1` loopback binding, per-launch random session token + `HttpOnly; SameSite=Strict` cookie (stripped from the URL bar automatically), Origin CSRF checks, and CSP headers.
   - **Windows DPAPI** encrypted account/secret vault (`providers.dpapi`) — API keys are never written to SQLite, logs, or UI responses.
   - Credential/secret leak blocker (`polyoffice/data_guard.py`) on prompts, outputs, Second Brain notes, and PC file reads/writes.
   - Windows **Job Object** process-tree guard (`ProcessTreeGuard`) so stopped CLI processes never leave orphan tasks behind.
   - Symlink/junction traversal protection and hardcoded system-folder blocks (`Windows`, `Program Files`, `.ssh`, browser profiles, etc.) for the PC Agent.

### Requirements

| Requirement | Details |
| :--- | :--- |
| **Operating System** | **Windows 10 / 11 (64-bit)** *(required for Windows DPAPI secret vault & Job Object process guard)* |
| **Python** | **Python 3.11 or newer** |
| **Python Dependencies** | **None required to run Studio** (100% Python standard library) |
| **Browser** | Microsoft Edge or Google Chrome (auto-opens in native app window; any modern browser works via the local URL) |
| **AI Providers** | Optional — works offline immediately with built-in Mock mode, or connect Ollama / LM Studio / local CLIs / API keys |

### Quick Start

1. **Clone the repository**
   ```powershell
   git clone https://github.com/batuhan-elitok/PolyOffice-Studio.git
   cd PolyOffice-Studio
   ```

2. **Launch PolyOffice Studio**
   - **Easiest (Windows):** Double-click **`BASLAT.bat`**
   - **Command line:**
     ```powershell
     python -m polyoffice
     ```
   - **Isolated Sandbox / Test Mode** *(separate data directory, external AI calls disabled)*:
     Double-click **`BASLAT_TEST.bat`** (or run `BASLAT_TEST.bat fresh` for a brand-new temp profile).

3. **Connect Your AI Models**
   - Open the **Model** tab in the left sidebar.
   - Click **Scan Local CLIs** to auto-detect installed `agy`, `codex`, `gemini`, `claude`, or local `Ollama` / `LM Studio` servers, or add an API / OpenAI-compatible provider manually.

4. **Enable PC Agent Folders (Optional)**
   - Open the **Agent** tab and add only the specific folders you want the Agent to read or edit.
   - Every file edit creates an automatic backup with a **1-click Undo (`Geri Al`)** button right in chat and in the Agent panel.

### Running Tests

All 910+ unit and integration tests run completely offline (loopback + synthetic mocks):

```powershell
python -B -m unittest discover -s tests -p "test_*.py"
```

Optional JavaScript syntax check (if Node.js is installed):

```powershell
node --check polyoffice/web_ui/app.js
```

> **Note on `requirements.txt`:** You do **not** need to run `pip install` to use PolyOffice Studio. `PyJWT[crypto]` in `requirements.txt` is only needed if you want to run the optional legacy OAuth test suite (`polyoffice/oauth.py`).

### Project Layout

```text
polyoffice/
  web_server.py       # Local loopback HTTP + SSE server & desktop window launcher
  __main__.py         # Entrypoint for `python -m polyoffice`
  agent_runtime.py    # Model-agnostic ReAct Agent loop
  pc_fs_tool.py       # Allowlisted PC filesystem guard, atomic undo & audit log
  second_brain.py     # Obsidian-compatible Markdown vault + SQLite FTS5 + graph
  memory_store.py     # Multi-chat threads & provider-independent project memory
  auto_planner.py     # Complexity-scaled team planner & ModelPolicy engine
  orchestrator.py     # Parallel multi-model DAG orchestrator & artifact staging
  providers/          # Adapters: Antigravity, Codex, Gemini, Claude, Ollama, OpenAI-Compat, APIs
  web_ui/             # Zero-build frontend (index.html, app.js, styles.css)
tests/                # 910+ offline unit & integration tests
samples/skills/       # Bundled sample SKILL.md modules
docs/                 # Architecture specs & historical release reports
```

---

<a id="-türkçe"></a>
## 🇹🇷 Türkçe

### PolyOffice Studio Nedir?

PolyOffice Studio, **yalnızca Python 3.11+ standart kütüphanesiyle** (sıfır zorunlu `pip` bağımlılığı) tamamen yerel `127.0.0.1` üzerinde çalışan ve Edge/Chrome masaüstü penceresinde açılan çok-sağlayıcılı yapay zeka çalışma ortamıdır.

Tek bir yapay zeka sağlayıcısına bağlı kalmak veya model/hesap değiştirdiğinde tüm konuşma hafızasını kaybetmek yerine; **proje sohbetlerini, ortak hafızayı ve Obsidian uyumlu 2. Beyin notlarını** kendi bilgisayarında tutar ve hangi modele geçersen geç kaldığın yerden kesintisiz devam etmeni sağlar.

### Temel Yetenekler

1. **Üç Çalışma Modu (Tek Alt Çubuktan Anında Geçiş)**
   - **💬 Doğrudan Sohbet (`Sohbet`)**: Bağlı herhangi bir modelle (Gemini 4, Codex GPT, Claude 5.5, yerel Ollama, LM Studio, DeepSeek, OpenRouter vb.) hızlı ve düşük tokenlı sohbet. Sohbet ortasında model değiştirsen bile hafıza korunur.
   - **🤖 Evrensel PC Agent (`Agent`)**: Yerel Ollama / LM Studio dahil tüm modellerle çalışan evrensel ReAct araç döngüsü (`polyoffice/agent_runtime.py`, `polyoffice/pc_fs_tool.py`). Yalnızca **senin izin listene eklediğin PC klasörlerinde** dosya okuma, arama, oluşturma ve düzenleme (CRLF / UTF-8 BOM uyumlu) yapar; her değişiklikte **otomatik yedek + 1 tıkla Geri Al (Undo)** ve denetim günlüğü tutar.
   - **⚡ Çoklu Ajan Ekibi (`Ekip` — Paralel DAG)**: Görev zorluğuna göre model/efor ölçekleyen otomatik planlayıcı + tam manuel ekip/görev editörü (`polyoffice/auto_planner.py`, `polyoffice/orchestrator.py`). Bağımsız uzmanları farklı sağlayıcılarda paralel çalıştırır, çapraz-model QA denetimi yapar, tek uzmanlı işlerde gereksiz sentez turlarını atlar ve üretilen dosyaları (dosya başı 256 KB'a kadar) unified diff önizlemesiyle aşamalandırır.

2. **Uygulama Geneli 2. Beyin (`2. Beyin`)**
   - Notları PARA klasörlerinde (`00_Inbox`, `10_Projects`, `20_Areas`, `30_Resources`, `40_Archives`) YAML başlıkları ve `[[wikilink]]` bağlantılarıyla taşınabilir **Obsidian uyumlu Markdown (`.md`)** dosyaları olarak saklar (`polyoffice/second_brain.py`).
   - Yerel **SQLite FTS5 (BM25)** arama indeksi + 1-hop bilgi grafiği ile sıfır internet ve sıfır ek token maliyetiyle bağlam getirir.
   - Kesin `Global` / `Proje` izolasyonu ve Obsidian veya VS Code üzerinden yapılan harici düzenleme/taşıma/silmelerle çift yönlü senkronizasyon sunar.

3. **Çoklu Sağlayıcı Motoru (Abonelik CLI · Yerel · API)**
   - **Abonelik / Yerel CLI (Ek API ücreti yok)**: Antigravity CLI (`agy` — Gemini 4 Neon/Carbon/Hydrogen & Claude 5.5), Codex CLI (`codex`), Gemini CLI (`gemini`), Claude Code CLI (`claude`).
   - **Yerel ve OpenAI-Uyumlu Evrensel Sunucular**: Yerel **Ollama** (`127.0.0.1`, 5 dk VRAM sıcak tutma), **LM Studio**, **vLLM**, **llama.cpp**, **DeepSeek**, **OpenRouter**, **Groq**, **Mistral** veya özel `/v1` uç noktaları.
   - **Bütçe Korumalı Resmî API'ler**: Açık kullanıcı onayı ve günlük USD harcama limitli OpenAI, Anthropic ve Gemini API'leri.
   - **Model & Efor Kuralları**: İstediğin model ailesini, tekil modeli veya düşünme seviyesini (`low`, `medium`, `high`, `xhigh`) kapatabilir ya da sınırlayabilirsin.

4. **Salt-Okunur Proje Danışmanı (`Danışman`)**
   - Sağ panelden istediğin modelle aktif projenin tüm sohbet geçmişini, geçmiş ekip görevlerini, 2. Beyin kataloğunu, çalışma alanı dosyalarını, izinli PC klasörlerini, son Agent dosya düzenlemelerini ve onaylı Skill'leri — yalnızca salt-okunur ve projeye izole biçimde — sorgulayabilirsin.

5. **Önce Güvenlik ve Gizlilik**
   - Sadece `127.0.0.1` yerel bağlantı, her açılışta rastgele oturum belirteci + `HttpOnly; SameSite=Strict` çerez (adres çubuğundaki `?token=` otomatik temizlenir), Origin CSRF ve CSP koruması.
   - **Windows DPAPI** şifreli hesap kasası (`providers.dpapi`) — API anahtarları asla SQLite veritabanına, günlüklere veya arayüze yazılmaz.
   - İstemlerde, çıktılarda, 2. Beyin notlarında ve PC dosya okuma/yazmalarında otomatik hassas bilgi / anahtar engelleyici (`polyoffice/data_guard.py`).
   - Windows **Job Object** süreç ağacı koruması (`ProcessTreeGuard`) ile durdurulan CLI görevleri arkada yetim süreç bırakmaz.
   - PC Agent için symlink/junction koruması ve kritik sistem klasörü engelleri (`Windows`, `Program Files`, `.ssh`, tarayıcı profilleri vb.).

### Sistem Gereksinimleri

| Gereksinim | Açıklama |
| :--- | :--- |
| **İşletim Sistemi** | **Windows 10 / 11 (64-bit)** *(Windows DPAPI kasa ve Job Object süreç koruması için gerekli)* |
| **Python** | **Python 3.11 veya üzeri** |
| **Harici Python Paketi** | **Gerekmez** (%100 Python standart kütüphanesiyle çalışır) |
| **Tarayıcı** | Microsoft Edge veya Google Chrome (otomatik masaüstü penceresinde açılır; yerel URL ile her modern tarayıcıda çalışır) |
| **AI Sağlayıcıları** | İsteğe bağlı — dahili çevrimdışı Mock modu ile hemen çalışır; dilersen Ollama / LM Studio / CLI / API bağlayabilirsin |

### Hızlı Başlangıç

1. **Repoyu indir**
   ```powershell
   git clone https://github.com/batuhan-elitok/PolyOffice-Studio.git
   cd PolyOffice-Studio
   ```

2. **PolyOffice Studio'yu başlat**
   - **En kolay yol (Windows):** **`BASLAT.bat`** dosyasına çift tıkla.
   - **Komut satırından:**
     ```powershell
     python -m polyoffice
     ```
   - **İzole Test / Deneme Modu** *(ayrı veri klasörü, dış AI çağrıları kapalı)*:
     **`BASLAT_TEST.bat`** çalıştır (sıfırdan temiz klasör için `BASLAT_TEST.bat fresh`).

3. **Yapay Zeka Modellerini Bağla**
   - Sol menüden **Model** ekranını aç.
   - Kurulu `agy`, `codex`, `gemini`, `claude` veya yerel `Ollama` / `LM Studio` sunucularını otomatik bulmak için **Yerel CLI'ları Tara** butonuna tıkla ya da API / OpenAI-Uyumlu hesap ekle.

4. **PC Agent Klasör İzni Ver (İsteğe Bağlı)**
   - Sol menüden **Agent** ekranına girip yalnızca erişmesini istediğin klasörleri ekle.
   - Her dosya düzenlemesi otomatik yedeklenir; hem sohbet içinde hem Agent panelinde **1 tıkla Geri Al (Undo)** butonu görünür.

### Testleri Çalıştırma

910+ birim ve entegrasyon testinin tamamı tamamen çevrimdışı çalışır:

```powershell
python -B -m unittest discover -s tests -p "test_*.py"
```

JavaScript sözdizimi kontrolü (Node.js kuruluysa):

```powershell
node --check polyoffice/web_ui/app.js
```

> **`requirements.txt` Notu:** PolyOffice Studio'yu çalıştırmak için `pip install` yapmana **gerek yoktur**. `requirements.txt` içindeki `PyJWT[crypto]` yalnızca isteğe bağlı eski OAuth birim testleri (`polyoffice/oauth.py`) içindir.

### Proje Yapısı

```text
polyoffice/
  web_server.py       # Yerel 127.0.0.1 HTTP + SSE sunucusu ve masaüstü pencere başlatıcı
  __main__.py         # `python -m polyoffice` giriş noktası
  agent_runtime.py    # Modelden bağımsız evrensel ReAct Agent döngüsü
  pc_fs_tool.py       # İzinli PC dosya koruyucu, atomik Geri Al ve denetim günlüğü
  second_brain.py     # Obsidian uyumlu Markdown kasası + SQLite FTS5 + bilgi grafiği
  memory_store.py     # Çoklu sohbet ve sağlayıcıdan bağımsız proje hafızası
  auto_planner.py     # Zorluk ölçekli ekip planlayıcı ve ModelPolicy motoru
  orchestrator.py     # Paralel çok-modelli DAG orkestratörü ve dosya aşamalandırma
  providers/          # Adaptörler: Antigravity, Codex, Gemini, Claude, Ollama, OpenAI-Compat, API'ler
  web_ui/             # Derleme gerektirmeyen modern arayüz (index.html, app.js, styles.css)
tests/                # 910+ çevrimdışı birim ve entegrasyon testi
samples/skills/       # Dahili örnek SKILL.md paketleri
docs/                 # Mimari belgeler ve tarihsel sürüm raporları
```
