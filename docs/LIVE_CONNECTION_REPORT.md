# PolyOffice v0.9.8 · Canlı bağlantı raporu

**2 Aralık 2026 · OAuth bağlantısı onarıldı.** Mevcut PolyOffice kaydı resmî tarayıcı akışında yeniden yetkilendirildi. Model ve efor metaverisi doğrulandı. Canlı GPT pilotu için harcama/kota teyidi bekleniyor. Normal canlı ofis sağlayıcı kanıtı olmadan kapalı kalıyor.

## 1. OAuth hatasının nedeni ve belirsizlik

Gerçek Windows kullanıcı profilindeki DPAPI dosyası açıldı. Etkin kayıt kullanıcının belirttiği kayıtla eşleşti ve kayıtlı host, OAuth istemcisi, subject ve iki token alanı mevcuttu. Erişim tokenının süresi dolmuştu ve yenileme zamanı gelmişti. Kullanıcının izin verdiği tek OAuth yenileme denemesi `reauthorization_required` ile bitti. O sırada çalışan kod bu hatayı yalnızca sağlayıcının kalıcı yenileme hata listesinden bir kod alırsa üretiyor ve asıl kodu düşürüyordu. Hangi kesin alt kodun geldiği geriye dönük belirlenemedi. Refresh token süresi, iptal veya önceki rotasyon arasında ayrım yapılamıyor.

İlk kısıtlı PowerShell işlemi kullanıcı kasasını görmedi. Gerçek Windows profiliyle çalıştırıldığında kasa doğrulandı. Sistem Python'unda PyJWT ve cryptography eksikti. Projenin `.venv` ortamına requirements.txt kuruldu, `pip check` geçti. Eksik paket ayrı bir hata olasılığıydı. Bağımlılıklar kurulduktan sonra gerçek yenilemenin reddedilmesi, bu denemedeki asıl engelin kalıcı OAuth reddi olduğunu gösterdi.

Resmî akış mevcut istemci kimliği, aynı host kaydı, PKCE, nonce ve loopback geri dönüşünü kullanıyor. Yenilemede aynı istemciyle `refresh_token` grant ve `resource` gönderiliyor, `scope` atlanıyor. Dönen kayıt Windows kullanıcı kapsamındaki DPAPI kasasına atomik yazılıyor. [Hesap ve yenileme](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions) · [OAuth hata türleri](https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery) · [Resmî giriş](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)

## 2. Kaynak değişiklikleri

- Pilot, OAuth kayıt ve DPAPI sorunlarını, eksik JWT/kripto bağımlılığını, TLS/ağ kesilmesini, katalog 401/403 hatasını ve yeniden yetkilendirmeyi ayrı tanı kodlarıyla bildiriyor. Sağlayıcının serbest metni, ham yanıtı, token veya kullanıcı girdisi çıktı olarak verilmez. Kalıcı yenileme hatasının yalnız izinli makine kodu şifreli kayıtta korunuyor.
- Yenilemeye başlamadan imza doğrulama bağımlılığı kontrol ediliyor. Bu, doğrulayıcının eksik olduğu biliniyorken yenileme tokenının döndürülmesini engelliyor. Geçici hatalar kalıcı kimlik kaydını silmiyor.
- `CANLI_PILOT.bat --metadata-only` mevcut onay sorusundan sonra hesap kataloğunu, eforları ve kota RPC'sini dener. Bu modun çıkarım çağrısı yok. Pilot, seçilen model için katalogdaki none/minimal/low seçeneklerinden ilkini kullanır ve gerçek terminal yanıtında doğrulanan model kimliğini raporlayabilir. Başarısız veya belirsiz gönderim yeniden denenmez.

## 3. Gerçek hesap bağlantısı

