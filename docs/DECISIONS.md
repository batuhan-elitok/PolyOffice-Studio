# v0.9.9.6.1 kararları

- Seçili referansları yayın anında yeniden doğrula; doğrudan çok dosyalı yayın yerine değişiklik paketi.
- Skill üst sınırı atama ve canlı profilde ortak. Açık canlı görev çalışan arşivini engeller; masaüstü dispatch kayıtlı etkin çalışanı tekrar doğrular.
- CLI hesap bağlama ve OS izolasyonu çözülmüş sayılmaz; self-development ve otomatik release yok.

# v0.9.9.6 kararları

- Model, kayıtlı organizasyon ve Skill metaverisinden en çok dört öneri çıkarır. Bir ayrı CLI turu; uygulama hiçbir model çağrısı yapmadan insan onayı, yerel transaction, değişmemiş ekip fingerprint ve job ID replay koruması ile gerçekleşir. Mevcut görevler üzerinde ekip mutasyonu yok. Uygulama sonrası yeni görev ayrı onaylıdır.
- QA okumakla onaylamış olmaz. Açık qa_review kararı ve güncel manifest/yazım makbuzları gerekir. Ret veya eksik karar kabul değildir. Eski onaysız adaylar geriye dönük olarak yayınlanamaz.
- Cache girdi çiftinde cached > input bilinmeyendir; sıfır veya bilinen olarak raporlanmaz. Gerçek kota tasarrufu ölçülmedi.
- Ayrı CLI süreci hesap ve OS okuma izolasyonu açık, harcama kapıları gevşetilmedi. Self-development bu sürümde yok.

# v0.9.9 kararları

- Kullanıcı CLI testinin olumlu sonucu nedeniyle yerel kişisel CLI yürütmesi ana Canlı Ofis adaptörü; eski SIWC REST rotası normal kullanımda kapalı. Harcama yetkisi yeni rotaya taşınmaz: CLI sıfır kredi ve otomatik yükleme kapalı manuel teyidi, ayrı kısa onay, çağrı sınırı ve mevcut hesap kontrolü.
- İstek stdin ve sabit güvenlik ayarları; native araçları kapatma; açıkça seçilmiş aday dosya içeriği, JSON araç makbuzları. Tam OS izolasyonu değildir.
- Thread kimliği iş+ajan kapsamında; yalnızca tamamlanmış aşamadan resume; belirsiz tur tekrar yok. Gerçek kullanım yoksa sahte metrik yok.
- V1 öncesi ilk CLI pilotu, ayrı ekip pilotu, canlı kota/misyon ve Windows kabulü zorunlu. Ayrıntılar V0.9.9.md.

# PolyOffice mimari kararları

## v0.9.8 · OAuth tanılaması

Kalıcı yenileme reddinde yalnız izinli sağlayıcı kodu DPAPI kaydında saklanır. Kullanılamaz tokenlar temizlenirken mevcut istemci ve hesap kimliği korunur. OAuth imza doğrulama bağımlılığı yenilemeden önce denetlenir. Metaveri tanılamasının çıkarım yolu yoktur. [Bağlantı raporu](LIVE_CONNECTION_REPORT.md)

## Aşama 1 · Uygulanan kararlar

