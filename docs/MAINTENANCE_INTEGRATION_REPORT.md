# PolyOffice v0.9.9.11 Windows bakım ve migrasyon denetimi

4 Aralık 2026 · Windows NT 10.0.26300 · Python 3.12.10 · SQLite 3.49.1

Kaynak arşiv `PolyOffice_v0.9.9.11.zip`, SHA-256 `1914e6aace2b83b1aab1d8904d2dc471b91703a7a387bb5b30d9189c8d4bbfd7`. Çalışma ayrı bir geliştirme kopyasında ve sentetik verilerle yürütüldü. Üretim ve gerçek kullanıcı verileri kullanılmadı. Canlı model kilidi kapalı.

## Bakım ekranı ve başlatıcı

`BAKIM.bat` ile sentetik profil altında gerçek Tk penceresi açıldı. Başlatıcı bulunan Python Launcher çalışır bir Tk yorumlayıcısına sahip değilse PATH üzerindeki Python'a başvuruyor. Gerçek pencere açılışında 0, enjekte edilen başlatma hatasında 23 çıkış kodu korundu ve test profili boş kaldı. Boş veya göreli yedekleme kaynağı artık seçim penceresinden önce reddediliyor. Bakım ekranı yedek ve geri yükleme işlemlerini yerel bir iş parçacığında çalıştırır ve işlem sürerken kapatma isteğini kabul etmez. Bu başlatıcı denetimi pencere açılışı ve çıkışını kapsar, dosya seçiciler otomatik testte taklit edilir. [Başlatıcı günlüğü](MAINTENANCE_WINDOWS_LAUNCHER.log) · [Yeniden üretim betiği](maintenance_launcher_check.py)

## Bakım kilidi, eşzamanlı SQLite ve dosya sınırı

- **Yüksek, giderildi.** Ana masaüstü varsayılan veya seçilen veri dizinini açarken artık junction denetiminden önce alt dizin oluşturmuyor. Sentetik komşu dizinde hiçbir dosya/klasör oluşmadığı gerçek Windows junction ile doğrulandı.
- **Orta, giderildi.** Bakım kilidi dosyasının görünen kimliği ile açık tanıtıcısının kimliğini, dosya türünü ve link sayısını kilit ediniminden önce ve sonra karşılaştırır. Backup ve restore son yayından önce üst dizinin kimliğini yeniden denetler. Hardlink kilit reddi, eşleşmeyen kilit tanıtıcısı ve üçüncü bir işlemin hazırlık sonrasında hedefi oluşturması test edildi. Bunlar yerel işletim sistemi sınırında kötü niyetli yazara karşı izolasyon garantisi sağlamaz.
- **Orta, mimari sınır.** Masaüstü ve bakım komutu aynı kökteki kalıcı kilide uyar. İkinci süreç kilit tutulurken reddedilir; süreç öldüğünde OS kilidi serbest bırakır. Eski sürümler, dış editörler ve yardımcı modüllere doğrudan erişim bu kilide katılmayabilir. SQLite online backup her DB için bağımsız snapshot alır, kaynak imzası ile `data_version` olağan eşzamanlı commit'i tespit eder. Dosya ağacı ve iki SQLite için tek atomik snapshot yok. Bakımın kapalı uygulama/dış editör koşulu korunuyor. [SQLite Backup API](https://sqlite.org/backup.html)

## Şema uyumluluğu, geri yükleme ve kesinti

Demo SQLite sürüm 1 ve 2, Live SQLite sürüm 0 ve 1 kabul ediliyor. Yeni dosyalar eski uyumlu şemayla oluşturuluyor, açılışta yerinde migrasyon yok. Bilinmeyen sürüm ve ilgisiz DB reddediliyor. Yedekten yükseltme iki veritabanını geçici dizinde ve ayrı transaction'larda doğruluyor. Windows son hedefi ancak ikisi de başarılı olduğunda yeniden adlandırma ile yayımlıyor. Yükseltme veya yeniden yükleme eski veri dizinine geri yazmıyor.

