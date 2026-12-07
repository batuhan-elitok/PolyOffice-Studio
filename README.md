# PolyOffice v1.0.0-dev.2 — Çoklu Model (Antigravity Neon · Gemini · Claude · GPT · Ollama) AI Ofis

Öncelik **abonelik / resmî yerel CLI** (`agy` [Antigravity: Gemini 4 Neon / Carbon / Hydrogen & partner Claude], `codex`, `gemini`, `claude`) + yerel **Ollama**, ikinci öncelik **bütçe korumalı resmî API Key** (Gemini API, Anthropic API, OpenAI API) olacak şekilde birleşik çok-sağlayıcılı, otomatik + manuel düzenlenebilir paralel DAG mimarisi eklendi.

## Yeni Yetenekler

- **Otomatik + Manuel Ekip, Model ve Skill Planlayıcı (`polyoffice/auto_planner.py`)**:
  - Yönetici AI'a (ör. Gemini 4 Neon veya Codex GPT-5.4) görev verildiğinde tüm etkin sağlayıcı modellerini ve onaylı Skill havuzunu inceleyerek rol bazlı en uygun alt modelleri, **çapraz-model QA denetimini** (Geliştirici ve QA farklı model ailesinden) ve paralel DAG planını otomatik kurar.
  - **Tam Manuel Kontrol:** Kullanıcı planı başlatmadan önce (veya istediği anda) herhangi bir çalışanın rolünü, sağlayıcı hesabını, modelini, düşünme/efor seviyesini, Skill'lerini (checkbox ile), kilidini ve DAG görev/bağımlılıklarını elle düzenleyebilir.
- **Antigravity (`agy` · Gemini 4 Neon) + Codex + Gemini + Claude + Ollama + API Adaptörleri (`polyoffice/providers/`)**:
  - `AntigravityCliAdapter`: Resmî `agy -p --output-format stream-json --model gemini-4-neon-{low|medium|high|xhigh}` desteği (Gemini 4 Neon, Carbon, Hydrogen, 3.8 Flash ve partner Claude modelleri).
  - `CodexCliAdapter`, `GeminiCliAdapter`, `ClaudeCliAdapter`, `OllamaLocalAdapter` ve resmî REST/SSE API adaptörleri (`GeminiApiAdapter`, `AnthropicApiAdapter`, `OpenAiApiAdapter`).
  - Tüm CLI alt süreçleri Windows **Job Object** (`ProcessTreeGuard`) ile korunur; durdurma/zaman aşımında yetim süreç kalmaz.
- **Paralel DAG Orkestratörü & 256 KB Çok Dosyalı Diff/Yayın (`polyoffice/orchestrator.py`)**:
  - Bağımsız görevler aynı anda farklı sağlayıcılarda paralel çalışır, hesap-bazlı kota izolasyonu sağlanır, QA reddi durumunda sınırlı otomatik geliştirici revizyon döngüsü işler.
  - Ajanların ürettiği `<<<FILE: yol>>>...<<<END_FILE>>>` dosya çıktıları 256 KB'a kadar aşamalandırılır, unified diff ile incelenir ve tek onayla çalışma alanına atomik uygulanır.
- **Yenilenen Yüksek DPI Uyumlu Arayüz (`polyoffice/ui_widgets.py`, `polyoffice/multimodel_panel.py`)**:
  - Çift sekme karmaşası kaldırıldı; tek satır 3'lü görünüm seçici (**1 · Görev & Ekip Planı**, **2 · Canlı DAG & Dosyalar**, **3 · Sağlayıcılar**), otomatik alt satıra sarmalanan taşmasız araç çubukları (`WrapToolbar`), kartlı tasarım ve tek tıkla kopyalanabilir CLI kurulum komutları eklendi.

## Hızlı Başlangıç

