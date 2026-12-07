# PolyOffice v0.9.9.9 Windows arayüz performansı ve entegrasyon raporu

4 Aralık 2026

## Sonuç

v0.9.9.8 backup-dev kaynak arşivi ayrı geliştirme dizinine çıkarıldı. Verilen UI yamasının git apply --check sonucu 0, kaynak uygulaması başarılı. İlk Windows koşusunda 651/651 test 62,464 saniyede geçti. Ek düzeltme ve regresyonlarla nihai koşuda 659/659, 0 başarısız, 0 atlanan. Nihai süre 64,334 saniye. Üretim/hazır veri dizinleri kullanılmadı. Canlı gönderim açılmadı, gerçek model çağrısı, ücretli API ve kredi tüketimi olmadı.

- Temel ZIP SHA-256 · 96f49d5ed98d410f34c51839d25206b2f1de38667faa90f3e413cb6a57b4e8b9
- Yama ZIP SHA-256 · f1f06a565ea54484fd6037a1823041c0a9ffae14119f402575f9d64b0e803a15
- Arşivdeki yama, rapor ve sentetik benchmark girdi olarak incelendi. Yetki sınırını kullanıcının talebi ve mevcut güvenlik kapıları belirledi. Ekteki Linux sonuçları Windows kanıtı olarak kullanılmadı. [Yama kontrol günlüğü](UI_PATCH_APPLY.log) · [Ekteki rapor](PolyOffice_v0.9.9.9_Rapor.md)

## SQLite değişiklik algılama ve görünürlük

PRAGMA data_version aynı bağlantıdan karşılaştırılıyor ve diğer bağlantıların commit'lerini gözlemliyor. total_changes kendi bağlantısındaki değişiklikleri yakalıyor. Yerel rollback sonrası gereksiz bir render oluşabilir. Dış rollback'in ve henüz commit edilmemiş verinin yenilemeye yansımadığı test edildi. Render başlamadan alınan revision değeri korunuyor. Render sırasında tamamlanan başka bir commit, sonraki tick'te tekrar görülür. Bu damgalar yalnız UI yenileme kararı için kullanılıyor. [SQLite data_version](https://www.sqlite.org/pragma.html#pragma_data_version)

Yama gizli Canlı Ofis poll işlemine sorgu yaptırmıyordu. Ek değişiklikler, tam yenilemenin gizli Canlı Ofis logu, kaynak toplamı ve geçmiş listesini okumasını da önledi. Bu paneller açıldığında güncel projeyle çizilir. Canlı Ofis, proje değişiminde eski iş seçimini temizler. Gizli poll mesaj kuyruğunu boşaltmaya devam eder. Başarısız görünür okuma sonraki yenilemeye açık kalır. İlk render otomatik seçim yaparsa seçim damgası güncellenir ve boş tekrar çizim engellenir.

Yama, harici dosya değişiklikleri için eski boşta taramayı da kaldırmıştı. Bu regresyon giderildi. Görünür gezgin, SQLite değişikliği olmasa da beş saniyede bir taranabilir. Proje değişimi ve yerel dosya işlemleri anında güncellenir. Gizli gezgin periyodik tarama yapmaz. Ayrıca Windows görev çubuğu için bekleyen Tk callback'i kapanışta iptal edilir.

## Sorgular, görev kapsamı ve token ölçümleri

