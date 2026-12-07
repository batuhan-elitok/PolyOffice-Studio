# PolyOffice v0.9.9.7.1 birleşim ve Windows doğrulama raporu

4 Aralık 2026

## Sonuç

Antigravity kaynak ve test değişiklikleri secure-dev tabanına ayrı bir çalışma dizininde uygulandı. İlk birleşim 608/608 Windows testi geçti. Üç ek birleşim testi dahil son koşu 611/611. Başarısız veya atlanan test yok. DPAPI, Tk, NTFS ve yerel Codex App Server testleri çalıştı. Canlı gönderim kapalı. Gerçek model isteği, ücretli API, ek kredi ve gerçek kimlik bilgisi aktarımı sıfır. Üretim uygulaması ve hesap kayıtlarında işlem yapılmadı.

## Yama kaynağı ve çakışmalar

İstenen adla bağımsız .patch ne verilen ZIP'te ne çalışma alanında bulundu. Antigravity ZIP'i tam kaynak ağacı içeriyordu. Antigravity sürüm notunda belirtilen orijinal v0.9.9.7 ağacı ile verilen Antigravity ağacının farkı git diff --no-index --binary ile yeniden üretildi. Bu fark kaynak/test değişikliklerine ek olarak sürüm metaverisi, belgeler ve Antigravity günlüklerini içerir. Özgün .patch dosyasının baytları doğrulanamadı. Depo talimatları ve arşiv belgeleri proje bağlamı olarak kullanıldı. Yetki sınırını kullanıcının bu birleştirme talebi belirledi.

- Orijinal ZIP SHA-256 · 373d4ecf041ae7056214d2da39b78638405725cc4dd9d023b8752479ab3d75b4
- Secure-dev ZIP SHA-256 · 4e173440235814f668ff755fe177d644187537ad4273db142d8de12dabbab1a7
- Antigravity ZIP SHA-256 · 8eb4845a06edd2bfb336279fc7ea649c0e11c97b6b5012ce2d76e94e71ad11d3

Tam yamada git apply --check -p2 sonucu 1. Çakışmalar docs/DECISIONS.md ve docs/STATUS.md dosyalarındaki ek bölümlerdeydi. Diğer 16 dosyada filtreli kontrol 0 verdi ve yama uygulandı. İki dokümanın ortak tabanı ve iki dalın ekleri doğrulanıp tek dosyada birleştirildi. [Birleştirme günlüğü](MERGE_ANTIGRAVITY_APPLY.log)

Secure-dev'in plan, spending, codex_probe, windows_isolation, cli_runtime, quota_wait, oauth ve selfdev kaynakları, secure-dev regresyonları ve App Server testi arşivle bayt düzeyinde eşleşti. Antigravity'nin değiştirdiği uygulama/test dosyaları kendi arşiviyle karşılaştırıldı. Birleşime özel üç yeni test tests/test_merge_regression.py içinde.

## Görev bütçesi ve iki dosyalı devam

Görevin ömrü için seçilen toplam çağrı sınırı ile tek kullanıcının bir seferde verdiği en fazla altı çağrılık izin ayrıldı. Toplam sınırı 18 olan iki dosyalı görev altıncı sentetik çağrıda QA kararı aldı ve son yönetici turundan önce durdu. Yeni claim, metadata sorgusu veya proje yazımı oluşmadı. SQLite yeniden açıldı ve ayrı bir çağrı onayıyla yalnız bekleyen final turu çalıştı. Toplam sınır altı seçildiğinde yeni onay görevi sürdüremedi.

Yeni birleşim testi farklı sağlayıcı kimliğinden alınan onayın duraklamış görevi sürdüremediğini doğruladı. Sentetik taşıma altı, metadata 12 işlemde kaldı. Aynı hesapla yeni onay yalnız bekleyen turu tamamladı. Bunlar gerçek kullanım sayacı değildir. Kullanıcı onayı dilimi sağlayıcı kota duraklamasından ayrı tutuluyor.

## Compact bağlam ve araç döngüleri

Tam dosya okuması için pay ayıran erken kabul, büyük hedef ve Skill birleşimini ilk turdan önce reddediyor. 30.000 UTF-8 bayt bütçesinde yalnız isteğe bağlı geçmiş makbuzlar ve uzman özetleri sayaçla çıkarılıyor. Hedef, güncel görev, Skill metni, manifest ve son okuma korunuyor. Zorunlu parçalar sığmazsa çağrı duruyor. Erken kontrol, sonradan oluşacak plan ve manifest büyüklüğüne matematiksel garanti vermez. Ek testler, geniş Skill girişinin çağrıya ve metadata sorgusuna ulaşmadığını, son dosya metninin eksilmediğini doğruladı.

Aynı ajanın aynı sonucu üç kez art arda vermesi veya aynı iki salt okunur sonucu A-B-A-B-A-B sırasıyla tekrarlaması durduruluyor. Daha uzun veya sonuç değerleri değişen döngüler ve ajan başına ayrı bütçe rezervi kapsam dışı. Bu durumlar genel görev sınırına tabi.

## Yönetici önerilerinin sıralı doğrulaması

Arşivlenen çalışana sonraki adımda atama engelleniyor. Dördüncü Skill, aynı Skill ailesi ve uzman sınırı doğrulanıyor. Önce Skill kaldırıp sonra yeni Skill atamak geçerli. Yerel önizleme, durum özeti, insan onayı ve transaction içi tekrar kontrolü korunuyor. Yeni birleşim testi dört uzman sınırında önce arşivleyip sonra uzman ekleyen önerinin onaysız etkisiz olduğunu, onayla bir kez işlendiğini ve yeniden uygulanamadığını doğruladı.