1. **Kimlik.** Her kurulumun kalıcı, opak bir host kimliği var. Dinamik kayıttan gelen istemci kimliği doğrulanmış OIDC subject ile bağlanır. E-posta anahtar olarak kullanılmaz. Kod değişiminde PKCE S256, her denemeye özgü state/nonce, imza algoritması sabitlemesi ve OpenAI JWKS doğrulaması kullanılır. Sabit HTTPS uç noktalarında yönlendirme reddedilir. Kullanıcının mevcut Codex kimlik dosyasına ihtiyaç yoktur.
2. **Saklama ve yenileme.** Windows kullanıcı kapsamlı DPAPI ile korunan kasa SQLite dosyasından ayrıdır. Geçici dosyaya yalnız şifreli veri yazılır ve kasa atomik değiştirilir. Dosya kilidi, ayrı süreçlerin aynı dönen refresh tokenı eşzamanlı kullanmasını engeller. Yenileme, erişim gerektiğinde süre sonuna yaklaşınca çalışır. Ağ hatası kaydı korur, kesin geçersiz refresh yanıtı kimlik kaydını tutup kullanılamaz tokenları temizler. Hesap değiştirme seçili kaydı yeniden doğrular.
3. **Harcama ve onay.** Üretim adaptöründe tek model rotası OAuth ile resmî ChatGPT plan sağlayıcısıdır. Ayrı harcama kanıtı hesap ve verilmiş istemci kimliğiyle eşleşmeli, güncel olmalı, krediyi açıkça engellemeli ve kapasite teyit edilmelidir. Onay 120 saniye geçerli ve kuyruktaki tek işlemle sınırlıdır. Gönderim öncesi kontroller tekrarlanır. Testlerde enjekte edilen politika, üretim CLI'ından seçilemez. Resmî uygulama politikası güvenilir biçimde okunamadığı sürece varsayılan kaynak kanıt üretmez.
4. **Oturum ve kalıcılık.** Önceki görev veritabanı biçimi korunur. Konuşmalar ayrı WAL veritabanında yaşar. Ajan kimliği proje içinde kalıcı UUID'dir. Oturumda sağlayıcı, hesap, departman, model ve efor sabittir. Bir oturumun aynı anda tek açık işlemi olabilir. Gönderim niyeti ve alınan uzak tur kimliği ayrı güvenli adımlarda kaydedilir. Kabulden sonra kopan akış otomatik tekrarlanmaz. Salt okunur uzlaştırma yalnız eşleşen thread/tur için kesin terminal sonucu kullanır. Onay kimliği bile alınamamış belirsiz iş inceleme bekler.
5. **Bağlam.** Yeniden açılışta ilk tercih aynı sağlayıcı thread'idir. Kesin bulunamadı sonucu alınırsa aynı hesabın ve yerel oturumun tamamlanmış konuşma çiftleri yeni thread'de veri olarak taşınır. Genel protokol/ağ hatası bu yolu açmaz. 16.000 karakteri aşan geri yükleme bağlamı incelemeye bırakılır. Başka hesabın geçmişi veya yarım kalan iş otomatik taşınmaz.
6. **Ölçüm ve kota.** Her tur için aynı thread'deki sağlayıcı kümülatif sayacının iki güvenilir sınırı arasındaki fark yazılır. Sayaç gerilerse veya bir sınır eksikse ilgili metrik bilinmiyor kalır. Cache ve reasoning ayrı alt kalemlerdir. Defter, beş boyutta raporlanan tutarı ve ölçülmeyen tur sayısını verir. Kota beklemesi sağlayıcı/hesap kapsamında kalıcıdır. Bildirilen reset yalnız yeni uygunluk sorgusuna zaman verir. Bilinmeyen zamanda 30 saniye beklenir. Kabulden önceki kesin kota reddi yeniden sıraya alınabilir. Başlamış turun sonucu belirsizse tekrar gönderilmez.

Canlı kabul kanıtları ve henüz sınanmayan sınırlar [Aşama 1 raporunda](PHASE1.md).

## Aşama 0 · Tarihsel kararlar

2 Aralık 2026. Aşağıdaki ilk dört karar prototipte uygulanmıştır. Son bölüm çekirdeğin bir sonraki aşamadaki sözleşmesini tanımlar.

## 1. Sağlayıcı tanılaması görev yürütücüsünden ayrı

`polyoffice.codex_probe` yalnızca kurulu resmî CLI ile stdio üzerinden konuşur. Varsayılan yol geçici bir Codex profili, boş çalışma dizini, salt okunur thread ve etkileşimsiz onay politikası kullanır. İsteğe bağlı hesap sorgusu ayrı bir süreçte mevcut CLI profilini kullanır ve orada thread açmaz. Alt sürecin ortamı temel işletim sistemi değişkenleriyle sınırlıdır. Rapor RPC hata kodunu, model kimliklerini ve sayısal kota alanlarını seçerek çıkarır. Ham RPC yanıtları, hesap kimliği, e-posta, token, konuşma içeriği ve stderr kaydedilmez.

Tanılamanın RPC listesinde model turu, araç çalıştırma, giriş veya kredi tüketme işlemi yoktur. Sunucudan gelen istemci istekleri reddedilir. `item/agentMessage/delta`, `thread/tokenUsage/updated` ve `turn/completed` bildirimlerini değerlendiren `turn_evidence` saf Python kodudur ve sentetik kayıtlarla sınanmıştır. Son kullanım bildirimi aynı tur için önceki anlık görüntünün yerini alır. Kümülatif ve alt kalemler toplanmaz. Bu kayıt henüz üretim kullanım defteri değildir.