- usage ve usage_rows, görev başına tek tek sorgu yerine proje başına tek JOIN kullanıyor. Tamamlanmış, başarısız ve belirsiz turlar korunuyor. Hazır tur, farklı proje ve CLI dışı filtreler eski davranışla eşleşti. Eksik token bilinmeyen olarak sayılıyor. Geçersiz cached/input çifti toplama katılmıyor. Üç veri büyüklüğünde eski ve yeni raporların sonuç özetleri karşılaştırıldı.
- Sohbet ve gözlemci için görünür ilk 100 işlemin başlıkları seçiliyor, yalnız bunların tur metinleri toplu yükleniyor. Gözlemcinin son taslak aktarımı en yeni kayıtla sınırlı. Başlık ve tur sorguları aynı kısa SQLite okuma anlık görüntüsünde. Ayrı bağlantının iki sorgu arasındaki commit'i ilk okumaya karışmadı ve sonraki okumada göründü. [SQLite WAL snapshot izolasyonu](https://www.sqlite.org/isolation.html)
- Ajan durum görünümü, tam iş cevaplarını yüklemeden tek sorguyla çalışıyor. Etkin görev ve bekleyen/çalışan tur önceliği test edildi.
- Misyon özetinde her canlı iş için yapılan origin sorgusu, proje ve origin filtreli tek JOIN'e taşındı. Başka proje, görev, legacy origin ve son durum kapsamı test edildi.
- Kaynaklar paneli CLI görünümünde demo token toplamını hesaplamıyor. Yerel görünümde ad çözümleme yalnız ajan boyutunda yapılıyor. Bu çalışmada sağlayıcının gerçek token bildirimi veya abonelik kotası ölçülmedi.

## Windows benchmark

Windows 11 derleme 26300, Python 3.12.10 ve SQLite 3.49.1. Aynı deterministik canlı SQLite fixture'ın her sürümde ayrı süreçte oluşturulan eş kopyası kullanıldı. 100, 500 ve 5.000 geçmiş canlı işte tamamlanmış, başarısız, belirsiz ve hazır kayıtlar ile bilinen/eksik kullanım yer aldı. Canlı çağrı yok. Arayüz ölçümü gerçek Tk üzerinde, Canlı Ofis/Kaynaklar/Geçmiş sekmeleri arkadayken yapıldı. Giren yamadaki Linux ölçümleriyle veri ve makine eşdeğerliği varsayılmadı.

SELECT ve PRAGMA sayısı ayrı tek çağrıda SQLite trace ile ölçüldü. Zaman ölçümlerinde trace kapalıydı. Her ölçüm yedi örneğin medyanı. Kısa işlemler örnek içinde tekrarlandı ve CPU süresi çağrı başına bölündü. CPU değeri süreç CPU milisaniyesi. Windows sayaç çözünürlüğü nedeniyle çok kısa görevlerde sıfır görülebilir. RAM için Windows working set, özel commit ve süreç tepe working set kaydedildi. Bunlar Tk, yorumlayıcı, SQLite önbelleği ve benchmark altyapısını içerir. Örnek başına medyan RAM farkı allocator yeniden kullanımında sıfır olabilir; bu bir tahsis profili değildir. UI callback işlemi ölçüldü; ekran çizim gecikmesi ve FPS ölçülmedi.

Aşağıdaki diziler taban → gelen yama → nihai kaynak sırasındadır. Sorgu sayıları SELECT, süreler milisaniye.

