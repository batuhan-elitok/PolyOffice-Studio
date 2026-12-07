# PolyOffice v0.9.9.7 güvenlik geliştirme raporu

4 Aralık 2026

## Sonuç

Geliştirme kopyasına iki bağımsız kontrol eklendi. Birincisi, SIWC App Server deneme akışında doğrulanan hesap, istemci, OAuth yetkisi ve hedef uç noktayı gönderime bağlıyor. İkincisi, Windows'ta yalnız sentetik girdiler kullanan, ağsız MXC süreç deneyini tekrarlanabilir kılıyor. Üretim sağlayıcı rotaları kapalı.

**Canlı kullanım için gereken kanıtlar eksik.** Açık belgelerde aynı SIWC kimlik bilgisine ve hedef rotaya bağlanan, makine tarafından doğrulanabilir dahil kullanım ve ek kredi engeli kanıtı bulunmadı. App Server ana süreci dar MXC profili altında SQLite başlangıcında durdu. Test komutunun ve onun alt sürecinin dosya izolasyonu bu bilgisayarda doğrulandı. Sağlayıcı ana sürecine aynı sonucu atfetmek mümkün değil.

Arşivdeki AGENTS.md ve proje spesifikasyonu mevcut güvenlik sınırları için okundu. Geliştirme kapsamını kullanıcı talebi belirledi. Orijinal ZIP'ten 169 dosya ayrı dizine çıkarıldı. Orijinal ZIP SHA-256 değeri 373d4ecf041ae7056214d2da39b78638405725cc4dd9d023b8752479ab3d75b4. Çalışan PolyOffice uygulaması, hesap kayıtları ve mevcut kurulum değiştirilmedi.

## Windows doğrulaması

- Orijinal sürümde 578 başarılı, 0 başarısız ve 0 atlanan test. Süre 59,600 saniye.
- Nihai geliştirme kopyasında 591 başarılı, 0 başarısız ve 0 atlanan test. Süre 47,265 saniye. 13 yeni regresyon testi dahil.

Windows 11 derleme 26300, Python 3.12.10, SQLite 3.49.1. POLYOFFICE_UI_TEST=1 ve POLYOFFICE_LOOPBACK_TEST=1 kullanıldı. DPAPI, NTFS dosya testleri, gerçek Tk diyalogları ve kurulu Codex App Server yerel SSE/yeniden başlatma testi çalıştı. App Server testindeki Responses istekleri yalnız 127.0.0.1'e ve sentetik Bearer başlığıyla yapıldı. Gerçek model isteği, ücretli API/kredi kullanımı ve gerçek kimlik bilgisi aktarımı sıfır.

İlk geliştirme koşusunda yerel entegrasyon bir hatayı yakaladı. Yeni çağrı kontrolü sqlite3.Row üzerinde sözlüğe özgü get yöntemini kullanıyordu. Anahtar erişimi düzeltilip tam koşu tekrarlandı. İlk hata günlüğü ve son başarılı koşu saklandı. [Temel test günlüğü](AUDIT_V0997_BASELINE.log) · [İlk regresyon koşusu](AUDIT_V0997_FIRST_REGRESSION.log) · [Nihai test günlüğü](AUDIT_V0997_FINAL.log)

## 1. Hesap, kapasite ve kredi güvenliğinin aynı rotaya bağlanması

### Uygulanan değişiklik

- PlanIdentity, yerel hesap kimliğini, OAuth istemcisini, doğrulanmış kullanıcı öznesini ve kesin erişim yetkisinin özetini birleştiriyor. Özne ve erişim özeti nesnenin olağan metin gösteriminde saklı tutuluyor. Bunlar günlük veya kalıcı DB alanı olarak kullanılmıyor.
- App Server açıldığında, hesap ve model kataloğu sorgusu kayıtlı **aynı erişim yetkisini ve hedef uç noktayı** kullanıyor. App Server alt sürecine verilecek OAuth erişim yetkisi ve hedef sabitleniyor. Oturum, thread, model, efor, kimlik veya rota değiştiğinde işlem yeni bir izin gerektiriyor.
- BoundPlanPolicy tam kimlik ve uç noktayla eşleşmeli. Dahil kapasite ve ek kredi engeli ayrı alanlarda kesin true olmalı. Gönderim anında sağlayıcı kanıtı, erişim yetkisi ve kullanıcı onayı ayrı ayrı zaman aşımına karşı kontrol ediliyor. Eski hesap düzeyi PlanPolicy tek başına bir turu geçiremiyor.
- Dış sağlayıcıya tur açma, hem abonelik adaptöründe hem App Server RPC katmanında kapalı. Yalnız tam sayısal loopback uç noktasında, uygulama testlerinin sağladığı sentetik yetki ve politika ile yürütme yolu denenebiliyor. Önceki native CLI ve doğrudan SIWC pilot kilitleri korunuyor. Bu test bağlantısı herhangi bir canlı kullanım yetkisi vermiyor.

