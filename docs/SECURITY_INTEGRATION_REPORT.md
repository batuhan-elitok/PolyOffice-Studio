# PolyOffice v0.9.9.10 güvenlik entegrasyonu

4 Aralık 2026 · Windows NT 10.0.26300 · Python 3.12.10 · Git 2.52.0.windows.1

## Yama uyumluluğu

659 testlik v0.9.9.9 UI-dev arşivi ayrı geliştirme kopyasına alındı. İlk `git apply --check` komutu `backup_bundle.py`, `codex_probe.py` ve `plan.py` için çakışma verdi. Diğer beş dosyanın filtreli kontrolü ve uygulaması geçti. Çakışan üç dosya elle birleştirildi. SQLite dosyalarının ve yan dosyalarının güvenli açılması, geri yüklemede şema ve yabancı anahtar doğrulaması, yerel Codex ikili keşfi, aynı taşıma yolundaki hesap/harcama bağlama kuralları ve fail-closed plan kabulü korundu. [Uygulama günlüğü](SECURITY_PATCH_APPLY.log)

## Birleşik değişiklikler

- **Stage yayını.** Windows'ta aynı dizindeki hazırlanmış dosya, hedefin üzerine yazmayan yeniden adlandırma ile yayımlanıyor. POSIX için hardlink yöntemi korunuyor. SQLite yayın niyeti yeni dosyanın hazırlık kimliğini (aygıt ve inode) ve beklenen SHA-256 değerini kapsıyor. Kesintiden sonra hedefin hem fiziksel kimliği hem içeriği doğrulanıyor. Aynı içeriğe sahip bağımsız hedef yayın olarak benimsenmiyor. Eski iki bağlantılı kurtarma kaydı ve mevcut dosya güncelleme akışı için uyumluluk korundu. Aynı SQLite defterinden yapılan yayınlar süreçler arası yayın kilidiyle sıralanıyor. Bu kanıt süreç kesintisi ve çakışma senaryolarını kapsıyor. Fiziksel güç kaybı, aynı alanı değiştirebilen dış yerel süreçler ve farklı dosya sistemi türlerinde dayanıklılık ayrıca doğrulanmalı. [Windows rename davranışı](https://docs.python.org/3.12/library/os.html#os.rename)
- **Arşiv ve çalışma alanı.** Yedek ve Self-Development ZIP okuyucuları üyeleri boyut ve toplam bütçeyle açıyor. Bozuk sıkıştırma hatası yapılandırılmış reddetmeye dönüyor. SQLite snapshot'ları denetlenen arşiv dizini altında geçici dosyalara alınıyor. Geçersiz Windows aygıt adları, üst dizin reparse noktaları ve çok bağlantılı dosyalar reddediliyor. Bu kontroller bir Windows sandbox'ı sağlamıyor. Demo-only yedekleme, ortak migrasyon ve uygulama/veri ortak geri dönüşü açık.
- **Self-Development.** Güven kökü, bu paketteki tüm `polyoffice/*.py` çalışma zamanı modüllerini kapsıyor. Envanter regresyonu yeni bir modül listeye eklenmeden pakete girerse başarısız olur. Girdi, hedef ve üst dizin kontrolleri önizleme ve yayın sınırlarında uygulanıyor. Aday statik kalıyor. İzole test yürütme ve otomatik terfi bu sürüme eklenmedi.
- **BUG-05 ve BUG-22.** Windows DPAPI kasası 30 saniyelik monoton son tarih ve bloklamayan kilit denemeleri kullanıyor. Kasa ve kilit dosyası için dosya türü, reparse noktası, çoklu bağlantı ve kilit tanıtıcısı kimliği kontrol ediliyor. DPAPI'ye ait değiştirilebilir arabellekler hata yolunda da temizleniyor. Python'un değiştirilemeyen kopyaları için silme garantisi yok. Refresh kilidi aynı yenileme kimliğini iki sürecin eşzamanlı döndürmesini önlemek için ağ işlemi boyunca tutuluyor. [Python Windows kilit API'si](https://docs.python.org/3.12/library/msvcrt.html#msvcrt.locking)
- **BUG-07.** Özel Codex profilinde HOME, kullanıcı verisi, geçici dizin, XDG ve SQLite yolları izole profil altında yeniden ayarlanıyor. Erişim anahtarı değişkenleri çocuk ortama taşınmıyor. Mevcut kullanıcı profiliyle yapılan ayrı metaveri yolu korunuyor. Bu, çocuk süreç profilinin yönlendirilmesidir. İşletim sistemi dosya izolasyonu kanıtı ve süreç ağacına Job Object uygulanması açık kaldı.
- **BUG-10.** OAuth token yanıtında yinelenen JSON alanları, biçim ve tür hataları, bozuk JWKS, geçersiz süreler ve sorunlu yerel kayıtlar güvenli hata yoluna taşındı. OAuth ham yanıtı ve kimlik bilgileri tanı çıktısına kopyalanmıyor. Anahtar döndürme ve önbellek geçerliliği ayrı tasarım istediği için JWKS önbelleği eklenmedi. Hesap testi yalnız yapay token değişimi için doğrulayıcı dikişini taklit ediyor. İmza testleri yerelde gerçek RSA doğrulaması yapıyor.
- **Sürüm.** Paket sürümü, README ve START_CODEX v0.9.9.10 ile eşitlendi. Eski sürüm kayıtları tarihsel belgeler olarak saklandı.

## Windows doğrulaması

| Koşu | Başarılı | Başarısız | Atlanan | Süre |
| --- | ---: | ---: | ---: | ---: |
| Yama sonrası | 672 | 0 | 0 | 72,778 sn |
| Nihai | 682 | 0 | 0 | 62,483 sn |

İlk koşu 659 taban regresyonu ve 13 yama testini, ikinci koşu ayrıca 10 entegrasyon regresyonunu içeriyor. Testler ayrı çalışma dizinlerinde Python unittest ile, Windows UI ve yerel loopback senaryoları etkin olarak çalıştı. Kanıtlara sentetik DPAPI kimlik döndürme, yerel App Server sürecinden yeniden başlatma testi, gerçek Windows junction/hardlink kontrolleri, ZIP akış sınırları, hatalı sıkıştırma, UI/SQLite regresyonları ve yayın öncesi/sonrası kesinti testleri dahil. Hardlink kullanılamadığında Windows yayınını doğrulayan test hardlink çağrısını yapay olarak engeller. exFAT ve FAT32 üzerinde fiziksel sürücü testi yapılmadı. [Yama sonrası günlük](SECURITY_WINDOWS_PATCH.log), [nihai günlük](SECURITY_WINDOWS_FINAL.log)

Ayrı gerçek yerel MXC probunda ana ve alt süreç sentetik proje dosyasını okuyabildi, komşu dosyaya erişemedi, proje yazımı ve loopback bağlantısı engellendi, özel geçici dizin yazılabildi. Aynı izolasyonda Codex App Server `initialize` sırasında `sqlite_startup_failure` döndürdü. `SQLITE_TMPDIR` yönlendirmesi bunu gidermedi. SQLite'ın hangi işletim sistemi çağrısında başarısız olduğu belirlenmedi. Yerel test çiftinin başarısı bu MXC sonucunu değiştirmiyor. [MXC günlüğü](SECURITY_MXC.log)

## Canlı kullanım sınırı ve kalan işler

Gerçek gönderim ve aday yürütme kapalı. Bu çalışmada gerçek model isteği, ücretli API, ek kredi işlemi veya gerçek hesap kimlik bilgisi aktarımı yapılmadı. Bir sonraki güvenlik kabulü için kullanılan gerçek yürütme yolunda hesap, dahil kapasite ve sıfır kredi politikasının sağlayıcı kanıtıyla bağlanması, ayrıca üretim Codex App Server sürecinin işletim sistemi izolasyonu içinde başlatılabilmesi gerekiyor. Kullanıcı beyanlı canlı mod, yerel model adaptörü ve ön ödemeli API önerileri bu entegrasyonun kapsamına alınmadı. [Sign in with ChatGPT / App Server](https://developers.openai.com/siwc/token-sharing-open-source/codex-app-server), [Windows sandbox](https://learn.chatgpt.com/docs/windows/windows-sandbox)

[Antigravity bulgu durumları](ANTIGRAVITY_STATUS.md) sağlanan özetin kapsama ve kanıt sınırlarını içerir. [Yedekleme](BACKUP_INTEGRATION_REPORT.md) ve [performans](UI_INTEGRATION_REPORT.md) raporları önceki ölçümleri korur.
