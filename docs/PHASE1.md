# Aşama 1 · Hesap bağlantısı, konuşma ve harcama güvenliği

**2 Aralık 2026.** PolyOffice adına resmî OAuth kaydı oluşturuldu. Kullanıcının sistem tarayıcısındaki onayı sonrasında OpenAI kimlik imzası ve plan paylaşım kapsamı doğrulandı. Hesaba özel model kataloğu okundu. **PolyOffice tarafından OpenAI'ye gönderilen gerçek model turu sayısı sıfır.** Kredi kullanımını engelleyen sağlayıcı ayarı bu çalışma sırasında doğrulanamadı.

## Kabul kaydı

| Deney | Sonuç | Kanıt ve kapsam |
|---|---|---|
| Yeni uygulama kaydı ve plan yetkisi | PASS · gerçek hesap | Loopback geri dönüşü, PKCE ile kod değişimi, OpenAI JWKS imzası, issuer, audience, nonce, süre ve kayıt kimliği doğrulandı. Yeniden açılan süreçte `account status` plan kapsamını gördü. |
| Abonelik hesabına özel modeller | PASS · gerçek hesap | OAuth erişim tokenıyla resmî `GET /v1/models` isteği 10 görünür model getirdi. `account options` bunları App Server'ın efor kataloğuyla eşledi. Örneğin `gpt-6.2-sol` için low, medium, high, xhigh, max ve ultra listelendi. Modelin çalıştığına ilişkin canlı kanıt henüz yok. |
| Kredi ve reset bilgisi | UNAVAILABLE · gerçek hesap | İncelenen SIWC belgeleri kredi kontrolünü ChatGPT kullanım ayarlarında tarif ediyor. Bu tercihi uygulama/hesap düzeyinde doğrulayan resmî bir okuma API'si tespit edilemedi. İzole abonelik profilinde `account/rateLimits/read` gerçek denemesi `-32600` döndürdü. Aşama 0'da mevcut birinci taraf CLI profilinden okunmuş pencereler buraya taşınmadı. Tarayıcı otomasyonu Windows üzerinde etkin URL'yi güvenle belirleyemediği için hesap ayarı okunamadı. |
| Canlı model denemesi ve canlı GPT geçmişi | UNAVAILABLE | Harcama kapısı kapalı. Giriş için verilen onay yalnızca hesap bağlantısını kapsadı. Model testi için onay istenmedi. Gerçek tur tokenı, kota aşımı veya gerçek GPT yanıtı ölçülmedi. |
| Konuşma içeren thread'i yeni süreçte sürdürme | PASS · gerçek App Server, sentetik model servisi | Kurulu CLI ilk soruyu yerel HTTP/SSE servisine gönderdi. Süreç kapandı. Yeni süreç aynı thread kimliğini sürdürdü. İkinci HTTP isteğinin gövdesinde ilk asistan yanıtı bulundu. İki model isteğinin ikisi de yalnızca `127.0.0.1` adresine gitti. |
| Kayıp terminal yanıtını geri alma | PASS · aynı entegrasyon | Yerel son durum ve yanıt eksik hale getirildi. Yeni süreç `thread/read` ile kayıtlı turn kimliğini buldu, sonuç tekrar yazıldı. Yerel sağlayıcıya üçüncü istek gelmedi. |
| İki ajan, hesap değişimi, model ve efor | PASS · yerel sınamalar | Aynı projede ayrı ajan UUID'leri ve thread'ler, ayrı bağlamlar. Aynı isimli ajan aynı projede hesaplar arasında kimliğini koruyor. Yeni oturum hesap/model/efor değerlerini sabitliyor. Gerçek ikinci bir kullanıcı hesabına giriş ve iki gerçek GPT ajanının konuşması sınanmadı. |
| OAuth yenileme ve saklama | PASS · Windows DPAPI ve sentetik OAuth; canlı yenileme UNAVAILABLE | Yeni bir süreç gerçek kaydı açabildi. Testlerde imza değişimi, nonce/audience/süre reddi, PKCE, hesap uyuşmazlığı, atomik yazma, geçici hata, iptal edilmiş refresh token ve rotasyon sınandı. Gerçek tokenın süresi dolmadan zorla yenileme yapılmadı. |
| Yerel checkpoint ve kota | PASS · mock | Kesin kayıp thread için yalnız aynı oturumun tamamlanmış geçmişi kullanıldı. Sonucu belirsiz isteğin tekrar gönderimi durduruldu. Reset gelince uygunluk yeniden sorgulandı. Bilinmeyen erişim beklemede kaldı, bağımsız hesap ilerledi. |
| Kullanım defteri | PASS · mock ve gerçek App Server'ın sentetik servisten aldığı ölçüm | Entegrasyondaki iki turun toplamı 20 sentetik token. Hesap, proje, departman, ajan ve görev kırılımları sınandı. Eksik telemetri ayrı sayılır. Bu ölçüm kullanıcının gerçek tüketimi veya faturası değildir. |

## Yerel çalıştırma