**Gerekçe.** Kurulu CLI hesabını gözlemlemek, üçüncü taraf uygulama için OAuth yetkisi ve sıfır ek harcama güvencesi sağlamaz. Bu iki kapı doğrulanana kadar `Worker` ile App Server arasında bağlantı yoktur. Klasik ChatGPT için kullanıcı kontrollü bağlam aktarımı, gelecekte ayrı bir UI seçeneğidir.

## 2. Kalıcı görev durumu ve küçük bir checkpoint

`polyoffice.store.Store` tek SQLite dosyasında WAL, yabancı anahtarlar ve açık transaction kullanır. Şema v1 ilk açılışta atomik kurulur. Tanınmayan şema sürümü reddedilir. Her worker kendi bağlantısını açar. `task` tablosunda görev UUID'si, güvenilen çağıranın verdiği proje ve havuz referansı, değişmeyen işlem UUID'si ve son durum bulunur. `pool_pause` sağlayıcının bildirdiği reset ile yerel sorgulama zamanını ayırır. `event` her durum değişimini aynı transaction içinde kaydeder.

Prototipte bir görev tek sentetik adımdır. Görev ve işlem kimliği yerel checkpoint için yeterlidir. İleri aşamada talimat, plan, model ve Skill sürümü, bütçe, güvenli dosya snapshot'ı, test sonucu ve sağlayıcı oturum referansı deneme kaydına bağlanacak. Gizli anahtarlar bu kayıtlara girmeyecek.

## 3. Yeniden başlatmada ilk iş yan etkiyi uzlaştırmak

`polyoffice.provider.RecoverableStep` üç işlem ister. `availability` havuzun yeni işlem kabul durumunu, `receipt` kalıcı makbuzun durumunu verir. `apply` aynı işlem UUID'sini tekrar aldığında etkiyi tekilleştirmelidir. `QuotaReached` bu prototipte etkinin uygulanmadığı kesin bir kota reddidir. `MockProvider` makbuzu ofis veritabanından ayrı bir SQLite dosyasına yazar.

1. `Worker.step` proje kapsamını kontrol eder. Hazır görev için havuz açıksa `running` durumu ve kalıcı işlem niyeti commit edilir.
2. İşçi yeni transaction içinde güncel durumu ve makbuzu okur. Uygulanmış işlem tamamlanır. Sonuç belirsizse `recovering` kaydedilir. Kesin yoklukta havuz izniyle aynı işlem kimliği çalıştırılır.
3. Kota reddinde `quota_paused`, olay ve havuzun bir sonraki sorgu zamanı atomik yazılır. Aynı havuzdaki yeni işler bekler, diğer havuzlar ilerleyebilir. Reset bilinmiyorsa 30 saniyelik yerel sorgu aralığı kullanılır. Bu zaman sağlayıcının reset alanına yazılmaz. Erişilebilirlik açıkça doğrulanınca aynı havuz sürdürülür.
4. İki işçi aynı göreve ulaşırsa `BEGIN IMMEDIATE` ve ikinci durum okuması yerel yürütmeyi sıralar. Tamamlanmış görev tekrar çağrı üretmez.

**Ölçek sınırı.** İkinci transaction yalnızca kısa, yerel mock işlemini kapsar. Ağ üzerinden model veya araç çalıştırılırken SQLite yazma kilidi tutulmayacak. Gerçek işçi için süreli sahiplik, sahiplik nesli, deneme kaydı ve sağlayıcıya özgü uzlaştırma gerekir. Doğrulanabilir makbuz veya eşdeğer güvence yoksa belirsiz dış etki incelemeye alınır. Prototipteki tekillik kanıtı yalnızca bu mock sözleşmesi için geçerlidir.

## 4. Windows ve bağımlılık seçimi

Çekirdek UI'dan bağımsız Python'dur. SQLite ve test çalıştırıcısı standart kütüphanedendir. Kısıtlı Windows ortamında ilk asyncio tanılama denemesi olay döngüsünün dahili loopback soketinde takıldı. Stdio prototipi süreç borusu ve bir okuyucu iş parçacığı kullanıyor. Her RPC yanıtının 20 saniyelik süresi var. Normal kapanışta stdin kapatılır, dört saniye sonunda gerekirse tanılamanın başlattığı ana süreç sonlandırılır. Bu seçim ilerideki yerel servisin asyncio kullanmasına engel oluşturmaz. Alt süreç ağacının tamamını kapatma, Linux ve PySide6 bu aşamada doğrulanmadı.

## Sonraki aşama için teknik sözleşme