Sıralı öneri denetimi bütün DB kurallarını temsil etmiyor. Projede etkin aynı Skill ailesi sürümü gibi kurallar yerel dry-run sırasında ayrıca sınanıyor. Global Skill metaverisinin proje dışı girdileri kapsaması önceki denetimdeki açık bulgu olarak kalıyor.

## QA ve aday ZIP

Bağımsız QA, adayları güncel sürümden okumalı. Ret, düz finish, eksik okuma ve eskimiş aday SHA-256 koşulları paket testlerinde doğrulandı. QA onayı alınsa bile bekleyen, tamamlanmamış görev ZIP üretmedi. Görev tamamlandığında iki aday ZIP'e girdi ve proje dosyaları yazılmadı. Yeni birleşim testi, dosya referansı duraklamada dışarıdan değiştikten sonra final turunun tamamlanmasını canlandırdı. İç QA kararı korunurken ZIP ihracı engellendi.

Doğrudan çok dosyalı yayın kilitli. ZIP özetleri içerik tutarlılığı sağlar. İmza, bağımsız yayın onayı, tam proje sürüm bağı ve dış süreçlerin doğrulama-yazma arasındaki etkisi açık. İhracat sonrası değişen referanslar uygulamadan önce tekrar doğrulanmalıdır. Teslimat beklenen bir görevin boş adayla tamamlanabilmesi de önceki açık bulgu.

## Hesap, kota ve Windows izolasyonu

Native CLI, doğrudan SIWC ve App Server gerçek model yolları kapalı. Hesap, OAuth/istemci ve uç nokta bağlaması yalnız yerel sentetik taşıma ile doğrulandı. Gerçek dahil kapasite ve kredi engeli için aynı rotaya bağlı sağlayıcı kanıtı bulunmuyor. CLI ön/son hesap kontrolü bir sağlayıcı isteğine hesap dayatmaz. OAuth rotasyonu yaşam döngüsü ve ayrı SQLite defterlerindeki arşivleme/gönderim yarışı açık. [Secure-dev raporu](AUDIT_V0997.md)

MXC deneyi tekrar çalıştırıldı. Sentetik ana komut ve çocuk süreç proje içi dosyayı okudu. Komşu dosya, proje içine yazma ve yerel test sunucusuna bağlantı engellendi. Özel scratch alanı yazılabilir kaldı. NTFS sabit bağlantı ve sembolik bağlantı girdi denetiminde reddedildi. App Server initialize aşamasında SQLite başlangıç hatasıyla durdu. Sağlayıcı ana süreci ve bütün alt süreçleri için izolasyon doğrulanmadı. [MXC deney günlüğü](MERGE_MXC.log)

## Self-Development ve açık bulguların durumu

SELFDEV statik inceleme ve yan yana kaynak önizlemesini koruyor. ZIP üye/yol denetimi, inceleme özeti ve üzerine yazmama testleri geçti. Aday kod çalıştırılmadı veya kurulmadı. MXC sonucu sabit ve güvenilir test komutuna ait. Tam ağsız aday test işçisi, bağımsız imza, demo/live/workspace tutarlı yedekleme, merkezi migrasyon ve uygulamayla veri neslini birlikte geri alma açık.

- Antigravity BULGU-05–08. Kredi kanıtı, OAuth yaşam döngüsü ve sağlayıcı ana süreç izolasyonu açık.
- BULGU-09. uncertain arşiv ön kontrolüne eklendi. Ayrı veritabanları arasında atomiklik sağlanmadı.
- BULGU-12–13. JSON fence ayrıştırması, sınırlı araç döngüsü ve benchmark dosyasını koruma test edildi. Editör satır sonu ve genel ajan bütçesi açık.
- BULGU-10/11/14/15/16. UI performansı, gezgin silme/adlandırma, Linux canlı kullanım, merkezi migrasyon ve belge temizliği bu birleşimde ele alınmadı.
- Önceki Codex takibi. Proje kapsamlı Skill metaverisi, güvenlik amaçlı Skill iptaliyle kuyruktaki snapshot ilişkisi ve sağlayıcı token ayrıntılarının eksikliği açık. [Antigravity dalı raporu](V0.9.9.7.1.md)

## Windows çalıştırma ve teslimat

Windows 11 derleme 26300, Python 3.12.10, SQLite 3.49.1 ve Git 2.52.0. İlk tam koşu 55,247 saniye ve son koşu 53,312 saniye. App Server alan testi yalnız 127.0.0.1 üzerinde sentetik HTTP/SSE kullandı. Test bağımlılıkları mevcut yerel ortamdan alındı.

    $env:POLYOFFICE_UI_TEST='1'
    $env:POLYOFFICE_LOOPBACK_TEST='1'
    python -B -m unittest discover -v
    python -B -m polyoffice.windows_isolation

[İlk birleşim koşusu](TEST_MERGED_WINDOWS.log) · [Nihai Windows günlüğü](TEST_MERGED_WINDOWS_FINAL.log)

Teslim edilen ZIP tek kaynak kökü içerir. Çalışma zamanı verisi, geçici test kopyaları ve kimlik depoları paketlenmedi. ZIP CRC ve bayt karşılaştırması ile Self-Development kaynak arşivi biçim denetimi yapıldı.

