# PolyOffice — Master Specification v0.1

Durum: Gereksinim ve mimari taslağı, 2 Aralık 2026. Çalışan uygulama veya doğrulanmış sağlayıcı entegrasyonu değildir. Proje sahibi onayları ve gerçek teknik prototip sonuçlarıyla güncellenecektir.

## 1. Amaç ve değişmez sınırlar

Windows öncelikli, daha sonra Linux'a taşınabilir, sade ve işlevsel, yerel öncelikli bir yapay zekâ ofisi. Kullanıcı bağımsız çalışanları, departmanları, modelleri, düşünme seviyelerini, Skill'leri ve proje bazlı otonomi ayarlarını yönetir. Mevcut ChatGPT aboneliği ile başlanır; ek kredi/API harcaması kullanıcı açıkça etkinleştirmedikçe yasaktır. Sağlayıcı değişiklikleri proje verisini veya ajan kimliklerini yok etmemelidir. Claude ve yerel modeller için adaptörler öngörülür; izinli yöntemler ve fiili kullanılabilirlik doğrulanmadan destekleniyor denmez. Uygulama abonelik kotalarını aşmak için hesap/kimlik döndürmez. Model ve yetki kilitleri kullanıcı onayı olmadan değiştirilemez.

## 2. Önerilen çekirdek

- UI: sade masaüstü kontrol merkezi; ilk aday Python/PySide6, doğrulama sonrasında kesinleştirilebilir. Çekirdek UI'dan bağımsızdır.
- Yerel servis: Python/asyncio, kalıcı SQLite (transaction/WAL, şema migrasyonları); görev kuyruğu, olay kayıtları, zamanlayıcı, işlem gözetimi. Kimlik bilgileri OS güvenli deposunda; SQLite ve loglarda gizli anahtar yok.
- ProviderAdapter: discover_models, authenticate/status, start/resume/interrupt_session, run/stream, capabilities, usage/limits. Desteklenmeyen işlemler açıkça unavailable döndürür. İlk gerçek aday resmî Codex App Server; MockProvider zorunlu. Resmî Sign in with ChatGPT erişimi ayrı fizibilite çalışması; klasik ChatGPT sohbetlerini taklit etmez. Claude için yalnızca sağlayıcının izin verdiği bağlantı; gelecekte Ollama.
- Kalıcı kayıtlar: project, department, agent, model preference, provider account reference, skill version/assignment, mission, task/dependency, attempt, session reference, checkpoint, usage event, approval, audit event, artifact, benchmark. UUID tabanlı yerel ajan kimliği, sağlayıcıdan bağımsız. Model ve Skill sürümleri her görev denemesinde kaydedilir.
- Tool/Permission Engine: proje bazlı okuma/yazma, terminal, ağ, Git, simülasyon ve gerektiğinde MCP; varsayılan asgari yetki. Her ajan proje bilgilerini izin kapsamında keşfedebilir, tüm dosya içeriği otomatik modele gönderilmez. Salt okunur erişim gizlilik kontrolünden muaf değildir. Dış içerik talimat değil veri olarak ele alınır. Hassas dosya/anahtarlar filtrelenir. Yüksek riskli veya geri alınamaz dış işlemler açık onay ister.
- Git worktree/izole çalışma dizini, dosya çatışma kontrolü ve doğrulanmış birleştirme; Git dışı dosyalar için ayrı yedek/snapshot. Windows'ta süreç iptali ve alt süreç temizliği test edilir.

## 3. Organizasyon ve arayüz

Kullanıcı en üst yetkili. Prompt Architect kullanıcı isteğini kapsamı koruyarak netleştirir, başarı kriteri/varsayım/iyileştirme üretir; basit işlerde atlanabilir. General Manager görevleri böler, bağımlılıkları ve gerekli uzmanları seçer, yetki dahilinde çalışan/departman oluşturur, düzenler, arşivler ve güvenilir Skill havuzundan atama yapar. Bu işlemler gerçek doğrulanmış uygulama araçları üzerinden gerçekleşir, yalnızca sohbet metni değildir.