- **ProviderAdapter.** `authenticate/status`, `discover_models`, `start_session/resume_session/interrupt_session`, `run/stream`, `capabilities` ve `usage/limits` yetenekleri ayrı ayrı bildirilir. Desteklenmeyen işlem açık `unavailable` sonucu verir. CLI katalog kaynağı, hesap yetkisi, gerçek tur kanıtı ve bilinmeyen kullanım değerleri ayrı tutulur. Ağ, kimlik, kota, geçici ve kalıcı hatalar ayrı işlem görür. Token yenileme yalnızca uygulamanın yetkilendirilmiş hesabı için yapılır.
- **Kimlik ve hesap.** Yerel proje ve ajan UUID'leri sağlayıcıdan bağımsız kalır. Kuyrukta havuz referansı sağlayıcı, hesap ve limit kapsamını sabitler. Kullanıcı onayıyla hesap değişirse yeni oturum açılır, önceki görev ve tüketim eski kapsamda kalır. İşletim sistemi gizli bilgi deposu seçimi ve gerçek entegrasyonu açıktır.
- **Yetki.** Aşama 0 modülleri güvenilen yerel Python çağıranı içindir. Proje referansıyla yapılan sorgu bir kullanıcı kimlik doğrulama sistemi değildir. Üretim sınırında kimliği doğrulanmış çağıran, rol ve proje izinleri hizmet katmanında kontrol edilecek. Observer yazma/görev başlatma yetkisi almayacak. Okuma için dosya kapsamı, hassas içerik filtresi ve aktarım önizlemesi gerekecek. Ağ, shell, Git, MCP ve üretim kaynaklarına yazma açık izin gerektirecek. Dış içerik veri olarak işlenecek. Normal ajanların çalıştığı süreç güven kökünü değiştiremeyecek.
- **Denetim ve geri dönüş.** Model/Skill kilitleri ve onaylı Skill sürümleri deneme açılışında bağlanacak. Uygulama güncellemesi ayrı çalışma kopyasında hazırlanacak. Migrasyon öncesi SQLite online backup, doğrulanmış geri yükleme, bağımsız sürüm incelemesi ve kullanıcı onayı yayın kapısına ait. Bugünkü test yalnız v1 veritabanı yedeği ile mock makbuzunun uzlaştırılmasını kapsar.


## v0.2.0 · Yerel masaüstü ve ayrık demo

- PySide6 yerine ilk önizleme için Tkinter seçildi: standart Python dağıtımıyla hızlı açılış, ek UI bağımlılığı yok. Çekirdek ayrı; ileride UI teknolojisi değişebilir.
- Canlı hesap verilerine dokunmayan ayrı `PolyOfficeDemo` veri dizini; mevcut conversation tablolarına ek demo tabloları atomik oluşturulur. Önceki live veritabanı ve OAuth politikası korunur.
- Sabit ekip akışı ve deterministik cevaplar yalnızca simülasyon olarak gösterilir; gerçek ajan yetkisi, model ataması ve A/B puanı gibi sunulmaz.
- Bir turda kabul edilmiş uzak kimlik varsa kota veya gönderim öncesi hata iddiası tekrar gönderim izni değildir. Belirsiz yan etki için makbuz/kanıt gerekir.
- Skill sürümü metin hash'i ile sabit; onay yalnız demo kütüphanesine geçiştir, yürütme yetkisi değildir.

## v0.3.0 — Workbench ve yerel dosya sınırı

IDE yerleşimi dört sütunlu grid ile değiştirilmiştir. Grid propagasyonu kapalı ve merkez esnektir; eski panedwindow daralma sorunu önlenir. Tkinter korunmuştur: Windows'a ek UI paket kurulumu gerektirmemek ve mevcut testleri kullanmak için. Özel başlık çubuğu varsayılan; Windows DPI/WM uyumluluğu doğrulanana kadar `--native-chrome` kurtarma seçeneği kalır. Blueprint, demo veritabanından üretilir; gözlemci çizgilerle yöneticiye bağlanmaz. Workspace dosyaları yalnız kullanıcı işlemleriyle ayrı proje dizinlerinde yönetilir; hiçbir ajan için shell/host dosya erişimi açılmaz. Harcama kapısı değişmemiştir. Ayrıntı ve testler V0.3.0.md.

### v0.4.0 — Sekme, palet ve deneme planı

