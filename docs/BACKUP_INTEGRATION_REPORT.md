# PolyOffice v0.9.9.8 yedekleme entegrasyonu ve Windows denetimi

4 Aralık 2026

## Sonuç

v0.9.9.7.1 birleştirilmiş kaynak arşivi ayrı geliştirme kopyasına çıkarıldı. Eklentiden backup_bundle.py, 20 test ve tarihsel eklenti notu alındı. Önce özgün eklentiyle **631/631**, sertleştirmeden sonra **641/641** Windows testi geçti. Nihai koşuda 0 başarısız ve 0 atlanan test var. Üretim uygulaması, gerçek kullanıcı verisi ve hesap kayıtları kullanılmadı.

Arşivdeki proje yönlendirmeleri çalışma bağlamı olarak okundu. Eklenti belgesindeki başka test ortamına ve canlı veri yoluna ait örnekler doğrulama talimatı olarak kullanılmadı. Bu denetimin komutları geçici sentetik veriyle çalıştırıldı. Yama ve test kapsamını kullanıcının mevcut isteği belirledi.

## Doğrulanan Windows davranışı

- **Temel koşu.** Birleşik 611 regresyon ve eklentinin 20 testi, Windows 11 derleme 26300, Python 3.12.10 ve SQLite 3.49.1 üzerinde 71,176 saniyede geçti. UI ve loopback opt-in bayrakları etkin. DPAPI ve App Server yeniden başlatma dahil. App Server testinin HTTP/SSE yanıtları yalnız 127.0.0.1 üzerindeki sentetik servisten geldi. [İlk Windows günlüğü](BACKUP_WINDOWS_INITIAL.log)
- **Nihai koşu.** Aynı ortamda 10 ek sertleştirme testiyle 641 test, 69,923 saniye. Junction ve hardlink testleri gerçek NTFS üzerinde çalıştı. [Nihai Windows günlüğü](BACKUP_WINDOWS_FINAL.log)
- **Komut satırı.** Sentetik veri klasörüyle modülün create ve restore komutları ayrı süreçlerde PASS döndürdü. Geri yüklenen canlı görev kimliği korundu. [CLI günlüğü](BACKUP_WINDOWS_CLI.log)

### SQLite, WAL ve kapsam denetimi