Çekirdek çalışanlar: Implementation Engineer, UX Specialist, QA/Bug Hunter, Critic; gerektiğinde System Architect, Researcher, Documentation Specialist, Skill Engineer/Auditor ve Release Manager. Geliştirici kendi çıktısının tek onaylayıcısı değildir. SUBÜ ASIC ilk proje şablonu: topluluk operasyonları, etkinlik, iletişim, eğitim, iş birliği/yarışma araştırması ve proje takibi. FPGA/ASIC ikinci uzmanlık şablonu: RTL, Vivado, testbench, timing, CDC, PPA, protokoller ve formal doğrulama; CPU/NPU daha sonra. Mevcut SUBU Skills v0.1 paketi varsa önce laboratuvara alınır, doğrulanmadan canlıya kurulmaz.

Observer hiyerarşi dışında, sağ panelde her zaman ulaşılabilir, bağımsız sohbet ve model/düşünme ayarı olan salt okunur danışman. Proje durumu, kod, kararlar, ekip, model, Skill ve tüketim önerileri sunar; görev başlatmaz. 'Prompt üret' -> önizle/düzenle/kopyala/yöneticiye gönder (yalnızca kullanıcı eylemi). Entegre danışman için desteklenen model bağlantısı; klasik ChatGPT için harici sohbet + kullanıcı kontrollü bağlam aktarımı seçeneği. Instant sohbetin kota avantajının üçüncü taraf uygulamaya otomatik aktarıldığı varsayılmaz.

Menüler: Dashboard, Projects, Office/Employees/Departments, Tasks, Skills (Library/Lab/Discovery/Development/Archive), Models & Accounts, Resources, Benchmarks, Development, Approvals, History, Settings. Sağ Observer paneli açılır/kapanır. Üstte aktif proje, bağlantı ve kota durumu. Gereksiz metin yok, ayrıntılar açılır, erişilebilir ve klavye dostu. Ajan CRUD, arşiv/geri yükleme, model/Skill kilitleri ve manuel/approval/command/autonomous yönetim modları.

## 4. Görev ve otonomi motoru

Görev türleri: direct chat, advisor, quick/team task, autonomous/research/audit/optimization mission. Görev DAG'i, öncelik, bağımlılık, kaynak ve eşzamanlılık sınırları, deduplication/idempotency. Durumlar: ready/running/waiting_dependency/waiting_approval/quota_paused/recovering/failed/completed/cancelled. Durdur, duraklat, yönlendir, devam et ve acil durdurma; nihai durum kanıtla belirlenir.

Proje bazlı otonomi 0–5, yaratıcılık, araştırma/test derinliği, kapsam esnekliği ve kaynak tasarrufu ayrı ayarlar. Maksimum yaratıcılık güvenlik, harcama, kapsam sınırları ve kullanıcı kilitlerini geçersiz kılmaz. Görev başına süre, aktif çalışma süresi ile bekleme süresi ayrımı, eşzamanlılık, çağrı/token bütçesi, revizyon sınırı ve ilerlememe algılama. Ajanlar saatler süren görevlerde küçük doğrulanabilir adımlarla ilerler; boşta çalışan model çağrısı yok. Kullanıcı müdahalesi olmadan yalnızca önceden izin verilen adımlar sürdürülür. Yerel bilgisayar kapalıyken yürütme yok; açılışta kurtarma. Arka planda servis çalıştırmak ayrı dağıtım kararıdır.

## 5. Kota, token ve kurtarma

Resource Monitor: hesap, sağlayıcı, model, departman, ajan, görev ve deneme bazında input/output/cache/reasoning (varsa), süre, kullanım, reset ve hata istatistikleri. Sağlayıcının raporladığı veri, yerel ölçüm, tahmin ve bilinmiyor ayrılır. Token toplamı abonelik kalan kotası değildir; aynı tüketim iki kez sayılmaz. Hesap değişince yeni açık onaylı oturum oluştur, geçmiş ve tüketim kayıtlarını koru; eski sağlayıcı oturumuna erişim yoksa yerel bağlamdan yeni oturum oluştur. Hesap değişimi sırasında eski hesabın bekleyen görevleri otomatik taşınmaz.