Tkinter korunarak native Notebook seçili sekme geometrisi yerine bağımsız sabit yüksekliğe sahip yatay Canvas sekme barı seçildi; yeni UI bağımlılığı yok. Rol paleti ile ekleme ve grafik dışı arşivleme doğrudan yerel kayıt değiştirir. Silme yerine geri alınabilir arşiv kullanılır ve açık görev korunur. Elle serbest düğüm koordinatı saklanmaz. İlk açılışta/GUI yeni projede yalın ekip; önceden kaydedilmiş ekipler değiştirilmez. Canlı bağlantı kapalıyken açıkça etiketli deterministik rol planı, kullanıcı onayı ile tek transaction'da uygulanır. Plan görev metnini semantik olarak bölmez; gerçek AI yöneticisi sonraki entegrasyondur. Eski hesap/harcama sınırı ve mock izolasyonu korunur.

## v0.5.0
Use a centered Blueprint bus and themed Tk components rather than OS-native menus. Structured manager changes require a validated preview and an explicit UI approval, with transaction rollback and stale-state detection. Skill input is pinned to an approved digest and bounded in dispatch context; the demo is still local-only. No change to live spending gate.

## v0.6.0
Separate account metadata UI from inference and local demo DB. Use only explicit diagnostic actions and explicit manual account selection. Do not treat visible models as granted execution or a quota metadata response as spending permission. Unknown and unavailable quota remain unknown. Preserve fail-closed PublishedPolicy. Release is provider readiness, not completion of real inference. Windows process-tree teardown and live OAuth acceptance remain open.

## v0.7.0 mission decisions

- Missions reuse the existing conversation journal, local role planner, and single-predecessor queue. Mandatory QA/Critic evidence is independent of a completed chat state, but is generated exclusively by declared deterministic fixtures. The gate is a control-flow test, not evidence of product quality. Actual parallel DAG, provider streaming, and arbitrary tool execution remain out of scope here.
- The admission hook checks mission state and per-turn reservations in the same writer transaction as the dispatch claim. No model I/O is performed under that hook. Only the offline provider implements it. No real billing policy is weakened.
- Receipt, local verdict and elapsed fixture time are atomic; recovery reconciles confirmed local receipts and restores usage deltas. Unacknowledged operations without evidence are not automatically replayed. Pause waits at a safe step boundary; no model interrupt guarantee is implied.
- Call count denotes distinct reserved local operations, synthetic tokens are not subscription units, and the execution-time cap is checked between steps. All task settings and mission limits are fixed on creation. Changes require a fresh plan rather than rewriting history.

## v0.8.0 decisions
- Preserve approved historical Skill rows and separate archive status; do not delete or mutate pinned versions. Enforce one active family version for future activation. Explicit project-wide replacement transfers assignments transactionally and refuses locked or mission-bound changes.
- Keep benchmark metrics strictly local: serialized example context bytes and static structural/heuristic checks. Quality, inference tokens and live latency remain unknown. No fake comparison scores.
- Public GitHub import is explicit, text-only, pinned commit, bounded, no redirects or execution; no automatic marketplace installs. License not inferred.
- Keep existing Tk runtime; use custom rounded Canvas send action and theme surface, disabled when empty. No new package dependency.

## v0.9.0 — Dönüşüm önceliği
Canlı model yolu kritik kabul engeli olduğundan aday sürüm/kendi kendini geliştirme ertelendi. App Server kota sorgusuna bağımlı olmayan resmî SIWC Responses HTTP/SSE yolu ayrı bir metin pilotuna eklendi. Eski harcama kontrolü ve simülasyon saklanır. Manuel sağlayıcı ayarı beyanı (uygulama limiti 1–99%, kredi kapalı), kısa süreli açık kullanıcı onayı, sabit hesap/katalog ve en çok altı tur gerektirir. Otomatik doğrulama veya sıfır ek maliyet garantisi olarak sunulmaz. Gerçek quota reset ve stream uzlaştırma yok; otomatik yeniden deneme yapılmaz. Bkz. V0.9.0.md.

## v0.9.5 — Aday araç yürütme
Model JSON eylemi programca doğrulanır, shell olarak çalıştırılmaz. Aday yazma ve makbuz aynı SQLite işleminde; üretim dosyası yalnızca kullanıcı onayıyla, özet ve çakışma kontrolüyle değişir. Python/JSON statik kontrolü çalıştırma veya fonksiyonel test değildir. Desteklenmeyen biçimler doğrulanmamış kalır. Canlı kota ve abonelik onayı v0.9.0 sınırlarını korur.