**PASS.** Kullanıcı açık tarayıcı akışını tamamladı. OpenAI imzalı OAuth yanıtı doğrulandı ve aynı yerel kayıt geri döndü. Akış aynı kayıtlı istemci kimliğini kullandı ve değişen subject/istemciyi reddediyor. Ayrı süreçte hem Python metaveri komutu hem `CANLI_PILOT.bat --metadata-only` başarıyla katalog okudu. Bu gerçek hesap kanıtı yetkilendirme ve metaveri ile sınırlı. Yeni refresh tokenın canlı rotasyonu bu işlem sırasında ölçülmedi.

## 4. Modeller, eforlar ve kota

- `gpt-5.6-luna` ve `gpt-6-luna` için low, medium, high, xhigh ve max.
- `gpt-5.6-sol`, `gpt-5.6-terra`, `gpt-6-sol`, `gpt-6-astra`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6.2-sol` ve `gpt-6.2-astra` için aynı seçenekler ve ultra.
- Model isimleri, bu hesabın yetkili OAuth bearer tokenıyla resmî katalogdan geldi. Eforlar kurulu App Server kataloğuyla eşleştirildi. Model/eforla gerçek çıkarımın kabulü henüz ölçülmedi. İlk tur için `gpt-5.6-luna / low` adaydır. Hesaba ait marjinal tüketim ölçümü yok.
- **UNAVAILABLE.** Abonelik profili `account/rateLimits/read` çağrısında `-32600` verdi. Kalan kota ve yenilenme zamanı bilinmiyor. [Resmî katalog](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) · [App Server](https://learn.chatgpt.com/docs/app-server)

## 5. Harcama güvenliği

**BLOCKED.** Hesap kapsamı ve katalog yanıtı ek kredilerin kapalı olduğunu kanıtlamaz. Aynı hesap ve PolyOffice kaydı için kaydedilmiş uygulama limiti, kredi izni ve dahil kapasite kullanıcıdan istendi. Business kaydıysa ilgili çalışma alanı kredi izni de doğrulanmalı. Üretim kapısının kanıt gereksinimi sürer. Tek kullanımlık sabit pilot ayrıca açık onay ister. [OpenAI kullanım ve kredi ayarları](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites)

## 6. Gerçek GPT yanıtı ve token tüketimi

**BLOCKED.** Gönderim sayısı 0. Gerçek yanıt, model kimliği ve tur tokenı ölçülmedi. Ücretli API ve kredi işlemi yapılmadı.

## 7. Gerçek çoklu ajan testi

**BLOCKED.** Tek tur ve ayrı ekip onayı gerçekleşmeden ekip testi başlatılmadı. Otomatik ekip ve aday dosya senaryoları test sağlayıcısı kullanıyor. Sürümdeki sınırlı aritmetik örnek denetimi işletim sistemi terminalinden Python çalıştırmaz.

## 8. Testler

```powershell
.\.venv\Scripts\python -m pip check
$env:POLYOFFICE_UI_TEST='1'
$env:POLYOFFICE_LOOPBACK_TEST='1'
.\.venv\Scripts\python -B -m unittest discover -v
CANLI_PILOT.bat --metadata-only
```

**319 keşif, 319 başarılı, 0 başarısız, 0 atlanan.** 314 mevcut ve 5 yeni test tek koşuda 92.318 saniyede tamamlandı. Önceki Windows sekme kırpılması testi ve yeni genişlik regresyonu geçti. Windows otomatik test sonuçları [test günlüğünde](LIVE_CONNECTION_TESTS.log). Gerçek platform kontrolleri Windows Tk, DPAPI, SQLite, süreç/lock ve kurulu Codex App Server ile çalışır. App Server entegrasyonunun model akışı yalnız yerel 127.0.0.1 test sağlayıcısıdır. Yenileme reddi, ağ, işlem sırasında hesap değişimi, harcama denetimi ve pilot tekilliği için sentetik sağlayıcı kullanılır.

## 9. Kalan hatalar ve riskler

Sağlayıcı kredi ve kota ayarı makinece doğrulanamıyor. Resmî yenileme yanıtı yeni bir token ürettikten sonra bağlantı veya kaydetme kesilirse, yeniden yetkilendirme gerekebilir. Taze katalog modelin gerçek çıkarım kabulünü veya fiyatını kanıtlamaz.

## 10. Değiştirilen dosyalar

`CANLI_PILOT.bat`, `polyoffice/oauth.py`, `polyoffice/live_pilot.py`, `polyoffice/live_runtime.py`, `tests/test_accounts.py`, `tests/test_pilot_diagnostics.py`, `docs/LIVE_CONNECTION_REPORT.md`, `docs/LIVE_CONNECTION_TESTS.log`, `docs/STATUS.md`, `docs/DECISIONS.md`.

## 11. v1.0 engelleri

Kredi kısıtı ve dahil kapasite teyidi, ayrı onaylı tek gerçek model isteği, en fazla altı çağrılık ayrı onaylı ekip pilotu, gerçek kullanım ve dosya kabul kanıtı, normal ofis için doğrulanmış sağlayıcı politikası ve gerçek kota sonrası güvenli devam henüz açık. OAuth bağlantısı çalışıyor. **Bu kurulumun mevcut abonelik üzerinden gerçek çalışanları ofis mantığında çalıştırdığı henüz doğrulanmadı.**

## 12. Canlı pilot öncesi doğrulama · 2 Aralık 2026

### Harcama denetimi

**BLOCKED · Hesaba özgü ayarlar.** OpenAI, Go/Plus/Pro için kaydedilmiş uygulama limitinin %100 altında olmasının o uygulamanın kredi kullanmasını engellediğini belirtiyor. Business kredi izinleri çalışma alanı kurallarına bağlı. ChatGPT kullanım sayfası ilk açılışta bekleme ekranı gösterdi ve daha sonra oturum açma ekranına yönlendirdi. Tarayıcıda aynı ChatGPT hesabıyla oturum açılması gerekiyor. Etkin PolyOffice kaydının ayarı, kredi izni ve dahil kapasitesi görülemedi. Hesap ayarı değiştirilmedi. [Resmî kullanım ve kredi ayarları](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites)

### Kota RPC'sinin kesin nedeni

**PASS · Tanı.** Gerçek PolyOffice kaydıyla izole App Server açıldı. OAuth plan kapsamı mevcuttu. `account/read` çağrısı `refreshToken: false` ile `account: null` ve `requiresOpenaiAuth: false` döndürdü. `account/rateLimits/read`, null, boş nesne ve `excludeResetCreditDetails: true` parametreleriyle ayrı ayrı `-32600` ve `codex account authentication required to read rate limits` verdi. Sunucunun açık kaynak regresyon testi bu hata kodu ve metnini Codex hesap kimliği yokluğuna bağlıyor. Belgelenen SIWC `env_key` yolu OAuth tokenını Responses sağlayıcısına verir ve ayrı Codex girişi gerektirmez. Bu profil için desteklenen bir kota/reset çözümü doğrulanamadı. Birinci taraf Codex kota verisi PolyOffice uygulama limiti olarak kullanılmadı. Kalan kota ve reset zamanı bilinmiyor. [SIWC App Server yapılandırması](https://developers.openai.com/siwc/token-sharing-open-source/codex-app-server) · [App Server hesap RPC'si](https://learn.chatgpt.com/docs/app-server#6-rate-limits-chatgpt) · [Resmî Codex regresyon testi](https://github.com/openai/codex/blob/main/codex-rs/app-server/tests/suite/v2/rate_limits.rs)

### Gerçek model ve ekip durumu

**BLOCKED.** Tek gerçek BLUE turu, terminal yanıtı, işlem süresi, sağlayıcı tokenları ve gerçek ekip yürütümü ölçülmedi. Bu çalıştırmada gerçek model çağrısı, ücretli API işlemi ve kredi tüketimi sıfır. Ekip başlatma için başarılı tek tur ve ayrı onay gerekli. Mevcut normal ofis sağlayıcı kanıtı gerektiriyor. Politika kaynağı bu kanıtı sağlayamadığı sürece ayrı tek tur pilotunun başarısı normal ofisi açmaz.

Önceki **319/319 Windows koşusu** ve yerel App Server/fixture konuşma kurtarma kanıtı geçerlidir. Bu çalıştırmada uygulama kodu değiştirilmedi. Test sağlayıcısının yanıtı canlı GPT kanıtı olarak kullanılmadı.

## 13. Tarayıcı oturumu sonrası harcama kontrolü · 2 Aralık 2026

**PASS · Resmî Kullanım ekranı.** PolyOffice için kaydedilmiş uygulama limiti %20 ve plan kullanma izni açık. Kaydet düğmesi pasifti. Diğer uygulamaların kredi kullanma izni ve otomatik kredi yükleme kapalı, gösterilen kredi bakiyesi 0. Ortak plan kullanımının beş saatlik penceresinde %98, haftalık penceresinde %95 kaldığı görüldü. Ekran sırasıyla yaklaşık 5 saat ve 6 gün 17 saat sonra yenilenme gösterdi. Bunlar gözlem anındaki ortak plan değerleri. PolyOffice'e özel kalan miktar veya kota RPC çıktısı olarak kaydedilmedi. Hesap ayarı değiştirilmedi.

Tek `Say exactly: BLUE` isteği için `gpt-5.6-luna / low` seçeneğiyle ayrı kullanıcı onayı istendi. Gerçek ekip yürütümü için başarılı bir BLUE testi ve ayrı onay koşulu geçerlidir. Uygulama kodu bu kontrolde değiştirilmedi.

## 14. Kullanıcı onaylı tek gerçek BLUE denemesi · 2 Aralık 2026

**INCOMPLETE · Gerçek OpenAI abonelik isteği.** Gönderimden hemen önce resmî Kullanım ekranında PolyOffice limiti %20, plan erişimi açık, uygulama kredisi ve otomatik yükleme kapalı, kredi bakiyesi 0 olarak yeniden görüldü. Ortak planın beş saatlik penceresinde %92, haftalık penceresinde %94 kalmıştı. Bu değerler tek isteğin token tüketimi olarak kullanılmadı.

Kullanıcının açık onayıyla mevcut OAuth kaydı ve hesap kataloğu tekrar denetlendi. App Server katalog seçeneklerinde `gpt-5.6-luna / low` bulundu. PolyOffice'in tek kullanımlık pilotu, resmî Responses adresine bu model ve efor ile yalnızca `Say exactly: BLUE` girdisi için bir gönderim denemesi yaptı. Ölçülen taşıma süresi **1,430 saniye**. Pilot `LiveUncertain` döndürdü. Tanılama belirli bir HTTP durumunu veya ham sağlayıcı yanıtını kaydetmedi. Bu hata sınıfı taşıma ve tamamlanma doğrulaması sorunlarını kapsadığından kesin neden ayrıştırılamadı.

- Onaylı gönderim denemesi: **1**. Otomatik tekrar: **0**. API anahtarı veya ücretli alternatif rota kullanılmadı.
- Doğrulanmış BLUE yanıtı, gerçek yanıt model kimliği ve sağlayıcı token tüketimi: **bilinmiyor**. Sağlayıcıda işlemin tamamlanıp tamamlanmadığı da bilinmiyor.
- Gerçek ekip pilotu: **başlatılmadı**. İlk tur başarı koşulu sağlanmadı. Yerel ekip ve kurtarma testleri ayrı sentetik kanıttır.
## v0.9.8.1 · Windows doğrulaması ve minimal pilot öncesi

Kaynak paketinin `docs/V0.9.8.1.md` sürüm notu incelendi. Önceki 1,430 saniyelik `LiveUncertain` sonucu tek başına kök nedeni göstermiyor. Yeni pilot yalnızca `model`, `input`, `store: false` ve `stream: true` gönderiyor. Sağlayıcı eforu varsayılan kalıyor. [Sürüm notu](V0.9.8.1.md)

- **Windows regresyonu:** 339 testin tamamı tek koşuda geçti. Başarısız ve atlanan test sayısı 0, süre 64,010 saniye. UI ve App Server loopback opt-in açık, App Server model akışı sentetik. [Windows test günlüğü](WINDOWS_V0981.log)
- **OAuth ve katalog:** Etkin PolyOffice kaydıyla resmî metaveri çağrısı başarılı. Sekiz görünür model döndü ve `gpt-5.6-luna` listede. App Server kota RPC'si yine `-32600` döndürdü. Bu RPC'den PolyOffice'e özgü kota ölçülmedi.
- **Resmî Kullanım ekranı:** Kaydedilmiş PolyOffice limiti %20, plan erişimi açık. Ek kredi izni ve otomatik kredi yükleme kapalı, bakiye 0. Ortak 5 saatlik kotada %87, haftalık kotada %93 kaldı. Ekran sırasıyla 3 saat 33 dakika ve 6 gün 16 saat sonra yenilenme gösterdi. Hesap ayarı değiştirilmedi.
- **Canlı minimal deneme:** Yeni ve ayrı kullanıcı onayı istendi. Bu kaydın yazıldığı anda gönderim sayısı 0. Başarılı gerçek yanıt alınana kadar ekip pilotu bekliyor.

## v0.9.8.1 · Kullanıcı onaylı tek minimal BLUE denemesi

**2 Aralık 2026 · INCOMPLETE.** Gönderimden hemen önce resmî Kullanım ekranında PolyOffice uygulama sınırı %20, plan erişimi açık ve kaydedilmiş durum, ek kredi izni ve otomatik yükleme kapalı, bakiye 0 olarak görüldü. Ortak planın beş saatlik penceresinde %81, haftalık penceresinde %92 kaldı. Hesap ayarı değiştirilmedi.

`CANLI_PILOT.bat --minimal-request` mevcut OAuth kaydını ve canlı kataloğu kontrol etti. Katalogdan doğrudan `gpt-5.6-luna` seçildi. Tek `Say exactly: BLUE` isteğinde efor ve instructions alanları gönderilmedi. Pilot süresi, son katalog/kimlik kontrolleri dahil **2,140 saniye**. Program çıkış kodu 1. [Pilot günlüğü](MINIMAL_BLUE_V0981.log)

- **HTTP durumu:** 200. Tanılamada `Content-Type` değeri `missing`.
- **Sağlayıcı hata kodu ve sorunlu parametre:** Çıktıda yok.
- **SSE durumu:** `unexpected_content_type`. Pilot SSE ayrıştırıcısını başlatmadı, terminal olay doğrulanmadı.
- **Güvenli istek kimliği:** Çıktıda yok. Başlığın gelmemesi ile güvenli biçim denetiminden geçmemesi ayrıştırılamıyor.
- **Hata kaynağı:** HTTP yanıtı, SSE için gereken içerik türünü sunmadı. Gövde işlenmedi. Başlığın nerede eksik kaldığı, yanıtın boş olup olmadığı ve sağlayıcıda çıkarımın çalışıp çalışmadığı bilinmiyor. HTTP 200 bu soruları yanıtlamıyor. Önceki genel `LiveUncertain` denemesinin aynı sebepten durduğu doğrulanmadı.
- **Gerçek yanıt ve kullanım:** BLUE, yanıt modeli ve sağlayıcı token sayıları doğrulanmadı. Bir gönderim denemesi ve sıfır tekrar. Ücretli alternatif rota kullanılmadı. Başarı koşulu karşılanmadığı için ekip pilotu başlamadı ve ekip onayı istenmedi.

Uygulama kodu değiştirilmedi. Windows 339/339 sonucu önceki otomatik koşuya aittir.

