# Aşama 0 teknik fizibilite raporu

Bu dosya Aşama 0 ölçümlerini korur. Daha sonra gerçek PolyOffice OAuth kaydı ve konuşma içeren yerel App Server deneyi tamamlandı. Güncel sonuçlar [Aşama 1 kabul kaydında](PHASE1.md).

**2 Aralık 2026 · Sonuç:** Windows'ta yerel görev ve kurtarma çekirdeğini geliştirmeye devam etmek uygulanabilir. Resmî Codex App Server'ın kontrol protokolüne erişildi. PolyOffice'in kullanıcı aboneliğiyle ve sıfır ek harcamayla canlı görev çalıştırması **UNAVAILABLE**. Aşağıdaki bulgular kurulu CLI sürümü ve bu çalıştırma için geçerlidir.

**PASS** gözlenen kabul ölçütünün karşılandığını, **FAIL** çalıştırılan deneyde beklenen sonucun alınamadığını, **UNAVAILABLE** gerekli önkoşul veya kanıtın eksik olduğunu belirtir. Resmî belgeler sağlayıcının tarif ettiği yolu gösterir. Çalıştırma kanıtı ayrı verilir.

## Windows ortamı ve tekrarlama

Windows NT 10.0.26300.0 AMD64, PowerShell 7.6.9, CPython 3.12.10, SQLite 3.49.1, Git 2.52.0.windows.1, Node 24.19.0, Codex CLI 0.171.0-alpha.13.2. Üç başlangıç dosyası iç içe bulunan `PolyOffice_Codex_Baslangic` dizinindeydi. Başlangıçta kaynak kod ve Git deposu yoktu.

Proje dizininde kullanılan komutlar aşağıdadır.

```powershell
codex --version
codex app-server --help
codex login status
python -B -m polyoffice.codex_probe
python -B -m polyoffice.codex_probe --existing-account
python -B -m unittest discover -v
```

Kısıtlı ortamda CLI kendi geçici PATH takma adını oluştururken erişim uyarısı verdi. Sürüm, yardım ve mevcut giriş türü yine okunabildi. İlk asyncio denemesindeki takılma CPython'un Windows loopback soketinde izlendi. Boru tabanlı son sürüm izole profil testini aynı kısıtlı ortamda tamamladı. Mevcut hesabın canlı kota sorgusu yönetilen sandbox dışında çalıştırıldı. Python paket kurulumu veya ücretli servis kurulumu gerekmedi.

## Gerçek Codex App Server gözlemleri