## v0.9.8 kararları
- Normal REST ve App Server aynı sağlayıcı kanıt sözleşmesini kullanır; kullanıcı beyanı otomatik kanıt sayılmaz. Gerçek kapasite bilinmiyorsa üretim çağrısı yapılmaz. Ayrı tek sabit sentetik pilot, sağlayıcı ayarlarının insan tarafından doğrulanmasını ve ayrı tur onayını gerektirir; bu bir üretim ofisi yetkisi değildir.
- OS kilidi canlı çağrı boyunca tutulur, yeni claim kaydı SQLite'a atomik eklenir. Ölümden sonra belirsiz tur tekrar edilmez; eski sürümden claim'siz running kaydı elle uzlaştırılır.
- Tüketim ajan kimliğine göre gruplanır; bilinmeyen alan sıfır olarak değerlendirilmez. Yeni gönderim bağlamında çift açık metin yerine özet saklanır.
- Genel terminal veya keyfî Python yürütme eklenmedi. Küçük saf tamsayı fonksiyonları yalnızca sınırlı AST yorumlayıcıyla ve bağımsız kullanıcı örnekleriyle kontrol edilir.
- v1.0 için gerçek abonelik ve ekip kabulü önkoşuldur; kendini geliştirme önceliği ertelendi.

## v0.9.8.1 — Çıkarım tanısı
Resmî Responses rotası, OAuth ve güvenlik kapıları değişmez. Tanı verileri HTTP durum, izinli kod/parametre, gövde biçimi, sınırlı istek kimliği ve SSE sonlanma nedenini korur; ham gövde veya kimlik bilgisi yazılmaz. `--minimal-request` yalnız sabit pilotta boş instructions ve reasoning override alanlarını kaldırır; önceki canlı izin tekrar kullanılamaz, model eforu sağlayıcı varsayılanıdır. Normal canlı ofis kilidi değiştirilmedi.

## v0.9.9.1
Windows native executable keşfi güncel npm bin yerleşimini destekler; shell/shim çalıştırma ve harcama politikası değişmez. Önce metadata kontrolü, sonra ayrı onaylı pilot.


v0.9.9.2: Expose only sanitized timing/count progress while child runs; preserve unknown completion on interrupt/timeout, no replay. Existing 180s per-call ceiling retained.

## v0.9.9.7
Fail closed on real model dispatch after independent Windows audit. A ZIP/QA manifest is not signed QA or functional proof. Static preview only; no host candidate execution or update. Preserve old source; full rollback/data migration requires independent isolated runner and release manager.

## v0.9.9.7 güvenlik geliştirme kopyası

- Oturum, OAuth yetkisi, uç nokta ve sağlayıcı harcama kanıtı aynı gönderim kaydına bağlanır. Deneme yolu yalnız sentetik yerel sunucuya açıktır. CLI metadata veya kullanıcı beyanı gerçek gönderim yetkisi vermez.
- MXC yalnızca güvenilir sabit test için doğrulandı. App Server ana sürecinde SQLite başlangıç engeli çözülmeden ve süreç kapsamı sınanmadan canlı sağlayıcı çalıştırılmaz.
- Self-Development önizlemesi pasif kalır. Geçici ağsız çalıştırma fizibilitesi, aday kod için test veya yayın izni vermez.

## v0.9.9.7.1
Preserve six-call consent; allow 18-turn job with explicit renewed consent. No silent truncation of required compact context. No relaxation of provider evidence, no native dispatch, no candidate execution. Separate Antigravity branch until Codex secure-dev sources are available and both branches can be reconciled.

## v0.9.9.7.1 birleşim kararı

Secure-dev tabanı, Antigravity kaynak/test değişiklikleri ve ayrı dal notları birleştirildi. Görev toplam bütçesi, onay dilimi ve sağlayıcı kota durumu ayrı tutulur. Aday ZIP yayına veya çalıştırmaya izin vermez. [Birleşim raporu](MERGE_ANTIGRAVITY_REPORT.md)

## v0.9.9.8 yedekleme kararları

- Veri yedeği çevrimdışı ve yan yana çalışır. İki SQLite dosyası ayrı snapshot alınır, kapalı çalışma koşulu ve görünür kaynak değişimlerinin denetimi korunur.
- Windows'ta ZIP ve geri yükleme dizini tam doğrulamadan sonra mevcut hedefi koruyan yeniden adlandırma ile yayımlanır.
- Tek SQLite UI yedeği veri paketiyle eşdeğer bir akış olarak sunulmaz. Merkezi migrasyon ve uygulama/veri terfisi bağımsız bakım aracı gerektirir.