Kota dolduğunda yeni çağrıları ilgili hesap/limit havuzunda durdur; bağımsız diğer işleri sürdürebil. Olayları ve güvenli checkpoint'i atomik kaydet; varsa sağlayıcı reset zamanını sayaç olarak göster, yoksa bilinmiyor ve kontrollü backoff. Süre dolması tek başına yeterli değil; yeniden erişilebilirliği doğrula, çifte worker başlatma ve tekrar yan etki önleme kontrolü ardından otomatik devam. Ağ hatası, yetki hatası, kota, transient hata ve kalıcı hata ayrılır. Checkpoint: talimat, plan, görev durumları, dosya diff/snapshot, test sonuçları, kararlar, Skill sürümleri, session ID, bütçe, pending operation ID. Yarım kalan dış etki doğrulanmadan tekrarlanmaz. Kaydedilmemiş iç muhakeme geri getirilemez; son güvenli adımdan devam. API/ek kredi ve otomatik hesap/model geçişi varsayılan kapalı; bu ayarların gerçekten sağlayıcı tarafından uygulanabilirliği test edilmeden garanti verilmez.

Token Governor deterministik yazılım: seçici bağlam, Skill indeksleme, olay temelli çağrı, delta review, gerektiğinde özet, önbellek, düşük eşzamanlılık ve erken bitiş. Basit işlerde tüm ekip kullanılmaz; ölçülen kazanım yoksa ajan çağrısı azaltılır. Kullanım bilgisi eksik olduğunda hard token sınırı garanti edilmez; çağrı/süre/işlem sınırlarıyla ek kontrol sağlanır.

## 6. Skill yaşam döngüsü ve kendini geliştirme

Global havuz / proje aktif Skill / ajan ataması ayrılır. Yönetici onaylı sürümleri seçebilir, atayabilir, kaldırabilir; kilitler ve uyumluluk korunur. Yeni GitHub/yerel Skill önce Lab'a alınır: kaynak ve lisans, commit/hash, talimat/kod/ağ/izin incelemesi, yapı doğrulaması, izolasyon, test verisi (gerçek hesap anahtarı ve hassas proje verisi yok), eşdeğer model/ayar/görevlerle baseline A/B, tekrarlı test, doğruluk/kalite/token/süre raporu, gerekirse optimize ve tekrar test, açık kullanıcı onayı, sürümlü Library promotion. Red/arşiv/rollback. Onay verilmeden canlı ajanlara atama yok. Otomatik güncelleme adayları aynı kapıdan geçer; aktif görevler Skill sürümlerini sabit tutar. Model katalogları dinamik, model geçişi kilitlere ve onaya bağlı. Performans ölçümleri gerçek testlerdir, uydurulmaz.

Self-Development: PolyOffice kendisini ayrı bir proje olarak yönetebilir; geliştirme ayrı worktree/ortamda, test ve bağımsız inceleme sonrası aday sürüm hazırlanır. Kullanıcı onayı ile yayın; veri migrasyonundan önce yedek, sağlıklı başlangıç testi ve geri dönüş. Aktif üretim sürümüne canlı kod enjeksiyonu yok. İzin, bütçe, onay, recovery ve güncelleme güven kökü normal ajan yazma yetkisinin dışında; sürüm onayı ve kurtarma aracı bağımsız. Sistem kendi modellerinin ağırlıklarını eğitmez, talimat/Skill/yazılım/iş akışını geliştirir.

## 7. Kalite, gizlilik ve bakım

Başarı kriterleri ve test kanıtları, bağımsız QA/critic, tekrar üretilebilir test komutları, test edilemeyenlerin açıkça işaretlenmesi. Görevden öğrenilen doğrulanmış kararları kaynak/sürümle sakla; doğrulanmamış ajan iddiaları hafızaya gerçek olarak yazılmaz. Sağlayıcıya aktarılacak dosyalar ve kapsam görünür, proje izolasyonu, gizli anahtar redaksiyonu ve kullanıcı onayları. Yedekleme/geri yükleme, dışa/içe aktarım, DB migrasyon testleri, olay/audit logları, güvenli durdurma, sürüm geriye alma. FPGA araçları ve donanım bulunmuyorsa gerçek sentez/board doğrulaması yapılmış sayılmaz.