- Masaüstünü açmak için `BASLAT.bat` çalıştırın → sol menüden **◈ Çoklu AI Ofis**.
- **3 · Sağlayıcılar (CLI · API)** → **Yerel CLI'ları Tara** → **Bulunanları Hesaplara Ekle**.
  - Antigravity CLI (`agy` — Gemini 4 Neon / Carbon / Hydrogen): `irm https://antigravity.google/cli/install.ps1 | iex` ardından `agy` ile giriş.
  - Gemini CLI (`gemini`): `npm install -g @google/gemini-cli` ardından `gemini` ile giriş.
  - Claude Code CLI (`claude`): `npm install -g @anthropic-ai/claude-code` ardından `claude login`.
- **1 · Görev & Ekip Planı** → **Örnek Skill'leri Yükle** → hedefi yaz → **Yönetici AI ile Planla** (veya **Hızlı Plan (Yerel)**) → istersen ekibi/modelleri/Skill'leri manuel düzenle → **Planı Başlat**.
- Testler: `python -B -m unittest discover -s tests -p "test_*.py"`

---

# PolyOffice v0.9.9.19.2 (Tarihsel Taban)

GPT doğrudan katalog ve Codex bağlantı tanısı ayrı; gerçek model gönderimi kapalı. [Rapor](docs/V0.9.9.19.2.md) · [Windows Codex kabulü](docs/CODEX_CONNECTION_ACCEPTANCE.md).

# PolyOffice v0.9.9.19.1

Çok ajanlı ofis bağlamında atanmış Skill’ler korunur; eksik geçmiş açıkça işaretlenir. Gerçek model gönderimi ve aday yürütme kapalı. [Güncel rapor](docs/V0.9.9.19.1.md).

## Başlatma

Windows'ta `BASLAT.bat` yerel masaüstünü, `BASLAT_TEST.bat` test ortamını açar. Yerel simülasyon, çalışma alanı ve kayıtlı görevler bağımsız kullanılabilir. Windows DPAPI ve yerel App Server entegrasyonu testlerinde sentetik kimlik ve loopback yanıtları kullanılır.

## Çevrimdışı kullanım

- QA onaylı tek dosya adayı, mevcut çalışma alanı referansları doğrulandığında kullanıcı onayıyla yayımlanabilir. Çok dosyalı aday için değişiklik ZIP'i hazırlanır.
- **BAKIM.bat**: tüm uygulama ve dış editörler kapalıyken iki SQLite dosyası ve çalışma alanı için ZIP yedeği, yeni klasöre geri yükleme ve isteğe bağlı şema/indeks yükseltme. Hesap kasası dışarıda kalır; ZIP şifreli değildir. Bkz. [bakım ve migrasyon raporu](docs/V0.9.9.11.md).
- `SELFDEV.bat inspect` ve `prepare` statik kaynak önizlemesi üretir. Güven kökü modüllerine aday değişikliği reddedilir. Aday kodunun yürütülmesi ve kurulum devre dışıdır.
- `CLI_KONTROL.bat` metaveri içindir. Gerçek model yolları ve eski pilotlar engellidir.

- Canlı ofiste **Test ZIP**: durdurulmuş tamamlanmış/başarısız araçlı görevin seçili aday dosyalarını test paketi olarak dışa aktarır; yürütme veya yayın onayı değildir. [Güncel rapor](docs/V0.9.9.18.1.md).

## Güncel kanıt ve tarihçe

[Windows güvenlik entegrasyonu](docs/SECURITY_INTEGRATION_REPORT.md) · [Antigravity durum listesi](docs/ANTIGRAVITY_STATUS.md) · [UI ölçümleri](docs/UI_INTEGRATION_REPORT.md) · [Yedekleme](docs/BACKUP_INTEGRATION_REPORT.md) · [Durum](docs/STATUS.md) · [Kararlar](docs/DECISIONS.md)

Önceki sürüm notları docs altında tarihsel kayıt olarak saklanır.

## Bakım komutları

`python -B -m polyoffice.backup_bundle create <veri-dizini> <yeni.zip> --closed`

`python -B -m polyoffice.backup_bundle restore <yedek.zip> <yeni-dizin> --upgrade`

`BASLAT.bat --data-dir "<yeni-dizin>"` geri yüklenen kopyayı hesap özellikleri olmadan açar; bu, salt okunur önizleme değil, düzenlenebilir bir test kopyasıdır. Orijinal dizine otomatik geçiş yapılmaz.