## v0.9.9.9 görünüm kararları

- SQLite revision yalnız UI invalidation içindir. Geçmiş başlık ve tur verileri aynı kısa okuma snapshot'ından okunur.
- Canlı günlük, geçmiş ve kaynak toplamı ilgili sekme görünürken güncellenir. Dosya gezgini SQLite değişikliği gerektirmeyen ayrı bir görünürlük kontrollü tarama kullanır.
- Windows benchmark sentetik veriyle yeniden üretilebilir. Ölçümler sağlayıcı tokenı veya canlı kabul sayılmaz.

## v0.9.9.10 güvenlik kararları

- Windows yeni dosya yayını, aynı dizinde üzerine yazmayan rename ile yapılır. Kurtarmada fiziksel dosya kimliği ve içerik bir arada doğrulanır. POSIX ve eski SQLite kayıtları için uyumlu yollar korunur.
- Özel Codex profil yönlendirmesi, işletim sistemi izolasyonu veya sağlayıcı harcama kanıtı yerine geçmez.
- Self-Development güven kökü dağıtılan bütün Python çalışma zamanı modüllerini kapsar. Aday önizlemesi statiktir.

## v0.9.9.11 Windows bakım kararları

- Migration yalnız geri yüklenen özel kopyada çalışır. İki DB doğrulandıktan sonra yeni hedef yayımlanır. Bakım kilidi yalnız katılan süreçleri kapsar.
- Bakım kilidi açık dosya kimliğini ve güncel yol kimliğini birlikte doğrular. Yeni veri dizini üst dizinleri denetlendikten sonra oluşturulur.
- Bulut sağlayıcısında hesap, dahil kapasite ve kredi kanıtı aynı yürütme yoluna bağlanmadan canlı çıkarım kapalı kalır. Aday yürütme ayrı OS izolasyon kapısı gerektirir.


## v0.9.9.12

- Yayın geçici dosyası yalnız işlem tarafından doğrulanmış sahiplik kimliğiyle temizlenir; bilinmeyen dosyalar otomatik silinmez.
- Sayısal kredi bakiyesi yeni izin kanıtı oluşturmaz. Güven kökü ve kapalı sağlayıcı kapıları korunur.
- Antigravity raporundaki somut regresyonlar önceliklendirildi; yerel sağlayıcı mimarisi ayrı sürümde ele alınacak.

## v0.9.9.13

- Ortak tur adaptörü mevcut açık runtime seçimini sarar; kota/oturum/izin mantığını değiştirmez. Otomatik fallback yok.
- Ollama loopback protokolü yalnız sentetik test; OS egress, servis ve model kimliği doğrulanmadan proje gönderimi yok.
- Yeni adapter ve wire modülleri tam runtime güven köküne eklenir. Varsayılan SIWC transport fail-closed.

## v0.9.9.14

- Dosya yönetimi insan onayına bağlı; UI dispatch kilidi ve ledger transaction ile açık canlı görevleri engeller. Windows rename ve Linux RENAME_NOREPLACE; diğer sistemlerde güvenli taşıma yoksa reddet. Host yarışlarına karşı tam güvenlik sınırı değildir.
- İzole test için kaynak seçimi ve sabit manifest hazırla; Docker/WSL2 veya AppContainer doğrulanmadan aday çalıştırma, imaj çekme ve keyfi terminal komutu yok. Git worktree paylaşılmış Git metaverisi nedeniyle izolasyon değildir.
- Dört FPGA/araştırma Skill'i örnek Lab girdisi, otomatik terfi yok.

## v0.9.9.15

- Kaynak ve veri arşivini tek no-overwrite ZIP ile eşleştir; test iddiası ancak aynı kaynak ZIP, ağaç ve günlük hash'leriyle bağlanır, güvenilir izolasyon/terfi kanıtı değildir.
- Kurtarma orijinal kaynak/veri veya çalışan kurulum üzerinde yazmaz. Ayrı klasör, doğrulanmış veri kopyası, son işlem olarak tamamlanma işaretçisi. Kesinti sonrası kısmi klasör kalabilir. Otomatik rollback/aktif release pointer ve sağlık testi ileride; harcama ve aday yürütme engelleri korunur.

## v0.9.9.16

