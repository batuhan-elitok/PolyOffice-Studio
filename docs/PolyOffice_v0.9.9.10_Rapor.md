# PolyOffice v0.9.9.10 — Denetim düzeltmeleri (Faz 1, ayrı yama)

## Kapsam ve kaynak

Kullanıcının aktardığı Codex sonuçları: 659/659 Windows testi, 5.000 sentetik görevde yenileme 10.036 SELECT/188,6 ms → 20 SELECT/2,0 ms. Bu rakamlar Codex tarafından bildirildi; burada tekrar ölçülmedi. Yeni Antigravity raporu 25 BUG ve 13 GAP içeriyor. Tam bütünleşik `PolyOffice_v0.9.9.9_ui-dev.zip` bu ortamda yok; Windows C: bağlantısı erişilebilir bir dosya değil. Bu çalışma için v0.9.9.7.1 Antigravity kaynak ZIP'i, önceki yedekleme eklentisi ve UI performans yaması birleştirilerek yerel taban kuruldu. Codex'e ait ek test ve güvenlik kodları yok. Tam uygulama ZIP'i değil, bu tabana göre üretilmiş birleştirme yaması teslim edilir. Codex dalının tamamı korunmalıdır.

## Değişiklikler

| Bulgu | Uygulanan değişiklik | Durum |
|---|---|---|
| BUG-01 | Yedek manifesti ve üyelerini `open().read(limit+1)` ile oku; başlık ve gerçek uzunluğu karşılaştır; kümülatif gerçek boyut sınırı uygula. | Yerel doğrulandı |
| BUG-02 | Plan ve probe yolları ortak native CLI keşfine yönlendirildi; bulunamazsa yapılandırılmış hata. Döngüsel importtan kaçınmak için yerel import. | Yerel/mock doğrulandı; Windows npm kabulü gerekli |
| BUG-03 | Selfdev önizleme ZIP'inde Windows no-replace rename, POSIX hardlink. | Kısmi; Stage.publish hardlink kurtarma protokolü bilinçli olarak değiştirilmedi. Windows testi gerekli. |
| BUG-04 | Yalnız kimlik/ağ yanıtı mocklanan beş DPAPI testinde verifier mock; subject değişimi spesifik hata koduyla doğrulanıyor. Eksik verifier testini değiştirmedik. | Windows koşusu gerekli |
| BUG-06 | Bilinen güven kökü modüllerinin normal aday ZIP ile değiştirilmesi/eklenmesi reddediliyor; salt referans satırı kabul ediliyor. | Statik koruma doğrulandı; secure-dev'e özgü tüm modüller için liste denetlenmeli. |
| BUG-08 | Eksik model efor listesi boş küme; bozuk tür/tekrarlı model kimliği yapılandırılmış engel. | Mock doğrulandı; izin varsayılmıyor. |
| BUG-09 | Bozuk deflate akışı güvenli ValueError; geçici yedek/restore alanı kontrol edilmiş hedef üst dizininde. | Kısmi: demo-only kurulum desteği hâlâ açık. Windows entegrasyonunda mevcut atomik yayın korunmalı. |
| BUG-13 | CONIN$/CONOUT$, boşluklu aygıt adları; workspace üst dizin ve hardlink okuma/içe aktarma kontrolü. | Kısmi: tüm skill yolları, hostile filesystem races, binary preview ve dosya silme kapsam dışı. |

BUG-01 için Antigravity'nin gerçek OOM iddiası bağımsız olarak yeniden üretilmedi; Python zipfile bazı açılmış veri sınırlarını zaten uygular. Ek sınırlar savunma katmanıdır, gerçek bir ZIP bombası ile bellek tükenmesi deneyi yapılmadı. Mevcut arşiv toplam RAM sınırı korunur; bu streaming restore mimarisi değildir. Güven kökü dosya listesi kendi başına kod yürütme güvenliği sağlamaz: başka bir modülün güven kökünü dolaylı değiştirmesi mümkündür. Aday kodu yürütme, kurulum ve canlı inference hâlâ kapalı kalmalıdır.

## Test kanıtı

- Yerel başsız tam koşu: 638 keşfedildi, 573 geçti, 65 atlandı, 0 hata/FAIL (11,325 s).
- Ayrı Xvfb ekran oturumlarında 57 arayüz testi: 57/57 geçti. Başsız koşudaki skip'lerin yerine sayıldı.
- Tekilleştirilmiş toplam: **630/638 geçti, 8 atlandı, 0 başarısız**. Atlananlar 7 Windows DPAPI ve 1 kurulu Codex loopback testi.
- Yeni testler: 13/13. Arşiv sınırları, bozuk sıkıştırma, trust-root, hardlink ve symlink, Windows aygıt adları, model eforu ve CLI keşif hata yolu.
- Hedefli test koşusu: 147 test, 132 geçti, 15 atlandı (tam koşunun alt kümesi).
- Temiz yerel worktree üzerinde git apply --check ve gerçek apply başarılı; 13 yeni test yeniden geçti.
- Windows 659-test dalı üzerinde uygulanabilirlik henüz doğrulanmadı. Değiştirilen DPAPI testleri Linux'ta atlandı. Gerçek Windows no-replace rename davranışı burada ölçülmedi.
- Canlı çağrı, gerçek hesap/kimlik bilgisi aktarımı ve ücretli API yok.

## Entegrasyon notları

Yamayı 659-testlik ui-dev dalının ayrı bir kopyasına uygula. Çakışmalar özellikle backup_bundle ve secure-dev modüllerinde olabilir. Codex'in daha sıkı schema, foreign key, açık işlem kontrolleri ve Windows no-replace restore yayınını kaldırma; var olan testleri koru. Mevcut güven kökü listesini gerçek bütünleşik modül envanteriyle karşılaştır. Bütünleşik test toplamı değişebilir; mevcut 659 + 13 = 672 yalnız çakışmasız ekleme varsayımıdır. Sürüm numarası ve dokümanlar tek kaynaktan eşitlenmeli; bu ayrı yamada __version__ değiştirilmedi.

## Kalan öncelikler

1. Faz 1 kalan: BUG-03 Stage.publish için Windows rename sonrası çökme kurtarması; BUG-05 kasa kilidi; BUG-07 profil izolasyonu; BUG-10 OAuth bozuk yanıtlar; BUG-11..25 kalanları ve sürüm/doküman tutarlılığı. Dosya sistemi işlemlerinde daha önce doğrulanan kurtarma kanıtını koru.
2. Faz 2: bakım kilidiyle bütüncül yedek/restore UI, iki DB için sürümlü migrasyon, kullanıcı onaylı dosya yönetimi. Yedekleme atomik snapshot olarak sunulmamalı.
3. Faz 3: sağlayıcı ana sürecinin Windows izolasyonu, aynı yürütme yoluna bağlı dahil kullanım/ek kredi yasağı kanıtı; güvenli aday test koşucu ve sürüm rollback. Bu kapılar kapanmadan gerçek v1.0 kabulü yapılamaz.