- **PASS · Protokol.** Kurulu `codex app-server --listen stdio://` ayrı bir süreçte başlatıldı. `initialize` yanıtı alındı, ardından `initialized` gönderildi. Bu deneyde uygulamanın kendi model girdisi ve `turn/start` sayısı sıfırdı.
- **PASS · Mevcut CLI girişi.** CLI, ChatGPT ile giriş yapıldığını bildirdi. İsteğe bağlı gerçek profil sorgusunda `account/read` ve `refreshToken=false` ile gelen hesap türü de `chatgpt` idi. PolyOffice adına oturum açılmadı ve token dışarı alınmadı.
- **PASS · Yerel katalog.** İzole profilde `model/list` 11 kimlik döndürdü, sonraki sayfa işareti yoktu. Sonuçlar arasında `gpt-6.2-sol`, `gpt-6.2-astra` ve `gpt-5.5` vardı. Bu RPC yerleşik veya önbellekteki kataloğu döndürebilir. Belirli hesaba açık model ve modelin gerçek çalışabilirliği **UNAVAILABLE**. [Resmî model keşfi](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
- **PASS · İki boş oturum.** Aynı boş çalışma dizininde iki `thread/start` çağrısı farklı thread kimlikleri döndürdü. Gerçek mesajlarla bağlamların bağımsız kaldığına ilişkin kanıt **UNAVAILABLE**. Gerçek projeden dosya verilmedi.
- **FAIL · Boş oturumu süreçler arasında devam ettirme.** Sunucu kapatıldı, aynı geçici profil ile yeniden açıldı ve ilk thread kimliğiyle `thread/resume` çağrıldı. RPC hata kodu `-32600` geldi. Son sürümün izole ve hesap metaverisi eklenmiş çalıştırmaları bu sonucu tekrarladı ve çıkış kodu 1 verdi. Hata kodu tek başına kesin nedeni göstermiyor. İçinde tamamlanmış tur bulunan thread ile yeniden açılış ayrı bir kabul ölçütüdür ve **UNAVAILABLE**.
- **PASS · Hesap düzeyinde kota alanları.** Son `account/rateLimits/read` örneğinde birincil pencere 300 dakika, kullanım %23 ve reset Unix zamanı 1796182876 idi. İkincil pencere 10080 dakika, kullanım %17 ve reset 1796238709 idi. Bunlar sağlayıcının o sorgudaki değerleridir. İstek başına maliyet, kesin kalan token sayısı, PolyOffice uygulama kotası veya ilerideki erişim bu değerlerden çıkarılamaz. Prototip bu iki pencereyi okur. Tüm model/havuz kategorilerinin keşfi ileriki aşamadadır. [App Server protokolü](https://learn.chatgpt.com/docs/app-server)
- **UNAVAILABLE · Gerçek streaming, tur tokenları ve interrupt.** Aktif model turu başlatılmadığından delta, tur başına input/output/cache/reasoning ve kullanıcı interrupt sonucunu ölçmek mümkün olmadı. Terminal durum ve tüketim ayrıştırıcısı yalnızca sentetik olaylarla sınandı.
- **UNAVAILABLE · SIWC ve kimlik yenileme.** PolyOffice'e ait yetkili OAuth istemcisi ve bu uygulamaya verilmiş plan paylaşım onayı doğrulanmadı. Belgelenen `env_key` akışında istemci OAuth tokenını yeniler, App Server'ı yenilenmiş ortamla başlatır ve kayıtlı thread'i sürdürür. Bu zincir deneyde çalıştırılmadı. [App Server entegrasyonu](https://developers.openai.com/siwc/token-sharing-open-source/codex-app-server) · [Önizleme sınırları](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- **UNAVAILABLE · Sağlayıcı tarafında sıfır ek harcama.** İki pencerenin okunması uygulamaya özgü kredi ayarını kanıtlamaz. Prototipte ücretli API istemcisi, kredi satın alma, reset kredisi kullanma, hesap/model değiştirme veya çıkarım yolu yoktur. Gerçek aşım davranışı denenmedi. Hesap bakiyesi ve fatura toplamları sorgulanmadı.

## Çevrimdışı deneyler

**PASS · 12/12.** `python -B -m unittest discover -v` komutu son doğrulamada çıkış kodu 0 verdi. Testler geçici dosyalar kullanır. Gerçek sağlayıcıya bağlanmaz ve duvar saatiyle reset beklemez.

- **Kalıcı kota ve erişim teyidi.** Sahte kota hatası sonrası DB yeniden açıldı. Reset öncesi iş bekledi. Reset anında erişim bilinmeyince tekrar bekledi, erişim onaylanınca tek etkiyle tamamlandı.
- **Bilinmeyen reset, havuz sınırı ve sabit hesap.** Gerçek reset alanı boş kaldı. Yerel yeniden sorgu zamanı ayrı tutuldu. Aynı havuzdaki yeni iş sağlayıcıyı sorgulamadan bekledi, başka havuz ilerledi. Görev eski havuzda kaldı.
- **Gerçek süreç çökmesi, sentetik yan etki.** Alt Python süreci makbuzu ikinci DB'ye commit eder etmez `os._exit(73)` ile kapandı. İlk DB'deki görev `running` kaldı. Makbuz bilinmeyince `recovering` oldu. Makbuz doğrulanınca ikinci `apply` çağrısı yapılmadan tamamlandı. Durum geçmişi ve tek etki sayıldı.
- **Eşzamanlılık.** İki ayrı SQLite bağlantısı ve iki worker aynı reset anında yarıştı. Uygulama çağrısı bir kez gerçekleşti, tek makbuz oluştu.
- **Proje kapsamı.** Başka proje referansıyla aynı göreve erişim reddedildi. Görev ve etki sayısı değişmedi.
- **Veri kurtarma.** Bilinmeyen ileri şema sürümü değiştirilmeden reddedildi. Ayrı testte SQLite online backup ile v1 veritabanının kota bekleyen hali geri açıldı. Yedek alındıktan sonra uygulanmış etki dış makbuzdan bulundu ve tekrarlanmadı.
- **Protokol ve kullanım.** Beş test izin verilen RPC listesi, beklenmeyen sunucu isteğinin reddi ve hata mesajının temizlenmesi, eksik kota alanları, iki ayrı thread/tur için sentetik akış ve tekrarlı token bildiriminin tekil işlenmesini kapsar. Eksik değerler bilinmiyor olarak kaldı.

Test kaynakları [kurtarma senaryoları](../tests/test_recovery.py) ve [protokol senaryoları](../tests/test_probe.py) içindedir. Model ve Skill kilitleri, Observer yetkileri, üretim dosyası koruması, süreç ağacını iptal ve eski uygulama sürümüne dönüş için üretim kabulü **UNAVAILABLE**. Bunlar [sonraki kapılarda](STATUS.md) ele alınacak.

## Abonelik ve diğer bağlantıların koşulları

**Sign in with ChatGPT.** Resmî yerel/açık kaynak yolu uygulamaya sabit, opak bir host kimliği, OAuth kaydı, kullanıcı onayı ve plan paylaşım izni gerektirir. Dağıtım/lisans uygunluğu henüz karara bağlanmadı. Özel, ücretli veya uzaktan sunulan dağıtımın uygunluğu ayrıca doğrulanmalı. Hesaba özel katalog yetkilendirilmiş token ile alınır. App Server bunu kullanarak resmî Responses uç noktasına bağlanabilir. Bu yolun belgelendirilmesi, bu projeye onay verildiği anlamına gelmez. [OpenAI entegrasyon rehberi](https://developers.openai.com/siwc/token-sharing-open-source)

**Kredi kapısı.** Sağlayıcı kişisel planlarda partner uygulamalar için kredi kullanım tercihini, otomatik kredi satın alımını ve uygulama limitini ayrı yönetiyor. Business için üyelik ve çalışma alanı izinleri belirleyici. Canlı testten önce seçilen hesap ve uygulama için ek kredi kullanımının engellendiği sağlayıcı kontrolünden doğrulanmalı. Deney bütçesini güvence altına alamıyorsak karar `UNAVAILABLE`. Kota tüketerek bu sınırı sınamak gerekmiyor. [Partner uygulama kontrolleri](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites) · [Esnek kredi kullanımı](https://help.openai.com/en/articles/12642688-using-credits-for-flexible-usage-in-chatgpt-personal-plans)

**Klasik ChatGPT / Instant.** Plan paylaşımı mevcut ChatGPT konuşmalarını veya anıları açmaz. Instant için ChatGPT ürününde tarif edilen kullanım koşulunu PolyOffice'e taşımak için kanıt yok. Harici sohbet ve kullanıcının seçtiği bağlamı elle aktarması şartnamedeki seçenek olarak korunuyor. [OpenAI plan paylaşım kapsamı](https://developers.openai.com/siwc/token-sharing-open-source) · [ChatGPT ve Codex kullanım limitleri](https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-usage-limits)

**Claude · UNAVAILABLE.** Anthropic, üçüncü taraf uygulamalarında Claude.ai girişine ve kullanıcı adına plan kimlik bilgileri üzerinden istek yönlendirmeye izin vermiyor. Değiştirilmemiş Claude Code'un kullanıcının kendi resmî giriş akışıyla çalışması ayrı koşullara tabi. Bu seçenek değerlendirilirken dağıtım ve sözleşme koşulları ayrıca doğrulanmalı. API/ücretli bulut yolu bu prototipe eklenmedi. [Anthropic kullanım ve kimlik doğrulama koşulları](https://code.claude.com/docs/en/legal-and-compliance)

## Canlı kabul deneyinin sırası

1. Dağıtım uygunluğu, kalıcı host kimliği, uygulamaya özel resmî giriş, güvenli kimlik deposu ve sağlayıcı tarafındaki kredi kısıtını doğrula. Kullanıcının plan paylaşımına onay vermesi bu noktada gerekir.
2. Aynı hesap ve sabit modelle, ayrı thread'lerde birbirinden farklı sentetik veri kullan. Thread/tur referanslarını yerel görevlere bağla. Her turun yalnız kendi girdisini gördüğünü ve terminal durumunu kaydet.
3. Bir turda delta ve kullanım bildirimlerinin varlığını ölç. Başka bir turu resmî `turn/interrupt` ile kes ve terminal durumunu doğrula. Eksik değerleri boş bırak.
4. Tamamlanmış bir thread'i yeni süreçte aç. OAuth yenileme sonrasında aynı hesabın ve thread'in korunduğunu doğrula. Erişim reddi, belirsiz yan etki ve eksik maliyet kanıtında bekle. Sonuçları tarih ve CLI sürümüyle bu rapora ekle.