Windows kabulü ve performans ölçümü için [bakım denetimine](docs/MAINTENANCE_INTEGRATION_REPORT.md), sağlayıcılar için [mimari değerlendirmeye](docs/PROVIDER_ARCHITECTURE_REVIEW.md) bakın.

## v0.9.9.12

Yayın geçici dosyası, Skill atama/sürüm değişimi, sayısal kredi tanılaması ve bakım arayüzü regresyonları giderildi veya sertleştirildi. [Yeni sürüm raporu](docs/V0.9.9.12.md). Canlı sağlayıcı gönderimi ve aday kod yürütme hâlâ kapalı.

## v0.9.9.13 — sağlayıcı sınırı

`python -B -m polyoffice.provider_adapter` statik sağlayıcı geliştirme durumunu gösterir. Codex CLI ve SIWC tur çağrıları ortak adaptör sınırından geçer. Ollama NDJSON protokolü yalnız sentetik loopback testleriyle doğrulanmıştır. Yerel/bulut gerçek gönderimleri ve aday kod yürütme kapalıdır. [Sürüm raporu](docs/V0.9.9.13.md).

## v0.9.9.14 — Dosya işlemleri ve test paketi

Gezgin sağ tık: dosya yeniden adlandırma/taşıma, boş klasör taşıma/silme, kalıcı dosya silme ve test paketi hazırlama. Önce ilgili editörleri kaydedip kapatın; açık canlı görev varsa taşıma/silme reddedilir. Hedef üzerine yazılmaz. Dolu klasörler ve case-only yeniden adlandırma desteklenmez. Silme geri alınamaz.

Test paketi için Python kaynakları ile kökte `test_*.py` veya RTL kaynakları ile kökte `tb.v` seçin; imaj için `ad@sha256:<64 hex>` girin. Bu yalnız kaynak ve önerilen politika ZIP'i oluşturur; hiçbir imaj indirilmez, aday çalıştırılmaz, izolasyon veya simülasyon sonucu iddia edilmez. ZIP şifreli değildir. [Sürüm raporu](docs/V0.9.9.14.md).

## v0.9.9.15 — Eşleştirilmiş kaynak/veri kurtarma paketi

Yeni çevrimdışı `polyoffice.release_bundle` CLI'sı kaynak ZIP (veya SELFDEV önizleme ZIP'i) ile mevcut doğrulanmış veri yedeğini aynı paket kimliğine bağlar. Kaynak ağacı karşılaştırması dosya bazında ekleme, silme ve değişiklik hash'lerini gösterir. Aday kodu açıp çalıştırmaz.

```text
python -B -m polyoffice.release_bundle source <kaynak.zip>
python -B -m polyoffice.release_bundle compare <eski-kaynak.zip> <yeni-kaynak.zip>
python -B -m polyoffice.release_bundle create <kaynak.zip> <veri-yedegi.zip> <yeni-cift.zip> --confirmed
python -B -m polyoffice.release_bundle inspect <cift.zip>
python -B -m polyoffice.release_bundle recover <cift.zip> <yeni-kurtarma-dizini> --expected-pair <pair_sha256> --confirmed
```

Önce tüm yazıcılar kapalıyken normal BAKIM yedeği alın. Paket seçimi kaynak ve veri uyumluluğunu otomatik kanıtlamaz; operatör doğru çifti seçmelidir. `recover` yeni bir klasörde `source.zip`, `data.zip`, geri yüklenmiş `data/` ve en son `RECOVERY_READY.json` üretir. Aktif uygulamayı kurmaz, çalıştırmaz veya yönlendirmez. v0.9.9.17 itibarıyla kurtarma önce özel staging alanında tamamlanır, hedef üzerine yazılmadan tek adımda yayımlanır. Kesintide kalan staging klasörlerini kullanmayın. Hesap kasası veri yedeği dışında kalır; paket şifreli/imzalı değildir ve hassas proje geçmişi içerebilir. Test iddiası `--claim <json> --log <utf8-log>` ile bağlanabilir; yalnız hash eşleşmesi, bağımsız kanıt değildir. [Ayrıntılar](docs/V0.9.9.15.md).