### Resmî seçenekler ve açık kapı

Sign in with ChatGPT, uygulamanın kayıtlı OAuth erişim yetkisini doğrudan veya Codex App Server env_key üzerinden Responses rotasına vermesini belgeliyor. Sunucu sürecinin aynı yetkiyi taşıması, arada başka CLI hesabının seçilmesini önleyen uygun yapı. Kurulu App Server ile bu aktarımın ve yeniden başlatma sonrası thread devamının **sentetik uç noktada** çalıştığı doğrulandı. Bağımsız CLI koşusunda anlık hesap ve kota sorgusunu ayrı süreçte yapmak bu bağı sağlamıyor. Model/list yerleşik katalog döndürebilir. Katalog, kapsam veya plan türü harcama kanıtı değildir. [OpenAI SIWC App Server](https://developers.openai.com/siwc/token-sharing-open-source/codex-app-server) · [OpenAI modeller ve çıkarım](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)

OpenAI uygulama limiti ve kredi yönetimini resmî Kullanım ekranında belgeliyor. Bu denetimde aynı OAuth yetkisine bağlı bir makine politikası kanıtı veren desteklenen bir SIWC okuma yolu saptanmadı. PublishedPolicy bu durumda boş döner. Kullanıcı beyanı, sonradan hesap doğrulaması, tahmin edilen kota, sentetik kanıt ve CLI kota metaverisi SIWC kanıtı olarak kullanılmıyor. Hesap değişikliği veya yetki yenilemesi yeni bağ ister. İzin geçerliliğinin kaybolduğu bir tur yeniden denenmez. [OpenAI hesaplar, oturumlar ve kullanım](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions) · [OpenAI önizleme sınırları](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)

Önerilen maliyet düzeni küçük metin işlerinde doğrudan resmî SIWC üzerinden sabit OAuth yetkisi ve yerel bağlam yönetimi. Yerel kalıcı thread gerektiren işler için ayrı App Server süreci düşünülmeli. Her iki seçenek de sağlayıcının aynı yürütme yolunda doğrulanabilen, zaman sınırlı kredi ve kapasite kanıtı ile OS izolasyon kapılarını geçmeli. Performans veya gerçek token maliyeti ölçülmedi.

## 2. Windows MXC, proje dışı erişim ve bağlantı güvenliği

Yeni probe, PolyOffice'in bulduğu Codex 0.173.0-alpha.4.1 yürütülebilirini kullanıyor. Otomatik geriye düşüş yerine açık MXC seçimi var. Deney için ayrı CODEX_HOME, salt okunur proje ağacı, yalnız izinli çalışma zamanı klasörleri, özel geçici yazma alanı ve ağsız izin profili oluşturuluyor. Ortam minimal sistem değişkenlerinden kuruluyor. Hesap, API anahtarı, üretim yapılandırması veya keyfî kullanıcı komutu almıyor. Geçici dizin çalışma sonunda kaldırılıyor. [Codex Windows sandbox](https://learn.chatgpt.com/docs/windows/windows-sandbox) · [Codex izin profilleri](https://learn.chatgpt.com/docs/permissions)

### Deneyde geçen kontroller

- Güvenilir Python işlemi ile onun başlattığı cmd.exe, proje içindeki sentetik dosyayı okuyabildi. İkisi de komşu dizindeki aynı erişim denetiminden geçemedi.
- Proje içi yazma reddedildi. Açık izinli geçici çalışma dizinindeki yazma, okuma ve temizleme başarılı oldu.
- Hostta çalışan 127.0.0.1 dinleyicisine normal kontrol bağlantısı yapılabildi. MXC içindeki test işlemi aynı dinleyiciye erişemedi. Bu deney dış ağ veya bütün Windows ağ yüzeylerinin kapsamlı doğrulaması değildir.
- NTFS sabit bağlantısı ve sembolik bağlantı, staging denetiminde taşınmadan reddedildi. Denetim reparse girdisini dolaşmadan reddeder, tek bağlantılı normal dosya ve dizin kabul eder. Bu deneme canlı bir sürece sonradan oluşturulan bağlantılar için yarış dayanıklılığını ölçmedi. Junction ve diğer reparse türleri için kural mevcut, ayrı çalışma zamanı matrisi yapılmadı.

### Sağlayıcı ana sürecinde kalan engel

Aynı sandbox önekiyle başlatılan gerçek App Server, initialize yanıtı vermeden SQLite durum başlangıcında durdu. Tanı denemesinde migrasyon 23 sırasında SQLite CANTOPEN (14) görüldü. Ayrı izinli çalışma zamanı ve SQLite durum diziniyle denemeler bunu çözmedi. Dolayısıyla App Server ana süreci ve onun tüm alt süreçlerinin proje dışını okuyamadığı kanıtlanmadı. Güvenlik sınırı genişletilip tekrar denenmedi. Uygulamaya canlı süreç başlatma yetkisi verilmedi. [MXC deney günlüğü](AUDIT_V0997_MXC.log) · [Codex SQLite yapılandırması](https://learn.chatgpt.com/docs/config-file/environment-variables)

Bir sonraki kabul, yalıtılmış App Server'ın private SQLite ile açılıp proje içi okuma pozitif kontrolünü ve proje dışı okuma/yazma negatif kontrollerini geçmesi. Aynı sınırın çocuk süreçlerde ve temiz oturumdan yeniden başlamada geçerli olması gerekir. Startup sorunu çözülene kadar düşük ayrıcalıklı AppContainer/LPAC veya ayrılmış Hyper-V ortamı değerlendirilebilir. Bunlar bu geliştirme kopyasında kurulmadı. [Windows AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer) · [Windows Sandbox yapılandırması](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-configure-using-wsb-file)

Yeniden üretim için geliştirme kopyasının kökünde çalıştırın.

    python -B -m polyoffice.windows_isolation

Bu komut sabit, sentetik kontroller çalıştırır. Sonuç JSON'u canlı gönderim veya aday yürütme kilidini açmaz.

## 3. Self-Development için geçici ağsız test ortamı

Geçici ağsız komut, alt süreç ve özel yazma alanı bu Windows hostunda **fizibilite** düzeyinde doğrulandı. Mevcut SELFDEV.bat statik kaynak önizlemesini koruyor. Yeni probe bir aday ZIP'i açmaz ve aday kodu çalıştırmaz.

Uygulanabilir sonraki adımlar:

1. Güvenilir çalıştırıcı ZIP manifesti, kaynak tabanı ve değişen dosya özetini doğrulasın. Dosyaları bağlantısız kopyalar olarak boş, geçici ve salt okunur aday ağacına hazırlasın. Doğrulama ile açma arasındaki yarışlar için denetlenebilir dosya tanıtıcıları veya tamamen ayrı bir guest dosya sistemi kullanılsın.
2. Test denetçisi, test listesi ve bağımlılık kilidi adayın yazma yetkisi dışında kalsın. Ayrı özel scratch alanı dışında yazma, tüm ağ ve üretim kimlik deposu kapalı olsun. İşlem ağacı için zaman, işlem sayısı, RAM ve çıkış sınırı uygulansın. Job Objects kaynak/yaşam döngüsü denetimi olarak kullanılabilir. [Microsoft Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)
3. Model kullanmadan derleme, sözdizimi, regresyon ve yedekten dönme testleri çalışsın. Test kanıtları adayın tam ağaç özeti ve güvenilir çalıştırıcı sürümüne bağlansın. Normal uygulama klasörü hiçbir aşamada yazılabilir olmasın.
4. Yayıncı, aday/test özeti ve insan onayını ayrı doğrulasın. Yan yana kurulum, quiesce edilmiş tutarlı veri yedeği, test edilmiş migrasyon, sağlık kapısı ve uygulama/veri eşleştirilmiş rollback ayrı geliştirme konularıdır.

## Değişen kaynaklar ve kanıtlar

- polyoffice/spending.py ve polyoffice/plan.py. Kimlik, hedef, kapsam ve süreye bağlı izin.
- polyoffice/codex_probe.py. Probe için seçilebilir stderr hedefi. Normal çalıştırma sessiz kalıyor.
- polyoffice/windows_isolation.py. Sabit Windows MXC önkoşul ve sentetik erişim deneyi.
- tests/test_secure_provider.py. Yeni regresyonlar. tests/test_app_server.py ve tests/test_provider_center.py mevcut fixture'ları yeni izin sözleşmesine uyarlıyor.
- docs/STATUS.md, docs/DECISIONS.md, bu rapor ve denetim günlükleri.

Bu ZIP, ayrı geliştirme kaynak paketi. İmzalı kurulum, üretim yükseltmesi veya güvenli canlı kullanım onayı verilmedi.
