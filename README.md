# PolyOffice Studio

[![CI](https://github.com/batuhan-elitok/PolyOffice-Studio/actions/workflows/ci.yml/badge.svg)](https://github.com/batuhan-elitok/PolyOffice-Studio/actions/workflows/ci.yml) [![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](./LICENSE) ![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)

> **Your private, all-in-one AI workspace on Windows** — bring your existing **Gemini, Antigravity, ChatGPT (Codex), Claude, and local AI (Ollama / LM Studio)** subscriptions into a single desktop studio with **multi-account auto-failover**, an **automatic Neural Second Brain**, **29 ready-to-use Skills**, **in-project AI coding with 1-click Undo**, and full **English / Turkish** support.

**[🇬🇧 English](#english) · [🇹🇷 Türkçe](#turkce)**

---

<a id="english"></a>
## 🇬🇧 English

### Why PolyOffice Studio?

Most people jump between separate browser tabs for ChatGPT, Gemini, Claude, and local models — losing context every time they switch tools, hit a quota limit, or start a new chat.

**PolyOffice Studio** solves this by putting **every AI you already use into one private desktop studio** that runs 100% on your own computer:

- **Never lose your memory when switching models or accounts** — Start a project with Gemini, continue with ChatGPT, debug with Claude, or go offline with Ollama. Your project files, chat threads, shared memory, and Second Brain stay right where they are.
- **No extra API bills required** — Connect your existing Google, ChatGPT, and Claude subscriptions directly via browser sign-in, or run completely free local models on your own GPU/CPU.
- **Zero complicated setup** — Runs natively with Python 3.11+ (no heavy packages or build tools needed) and opens in its own clean desktop window.

---

### What Makes It Different?

#### 1. Multi-Account Support & Automatic Quota Failover (Zero API Keys)
- **Connect multiple accounts side-by-side:** Have two Google accounts, or both a personal and work ChatGPT/Claude subscription? Add them directly through official browser sign-in — no API keys needed.
- **Isolated profiles & custom names:** Each extra account stays signed in inside its own isolated profile and can be renamed however you like (e.g., *Personal Gemini*, *School Gemini*, *Work GPT*). Accounts are cleanly grouped by provider (**Google Gemini**, **OpenAI / GPT & Codex**, **Anthropic Claude**, **Local & Custom**).
- **Automatic failover:** Turn on **Auto Account Switch** — when one account hits its quota limit, PolyOffice automatically continues your work on a backup account in the same provider family, without ever silently switching to a paid API.

#### 2. Automatic Neural Second Brain (`2. Beyin`)
- **Learns automatically as you chat (zero extra tokens):** As you make decisions, state preferences, or define project rules, PolyOffice quietly captures them into a linked knowledge web on your machine.
- **Smart, low-token recall:** When you ask something later, PolyOffice follows the relevant branches of your Second Brain and sends only the compact facts the AI needs — giving you personalized answers faster and with far fewer tokens.
- **You are always in control:** Browse, search, edit, or delete any note anytime (saved as standard Markdown files compatible with **Obsidian**). Want a fresh, unbiased answer? Simply toggle Second Brain off or say *"don't use second brain"* in your message.
- **Also available standalone (MCP):** Want to use this exact live memory vault directly inside **Codex**, **Antigravity**, **Claude Code**, or **Cursor** without opening the full desktop studio? Check out the companion [**PolyOffice Second Brain (Standalone MCP)**](https://github.com/batuhan-elitok/PolyOffice-Second-Brain) repository — both tools sync against the same live vault concurrently.

#### 3. Three Work Modes for Every Kind of Task
- **💬 Direct Chat:** Fast, low-token conversation with any single model. Ideal for everyday questions, brainstorming, and quick coding help.
- **🤖 Universal Agent (In-Project & PC):** Turn any model — even local Ollama or LM Studio models — into a hands-on assistant that can create, read, edit, and organize files **directly inside your active project** or inside **specific PC folders you explicitly allow**. Every file change creates an automatic backup with **1-click Undo**, and you can choose how deeply the Agent works (8, 16, 32, or 60 steps).
- **⚡ Multi-Agent Team:** For complex projects, a Manager AI plans the work, assigns specialists across different models (for example, Gemini for architecture, GPT for coding, Claude for review), runs independent steps in parallel, and lets you preview diffs or apply all generated files to your project in **1 click**.

#### 4. Full Control Mid-Task: Pause, Resume & Finish
- Never feel trapped watching a long task run. You can **⏸ Pause** an Agent or Multi-Agent Team at any moment, review progress, and **▶ Resume** right where it stopped — or **⏹ Finish & Close** cleanly while keeping all results produced so far.

#### 5. 29 Ready-to-Use Skills & Flexible Skill Stacking
- Includes **29 curated Skill modules** (covering structured *Superpowers* workflows like brainstorming, systematic debugging, TDD, security audits, Unity game dev, API design, UI/UX, and friendly everyday assistant styles) organized into **6 clear categories**.
- Attach up to **200 Skills per chat** (automatically packed within the 48 KB active prompt context budget, with a clear UI notice if any Skill is skipped), or create your own reusable Skills inside the studio.

#### 6. Project Organization, Built-in Advisor & Bilingual UI
- **Multiple chats inside every project:** Keep separate threads for architecture, backend, UI, or experiments inside the same project — all sharing the same workspace files and project memory.
- **Read-Only Project Advisor:** An always-ready side panel where you can ask questions about your project's files, chats, and history without any risk of changing files.
- **Instant `TR | EN` Language Switch:** Switch the entire interface and AI response language between English and Turkish in one click.
- **Model & Effort Rules:** Easily block or allow specific providers, models, or reasoning effort levels (Low / Medium / High / Max) to save quota and stay in control.

#### 7. Privacy & Safety Built In
- **100% local & private:** Everything lives on your PC (`127.0.0.1`) — no external telemetry, no cloud database holding your chats.
- **Encrypted key storage:** Any optional API keys are encrypted with **Windows DPAPI** and never exposed in logs or plain text.
- **Strict safety boundaries:** Built-in credential leak blocking, read-only defaults for external tools, explicit confirmation before applying changes, and hardcoded protection against modifying sensitive OS folders.

---

### Requirements

| Requirement | Details |
| :--- | :--- |
| **Operating System** | **Windows 10 / 11 (64-bit)** |
| **Python** | **Python 3.11 or newer** |
| **Extra Packages** | **None required** (runs purely on Python's built-in library) |
| **Browser** | Microsoft Edge or Google Chrome (opens automatically as a clean app window) |
| **AI Accounts** | Optional — works offline right away in Demo/Mock mode, or connect your existing Gemini / Antigravity / ChatGPT / Claude subscriptions, local Ollama / LM Studio, or API keys |

### Quick Start

1. **Download the project**
   ```powershell
   git clone https://github.com/batuhan-elitok/PolyOffice-Studio.git
   cd PolyOffice-Studio
   ```

2. **Launch PolyOffice Studio**
   - **Console-Free Desktop Launch (recommended):** Double-click **`BASLAT.vbs`**, or run **`MASAUSTU_KISAYOL_OLUSTUR.bat`** once (or click **`📱 Phone → Create Desktop Icon`** inside the app) to add a **`PolyOffice Studio`** Desktop shortcut that launches directly via `pythonw.exe -B -m polyoffice.web_server` (WSH-free, falling back to `BASLAT.vbs` if needed) with **zero CMD window**.
   - **Console Debug Mode:** Run **`BASLAT.bat --console`** whenever you explicitly want live terminal logs (or **`BASLAT_TELEFON.bat`** for console + Wi-Fi Phone Access).
   - **Safe Sandbox / Test Mode** *(separate test profile, external AI calls disabled)*: Double-click **`BASLAT_TEST.bat`**.

3. **Monitor & Reply from Your Phone (Optional, Same Wi-Fi)**
   - Click **`📱 Phone`** in the top bar → **`Enable Phone Access & Generate QR`** and scan the locally generated QR code with your phone camera. Check live status, quota limits, and send replies right from your phone — turn off anytime in 1 click.

4. **Connect Your Accounts**
   - Go to the **Models** tab.
   - Click **Scan Local CLIs** to auto-detect installed tools (Antigravity, Codex, Gemini CLI, Claude Code, Ollama), or use **`+ Gemini` / `+ GPT` / `+ Claude`** to sign in with extra accounts directly through your browser.

5. **Start Working**
   - Pick **Chat**, **Agent**, or **Team** on the main screen, choose your model, attach any Skills you like, and go. Click **`?`** in the top bar anytime for the built-in Quick Start guide.

### Running Tests (Offline)

```powershell
python -B -m unittest discover -s tests -p "test_*.py"
```

### License

PolyOffice Studio is licensed under the [GNU General Public License v3.0 (GPL-3.0)](./LICENSE).

---

<a id="turkce"></a>
## 🇹🇷 Türkçe

*[⬆ Jump to English](#english)*

### PolyOffice Studio Nedir?

Günümüzde çoğu kişi ChatGPT, Gemini, Claude ve yerel yapay zeka modelleri arasında sürekli sekme değiştiriyor — her model veya hesap değiştirdiğinde konuşma geçmişini, proje bağlamını ve kişisel tercihlerini baştan anlatmak zorunda kalıyor.

**PolyOffice Studio**, kullandığın tüm yapay zekaları **bilgisayarında %100 yerel çalışan tek bir masaüstü stüdyoda** birleştirir:

- **Model veya hesap değiştirsen de hafıza silinmez:** Bir projeye Gemini ile başlayıp ChatGPT ile kod yazabilir, Claude ile inceleyip yerel Ollama modeliyle çevrimdışı devam edebilirsin. Tüm proje dosyaların, sohbetlerin ve 2. Beyin bilgin yerinde kalır.
- **Ek API faturası gerekmez:** Mevcut Google (Gemini / Antigravity), ChatGPT (Codex) ve Claude aboneliklerini doğrudan tarayıcı girişiyle bağlayabilir ya da kendi bilgisayarında ücretsiz yerel modeller çalıştırabilirsin.
- **Zahmetsiz kurulum:** Yalnızca Python 3.11+ ile çalışır (ek paket kurulumu gerektirmez) ve Windows'ta kendi temiz uygulama penceresinde açılır.

---

### Öne Çıkan Farklılıklar

#### 1. Çoklu Hesap Desteği & Otomatik Kota Geçişi (API Key Olmadan)
- **Birden fazla hesabı yan yana bağla:** 2 farklı Google hesabın ya da kişisel + iş ChatGPT/Claude aboneliğin mi var? API anahtarıyla uğraşmadan, doğrudan resmî tarayıcı giriş ekranıyla ek hesaplarını bağlayabilirsin.
- **İzole profiller ve özel isimlendirme:** Eklenen her hesap ayrı bir izole profilde oturumunu korur; hesaplara **`✎`** ile istediğin adı verebilirsin (*Kişisel Gemini*, *Okul Hesabı*, *İş GPT* gibi). Tüm hesaplar **Google Gemini**, **OpenAI / GPT & Codex**, **Anthropic Claude** ve **Yerel & Özel Modeller** grupları altında derli toplu listelenir.
- **Otomatik Hesap Değiş:** Bir hesabın kotası dolduğunda PolyOffice çalışmanı aynı ailedeki yedek hesaba otomatik olarak geçirip kaldığı yerden devam eder — üstelik senin açık onayın olmadan asla ücretli API'ye geçmez.

#### 2. Otomatik Sinir Ağı 2. Beyin (`2. Beyin`)
- **Sen konuştukça kendiliğinden öğrenir (ek token harcamaz):** Kararlarını, kodlama alışkanlıklarını, sevdiğin araçları ve proje kurallarını sohbet sırasında otomatik olarak yerel bir bilgi ağına (`[[bağlantılı]]` notlar halinde) kaydeder.
- **Az token, tam isabetli yanıtlar:** Daha sonra yeni bir şey sorduğunda tüm geçmişi göndermek yerine bu sinir ağındaki ilgili dalları takip edip yalnızca gerekli özet bilgileri modele aktarır — hem çok daha az token harcar hem de seni tanıyan yanıtlar verir.
- **Kontrol tamamen sende:** İstediğin notu düzenleyebilir veya silebilirsin (notlar **Obsidian** uyumlu standart Markdown dosyaları olarak tutulur). Tamamen bağımsız ve sıfırdan bir yanıt istediğinde arayüzden kapatabilir veya mesajına *"2. beyini kullanma"* yazabilirsin.
- **Bağımsız MCP sürümü de mevcut:** Masaüstü stüdyoyu açmadan doğrudan **Codex**, **Antigravity**, **Claude Code** veya **Cursor** içinde aynı canlı hafıza kasasını kullanmak istersen [**PolyOffice Second Brain (Bağımsız MCP)**](https://github.com/batuhan-elitok/PolyOffice-Second-Brain) reposuna göz atabilirsin — iki araç aynı kasayla eşzamanlı çalışır.

#### 3. Her İşe Uygun 3 Net Çalışma Modu
- **💬 Doğrudan Sohbet:** Tek modelle hızlı, sade ve en düşük token tüketimli sohbet. Günlük sorular, fikir geliştirme ve hızlı destek için birebir.
- **🤖 Evrensel Agent (Proje İçi & PC):** Yerel Ollama / LM Studio modelleri dahil her yapay zekayı gerçek bir asistana dönüştürür. Aktif proje içinde doğrudan dosya oluşturup düzenleyebilir, istersen yalnızca senin izin verdiğin bilgisayar klasörlerinde işlem yapabilir. Her dosya değişikliğinden önce otomatik yedek alır ve **tek tıkla Geri Al (Undo)** sunar. Görev derinliğini ihtiyacına göre (8, 16, 32 veya 60 adım) seçebilirsin.
- **⚡ Çoklu Ajan Ekibi:** Büyük ve karmaşık işlerde Yönetici AI işi parçalara böler, farklı modellerden uzmanlar atar (ör. planlama için Gemini, kodlama için GPT, kalite kontrol için Claude), bağımsız adımları paralel çalıştırır ve çıkan tüm dosyaları önizleme + **tek tıkla projeye uygula** kolaylığıyla teslim eder.

#### 4. Görev Ortada İken Tam Kontrol: Duraklat, Devam Et & Bitir
- Uzun süren bir Agent veya Ekip görevini istediğin anda **⏸ Duraklat** ile kesebilir, yapılanları inceleyip **▶ Devam Et** diyerek tam kaldığı adımdan sürdürebilir veya **⏹ Bitir & Kapat** ile o ana kadar üretilen sonuçları koruyarak kapatabilirsin.

#### 5. 29 Hazır Skill Kütüphanesi & Esnek Skill Birleştirme
- Beyin fırtınası, sistematik hata ayıklama, test odaklı geliştirme, güvenlik denetimi, Unity oyun geliştirme, arayüz tasarımı ve samimi günlük asistan gibi **6 kategoriye ayrılmış 29 hazır Skill** uygulamayla birlikte gelir.
- Bir sohbete veya Agent görevine **200'e kadar Skill** bağlayabilir (doğrudan sohbette 48 KB aktif bağlam bütçesine göre sıralanır, bütçe aşılırsa arayüz hangi Skill'in atlandığını açıkça bildirir), kendi özel Skill'lerini de oluşturup onaylayabilirsin.

#### 6. Proje İçi Çoklu Sohbet, Salt-Okunur Danışman & Çift Dil (`TR | EN`)
- **Her projede ayrı sohbet başlıkları:** Aynı proje içinde mimari, arayüz, hata ayıklama gibi ayrı sohbetler aç; hepsi ortak proje dosyalarını ve ortak hafızayı paylaşsın.
- **Salt-Okunur Proje Danışmanı:** Sağ paneldeki Danışman projenin dosyalarını, geçmişini ve 2. Beyin notlarını görerek sorularını yanıtlar — hiçbir dosyayı değiştirmez.
- **Tek Tıkla İngilizce / Türkçe:** Üst çubuktaki **`TR | EN`** butonuyla hem arayüzü hem yapay zeka yanıt dilini anında değiştirebilirsin.
- **Model & Seviye Kullanım Kuralları:** İstemediğin sağlayıcıları, modelleri veya düşünme seviyelerini (Düşük / Orta / Yüksek / Maks) tek panelden kapatıp kotanı koruyabilirsin.

#### 7. Gizlilik & Güvenlik Öncelikli Tasarım
- **%100 bilgisayarında kalır:** Sohbetlerin, notların ve proje dosyaların harici bir sunucuda saklanmaz; uygulama yalnızca yerel `127.0.0.1` üzerinde çalışır.
- **Şifreli kasa:** İsteğe bağlı girilen API anahtarları **Windows DPAPI** ile şifrelenir; loglarda veya düz metin dosyalarda asla görünmez.
- **Güvenlik duvarları:** Şifre/anahtar sızıntısı engelleyici, hassas sistem klasörlerine erişim kilidi ve kritik işlemlerde açık kullanıcı onayı standart olarak aktiftir.

---

### Gereksinimler & Hızlı Başlangıç

- **Sistem:** Windows 10 / 11 (64-bit) ve **Python 3.11+** *(ek `pip` paketi gerekmez)*

1. **Projeyi indir:**
   ```powershell
   git clone https://github.com/batuhan-elitok/PolyOffice-Studio.git
   cd PolyOffice-Studio
   ```
2. **Uygulamayı başlat:**
   - **Konsolsuz Masaüstü Başlatma (önerilen):** Doğrudan **`BASLAT.vbs`** dosyasına çift tıkla veya bir kez **`MASAUSTU_KISAYOL_OLUSTUR.bat`** çalıştır (ya da uygulama içinden **`📱 Telefon → Masaüstü Kısayolu Oluştur`**) — doğrudan `pythonw.exe -B -m polyoffice.web_server` üzerinden (WSH gerektirmeden, gerekirse `BASLAT.vbs` yedeğiyle) hiç siyah CMD penceresi açmadan başlar.
   - **Konsollu Hata Ayıklama Modu:** Canlı terminal çıktısı görmek istediğinde **`BASLAT.bat --console`** (veya konsol + Wi-Fi telefon erişimi için **`BASLAT_TELEFON.bat`**) çalıştır.
   - **İzole test / deneme modu:** **`BASLAT_TEST.bat`**.
3. **Telefondan Takip Et & Yanıt Ver (İsteğe Bağlı, Aynı Wi-Fi):**
   - Üst çubuktan **`📱 Telefon`** → **`Telefon Erişimini Aç & QR Kod Üret`** tıkla, QR kodu telefon kamerasıyla okut. Canlı görevleri, kotaları ve yanıtları telefondan görüp yeni mesaj gönder; istediğin an tek tıkla kapat.
4. **Hesaplarını bağla:**
   - **Model** sekmesinden **Yerel CLI'ları Tara** butonuna tıkla veya **`+ Gemini` / `+ GPT` / `+ Claude`** ile tarayıcıdan ek hesaplarını bağla.
5. **Çalışmaya başla:**
   - Ana ekrandan **Sohbet**, **Agent** veya **Ekip** modunu seç. İlk kullanım için üst çubuktaki **`?`** rehberine göz atabilirsin.

### Çevrimdışı Testleri Çalıştırma

```powershell
python -B -m unittest discover -s tests -p "test_*.py"
```

### Lisans

PolyOffice Studio [GNU Genel Kamu Lisansı v3.0 (GPL-3.0)](./LICENSE) ile lisanslanmıştır.
