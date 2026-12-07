# PolyOffice v0.9.9.9 — Arayüz performansı / ayrı entegrasyon yaması

## Temel ve kapsam
Codex'in kullanıcı tarafından aktarılan v0.9.9.8 backup-dev raporu 641/641 Windows testi bildiriyor. Bu dalın ZIP'i sohbete yüklenmedi; yerel C: bağlantıları bu ortamdan erişilebilir değil. Çalışma tabanı burada mevcut `PolyOffice_v0.9.9.7.1_Antigravity.zip` paketidir. Teslim tam bir birleşik sürüm değil; altı kaynak/test dosyasına ilişkin patch ve doğrulama çıktılarıdır. Codex'in güvenlik ve yedekleme kodlarıyla otomatik uyumluluğu iddia edilmez. Sürüm numarası bilinçli olarak değiştirilmedi. Canlı gönderim kapısı, sağlayıcı ve yedekleme kodlarına dokunulmadı.

## Uygulama
- `ui_refresh.py`: SQLite `PRAGMA data_version` ile başka bağlantılardaki commit'leri, `total_changes` ile aynı bağlantının yazmalarını izler. Yalnızca görünüm geçersizleştirme için kullanılır; güvenlik/izin/QA kararları için kullanılmaz.
- `desktop.py`: saniyelik demo `tick()` çalışmaya devam eder, değişiklik yoksa tam render yerine durum/kota geri sayımı güncellenir. Proje değişikliği ve iki DB'nin değişiklikleri algılanır. Render başında alınan stamp, render sırasında gerçekleşen eşzamanlı commit'in sonraki tick'te gözlenmesini sağlar. Kullanıcının doğrudan işlemleri ve açık `refresh()` çağrıları korunur. Görev detayına mevcut görev listesi geçirilir; aynı liste ikinci kez sorgulanmaz.
- `live_panel.py`: 350 ms mesaj kuyruğu boşaltımı devam eder. Sekme gizliyken bu poll yolundaki render ve DB sorgusu atlanır. Görünürken kayıt/iş seçimi değişmediğinde ağır render atlanır. Başarısız DB okumasından sonra sonraki poll yeniden deneyebilir. Açık refresh ve değişiklik sonrası masaüstünün tam yenilemesi yine gizli sekmeyi render edebilir; tüm görünüm katmanı henüz tembel değildir.
- `live_office.py`, `live_bridge.py`: `usage_entries()` üzerinden proje başına tek JOIN ile bildirilen turlar akıtılır. Sıra, ajan kimlikleri, kapsam, bilinmeyen token ayrımı ve CLI filtresi korunur. `usage()` ve `usage_rows()` görev başına sorgu döngüsünü kaldırır. `view_jobs()` ve `agent_states()` henüz aynı optimizasyona alınmadı. Veritabanı şeması veya veri değişikliği yapılmaz.
- `tests/test_ui_refresh_perf.py`: 10 yeni test: aynı/harici DB değişikliği ve rollback; boşta tick ve durum yenileme; değişiklikte tam refresh; gizli sekme ve kuyruk; görünür sekme ve seçim; DB hata toparlanması; ölçüm kapsamı, geçersiz cache ve bilinmeyen token; tarihçe sorgu sayısı; gerçek Tk üzerinde harici commit sonrası güncelleme.

## Test kanıtı
Linux, yerel SQLite ve Xvfb. `python -m unittest discover -s tests -t . -v`: 605 keşfedildi, 540 geçti, 65 atlandı. 57 UI testi ayrı Xvfb süreçlerinde 57/57 geçti. Birleştirilmiş benzersiz sonuç: **597/605 başarılı, 0 gözlemlenen hata, 8 atlanan** (7 Windows DPAPI + 1 kurulu Codex loopback testi). Yeni 10 testin tümü (9 çekirdek + 1 gerçek Tk) geçti. Patch `git diff --check` ve temiz orijinal çıkarımında `git apply --check` geçti; temiz kopyaya uygulandı, yeni çekirdek testleri yeniden 9/9 geçti. Windows birleşik 641 tabanına ait değildir; sayıların doğrudan toplanması bir kabul sonucu oluşturmaz.

## Ölçülen performans
Yerel sentetik SQLite geçmişi, 100 ve 500 iş, tamamlanmış/başarısız/belirsiz/bekleyen turlar, bilinen ve eksik kullanım; 7 ölçümün medyanı. Eski fonksiyonlar değişmemiş kaynak tabandan alınmış, aynı DB üzerinde yeni fonksiyonlarla karşılaştırılmıştır. Her iki veri büyüklüğünde iki fonksiyonun sonuçları birebir eşittir.

| İş sayısı | Fonksiyon | Önce SELECT | Sonra SELECT | Önce ms | Sonra ms |
|---:|---|---:|---:|---:|---:|
|100|usage|101|1|2.615|1.696|
|100|usage_rows|101|1|1.224|0.489|
|500|usage|501|1|9.138|5.399|
|500|usage_rows|501|1|5.892|2.222|

Ek Tk deneyi: 100 geçmiş iş, 10 ardışık boşta callback, güncel renderer kullanılarak eski tam-yenileme zamanlaması taklit edildi. Tam yenileme 240 demo SELECT + 1110 live SELECT, değişiklik kontrollü yol 70 demo SELECT + 0 live SELECT; her iki yolda 20 PRAGMA. Ölçülen callback toplamı 32.862 ms / 0.584 ms. Bu gerçek FPS, Windows gecikmesi, CPU/RAM oranı veya tüm uygulama hızlanması değildir. Ekran boyutu 1600×1000 Xvfb; gerçek Windows performansı yeniden ölçülmelidir.

## Entegrasyon
1. 641 testlik `backup-dev` dalını yeni bir çalışma kopyasına kopyala. Patch'i kaynak kökünden `git apply --check <patch>` ile kontrol et; başarılıysa `git apply <patch>`. Çakışma varsa elle inceleyerek birleştir. Dosyaların bütünüyle eski dal kopyasını kullanma.
2. Yeni ve mevcut bütün testleri Windows'ta çalıştır; görünür/gizli UI, farklı DPI, iki SQLite bağlantısında eşzamanlı commit, yedekleme ve güvenlik regresyonlarını kontrol et. Gerçek model çağrısı yapma, gönderim kilidini kaldırma.
3. Entegre ZIP ve raporu yükle. Ayrı patch dosyası ayrıca paketin içinde vardır.

## Açık konular
Aktif görevde tam yenileme maliyeti hâlâ büyüyebilir; görünür panel bazlı ayrıştırma, geçmiş sayfalaması, arka plan okuma ve indeks ölçümü sonraki iyileştirmelerdir. Dosya silme/yeniden adlandırma, CRLF, tam veri migrasyonu, yedekleme UI, atomik snapshot, sürüm/veri rollback bu patch kapsamında değildir. Hesap bağlama ve OS seviyesindeki sağlayıcı izolasyonu kanıtı halen eksik; canlı çağrı kapalı kalmalıdır. Aday kod çalıştırılmaz. Hiçbir gerçek model çağrısı veya gerçek kullanıcı verisi kullanımı yapılmadı.