## v0.9.9.16 — Test ZIP doğrulaması ve sentetik Docker deneyi

`python -B -m polyoffice.test_execution inspect <test.zip>` kaynakları ve manifesti yeniden doğrular. Manifestteki komutlar çalıştırılmaz; izinli komutlar ve politika kaynaklardan yeniden üretilir. Sonuç her zaman aday yürütmeyi engeller.

Bağımsız denetçi için ayrı bir sentetik deney komutu vardır:

```text
python -B -m polyoffice.test_execution probe --docker <mutlak-docker-yolu> --image <yerelde-mevcut-guvenilen-imaj@sha256:64hex> --confirm-fixture
```

Yalnız güvenilir, önceden kurulmuş yerel Docker ve imajla, bağımsız inceleme sonrası çalıştırılmalıdır. İmaj indirme veya kurulum yapmaz; aday kodu, gerçek proje veya hesap verisi almaz. Linux konteyner motoru gerektirir. Docker soketi/daemon ve imajın güvenilirliği bir önkoşuldur, bu komut bunu kanıtlamaz. `fixture_passed` yalnız sabit sentetik deneyin sonucudur; `isolation_verified` daima false ve aday yürütme kapalıdır. Windows bind yol dönüşümü veya farklı inspect şeması doğrulanamazsa deney reddedilir. `cleanup: unconfirmed` durumunda rapordaki konteyner adı bağımsız incelenmelidir; otomatik tekrar yapılmaz. [Ayrıntılar](docs/V0.9.9.16.md).

## v0.9.9.17 — Regresyon ve kurtarma güvenilirliği

Antigravity v0.9.9.16 denetiminin ilk düzeltme paketi. Basic kimlik filtresi sıradan teknik İngilizceyi reddetmez; gerçek Basic header ve Base64 kullanıcı/parola deseni kontrol edilir. Verilog `.V`/`.SV` dosyaları artık komut listesine dahil edilir, `/src` include yolu eklenir. Eski Verilog test ZIP'lerini yeniden üretin; eski komutlar otomatik kabul edilmez. Python kaynak uzantısı `.py`, Verilog testbench adı `tb.v` kalır. `release_bundle inspect` salt-okunur kaynak için ayrı `--work-dir <mevcut-yazilabilir-dizin>` alabilir. Kurtarma Windows/Linux üzerinde doğrulanan özel staging dizininden üzerine yazmadan yayımlanır; hedefte kısmi kopya bırakmamak için diğer platformlarda güvenli rename desteği yoksa reddedilir. `TEST.bat` günlükleri TEMP altında tutar. Gerçek sağlayıcılar, Docker aday çalıştırma ve aktif sürüm değişikliği kapalıdır. [Sürüm raporu](docs/V0.9.9.17.md).

## v0.9.9.17.1 — Şema ve Blueprint

Yeni veritabanları güncel indekslerle başlar; mevcut veriler otomatik yükseltilmez. Blueprint SQL sorguları toplulaştırıldı. Hardlink fixture izin kısıtları ve scratch tanısı iyileştirildi. Windows case-only rename kodu gerçek NTFS kabulü bekliyor. 823 test: 803 benzersiz PASS, 20 ortam SKIP (68 UI testi ayrı süreçlerde). Tek süreç UI discover iki kez takıldı; kök neden açık. [Sürüm raporu](docs/V0.9.9.17.1.md). Canlı gönderim ve aday yürütme kapalı.

## v0.9.9.18 — İzolasyon deneyi ve test paketi

WSL2 mount ve Linux rootless uyumluluk kodu, nonce, seccomp, güvenli çalışma dizini ve çoklu dosya seçici. [Güncel rapor](docs/V0.9.9.18.md). 831 test: 811 PASS, 20 ortam SKIP. Gerçek Docker ve aday yürütme doğrulanmadı; canlı gönderim kapalı.
