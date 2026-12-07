# v0.9.9.19.2 — Güncel kabul

Modeller sekmesinde GPT doğrudan katalog ve Codex bağlantı testi yalnız metaveri. [Windows adımları](docs/V0.9.9.19.2.md) · [Codex denetimi](docs/CODEX_CONNECTION_ACCEPTANCE.md). Gerçek çıkarım kapalı. Aşağısı tarihçedir.

# v0.9.9.19.1 — Güncel kabul sınırı

Sentetik ajan cevaplarıyla ofis bağlamı ve durdurup yeniden açma testi. Gerçek model, Docker ve Windows kabulü açık; [rapor](docs/V0.9.9.19.1.md). Aşağısı tarihçedir.

# v0.9.9.19 — Güncel kabul sınırı

Yeni yerel protokol yalnız kendi 127.0.0.1 sentetik test sunucusunda doğrulandı. Gerçek model veya Docker kurma/çalıştırma talimatı değildir; mevcut canlı ve harcama kapıları değişmedi. [Rapor](docs/V0.9.9.19.md). Aşağısı tarihçedir.

# v0.9.9.18.1 — Güncel kabul sınırı

Canlı ofiste Test ZIP, tamamlanmış/başarısız araçlı görevden seçili adayları paketler; kaynak proje değişmez, yürütme yok. [Rapor](docs/V0.9.9.18.1.md). Gerçek Docker/Windows/model kabulü açık. Aşağısı tarihçedir.

# v0.9.9.18 — Güncel kabul sınırı

[Güncel rapor](docs/V0.9.9.18.md). Test paketi dosya seçicisi yalnız ZIP hazırlar; gerçek aday kodu, model gönderimi ve aktif sürüm geçişi kapalı. Gerçek Docker fixture doğrulaması ayrı operatör kabulü gerektirir. Aşağısı tarihçedir.

# v0.9.9.17.1 — Güncel kabul sınırı

[Güncel sürüm raporu](docs/V0.9.9.17.1.md): mevcut DB otomatik yükseltilmez. Windows case-only rename, hardlink ve tek-süreç UI kabulü açık. Kullanıcı testi v1.0 öncesi zorunlu değildir; gerektiğinde ayrı sentetik kopyada yapılır. Gerçek model, aday yürütme ve aktif sürüm geçişi kapalı. Aşağısı tarihçedir.

# v0.9.9.17 — Güncel kabul sınırı

Önce [güncel sürüm raporuna](docs/V0.9.9.17.md) bakın. Gerçek model/pilot gönderimi, aday kodu çalıştırma, kurulum ve otomatik release geçişi kapalıdır. Aşağıdaki eski prosedürler tarihsel kayıttır; gerçek gönderim önerileri geçerli değildir. Birleşik kullanıcı kabulü v1.0'a bırakılabilir. Windows'a özgü testler gerekirse ayrı, sentetik ve veri kopyasında yapılır.

# v0.9.8 güncel kabul

Önce [pilot prosedürünü](docs/V0.9.8.md) takip et. Normal canlı ofis sağlayıcı kanıtı olmadığı için kapalıdır. Önceki deneme planlarında geçen canlı gönderim talimatları bu sürümde geçerli değildir. Yeni Windows testinde sekme görünürlüğü, kilitli ajan modeli, OS kilidi/kurtarma ve gerçek tek tur pilotu önceliklidir. Gerçek ekip veya kota testi için ayrıca kabul gerekir.

# PolyOffice v0.8.0 — Birikimli Windows kabul testi

Önce `BASLAT_TEST.bat` ile aç. Bu başlatıcı `%LOCALAPPDATA%\PolyOfficeDemo_Test_v070` altında bağımsız, kalıcı bir deneme veritabanı kullanır. Ana v0.3 verilerini değiştirmez. `BASLAT.bat` ise önceki normal demo verilerini kullanır. Her iki modda da gerçek model bağlantısı kapalıdır; hiçbir test için abonelik/ek kredi gerekmez. Test ortamı yeniden açıldığında kaldığı durumdan devam eder; sıfırlamak için program kapalıyken test klasörünü başka bir adla yedekle. Ana veri klasörünü silme.

