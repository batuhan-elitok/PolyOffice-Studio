# PolyOffice Studio

> **Local-first, multi-provider AI workstation for Windows** — uniting subscription CLIs, local LLMs, and budget-guarded APIs with **in-project AI coding**, **Pause / Resume / Close task control**, a persistent **Second Brain**, an allowlisted **Universal PC Agent (1-click Undo)**, a **Parallel Multi-Agent DAG Engine**, and full **EN / TR bilingual UI**.

**[🇬🇧 English](#-english) · [🇹🇷 Türkçe](#-türkçe)**

---

<a id="-english"></a>
## 🇬🇧 English

### What is PolyOffice Studio?

PolyOffice Studio is a desktop AI workstation that runs **100% locally on `127.0.0.1`** using **only the Python 3.11+ standard library** (zero required `pip` dependencies) and opens in a clean native Edge/Chrome app window.

Instead of locking you into a single AI vendor or losing context whenever you switch models or accounts, PolyOffice Studio keeps your **project files, multi-chat history, shared memory, and Obsidian-compatible Second Brain** locally on your machine — letting any model develop your project directly or pick up right where another model left off.

### Key Features (`v1.3.0`)

1. **Three Clear Work Modes (With Interactive Welcome Guide & Mode Tips)**
   - **💬 Direct Chat (`Sohbet`)**: Fast, lowest-token single-model chat with any connected provider (Gemini, Codex GPT, Claude, local Ollama, LM Studio, DeepSeek, OpenRouter, etc.). Switch models mid-thread without losing memory.
   - **🤖 Universal Agent (`Agent` — In-Project & PC)**: A model-agnostic ReAct tool loop (`polyoffice/agent_runtime.py`) that works even with local Ollama / LM Studio models:
     - **Direct In-Project Development (`ws_*`)**: Ask the Agent to create, read, edit, organize, or delete files **directly inside the active PolyOffice project** — updates the File Explorer & built-in Code Editor live, shows clickable "Open in Editor" chips, and records **automatic 1-click Undo backups**.
     - **Allowlisted External PC Folders (`fs_*`)**: Optionally allowlist external folders on your PC (with CRLF / UTF-8 BOM preservation, automatic pre-edit backups, 1-click Undo, and immutable audit logs).
   - **⚡ Multi-Agent Team (`Ekip` — Parallel DAG)**: Automatic complexity-scaled planner + full manual team/task editor (`polyoffice/auto_planner.py`, `polyoffice/orchestrator.py`). Runs specialists in parallel across different providers, supports cross-model QA review, and lets you preview diffs or apply all generated files to your project in **1 click**.

2. **Full Task Control — Pause, Resume & Finish/Close**
   - **⏸ Pause (`Duraklat`)**: Safely interrupt an active **Agent** or **Multi-Agent Team** run without losing completed work — saves a durable checkpoint.
   - **▶ Resume (`Devam Et`)**: Continue right from the paused step without redoing completed nodes or tool calls.
   - **⏹ Finish & Close (`Bitir & Kapat`)**: Cleanly terminate any running or paused task and deliver all partial results to chat.

3. **Seamless Bilingual Interface (`TR | EN`)**
   - Switch instantly between **English** and **Turkish** from the topbar `TR | EN` switcher (zero reload, persisted locally).
   - The active language is passed to Direct Chat, Universal Agent, and the Read-Only Observer so AI responses match your chosen UI language.
   - Built-in **`?` Quick Start Guide** modal explains all modes, task controls, and keyboard shortcuts for first-time users.

4. **App-Wide Second Brain (`2. Beyin`) & Shared Memory**
   - Stores notes as portable **Obsidian-compatible Markdown (`.md`)** files organized in PARA folders (`00_Inbox`, `10_Projects`, `20_Areas`, `30_Resources`, `40_Archives`) with YAML frontmatter and `[[wikilink]]` support (`polyoffice/second_brain.py`).
   - Local **SQLite FTS5 (BM25)** search index + 1-hop knowledge graph (zero internet, zero extra API calls).
   - Strict `Global` vs `Project` scope isolation and two-way sync with external edits/moves/deletes in Obsidian or VS Code.

5. **Multi-Provider Engine (Subscriptions · Local · API)**
   - **Local Subscription CLIs (No extra API billing)**: Antigravity CLI (`agy`), Codex CLI (`codex`), Gemini CLI (`gemini`), Claude Code CLI (`claude`).
   - **Local & Universal OpenAI-Compatible Servers**: Local **Ollama** (`127.0.0.1`), **LM Studio**, **vLLM**, **llama.cpp**, **DeepSeek**, **OpenRouter**, **Groq**, **Mistral**, or any OpenAI-compatible `/v1` endpoint.
   - **Budget-Guarded Official APIs**: OpenAI, Anthropic, and Gemini APIs with explicit confirmation and daily USD caps.
   - **Model & Effort Policy Rules**: Block or allow specific model families, individual models, or reasoning effort levels (`low`, `medium`, `high`, `xhigh`).

6. **Read-Only Project Observer (`Danışman`)**
   - Always-available right sidebar with full read-only visibility into the active project's chats, DAG jobs, Second Brain catalog, workspace files, PC roots, recent Agent edits, and approved Skills. Never modifies files.

7. **Security & Privacy First**
   - Strict `127.0.0.1` loopback binding, per-launch session token + `HttpOnly; SameSite=Strict` cookie (auto-stripped from URL), Origin CSRF checks, and CSP headers.
   - **Windows DPAPI** encrypted secret vault (`providers.dpapi`) — API keys never touch SQLite, logs, or UI responses.
   - Credential leak blocker (`polyoffice/data_guard.py`), Windows Job Object process-tree guard, and hardcoded system-folder + symlink/junction containment for the Agent.

### Requirements

| Requirement | Details |
| :--- | :--- |
| **Operating System** | **Windows 10 / 11 (64-bit)** *(for Windows DPAPI secret vault & Job Object process guard)* |
| **Python** | **Python 3.11 or newer** |
| **Python Dependencies** | **None required** (100% Python standard library) |
| **Browser** | Microsoft Edge or Google Chrome (auto-opens in native app window; any modern browser works via the local URL) |
| **AI Providers** | Optional — works offline out of the box in Mock mode, or connect Ollama / LM Studio / local CLIs / API keys |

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
     Double-click **`BASLAT_TEST.bat`** (or run `BASLAT_TEST.bat fresh` for a clean temporary profile).

3. **Connect Your AI Models**
   - Open the **Models (`Model`)** tab and click **Scan Local CLIs** to detect installed CLIs or local `Ollama` / `LM Studio` servers, or add any custom API / OpenAI-compatible provider.

4. **Start Developing Inside Your Project**
   - Pick **🤖 Agent** on the Welcome screen and tell the AI to create or edit files inside your project (e.g., *"Create `src/app.py` and `tests/test_app.py`"*). Files appear live in the Explorer and Code Editor with **1-click Undo**.

### Running Tests

All unit and integration tests run completely offline (loopback + synthetic mocks):

```powershell
python -B -m unittest discover -s tests -p "test_*.py"
```

Optional JavaScript syntax verification (requires Node.js):

```powershell
node --check polyoffice/web_ui/i18n.js
node --check polyoffice/web_ui/app.js
```

> **Note on `requirements.txt`:** No `pip install` is required to run PolyOffice Studio. `PyJWT[crypto]` is only optional for running legacy OAuth unit tests.

### Project Layout

```text
PolyOffice-Studio/
├── BASLAT.bat              # Windows 1-click launcher
├── BASLAT_TEST.bat         # Isolated offline test launcher
├── TEST.bat                # Unit test runner script
├── requirements.txt        # Zero mandatory runtime dependencies
├── docs/
│   └── ARCHITECTURE.md     # System architecture & security specification
├── polyoffice/
│   ├── __main__.py         # Entrypoint for `python -m polyoffice`
│   ├── web_server.py       # Loopback HTTP + SSE server & app window launcher
│   ├── agent_runtime.py    # Universal ReAct Agent loop (ws_* + fs_* + brain + pause/resume)
│   ├── pc_fs_tool.py       # Allowlisted filesystem guard, atomic 1-click Undo & audit log
│   ├── orchestrator.py     # Parallel multi-model DAG engine (pause/resume/terminate)
│   ├── auto_planner.py     # Complexity-scaled team planner & ModelPolicy
│   ├── memory_store.py     # Per-project multi-chat threads & shared memory (SQLite)
│   ├── second_brain.py     # Obsidian-compatible Markdown vault + SQLite FTS5 + graph
│   ├── providers/          # Antigravity, Codex, Gemini, Claude, Ollama, OpenAI-Compat, APIs
│   └── web_ui/             # Zero-build frontend (index.html, i18n.js, app.js, styles.css)
├── samples/skills/         # 15 curated SKILL.md modules
└── tests/                  # 920+ offline unit & integration tests
```

---

<a id="-türkçe"></a>
## 🇹🇷 Türkçe

### PolyOffice Studio Nedir?

PolyOffice Studio, **yalnızca Python 3.11+ standart kütüphanesiyle** (hiçbir zorunlu `pip` paketi olmadan) **%100 yerel (`127.0.0.1`)** çalışan ve Windows'ta doğrudan temiz bir Edge/Chrome uygulama penceresinde açılan çoklu yapay zeka çalışma istasyonudur.

Tek bir yapay zeka sağlayıcısına bağımlı kalmadan veya model/hesap değiştirdiğinizde konuşma bağlamını kaybetmeden; **proje dosyalarınız, sohbet geçmişiniz, ortak proje hafızanız ve Obsidian uyumlu 2. Beyin bilginiz** tamamen bilgisayarınızda saklanır.

### Temel Özellikler (`v1.3.0`)

1. **Üç Net Çalışma Modu (Başlangıç Kartları & Canlı Mod İpuçları)**
   - **💬 Doğrudan Sohbet (`Sohbet`)**: Tek modelle hızlı ve en az tokenlı konuşma (Gemini, Codex GPT, Claude, yerel Ollama, LM Studio, DeepSeek, OpenRouter vb.). Sohbet ortasında model değiştirseniz bile bağlam korunur.
   - **🤖 Evrensel Agent (`Agent` — Proje İçi & PC)**: Yerel Ollama / LM Studio modelleriyle bile çalışan model-bağımsız araç döngüsü:
     - **Proje İçinde Doğrudan Geliştirme (`ws_*`)**: AI'a doğrudan *"bu projede dosya oluştur / düzenle / test yaz"* diyerek aktif projeyi içeriden geliştirebilirsiniz. Dosyalar Gezgin ve Kod Editörü'nde anlık güncellenir, sohbet içinde tek tıkla **"Editörde Aç"** kartları ve **1-tık Geri Al (Undo)** yedekleri oluşur.
     - **İzinli Harici PC Klasörleri (`fs_*`)**: İsteğe bağlı olarak bilgisayarınızdaki belirli klasörlere okuma/yazma izni verebilirsiniz (CRLF / UTF-8 BOM korumalı, otomatik yedekli ve denetim günlükli).
   - **⚡ Çoklu Ajan Ekibi (`Ekip` — Paralel DAG)**: Görev zorluğuna göre model ve efor ölçekleyen planlayıcı + tam manuel ekip/görev editörü. Farklı modelleri eşzamanlı çalıştırır, çapraz-model QA denetimi yapar ve üretilen dosyaları diff önizlemesiyle veya **tek tıkla tümünü projeye uygula** butonuyla aktarır.

2. **Görev İlerlerken Tam Kontrol — Duraklat, Devam Et & Bitir/Kapat**
   - **⏸ Duraklat**: Çalışan **Agent** veya **Çoklu Ajan Ekibi** görevine güvenle kesme gönderip tamamlanan adımları kaybetmeden duraklatır.
   - **▶ Kaldığı Yerden Devam Et**: Tamamlanmış adımları tekrar çalıştırmadan tam kaldığı adımdan devam eder.
   - **⏹ Bitir & Kapat**: Çalışan veya duraklatılmış görevi tamamen sonlandırır ve o ana kadar üretilen çıktıları sohbete işler.

3. **Kusursuz Türkçe / İngilizce Dil Desteği (`TR | EN`)**
   - Üst çubuktaki **`TR | EN`** düğmesiyle sayfa yenilemeden tüm arayüzü anında İngilizce veya Türkçe yapabilirsiniz.
   - Seçilen dil doğrudan sohbet, Agent ve Danışman isteklerine iletilir; yapay zeka yanıtları arayüz dilinizle uyumlu gelir.
   - Üst çubuktaki **`?` Hızlı Başlangıç Rehberi** uygulamayı ilk kez kullananlar için 3 modu, görev kontrollerini ve kısayolları özetler.

4. **Uygulama Geneli 2. Beyin (`2. Beyin`) & Ortak Proje Hafızası**
   - Notlar **Obsidian uyumlu yerel `.md` dosyaları** olarak PARA klasörlerinde (`00_Inbox`, `10_Projects`, `20_Areas`, `30_Resources`, `40_Archives`) saklanır; yerel **SQLite FTS5** araması ve `[[wikilink]]` bilgi grafiğiyle sıfır internetle çalışır.

5. **Çoklu Sağlayıcı Motoru (Abonelik CLI · Yerel · API)**
   - **Yerel Abonelik CLI'ları (0 TL ek API):** Antigravity (`agy`), Codex (`codex`), Gemini CLI (`gemini`), Claude Code (`claude`).
   - **Yerel ve OpenAI-Uyumlu Sunucular:** Yerel **Ollama**, **LM Studio**, **vLLM**, **llama.cpp**, **DeepSeek**, **OpenRouter**, **Groq**, **Mistral**.
   - **Bütçe Korumalı Resmi API'ler** ve **Model / Efor Kullanım Kuralları**.

6. **Salt-Okunur Proje Danışmanı (`Danışman`) & Üst Düzey Güvenlik**
   - Sağ paneldeki Danışman projenin tüm geçmişini, ekip görevlerini, 2. Beyin notlarını ve proje dosyalarını salt-okunur inceler; dosya değiştirmez.
   - Yalnızca `127.0.0.1` bağlantısı, `HttpOnly` oturum çerezi, CSRF/CSP koruması, **Windows DPAPI** şifreli anahtar kasası, sır/anahtar sızıntı engeli ve sistem klasörü / symlink güvenlik duvarı her zaman aktiftir.

### Hızlı Başlangıç

1. **Projeyi indirin:**
   ```powershell
   git clone https://github.com/batuhan-elitok/PolyOffice-Studio.git
   cd PolyOffice-Studio
   ```

2. **Uygulamayı başlatın:**
   - **En kolay yol (Windows):** **`BASLAT.bat`** dosyasına çift tıklayın.
   - **Komut satırından:** `python -m polyoffice`
   - **İzole test / demo modu:** **`BASLAT_TEST.bat`**

3. **Testleri çalıştırın (tamamen çevrimdışı):**
   ```powershell
   python -B -m unittest discover -s tests -p "test_*.py"
   ```
