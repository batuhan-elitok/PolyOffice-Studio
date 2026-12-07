# PolyOffice — v0.9.9.8 yedekleme altyapısı (ayrı eklenti)

## Temel ve kapsam

Codex'in bildirdiği 611/611 Windows testi, v0.9.9.7.1 secure-dev + Antigravity birleşiminin kendi ortamındaki kabul kanıtıdır. Birleşik ZIP bu çalışma ortamına yüklenmediğinden o kaynak kodu burada denetlenmedi veya değiştirilmedi. Bu eklenti mevcut yerel `PolyOffice_v0.9.9.7.1_Antigravity.zip` üzerinde geliştirilmiştir. Eklenti yalnızca yeni modül, test dosyası ve bu belgeyi ekler; mevcut güvenlik/yürütme modüllerinin üzerine yazmaz. Sürüm numarasını değiştirmez ve tam v0.9.9.8 teslimi değildir.

## Yapılan geliştirme

- `polyoffice/backup_bundle.py`: kullanıcı tarafından açıkça başlatılan çevrimdışı `create` ve `restore` işlemleri.
- `demo.sqlite` ve `live-office.sqlite` dosyalarını SQLite Backup API ile kopyalar. `quick_check` ve beklenen temel tablolar kontrol edilir. WAL'a işlenmiş, ana dosyaya henüz checkpoint edilmemiş kayıtlar da dahil edilir.
- `workspaces/` altındaki normal dosyaları, ikili verileri, satır sonlarını ve boş klasörleri korur. Çalışan süreç/dispatching durumlarını reddeder. Kaynak dosya envanteri ve DB `data_version` değişim denetimleri sıradan eşzamanlı değişiklikleri tespit eder.
- Kapsam, iki veri tabanı ve çalışma alanı ile sınırlıdır. Kök dizindeki DPAPI vault, CLI kimlik bilgisi dizini, kilitler ve WAL/SHM yan dosyaları arşive konmaz. Çalışma alanı ve DB'lerde kullanıcının kendi hassas verileri bulunabilir; ZIP şifrelenmez. Harici Codex oturumlarının yeniden erişilebilirliği garanti edilmez.
- Manifest her dosyanın SHA-256 ve boyutunu içerir. Geri yüklemeden önce bütün içerik ve iki SQLite kopyası doğrulanır. Arşivden yol geçişi, özel/bağlantılı üyeler, çakışan adlar, yinelenen JSON anahtarları, beklenmeyen dosyalar ve aşırı boyutlar reddedilir. Geri yükleme yalnızca yeni bir dizine yapılır, hata halinde yeni oluşturulan dizin temizlenir. Mevcut veri ve kaynak dosyalar üzerine yazılmaz.
- Sınırlar: 4096 üye, tek dosya 64 MiB, toplam içerik 128 MiB, manifest 2 MiB. Büyük FPGA çalışma alanları için henüz uygun olmayabilir. Boyut sınırları geliştirmenin ilerleyen aşamasında değerlendirilmelidir.

## Kullanım (yalnızca birleşik dalda bağımsız inceleme sonrası)

Önce tüm PolyOffice örneklerini ve çalışma alanını değiştiren diğer uygulamaları kapat. `--closed` operatörün beyanıdır; süreçlerin durduğuna dair OS seviyesinde kanıt değildir. Komutları proje kaynak kökünde çalıştır. Yedek ve geri yükleme hedefi mevcut olmamalıdır, üst klasörü mevcut olmalıdır. Örnek PowerShell:

```powershell
python -m polyoffice.backup_bundle create "$env:LOCALAPPDATA\PolyOfficeDemo" "$env:USERPROFILE\Desktop\PolyOffice-backup.zip" --closed
python -m polyoffice.backup_bundle restore "$env:USERPROFILE\Desktop\PolyOffice-backup.zip" "$env:USERPROFILE\Desktop\PolyOffice-Restore-Test"
```

İsteğe bağlı geri yüklenmiş kopyanın çevrimdışı açılması (sadece inceleme için, demo görev motoru kendi yerel işlemlerini ilerletebilir):

```powershell
python -m polyoffice.desktop --data-dir "$env:USERPROFILE\Desktop\PolyOffice-Restore-Test"
```

Üretim verilerinde deneme önerilmez; önce sentetik test. Geri yükleme kodu arşivden Python veya başka aday kod çalıştırmaz. Bir ZIP'in manifesti imza veya güvenlik sertifikası değildir; yalnızca kendi oluşturduğun/güvendiğin arşivleri geri yükle.

## Test kanıtı

Linux, Python 3.13.5 ortamı; test komutları kaynak kökünde `python -B -m unittest tests.test_backup_bundle -v` ve `python -B -m unittest discover -v`.

- 20/20 yeni yedekleme testi geçti. Testler gerçek yerel PolyOffice şemalarını, sentetik görev ve model yanıtlarını, gerçek SQLite ve dosya sistemi işlemlerini kullanır; model sağlayıcısına bağlantı kurulmaz.
- Tüm keşif: 615 test, 551 geçti, 0 başarısız/hata, 64 atlandı. 56 opt-in arayüz, 7 Windows DPAPI, 1 opt-in Codex loopback. Birleşik 611 testlik dal bu ortamda bulunmadığı için bu toplam ona ait değildir.
- Özellikle QA onayı, aday dosya ve araç makbuzları ile görevlerin geri yüklenmesi; WAL; bozuk SQLite; manifest uyuşmazlığı; yollar/hardlink/symlink; kaynak değişimi; hedef üzerine yazmama ve yazma hatasında temizleme sınandı.

## Açık konular

Çapraz SQLite ve dosya sistemi üzerinde atomik anlık görüntü garantisi yoktur; program kapalıyken çalıştırılmalıdır. İşlem sırasında zorla kapatma/güç kesilmesi kısmi yeni arşiv veya hedef bırakabilir. Manifest ve bütünlük doğrulaması eksik arşivi engeller, ancak tam crash-safe kurulum veya kaynak sürüm/veri ortak rollback sistemi henüz yoktur. Mevcut masaüstü yedekleme düğmesi bu modüle bağlanmadı. Veritabanı migrasyonu, uygulama sürümü kurulumu, canlı yeniden bağlanma, gerçek Windows çalışması, OS izolasyonu ve sağlayıcı kimlik/harcama kanıtı henüz doğrulanmadı. Canlı çağrı kilidi değiştirilmedi.