- **Orta, giderildi.** İndeks doğrulaması aynı kolon adlarıyla yanlış collation veya sıralamayı kabul edebiliyordu. Artık indeksin anahtar kolonları, sırası, collation'ı, benzersizlik ve kısmi indeks nitelikleri denetleniyor. Uyumsuz tanım bütün DB işlemini geri alıyor. [SQLite PRAGMA index_xinfo](https://sqlite.org/pragma.html#pragma_index_xinfo)
- **Doğrulandı.** İkinci DB aşamasındaki yapay hata ile ayrı Windows sürecinin birinci DB commit'inden sonra zorla sonlandırılması farklı senaryolarda test edildi. Son hedef yayımlanmadı. Orijinal SQLite dosyaları ve yedek arşivi bayt düzeyinde korundu. Bakım kilidi süreç sonlanınca tekrar alınabildi ve yeni bir restore tamamlandı. Son yayından önce bağımsız oluşan mevcut hedef korunuyor.
- **Açık.** Zorla kapatmada yayımlanmamış geçici dizin kalabilir. Test sürecin kapanmasını kapsar. Güç kaybı, ağ dosya sistemleri, POSIX tarafında kesinti sonrası tam atomik terfi, uygulama ve verinin birlikte geri alınması ve dış editörlerin kilide katılımı doğrulanmadı. Geri yüklenen veri dizini düzenlenebilir. Yedek şifrelenmez ve hesap kasası içermez.

## İndeks performansı

Windows'ta 100, 500 ve 5.000 sentetik iş/sohbet satırında eski ve yükseltilmiş SQLite dosyaları karşılaştırıldı. Her sorgu için 7 grubun her birinde 120 sıcak yürütme yapıldı. Günlükte medyan süre, sorgu planı, sonuç satırı sayısı, geçiş süresi ve veritabanı diskteki boyutu var. Bu deney arayüz uçtan uca gecikmesini, eşzamanlı yazma maliyetini veya RAM tüketimini ölçmedi.

5.000 satır senaryosunda sohbet geçmişi **145,42 → 6,97 µs**, etkin proje işleri **185,08 → 36,47 µs**, hesap/durum filtresi **184,18 → 31,98 µs**, görev geçmişi olayı **140,58 → 4,46 µs**. Proje arayüzünün sıralı liste sorgusu **309,67 → 175,46 µs**, fakat sorgu planı hâlâ geçici B-tree ile sıralıyor. İlk satırı hemen bulabilen Skill sorgusundaki fark küçük kaldı. İki DB toplamı yaklaşık **2,40 → 3,02 MB** oldu. [Tam ölçüm](MAINTENANCE_WINDOWS_BENCHMARK.log) · [Ölçüm betiği](maintenance_benchmark.py)

## Windows test sonuçları

Değişmemiş kaynak tabanı 694 başarılı. Entegre kopyada 701 başarılı. Her iki koşuda başarısız ve atlanan test sayısı 0. `POLYOFFICE_UI_TEST=1` ve `POLYOFFICE_LOOPBACK_TEST=1` ile `python -B -m unittest discover -v` çalıştırıldı. Windows DPAPI sentetik kayıt kullandı. Kurulu Codex App Server gerçek yerel süreç olarak çalıştı, HTTP yanıtları ve token değerleri test loopback sunucusundan geldi. Arayüz testleri gerçek Tk ekranıyla çalıştı. [Arşiv tabanı](MAINTENANCE_WINDOWS_BASELINE.log) · [Nihai koşu](MAINTENANCE_WINDOWS_FINAL.log)

## Sağlayıcı sınırı

Ortak ProviderAdapter geçişi, kapalı bulut özellikleri ile Ollama, SIWC HTTP/SSE anomalisinin olası nedenleri ve aday çalıştırma izolasyonu ayrı raporda yer alır. HTTP 200 ve eksik Content-Type olayının kök nedeni doğrulanmadı. Canlı veya ücretli çağrı, ek kredi, gerçek hesap aktarımı ve aday kod yürütmesi yapılmadı. [Sağlayıcı mimarisi](PROVIDER_ARCHITECTURE_REVIEW.md)