| No | Yapılacak işlem | Beklenen sonuç |
|---|---|---|
| 1 | Ofis, Görevler, Skill Merkezi, Kaynaklar, Geçmiş, Ayarlar menülerine sırayla tıkla. | Hepsi üstte kendi sekmesini açar. Önceki sekmeler kalır. Etkin sekme tek satırda belirginleşir. Çok sekmede `‹`, `›`, `⋯` ile gez. Kapatma `×`/Ctrl+W ile çalışır; Sohbet ve Ofis sabittir. |
| 2 | Pencereyi büyüt, geri al, sağ alt köşeden küçült. Görünüm'den Gezgin ve Danışman panellerini gizle/geri aç. | Başlık ve sekmeler kaymaz, paneller birbirini ezmez. Windows ölçeklendirmesi %100 ve %125/%150 ise mümkünse iki ayarda kontrol et. Dar ekranda Blueprint dikey kayar. |
| 3 | Yeni proje oluştur, örneğin `FPGA Deneme`. Ofis'e geç. | Yeni projede Yönetici, İstek Mimarı ve Gözlemci bulunur. Önceki projeye ait görev/dosya görünmez. |
| 4 | Ajan Paleti'nden Araştırmacı kartını Blueprint'e tutup bırak. Bir de aynı rolü ekle. | İki ayrı çalışan kimliği, benzersiz adlar ve Araştırma departmanı oluşur. Bir kartı grafiğin dışına sürükle. Kart kaybolur, arşive alınır. Liste/arşiv > Arşivi göster > Arşivle/geri al ile geri getir. ESC sürüklemeyi iptal eder. |
| 5 | Sohbet'te Yönetici seçiliyken `Verilog UART modülü yaz, test et.` yaz ve Gönder. Önizlemeyi önce Vazgeç, sonra tekrar açıp Onayla ve başlat. | İlkinde kayıt oluşmaz. İkincide Yönetici, Geliştirici ve Test Uzmanı kullanılır/oluşturulur. Ofis otomatik güncellenir. Görevler'de üç yerel aşama tamamlanır. Kod üretilmesi veya gerçek testbench çalışması beklenmez. |
| 6 | Yöneticiye `Bir web sitesi geliştir, arayüzü incele, test et.` görevini ver. | Farklı ekip planı çıkar; UX rolü eklenir, diğer çalışanlar korunur. Gerçek GPT seçimi değildir; anahtar sözcük tabanlı denemedir. |
| 7 | Ayarlar > 20 sn kota testi. Bir görev gönder; kota beklerken uygulamayı kapatıp tekrar BASLAT_TEST ile aç. | Sayaç saklanır, süre bitince iş bir kez tamamlanır. Görev geçmişinde tek tamamlanma görünür. Kaynaklardaki tüketim sentetiktir. |
| 8 | Gezgin'deki + ile `notlar.md` oluştur, birkaç satır yaz, Ctrl+S. Sekmeyi kapat, dosyaya çift tıkla. | Metin korunur. Kaydedilmemiş değişiklikleri kapatırken onay ister. Diğer proje dosyaları ayrı kalır. |
| 9 | Sağdaki Danışman'a `Bu projede hangi çalışanlar var?` yaz. Prompt üret, metni düzenle, Aktar. | Yerel özet görünür; aktarım yalnızca Sohbet kutusunu doldurur, görev başlatmaz. |
| 10 | Skill Merkezi > SUBÜ paketi al. Bir Skill seç, Statik test, Onayla, Projede etkinleştir ve Çalışana ata. | Statik testi geçmeden onaylanmaz; atanan Skill sayısı kartta artar. Gerçek A/B değerlendirmesi henüz yapılmaz. |

## Otomatik test

`TEST.bat` dosyasını çalıştır. v0.9.9.17 itibarıyla sonuçlar `%TEMP%` altında `PolyOffice_TEST_...txt` dosyasına yazılır; konumu TEST.bat gösterir. Testler geçici veri kullanır; gerçek model çalıştırmaz. PyJWT/crypto paketleri kurulu değilse imza testleri atlanabilir. İstersen `requirements.txt` içindeki eski bağımlılıkları bir sanal ortamda kur; günlük uygulama için gerekli değildir. Codex loopback testi bu başlatıcıda özellikle kapalıdır.

Hata bildirirken test numarası, beklenen/gerçek davranış, ekran çözünürlüğü ve Windows ölçek yüzdesini belirt. Varsa ekran görüntüsü ve TEST.bat günlük dosyasını paylaş. Kişisel OAuth bilgisi/anahtar gönderme.