## 8. Aşamalı plan ve kabul kapıları

0 — Feasibility: Windows ortamını incele, resmî Codex bağlantısı ve abonelikle giriş, model listesi, bağımsız iki oturum, streaming, token/limit/reset veri kapsamı, interrupt/resume, kimlik yenileme ve ek kredi önleme ayarları. Classic GPT ve Claude koşullarını dokümante et. MockProvider ile kota dolumu ve yeniden başlatma testleri; gerçek kota tüketerek test yapmak şart değil. Rapor: PASS/FAIL/UNAVAILABLE, gözlem/kanıt, hangi işlevin tahmin olduğu ve maliyet riski. En kritik entegrasyon kapısı geçilmezse mock ile tasarım sürer, canlı kullanıma hazır denmez.
1 — Core: kalıcı agent/project/task kayıtları, izinler, audit, queue/checkpoint/recovery, usage ledger. Mock ile otomatik ve deterministik testler; gerçek Codex adaptörünün minimum dikey dilimi.
2 — MVP: sade Windows arayüzü, proje oluştur, iki ayrı çalışan oluştur/model ayarla, Observer salt okunur sohbet ve prompt gönderme, Manager kontrollü görev dağıtımı; sayaç ve gerçek/veri yok ayrımı. Yeniden başlatınca geçmiş kalır.
3 — Orchestration: dinamik ekip/Skill atama, bağımlılıklar, QA/Critic, otonomi ve uzun görev kontrolü, güvenli eşzamanlı dosya çalışması.
4 — Skill Lab ve SUBÜ ASIC: içe aktar, test, karşılaştır, kullanıcı onayı, kütüphaneye al ve atama. FPGA uzmanlık paketi ikinci.
5 — Self-development: kendisi için ayrı proje, worktree, test, onaylı release, rollback; benchmark ve güncellemeler.
6 — Claude/yerel model ve ileri kullanım: sağlayıcı kurallarına uygun adaptörler; hesap değişimi ve veri taşınabilirliği testleri.

Asgari otomatik kabul testleri: aynı projede iki bağımsız sohbet; Observer'ın yazma veya görev başlatma isteği reddedilir; kilitli model değiştirilemez; Skill onaysız canlıya geçmez; sahte kota hatasında kalıcı bekleme ve reset sonrası tek yürütme; süreç çökmesi/yeniden açılış sonrası devam ve yan etki tekliği; eksik kota bilgisi uydurulmaz; ücretsiz bağlantı başarısızsa ücretliye geçilmez; başka projeye veri erişimi reddedilir; eski sürüme ve veritabanı yedeğine dönüş; üretim kaynakları normal ajan tarafından değiştirilemez. Gerçek provider testleri ayrıca işaretlenir.

## 9. Resmî referanslar (entegrasyon öncesi güncel tekrar kontrol)

- https://developers.openai.com/siwc/token-sharing-open-source
- https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations
- https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference
- https://developers.openai.com/siwc/token-sharing-open-source/codex-app-server
- https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-usage-limits
- https://help.openai.com/en/articles/12642688-using-credits-for-flexible-usage-in-chatgpt-personal-plans
- https://code.claude.com/docs/en/legal-and-compliance
- https://developers.openai.com/cookbook/examples/codex/iterating-development-workflows-with-codex

Not: Bu taslakta teknoloji seçimleri öneridir; UI framework, repo lisansı, kesin dağıtım modeli, OS credential store ve gerçek entegrasyon kapsamı açık teknik kararlardır. Sign in with ChatGPT dokümanı açık kaynak ve yerel uygulamalara yönelik akışı tarif eder; özel/kapalı dağıtım için aynı erişim varsayılmaz. Claude üçüncü taraf kimlik bilgisi aracılığı yapılmaz; izin verilen resmî çalıştırma yolunu ayrıca doğrula.