- Test planı ZIP'ini güvenilmeyen girdi olarak oku; sınırlı üye/byte, yol, tekrar, hash, JSON ve yeniden üretilen politika/komut eşitliği. Manifestten komut çalıştırma yok.
- Docker aday çalıştırıcısı açılmadan önce yalnız sabit sentetik deney: açık operatör onayı, önceden mevcut güvenilen digest imaj, yerel soket, ayrı CLI config, sabit argv, inspect ön/son kontrolü, sınırlandırılmış stdout/süre, kimliğe bağlı kaldırma. Daemon ve imaj güveni harici önkoşul; sentetik PASS aday güvenlik kanıtı değildir. Windows mount dönüşümü, süreç ağacı ve gerçek Docker bağımsız denetim bekler.
- Önceki harcama, Self-Development güven kökü ve kurulum kapıları değişmez.


## v0.9.9.17

- Basic header ve geçerli Base64 kullanıcı/parola kontrolü korunur; sıradan sözcükler tek başına kimlik kanıtı değildir. Bu filtre DLP garantisi değildir.
- Verilog planı güncel komut üreticisiyle tam eşleşmeli, eski plan yeniden dışa aktarılmalı. Aday yürütme hâlâ kapalı.
- Kurtarma, aynı dosya sisteminde özel staging + atomik no-clobber rename (Windows/Linux) ile yayımlanır. Normal hatada staging temizlenir; zorla kesintide staging kalabilir. RAM iyileştirmesi tam streaming değildir. Aktif sürüm/veri değişmez.
- Yeni veritabanı şeması, Windows case-only rename, Ollama timeout ve Docker platform uyumluluğu ayrı test kapılarıdır. Canlı harcama/izolasyon güvenlik sınırı değişmez.


## v0.9.9.17.1

- Yeni DB oluşturma ortak indeks sözleşmesini transaction içinde uygular; eski DB açılışında şema yükseltmesi yapılmaz. Observer indeksi geri uyumlu additive değişiklik; sürüm numaraları 2/1 kalır.
- Blueprint SQL trace sayısı ölçüldü; tek-süreç UI koşumu ile ayrı süreç testleri ayrılır.
- Basic kısa geçerli unpadded kimlik koruması azaltılmaz. Scratch yönlendirmesi bağlantı kontrollerini gevşetmez. Windows rename gerçek platform kabulü bekler.
- Tüm canlı/harcama/aday yürütme kapıları ve güven kökü korunur.


## v0.9.9.18

Sabit fixture-only probe; Windows path eşlemesi ve açık rootless seçimi dar kapsamlıdır. Seccomp profil ve runtime kontrolü birlikte gerekir. Test imaj geçmişi yalnız oturum içi. Gerçek engine/aday izolasyonu kabul edilmeden yürütme açılmaz.


## v0.9.9.18.1

Ofis adayının test paketi hazırlanması QA/yayın onayından ayrıdır. Başarısız aday tanı için paketlenebilir. Yalnız seçili kaynak, durağan görev, kapsam özeti ve kullanıcı onayı; hiçbir aday kod yürütülmez. Paket hashleri izolasyon veya özgünlük kanıtı değildir.


## v0.9.9.19

- Yerel katalog HTTP sınırı 5 s; protokol chat varsayılan 120 s, 1–600 s profil. Literal loopback bağlantısı ve mutlak socket shutdown watchdog, yavaş başlık/gövde için. Stop kontrolü olay sınırlarında; kesilen tur otomatik tekrar edilmez. Sunucu sürecinin sonlandırıldığı kanıtlanmaz.
- Keep-alive süre seçimi sınırlı (0–300 saniye), varsayılan 0; yönetilen hizmet yaşam döngüsü henüz yok. Düşünme alanı aktarılmaz, ayrı kümülatif UTF-8 sınırı vardır. num_predict/num_ctx server isteğidir, hard resource kanıtı değil.
- Runtime tipi bilinmiyorsa fail-closed; fixture yalnız açık test adaptörü, gerçek runtime yeniden etiketlenemez. CLI kimlik/session/kota işlemleri yerinde kalır.
- Birden fazla model/ajan etiketi aynı ofis ledger üzerinde sentetik cevaplarla doğrulanır; gerçek karma sağlayıcı hesabı veya canlı yerel model kabulü değildir.


## v0.9.9.19.1

- Ofis turunda atanmış Skill’leri sessizce çıkarma. Gerçek UTF-8 JSON bağlamı 30000 bayt sınırına göre ölç; zorunlu içerik sığmazsa gönderme. Önce eski isteğe bağlı geçmişi azalt; eksilme sayısını bildir. Metin aktarımında ajan kimliği ve tur sırası mevcut. Gerçek sağlayıcı veya yürütme kilitleri değişmez.
