# Antigravity bulgu durumu

Kaynaklar, güvenlik yaması özeti ve kullanıcının paylaştığı mimari analizdir. Bazı maddeler grup halinde verildi. Grup satırları bu yüzden kesin bir alt madde eşlemesi iddia etmez. Durumlar v0.9.9.10 geliştirme kopyasına aittir. [Teknik rapor](SECURITY_INTEGRATION_REPORT.md) · [Windows testi](SECURITY_WINDOWS_FINAL.log)

| Madde | Durum | Kapsam ve kanıt |
| --- | --- | --- |
| BUG-01 | Giderildi | ZIP üyeleri ve toplam bütçe sınırlandırıldı, gerçek akış ve boyut kontrolleri test edildi. |
| BUG-02 | Giderildi | Plan ve metaveri probu ortak yerel CLI keşfi kullanıyor; bulunamayan CLI testi geçti. |
| BUG-03 | Giderildi | Windows Stage, yedek ZIP'i ve statik aday dosyasında üzerine yazmayan rename. Stage süreç kesintisi ve hardlink bağımlılığı test edildi; POSIX fallback korundu. |
| BUG-04 | Giderildi | Hesap uyuşmazlığı beklenen neden üzerinden doğrulanıyor; yerel RSA imza regresyonları ayrı. |
| BUG-05 | Giderildi | Kasa kilidi süre sınırlı; gerçek Windows kilit rekabetinde zaman aşımı ve veri koruma testi geçti. |
| BUG-06 | Giderildi | Bütünleşik Python çalışma zamanı güven kökünde, envanter regresyonu var. |
| BUG-07 | Kısmi | Profil ve SQLite geçicileri özel köke yönlendirildi; App Server MXC başlangıcı hâlâ engelli. |
| BUG-08 | Giderildi | Eksik ve bozuk eforlar izin üretmiyor; tekrar eden model kimlikleri reddediliyor. |
| BUG-09 | Kısmi | Bozuk deflate yapılandırılmış hata, snapshot arşiv dizini altında. Demo-only yedek açık. |
| BUG-10 | Giderildi | Bozuk OAuth/JWKS yanıtı, yanlış tür, yinelenen alan ve süre hataları güvenli biçimde reddediliyor. |
| BUG-11 / BUG-12 | Açık | Grup özeti Skill geçişinde canlı boşta olma kontrolü, Skill tavanı, bozuk/arşivli Skill çıkarma ve seed transaction önerilerini içeriyor. Bu sürümde grup için yeni kapanış kanıtı yok. |
| BUG-13 | Kısmi | Workspace ad, üst dizin, junction ve hardlink kontrolleri test edildi. Ayrı Skill içe aktarma yolunun aynı korumalara alınması açık. |
| BUG-14 | Açık | Özel profil düzenlendi. Windows Job Object ve RPC satır/kuyruk sınırı entegrasyonu açık. |
| BUG-15 | Açık | Ek DLP kalıpları ve sözcük sınırları için özel değişiklik veya doğrulama yapılmadı. |
| BUG-16 | Belirsiz | Madde metni sağlanmadı. |
| BUG-17 / BUG-18 / BUG-19 | Açık | Grup özeti proje oluşturma, onay kaydırma, Enter davranışı ve BASLAT argümanlarını kapsıyor. Yeni düzeltme kanıtı yok. |
| BUG-20 | Belirsiz | Madde metni sağlanmadı. |
| BUG-21 | Belirsiz | Madde metni sağlanmadı. |
| BUG-22 | Kısmi | Sahip olunan DPAPI tamponları temizleniyor. Python kopyaları ve JWKS önbelleği açık. |
| BUG-23 | Belirsiz | Madde metni sağlanmadı. |
| BUG-24 | Belirsiz | Madde metni sağlanmadı. |
| BUG-25 | Açık | Yeni indeks grubu ve merkezî şema/migrasyon sürümü geliştirilmedi; mevcut performans regresyonları geçti. |
| GAP-01 | Belirsiz | Madde metni sağlanmadı. |
| GAP-02 | Belirsiz | Madde metni sağlanmadı. |
| GAP-03 | Belirsiz | Madde metni sağlanmadı. |
| GAP-04 / GAP-05 | Açık | Merkezî migrasyon, birleşik yedekleme bakım kipi ve yan yana salt okunur geri yükleme önizlemesi. |
| GAP-06 | Açık | Statik Self-Development önizlemesi sertleştirildi. Ağsız aday yürütme, insan onaylı terfi ve geri dönüş ayrı kabul gerektiriyor. |
| GAP-07 / GAP-09 | Açık | Birleşik sağlayıcı adaptörü ve eski yürütme yollarının konsolidasyonu. |
| GAP-08 / GAP-10 / GAP-13 | Açık | Grup özeti çalışma alanı işlemleri, örnek Skill'ler ve masaüstü modülerliği önerilerini içeriyor. |
| GAP-11 | Belirsiz | Madde metni sağlanmadı. |
| GAP-12 | Belirsiz | Madde metni sağlanmadı. |

**Sürüm çıkışını engelleyenler.** Sağlayıcının gerçek yürütme yoluna bağlanmış hesap, dahil kapasite ve kredi politikası kanıtı açık. Codex App Server'ın MXC içinde başlaması doğrulanamadı. Ayrı aday yürütme/paket terfisi işlevleri için uçtan uca izolasyon kanıtı yok. Canlı ve aday yürütme kilitleri kapalı.


## v0.9.9.11 ek değerlendirme

- GAP-01: canlı çıkarım kilidi kapalı; GAP-02: aynı yürütme yoluna bağlı harcama kanıtı yok; GAP-03: MXC altında sağlayıcı başlatma kanıtı yok. Önceki belirsiz satırları Antigravity metnindeki tanımlara göre netleştirir.
- GAP-04/05: ayrı bakım ekranı, desteklenen masaüstü başlatıcısı ile yedekleme arasında OS kilidi, iki şema için sürüm uyumluluğu ve isteğe bağlı kopya migrasyonu eklendi. Tüm yazıcılar için kilit, atomik snapshot ve tüm şema DDL merkezi yönetimi açık.
- BUG-19: BASLAT.bat argümanları iletiliyor; diğer alt maddeler açık. BUG-25: altı indeks yalnız yükseltilen kopyaya ekleniyor; yeni Windows performans ölçümü yapılmadı.
- GAP-11/12: genel izole kod/test/FPGA koşucusu ve uzun canlı otonom görev DAG akışı henüz doğrulanmadı.