- **100 iş.** usage 101 → 1 → 1 sorgu ve 1,742 → 0,889 → 0,877 ms. usage_rows 101 → 1 → 1 sorgu ve 1,247 → 0,422 → 0,398 ms. Gizli sekmelerde commit sonrası yenileme 236 → 135 → 20 sorgu; 5,213 → 3,189 → 0,928 ms duvar zamanı ve 3,676 → 3,289 → 0,521 ms CPU.
- **500 iş.** usage 501 → 1 → 1 sorgu ve 8,769 → 4,451 → 4,473 ms. usage_rows 501 → 1 → 1 sorgu ve 6,396 → 2,001 → 2,024 ms. Gizli sekmelerde commit sonrası yenileme 1.036 → 535 → 20 sorgu; 19,442 → 10,267 → 1,096 ms duvar zamanı ve 19,531 → 9,766 → 0,504 ms CPU.
- **5.000 iş.** usage 5.001 → 1 → 1 sorgu ve 92,983 → 48,835 → 50,862 ms. usage_rows 5.001 → 1 → 1 sorgu ve 65,756 → 21,871 → 23,163 ms. Gizli sekmelerde commit sonrası yenileme 10.036 → 5.035 → 20 sorgu; 188,595 → 96,620 → 2,015 ms duvar zamanı ve 187,500 → 93,750 → 1,875 ms CPU. İlk 100 geçmiş kayıt 5.001 → 5.001 → 2 sorgu ve 65,215 → 63,982 → 0,673 ms. Ajan durumu 5.001 → 5.001 → 1 sorgu ve 52,498 → 52,660 → 8,094 ms.
- **10 boşta tick.** 100/500/5.000 işte taban 2.360/10.360/100.360 SELECT çalıştırdı. Yama ve son kaynak her üç boyutta da 70 SELECT çalıştırdı. Nihai test ayrıca 20 PRAGMA yaptı. 5.000 işte 10 callback duvar süresi 1.978,195 → 0,829 → 0,899 ms.
- **Yüklü süreç RAM'i.** 100 işte working set 51.644 → 51.800 → 51.704 KiB. 500 işte 53.520 → 52.800 → 51.764 KiB. 5.000 işte 70.148 → 70.272 → 57.276 KiB, özel commit 49.288 → 49.304 → 35.456 KiB ve süreç tepe working set 70.564 → 70.496 → 57.276 KiB. Küçük işlerdeki yakın değerler belirgin RAM kazanımı göstermez.

usage, usage_rows, ilk 100 geçmiş kayıt ve ajan durumu için sonuç özetleri dokuz koşunun eşleştirilmiş kayıtlarında aynı. Nihai kullanım toplama sürelerinin gelen yamaya yakın olması beklenen sonuç. Ek çalışmanın ölçülen kazancı geçmiş okuma, ajan durumu ve görünürlük üzerinden geliyor.

Ham ölçümler ve SHA-256 sonuç karşılaştırması [Windows benchmark JSON](UI_WINDOWS_BENCHMARK.json) dosyasında, deney kodu [benchmark betiğinde](ui_windows_benchmark.py).

## Açık performans sınırları

Aktif görünümde her DB commit'i hâlâ genel UI revision'ını değiştirebilir. Yerel görev listesi ve demo sohbeti tam proje geçmişini okuyabiliyor. Aktif canlı kayıt ayrıntısının proje token özeti iş sayısıyla büyür. Çok proje için usage_rows proje başına sorgu yapar. SQLite sorgu planı ve farklı disk/DPI donanımlarında ayrı doğrulama bu teslimde yapılmadı. Görünüm başına invalidation, geçmiş sayfalama ve daha küçük SQLite okuma projeksiyonları sonraki ölçüm konularıdır.

Yedekleme ve geri yükleme kodu, SQLite şemaları, CLI/SIWC gönderim kapıları, hesap bağlama ve MXC probe kaynakları temel arşivle bayt düzeyinde korundu. Dar MXC'deki App Server başlangıç engeli ve gerçek dahil kullanım/kredi kanıtı bu UI işinde çözülmedi.

## Testler ve teslimat

Windows üzerinde POLYOFFICE_UI_TEST=1 ve POLYOFFICE_LOOPBACK_TEST=1 ile python -B -m unittest discover -v. DPAPI, NTFS yedekleme, gerçek Tk ve yalnız 127.0.0.1 sentetik App Server devam testi dahil. [Yama sonrası 651 test](UI_WINDOWS_PATCH.log) · [Nihai Windows testleri](UI_WINDOWS_FINAL.log)

Başlıca değişiklikler desktop.py, live_panel.py, live_bridge.py ve mission_panel.py. Gelen yamadaki ui_refresh.py, live_office.py kullanım özeti ve on yeni test entegre edildi. Sekme aktivasyonu davranışı değiştiği için Tk testinde gizli panelin iş listesini görünür olunca okuma beklentisi güncellendi. Ek regresyonlar tests/test_ui_performance_followup.py içinde. Uygulamanın iç sürüm metaverisi gelen yamadaki gibi korundu. Kaynak ZIP bütünlüğü ve Self-Development kaynak arşivi biçimi doğrulandı.