SQLite Backup API iki SQLite dosyasının tutarlı **ayrı** kopyalarını oluşturur. Windows testinde checkpoint edilmemiş ancak commit edilmiş WAL verisi geri yüklendi. Orijinal WAL, SHM ve journal dosyaları arşivlenmedi. Çıktı veritabanları bağımsız rollback-journal kipiyle yazıldı. Geri yükleme sırasında yalıtılmış geçici kopyalar salt okunur ve immutable modda, yan dosyaya ihtiyaç duymadan denetleniyor. [SQLite Backup API](https://www.sqlite.org/backup.html) · [SQLite WAL](https://www.sqlite.org/wal.html)

Önceki eklenti SQLite bütünlüğü ve tek bir tablo adıyla yetiniyordu. Bu sayede başlatmada kullanılamayacak eksik bir şema, tutarlı ZIP özetleriyle geri yüklenebiliyordu. Bu yol mevcut demo ve live şema sürümleri, gerekli temel tablolar/sütunlar, integrity_check ve foreign_key_check ile kapatıldı. Çalışan görev veya açık canlı işlem kaydı, hem oluşturma hem geri yükleme doğrulamasını engelliyor. Kısmi şema, bilinmeyen sürüm, bozuk yabancı anahtar ve açık claim ek regresyonlarla reddedildi. Bu kontroller kaynak ağacına uygun temel şemayı denetliyor. Gelecek sürüm migrasyonu veya imzalı arşiv yetkisi sağlamıyor.

Kapsam demo.sqlite, live-office.sqlite ve workspaces. Projeler, yerel ajanlar, görevler, QA/aday kayıtları, ikili dosyalar, satır sonları ve boş klasörler geri yükleme testlerinde korundu. Kök kimlik depoları, Codex geçmişi, bağımsız depo ve uygulama kurulumu kapsam dışında. Dış sağlayıcı oturumuna geri bağlanma garanti edilmez. ZIP düz metin veriyi ve veritabanındaki konuşmaları sıkıştırır. Çalışma alanına elle konmuş dosyalar da kapsam içindedir. Manifest özeti bütünlük denetimi sağlar, kaynak doğrulaması veya şifreleme sağlamaz. Yalnızca güvenilen arşivlerin işlenmesi gerekir.

### Windows yolları, junction ve hardlink

Kaynak envanterinde ve geri yükleme hedefinin üst dizin zincirinde junction reddedildi. Testler yalnız geçici dizinlerde çalıştı ve dış sentetik dosya korunarak tamamlandı. Normal dosyalarda hardlink reddi mevcut ve yeni Windows testinde SQLite WAL yan dosyasına da uygulandı. Windows cihaz adları, alternatif veri akışı sözdizimi, standart dışı Windows yol ad alanları ve ZIP ad çakışmaları engellendi.

Dosya okuma, açılmış tanıtıcının kimliği ile ön/son yol bilgilerini denetliyor. Geliştirme sırasında Windows lstat ve fstat ctime değerlerinin aynı dosyada farklı olabildiği gözlemlendi. Açılış karşılaştırmasında ortak kimlik, boyut ve içerik zaman damgası alanları kullanıldı. Son kontrol aynı API içindeki ölçümleri karşılaştırıyor. SQLite kendi tanıtıcısını açtığı için bu kontroller kötü niyetli yerel süreçlere karşı tanıtıcı tabanlı bir OS sınırı oluşturmaz. [Windows reparse noktaları](https://learn.microsoft.com/en-us/windows/win32/fileio/reparse-points) · [Python dosya meta verisi](https://docs.python.org/3.12/library/os.html#os.stat)

### Eşzamanlı yazma ve yayımlama

Önceki eklenti ZIP'i ve geri yükleme hedefini doğrudan oluşturuyordu. Windows'ta artık aynı üst dizinde geçici üretim ve hedefin üzerine yazmayan rename kullanılıyor. Geri yüklenen dosyalar geçici dizinde arabellek boşaltıldıktan sonra fsync ile kapatılıyor ve SQLite kontrolleri bitince hedef adı görünür hale geliyor. İki eşzamanlı geri yüklemede yalnız biri tamamlandı. Son anda oluşan ZIP hedefi korunarak yedekleme reddedildi. Sentetik yazma hatası nihai klasör veya kısmi dosya yayımlamadı. POSIX kolunda ZIP için hardlink ile yayımlama ve geri yüklemede mevcut olmayan dizine özel oluşturma var. POSIX kolu bu Windows denetiminde çalıştırılmadı. Güç kesintisi ve Windows dizin metaverisinin diske kalıcı yazılması ayrıca sınanmadı. [Python rename davranışı](https://docs.python.org/3.12/library/os.html#os.rename)

Kaynak değişimi ve ayrı bağlantının SQLite commit'i testte yedeği engelledi. SQLite data_version, dosya tanıtıcısı ve envanter kontrolleri gözlenebilen değişiklikleri yakalar. İki SQLite dosyası ve çalışma alanı için tek transaction yok. --closed kullanıcının kapatma beyanı, süreç kilidi değildir. Aynı kullanıcı hesabıyla çalışan başka bir süreç dosya veya dizinleri değiştirebiliyorsa bu modüle güvenlik izolasyonu atfedilmemeli. [SQLite PRAGMA data_version](https://www.sqlite.org/pragma.html#pragma_data_version)

**Çalışma zamanı riski.** Test Python'unun bildirdiği SQLite 3.49.1 sürümü, SQLite'ın nadir eşzamanlı yazma/checkpoint WAL-reset hatası için bildirdiği olası sürüm aralığında. Bu denetimde o hata üretilmedi ve kullanılan derlemede üreticiye özel geri alınmış düzeltme doğrulanmadı. Canlı çok yazıcılı kullanım veya merkezi snapshot tasarımı için düzeltmeli SQLite derlemesi ayrıca doğrulanmalı. [SQLite WAL-reset duyurusu](https://www.sqlite.org/wal.html#the_wal_reset_bug)

## Hesap izolasyonu ve üretim sınırı

Temel arşivdeki bütün uygulama ve önceki test dosyaları yeni eklenen yedekleme modülü dışında bayt düzeyinde korunmuştur. CLI/SIWC gerçek gönderim kapıları, hesap bağlama, kota/kredi politikası, OAuth ve MXC kodları korunuyor. Yedekleme çalışması gerçek sağlayıcı kapasite veya kredi kanıtı üretmez. App Server'ın dar MXC ortamındaki SQLite başlangıç engeli bu işin kapsamı dışında kaldı.

## Arayüz, merkezi migrasyon ve birlikte geri alma

### Arayüz akışı

Bugünkü Geçmiş/Ayarlar düğmesi tek demo.sqlite yedeğini alıyor. Veri paketi ayrı bir çevrimdışı komut olarak kalıyor. Uygun arayüz tasarımı kullanıcının kapsamı görmesini, hedefi yeni bir dış dosya olarak seçmesini ve varsa açık işleri incelemesini sağlar. Ardından masaüstü yeni işleri durdurur, mevcut yazıcıları kapatır ve aynı veri dizinini kullanan diğer uygulama örnekleri için ortak OS bakım kilidi edinir. Aynı kilit taşınarak ayrı bakım çalıştırıcısına geçilir. Kopan veya belirsiz sağlayıcı gönderimleri tekrar edilmez. Geri yükleme önizlemesi doğrulanmış yeni dizinde açılır. Hesap bağlantıları bu inceleme kipinde kapalı kalır. Geçici kopyanın uygulama açılışında değiştirilmesi gerekirse bu bir deneme kopyası olmalı.

### Merkezi veritabanı migrasyonu

Demo ve canlı defter için birlikte tanımlanan uygulama sürümü ve şema uyumluluk matrisi gerekli. Mevcut canlı şema merkezi user_version migrasyon hattına sahip değil. Bağımsız migrasyon çalıştırıcısı orijinal dosyaları sabit tutup iki SQLite kopyasını yeni veri neslinde yükseltmeli. Her adım öncesi tekrar uygulanabilirlik ve sürüm sınırı denetlenmeli. İki DB arasında transaction birliği varsayılmamalı. Amaç, yeni nesli eksiksiz hazırlayıp çapraz proje/görev ilişkilerini, bütünlüğü, sentetik sağlık testini ve tekrar açılışı birlikte doğrulamak. Yalnız doğrulanan nesil terfi etmeli.

### Uygulama ve veri neslinin ortak geri alınması

Sürüm A / veri nesli A ve sürüm B / veri nesli B yan yana tutulmalı. Ayrı bir güvenilir başlatıcı, uygulama ve veri neslini aynı imzalı terfi kaydına bağlamalı. Bakım kilidi sürerken yeni kopyada doğrulama bitince tek etkin nesil işaretçisi değiştirilmeli. İlk sağlık kontrolü başarısız olduğunda kullanıcı trafiği açılmadan A/A çiftine dönülebilir. B yeni veri kabul ettiyse eski DB sessizce üzerine konmamalı. B saklanmalı ve gerekirse bağımsız veri uzlaştırma süreci yürütülmeli. Bu teslimatta üretim launch/promotion, imza, merkezi migrasyon veya geri dönüş işlemi uygulanmadı.

## Komutlar ve çalışma sınırları

Komutları geliştirme kaynağında, uygulama ve yazıcılar kapalıyken, yalnızca güvenilen arşiv ile çalıştırın. Örnek yol adları sentetik ortama aittir.

    python -B -m polyoffice.backup_bundle create C:\audit\test-data C:\audit\backup.zip --closed
    python -B -m polyoffice.backup_bundle restore C:\audit\backup.zip C:\audit\restored-data

Tam paket testinde POLYOFFICE_UI_TEST=1 ve POLYOFFICE_LOOPBACK_TEST=1 ile python -B -m unittest discover -v çalıştırıldı. Modül sınırları tek dosya 64 MiB, toplam açılmış içerik 128 MiB, manifest 2 MiB ve 4096 girdi. Büyük proje arşivleri, uzun yol yapılandırmaları, ağ dosya sistemleri, elektrik kesintisi ve kötü niyetli yerel süreç yarışları doğrulanmadı.

## Paket kaynakları

- Temel ZIP SHA-256 · f63670447be50fac7227dc86e7643a1675e24b22ff8c5987410448ee02d97051
- Eklenti ZIP SHA-256 · 337f71f9e01288af41e9de7b4da52d1df12959777a709c9559d59f5470942ba4
- Düzeltilen kaynak · polyoffice/backup_bundle.py
- Testler · tests/test_backup_bundle.py ve tests/test_backup_windows_safety.py
- Eklentinin özgün tasarım ve test notu · [BACKUP_V0998_ADDON.md](BACKUP_V0998_ADDON.md)