## v0.5.0 ek kabul
- Ofis kartlarını, merkezi dikey hattı ve uç portlarını farklı ekip boyutlarında kontrol et. Gözlemci bağlantısız olmalı.
- Sağ tık özel koyu menüsünü aç, Esc ile kapat; klavye ile seçim yap. Yönetici işlemlerini önizle, iptal et ve tekrar onayla. Kilitli çalışanı değiştirmeyi dene; engellenmeli.

## v0.6.0 ek kabul
- Test modunda Modeller sekmesini aç: hesap ve model okuma düğmeleri devre dışı olmalı.
- Normal BASLAT.bat ile aç, Modeller > Hesapları oku. Mevcut DPAPI kaydının görünmesini bekle. Hesap yoksa resmî bağlantı açılır; önceki kullanıcı kayıtlarını silme.
- Modelleri oku / Kotayı oku: sonuç veya açık hata gösterilmeli. Bilinmeyen kota %0 olarak gösterilmemeli. Bu işlemler gerçek model turu değildir.
- Canlı model kullanımı hâlâ kapalıdır; test amacıyla harcama korumasını devre dışı bırakma.

## v0.7.0 ek kabul (v1 birleşik kontrolüne bırakılabilir)
- Misyonlar > hedef yaz > sınırlar > örnek hata sonrası revizyon > ekip onayı. 2 tur, QA ve Critic kontrolü, sentetik tüketim ve çalışma noktaları görünür.
- Tekrarlanan hata senaryosunda döngü durur ve İnceleme gerekli gösterilir.
- Kota simülasyonu, misyon duraklatma/başlatma ve programı kapatıp açma ile geçmiş korunur.
- Küçük token bütçesinde yeni işlem kabul edilmez; tamamlanan geçmiş korunur. Gerçek AI testi değildir.

## v0.8.0 ek kabul (v1 birleşik kontrolüne bırakılabilir)

- Skill Merkezi: SUBÜ paketi al; Deneme filtresi, arama, statik test, onay, Kütüphane geçişi, projede etkinleştirme, atama. Onaysız aday atanamamalı.
- Diğer > Yeni sürüm oluştur; eski içeriğin değişmediğini doğrula. Karşılaştır > aynı ailenin eski sürümü; Benchmark tabında baytlar ve gerçek kalite/token ölçülmedi ibaresi görülmeli. JSON raporu dışa aktar.
- Yeni sürümü onayla ve açık onayla değiştir, eski sürüme geri dön, etkin olmayan sürümü arşivle/geri al. Bekleyen görev sürümünün korunması, kilitli/aktif misyon kısıtları.
- İsteğe bağlı GitHub testi: gerçek herkese açık sabit commitli SKILL.md adresi, onay sonrası Deneme'ye gelmeli. Script yürütme yok.
- Sohbet/danışman gönder düğmesi boşken pasif, metin varken yuvarlak aktif; Ctrl+Enter ve fare davranışı, küçük pencere ve Windows DPI.

## v0.9.0 canlı kabul (kritik)
[Canlı ofis kabul talimatları](docs/V0.9.0.md). Kullanıcı v1.0’a kadar yerel arayüz testlerini erteleyebilir; fakat gerçek hesapta tek model turu ve ekip görevi başarısı olmadan v1.0 tam işlevsel kabul edilemez. Test modu gerçek çağrı yapmaz.

## v0.9.5 toplu kabul maddeleri (v1.0 öncesi)
- Gerçek tek GPT turu başarılı olduktan sonra Canlı ofiste yönetici + geliştirici + QA, Araçlı görev; kişisel veri içermeyen bir küçük Python dosyası seç. Aday dosyayı değiştirip sözdizimi kontrolü iste. Önce üretimin değişmediğini, sonra fark ve açık onayla yayımlandığını doğrula.
- Çakışan dosya değişikliği reddedilmeli; geçersiz Python/JSON başarıyla teslim edilmemeli. Gerçek tüketim ancak sağlayıcının bildirdiği veriden alınmalı. Kota dolunca hesabın yeni işleri durmalı.
- Bu pilot model kodunu çalıştırmaz; Verilog doğrulama ve terminal testi ayrı açık kabul maddeleridir.