Windows, CPython 3.12.10 ve kurulu Codex CLI 0.171.0-alpha.13.2 ile çalıştırıldı. OAuth doğrulaması için proje sanal ortamında PyJWT 2.15.1 ve cryptography 50.0.2 kullanıldı. Yeni bir makinede aşağıdaki komutları proje dizininde çalıştırın.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -B -m unittest discover -v
```

Kurulu App Server ile loopback entegrasyonu ayrıca etkinleştirilir. Test kendi geçici profilini ve sahte tokenını üretir. Kişisel hesaba bağlanmaz.

```powershell
$env:POLYOFFICE_LOOPBACK_TEST='1'
.\.venv\Scripts\python -B -m unittest discover -v
```

Son çalıştırmada **30/30 PASS**, atlanan test sayısı 0, çıkış kodu 0. Bunların 12'si Aşama 0 regresyon testi, 17'si Aşama 1 bileşen ve hata senaryosu, biri kurulu App Server ile loopback entegrasyonudur. İki ayrı kasa erişimi aynı anda yenileme istediğinde sahte OAuth servisine tek refresh çağrısı gitti. Bağımlılık denetimi (`pip check`), Python sözdizimi ve belge içi yerel dosya bağlantıları da geçti. Gerçek hesap girişi ve katalog ölçümleri bu 30 testten ayrı çalıştırıldı.

**Hesap araçları.** `python -m polyoffice.account status` etkin yerel kayıt ve plan yetkisini, `models` hesaba ait model listesini, `options` model/efor eşleşmesini gösterir. `limits` ayrı abonelik profilinde resmî kota RPC'sini dener. Kimlik veya izin yeniden gerekirse `connect` sistem tarayıcısını açar. Kayıtlı hesaplar `list` ile listelenir. Kullanıcı `connect --account <kayıt-UUID>` ile kayıtlı hesabı yeniden yetkilendirebilir. Başarılı doğrulamadan sonra etkin hesap değişir. Hesap kayıtlarını ayırt etmek için yerel UUID kullanılır. Token veya callback adresi komut satırına girilmez.

**Oturum araçları.** `python -m polyoffice.chat --help` mevcuttur. `new` proje, departman, ajan, model ve efor alır. `queue-trial <oturum> --task <görev>` yalnızca kısa, sabit bir test mesajını sıraya alır. `history <oturum>` yerel geçmişi, `usage <boyut>` raporlanan miktarı ve bilinmeyen tur sayısını gösterir. `tick` bir kuyruk geçişi yapar. `watch` ön planda 30 saniye arayla uygun işleri kontrol eder ve Ctrl+C ile durur. `reconcile <işlem>` kabul edilmiş turu salt okunur sorgular. `approve-trial` ancak uygulama yetkisi, doğrulanmış güncel harcama kanıtı ve kapasite mevcutken kullanıcıdan tek işleme bağlı onay ister. Dağıtılan politika kaynağı bu kanıtı alamadığı sürece kapalıdır. Bir CLI bayrağı, bakiye, kullanıcının giriş yapmış olması veya model kataloğu kapıyı açmaz.

**Veri konumu.** Windows kullanıcı profili altındaki `%LOCALAPPDATA%\PolyOffice` konumunda DPAPI ile korunan kimlik kasası bulunur. Sohbet komutları kullanıldığında ayrı bir SQLite dosyası oluşturulur. App Server geçmişi hesap ve yerel oturum UUID'lerine göre ayrılır. Konuşma metinleri ve checkpoint'ler yerel dosyalarda açık metindir. Bu sürüm güvenilen yerel işletim sistemi kullanıcısı içindir. Ajanların bu dizine veya güvenlik koduna yazabildiği bir dağıtım desteklenmez.

## Devam koşulu

Kişisel planlarda sağlayıcının kaydedilmiş uygulama limiti ve uygulamalar için kredi kullanım izni, Business'ta üyeliğe ait çalışma alanı kredi izni incelenmeli. Kanıt etkin PolyOffice kaydıyla eşleşmeli ve model isteği anında geçerli olmalı. İncelenebilen bir ekran görüntüsü denetim için yardımcıdır, otomatik yürütmeye kalıcı yetki vermez. Güvenilir politika kaynağının entegrasyonu açık iştir. Koşullar sağlanınca kullanıcının seçeceği düşük eforlu modelde sentetik girdili tek tur için ayrı onay istenir. Sonrasında sunucu yeniden başlatılıp kayıtlı tur önce salt okunur doğrulanabilir. İkinci model turu ayrıca onay gerektirir.

## Resmî kaynaklar

- Dinamik istemci kaydı, zorunlu kapsamlar ve doğrulama. [OpenAI SIWC giriş akışı](https://developers.openai.com/siwc/token-sharing-open-source/sign-in) · [OpenID yapılandırması](https://auth.openai.com/.well-known/openid-configuration)
- Hesap eşlemesi, dönen refresh token ve iptal edilmiş oturumlar. [Hesap ve oturumlar](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions) · [Token alanları](https://developers.openai.com/siwc/token-sharing-open-source/token-reference) · [Hata yönetimi](https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery)
- Resmî plan sağlayıcısı, HTTP/SSE, yerel thread ve sınırlamalar. [SIWC App Server](https://developers.openai.com/siwc/token-sharing-open-source/codex-app-server) · [Model keşfi](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) · [Önizleme sınırları](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations) · [App Server RPC](https://learn.chatgpt.com/docs/app-server)
- Hesap türüne göre uygulama limiti ve krediler. [OpenAI kullanım ayarları](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites)
