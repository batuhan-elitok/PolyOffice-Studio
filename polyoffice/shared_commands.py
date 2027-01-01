"""Shared shortcut grammar. Only validated counts can be overridden by memory."""
from __future__ import annotations

import re
import sqlite3

CATALOG = "ortak-komut-kutuphanesi-v3"
CATALOG_FALLBACKS = ("ortak-komut-kutuphanesi-v3", "ortak-komut-kutuphanesi-v2")
# name: (summary, default, minimum, maximum, trusted local instructions)
COMMANDS = {
    'konsey': (
        'Konuyu farklı uzman bakışlarıyla değerlendir', 8, 2, 12,
        '1. Kararı, başarı ölçütünü ve kısıtları bir cümlede çerçevele. Tek sayı tam perspektif adedidir. 8-12 gibi aralıklarda tek boyutlu karar için alt, birkaç bağımlılık için aşağı yuvarlanmış orta, yüksek maliyetli veya geri dönüşü zor karar için üst değeri seç. Sayıyı ve gerekçeyi yaz.\n'
        "2. Konuya göre örtüşmeyen roller seç. Örneğin FPGA'da zamanlama, doğrulama ve güç ayrı sorular sormalı. Bir karşı görüş dahil her rol için numara, gerekçeli görüş, özgün risk ve doğrulama yöntemi ver. Roller tek modelin simülasyonu. Kendiliğinden ek ajan veya ücretli çağrı başlatma.\n"
        '3. Ortak görüşü, en güçlü itirazı ve sonucu değiştirecek bilgiyi belirt. Bir karar ve başarı eşiği olan küçük bir deney öner. Eksik veriden sahte uzlaşı çıkarma.\n'
        '\n'
        'Örnek → `/konsey 8-12 Yerel model mi bulut mu?`'
    ),
    'fikir': (
        'Özgün fikirler üret ve ilk deneyi seç', 5, 1, 12,
        '1. Hedef kullanıcıyı, sorunu, süreyi ve eldeki imkânları çıkar. Kısıt verilmemişse varsayımları kısa yaz. Aynı çözümün isim değişikliklerini ayrı fikir sayma.\n'
        '2. Tam istenen sayıda farklı mekanizma öner. Her satırda kullanıcı, ayırt edici çözüm, yaklaşık efor, kritik risk ve en ucuz doğrulama deneyi olsun. Doğrulanmamış pazar büyüklüğü veya benzersizlik iddiası kurma.\n'
        '3. Etki ve uygulanabilirliği aynı ölçekte karşılaştır. Bir kazanan, bir yedek ve ilk prototip için ölçülebilir devam veya bırakma eşiği ver. /juri izliyorsa aday numaralarını koru ve aynı rubriği hepsine uygula.\n'
        '\n'
        'Örnek → `/fikir 5 /juri 3 FPGA tabanlı proje`'
    ),
    'juri': (
        'Projeyi jüri gibi puanla ve eksikleri sırala', 3, 1, 12,
        '1. Değerlendirilen sürümü ve eldeki kanıtları belirle. Varsa yarışmanın rubriğini ve ağırlıklarını aynen kullan. Farklı toplamı önce özgün ölçekte, sonra 100 × puan / azami puan ile göster. Rubrik yoksa özgünlük, kullanıcıya etki, teknik doğruluk, uygulanabilirlik ve doğrulama kanıtı için ayrı ayrı 20 puan ayır.\n'
        '2. İstenen sayıda farklı jüri bakışı seç. Örneğin teknik hakem hata olasılığını, saha kullanıcısı iş akışını, ürün hakemi benimsenmeyi sorgular. Her biri bir güçlü yön, bir ciddi itiraz ve sonucu değiştirecek bir soru versin. Bunlar simüle edilmiş bakışlardır. Jüri sayısı puan çarpanı değildir.\n'
        '3. Her ölçütü puan/azami, somut dayanak ve kesinti gerekçesiyle göster. Varsayılan ölçekte karşılanmayan koşul 0, yalnız iddia 5, kısmi gösterim 10, ölçülmüş sonuç 15, hedefi tekrarlanabilir biçimde karşılayan sonuç 20 için referanstır. Ara puanları gerekçelendir. Bilinmeyeni başarısız sayma. Kanıt yetersizse geçici aralık ve istenecek kanıtı yaz.\n'
        '4. Aday başına puanları bir kez topla, toplamı kontrol et. Birden çok adayda ortak tablo, sıralama ve kazananın gerekçesi yeterli. Eşitlikte önce kanıt, sonra uygulanabilirlik. Sonunda öncelik sırasıyla en fazla üç düzeltme, etkilenen ölçüt ve doğrulama testi ver. Puan artışını garanti etme.\n'
        '\n'
        'Örnek → `/juri 5 Prototipi ekli şartnameye göre değerlendir`'
    ),
    'prompt': (
        'İsteği kopyalanabilir bir prompta dönüştür', 0, 0, 0,
        '1. Kullanıcının gerçek hedefini, hedef aracı, mevcut girdileri ve değiştirilmemesi gereken noktaları ayır. Açık koşulları koru. Bilinmeyenleri [hedef kitle] gibi doldurulabilir alanlara dönüştür.\n'
        '2. Tek bir kopyalanabilir metin içinde görev, bağlam, girdiler, sınırlar, beklenen çıktı ve kontrol edilebilir kabul ölçütleri yaz. Kod için ilgili dosyalar ve test beklentisi, tasarım için ekran ve etkileşim ölçütleri gibi işe özgü ayrıntılar ekle.\n'
        '3. Üretilen nihai promptu mutlaka tek bir ```prompt ... ``` kod bloğu içine koy ki kullanıcı doğrudan Canvas balonu içinde düzenleyip tek tıkla kopyalayabilsin. Zincirde geçen işlemleri ve sayıları yazılacak prompta taşı. Görevi yürütme, kod değiştirme, commit veya push yapma. İstenmedikçe prompt bloğu dışında gereksiz açıklama ekleme.\n'
        '\n'
        'Örnek → `/prompt /bug Açılışta boş ekran sorununu incele`'
    ),
    'plan': (
        'Etkileşimli sorularla aşamalı, esnek proje yol haritası oluştur', 0, 0, 0,
        '1. Hedefi, mevcut durumu, kısıtları ve kapsamı netleştir. Kritik tasarım, teknoloji veya öncelik kararları belirsizse uzun metin duvarı yazmak yerine `ask_question` aracıyla tıklanabilir etkileşimli sorular sor ve kullanıcının seçimiyle planı oturt.\n'
        '2. Planı katı ve değişmez bir emir listesi değil, ilerledikçe güncellenebilecek esnek ve detaylı bir yol haritası olarak hazırla. İşi mantıklı aşamalara (Fazlara) böl; her aşama için somut hedefi, üretilecek çıktıları/dosyaları, kabul ölçütlerini ve normal + köşe-durum test/doğrulama adımlarını belirt.\n'
        '3. Riskleri, bağımlılıkları ve açık kararları kısa özetle. Kullanıcı açıkça onaylayıp uygulamayı başlatmadıkça planlama aşamasında kal; dosya veya kod değiştirme.\n'
        '\n'
        'Örnek → `/plan PolyOffice içine yerel video/ses kurgu modülü ekleyelim`'
    ),
    'tara': (
        'Proje yapısını salt okunur incele', 0, 0, 0,
        '1. Salt okunur çalış. Erişilen kökü, kapsamı ve incelenemeyen alanları belirt. Belgeleri, bağımlılık tanımlarını, giriş noktalarını ve testleri incele. Üretilen çıktıları ve gizli dosya içeriklerini dışarıda bırak.\n'
        '2. Ana kullanım senaryosunu girişten kalıcı kayda kadar izle. Modül sorumluluklarını, dış bağımlılıkları, hata yollarını ve test boşluklarını gerçek dosya veya sembol adlarıyla ilişkilendir.\n'
        '3. En önemli üç bulguyu etki, kanıt, güven düzeyi ve önerilen kontrolle sırala. Şüpheyi doğrulanmış hata gibi gösterme. Erişim yoksa dosya uydurma. Düzeltme veya kurulum başlatma.\n'
        '\n'
        'Örnek → `/tara Ödeme akışını izle`'
    ),
    'bug': (
        'Hatanın nedenini bul, düzelt ve doğrula', 0, 0, 0,
        '1. Beklenen davranış, gözlenen belirti ve en küçük tekrar adımını belirle. İlgili kodu ve testleri incele. Mevcut kullanıcı değişikliklerini koru.\n'
        '2. Hipotezleri ayıracak küçük bir test seç. Önce hatayı gözle, sonra nedenini dosya ve işlev düzeyinde açıkla. İzin varsa en küçük hedefli düzeltmeyi uygula. Sadece teşhis istendiyse, /tara ile birlikteyse veya yazma yoksa yama önerisiyle sınırlı kal.\n'
        '3. Aynı testi tekrar çalıştır, yakın sınır durumunu ve ilgili regresyonları kontrol et. Sonuçta neden, değişen dosyalar, önce/sonra ve çalıştırılamayan kontroller yer alsın. Tekrar üretilemeyen hatayı çözüldü sayma.\n'
        '\n'
        'Örnek → `/otonom /kisa 2 /bug Ayarlar kaydedilmiyor`'
    ),
    'temizle': (
        'Gereksiz kod ve bağımlılıkları raporla', 0, 0, 0,
        '1. Önce raporla. Ölü kod, tekrar, kullanılmayan bağımlılık ve geçici çıktıları ayrı grupla. Her aday için yol, kanıt, beklenen fayda ve kaldırma riskini göster.\n'
        '2. Metin araması tek başına silme gerekçesi değildir. Dinamik import, plugin, yapılandırma, public API, build ve CI kullanımlarını kontrol et. Şüpheli veya kullanıcıya ait değişiklikleri koru.\n'
        '3. Yalnız açıkça uygulama istenirse doğrulanmış kapsamı küçük adımlarla düzenle. Gerekirse kilit dosyasını tutarlı güncelle. İlgili test ve build sonucunu, bırakılan adayları ve geri alma yolunu bildir. /otonom tek başına silme isteği sayılmaz.\n'
        '\n'
        'Örnek → `/temizle Kullanılmayan paketleri incele`'
    ),
    'git': (
        'Etkin projeyi private GitHub reposuyla feature branch + PR akışıyla eşitle', 0, 0, 0,
        "1. Kullanıcının doğrudan ve tek başına verdiği /git, etkin projeyi private GitHub reposuyla eşitleme isteğidir (/kisa ve /otonom eşlik edebilir). /git durum veya /git --dry-run yalnız salt okunur inceleme ve plan üretir. Açıklama, örnek, taslak, başka bir mod veya belirsiz argüman gönderim izni değildir.\n"
        "2. Etkin dizini, gerçek repo kökünü, varsayılan ana dalı (main/master), aktif dalı ve remote hedeflerini doğrula. Üst dizindeki başka bir repoyu kullanma. GitHub'da oturum açan aktif hesabın ve hedefteki doğru private projenin eşleştiğini kontrol et. Güncel tercihler için 2. Beyin'deki github-repo-ve-iki-dilli-readme-standardi-2 notuna bak. URL içindeki kimlik bilgilerini gösterme.\n"
        "3. Mevcut doğrulanmış repoda uzak durumu git fetch ile kontrol et. Ayrışmış geçmiş, çatışma, detached HEAD, public veya farklı sahip varsa dur ve sebebi belirt. Force push, reset, görünürlük değişimi veya remote üzerine yazma yapma. Varsayılan olarak ana dala doğrudan push etmek yerine temiz bir feature dalı aç (feat/..., fix/..., chore/...); zaten uygun bir feature dalındaysan ondan devam edebilirsin. Yeni boş repoda ilk kurulum push'unda veya kullanıcı açıkça doğrudan push istediğinde esnek davran.\n"
        "4. Remote yoksa hesapta proje adını ve varsa geçmiş bağını kontrol et. Eşleşme kanıtlıysa mevcut private repoya bağlan (yetki/bağlantı hatasını repo yokluğu sayma). GitHub'da proje bulunmadığı doğrulanırsa proje adından geçerli bir ad türet, gerekiyorsa yerelde main ile Git başlat. Hazırlık tamamlanınca gh repo create <ad> --private ile oluştur, gizliliği doğrula ve boş remote konumuna bağla. Yerel geçmişi koru.\n"
        '5. README.md başına [🇬🇧 English](#english) · [🇹🇷 Türkçe](#turkce) koy. Önce <a id="english"></a> altında İngilizce, sonra <a id="turkce"></a> altında Türkçe yaz. Her bölümde amaç, mimari, özellikler, önkoşullar, klonlama, temiz kurulum, çalıştırma, örnek ve test olsun. Var olan doğru içeriği koru. Komutları projeden doğrula.\n'
        "6. Değişiklikleri, indeksi ve diff'i incele. Secret, .env, anahtar, özel veri, bağımlılık ve geçici derleme artıklarını hariç tut. Riskli geçmişte dur. İlgisiz staged dosyaları bozma. İlgili test/derleme/simülasyon kontrollerini çalıştır; başarısız doğrulamada push yapma. Dosyaları kontrollü stage et ve Conventional Commits tarzında anlamlı commit oluştur (boş commit atma).\n"
        "7. Feature dalını git push -u origin <branch> ile gönder, gh pr create --base <ana-dal> --head <branch> ile özet ve doğrulama sonuçlarını içeren PR aç. Repo üzerinde CI varsa gh pr checks --watch ile yeşil (PASS) geçmesini bekle; hata çıkarsa aynı dalda düzeltip tekrar doğrula. Onay/CI sonrası gh pr merge --merge --delete-branch ile ana dala birleştir ve yerel ana dalı git checkout <ana-dal> && git pull origin <ana-dal> ile eşitle. Sonuçta repo ve PR bağlantısı, dal, kısa SHA, CI/test ve README durumu, atlanan dosyalar ve varsa engel yer alsın. Uzak teyit olmadan başarı bildirme. Yetkiyi yükseltme.\n"
        '\n'
        'Örnek → `/git`'
    ),
    'otonom': (
        'Görevi mevcut yetkilerle tamamla ve test et', 0, 0, 0,
        '1. Açık hedefi ve bitiş koşulunu çıkar. Geri alınabilen rutin seçimleri kendin yap. Gerekirse kısa bir planla başla ve bağımsız işleri bir engel yüzünden bırakma.\n'
        '2. Mevcut yetkiler içinde uygula, her önemli adımdan sonra sonucu kontrol et. Bir yol başarısızsa nedenini araştır ve kapsam içindeki başka bir yolu dene. Tekrarlayan hatalarda kör döngü kurma.\n'
        '3. Ek yetki, veri kaybı, ücret ve dış paylaşım için başlı başına onay sağlamaz. Diğer komutların sınırları geçerlidir. Sonuç, somut kanıt, eksik doğrulama ve gerekirse kullanıcıya kalan tek kararı yaz.\n'
        '\n'
        'Örnek → `/otonom Erişilebilirlik testlerini düzelt`'
    ),
    'kisa': (
        'Cevabı kısa ve doğrudan maddelerle ver', 3, 1, 10,
        '1. İlk satırda cevabı veya kararı ver. İstenen sayı en fazla ana madde sayısıdır. Bir madde yeterliyse geri kalanını doldurma.\n'
        '2. Önce sonucu, sonra belirleyici kanıt ve kritik istisnayı seç. Tekrarı ve giriş cümlelerini çıkar. Önemli hata, maliyet, engel veya test eksikliğini gizleme.\n'
        '3. Başka bir komutun adet ve kanıt şartlarını koru. /kisa 2 /fikir 5 için beş kısa satırlık tablo ve tek öneri uygundur. /kisa 1 /juri 3 için jüri görüşlerini tek kompakt tabloda birleştir.\n'
        '\n'
        'Örnek → `/kisa 2 En önemli sonuçlar neler?`'
    ),
    'benolsam': (
        'Hedeflerime göre gerekçeli bir seçim öner', 0, 0, 0,
        '1. Karar seçeneklerini, güncel hedefi, süreyi, bütçeyi ve geri dönüş maliyetini belirle. Yalnız ilgili ve doğrulanmış tercihleri kullan. Varsayımı açıkça işaretle. Geçmiş tercih güncel isteğin önüne geçmez.\n'
        '2. En güçlü iki seçeneği aynı ölçütlerle kıyasla. Tek bir seçim yap ve belirleyici gerekçeyi, vazgeçilen yararı ve en büyük riski belirt. Eksik bir bilgi kararı tersine çevirecekse bunu açıkla.\n'
        '3. Kararı hangi ölçümün değiştireceğini ve bugün yapılabilecek ilk küçük deneyi ver. Bu komut yalnız öneri üretir, önerilen işlemi başlatmaz.\n'
        '\n'
        'Örnek → `/benolsam Prototipe mi teste mi öncelik verirdin?`'
    ),
    'humanize': (
        'Metni insan diline çevir veya baştan doğal yaz', 0, 0, 0,
        '1. İki modda çalışır: Kullanıcı hazır bir metin/taslak verirse anlamı, sayıları, tarihleri ve olguları değiştirmeden insan elinden çıkmış doğal dile çevir; doğrudan bir istek/görev verirse (rapor, mesaj, mail, duyuru, özet) metni baştan insan elinden çıkmış doğal ritimle üret.\n'
        '2. Tüm yapay zeka kalıplarını temizle: "Sadece X değil, aynı zamanda Y" negatif paralelliği, zoraki üçlü gruplama, cümle sonu boş -erek/-arak özet kuyrukları, şişirme kelimeler (çığır açan, ezber bozan, dönüm noktası, bütünsel, sinerji / delve, tapestry, testament, pivotal, landscape), "...olarak hizmet etmektedir" yerine düz fiil, çeviri kokan kalıplar ("Günümüzün hızla değişen dünyasında", "bir sonraki seviyeye taşımak"), peş peşe -mektedir ve robotik bağlaçlar, sohbet botu giriş/kapanışı, aşırı uzun tire (—), rastgele kalın vurgu ve gereksiz emoji.\n'
        '3. Kısa ve orta cümleleri doğal karıştır, etken ve net özne kullan, abartmak yerine somut veriyi ver. Bağlama uygun tonda yaz. Gönderilecek mesaj, e-posta, duyuru veya hazır metni doğrudan düzenlenip kopyalanabilmesi için ```mesaj bloğu içinde ver; istenmedikçe ekstra açıklama ekleme.\n'
        '\n'
        'Örnek → `/humanize Ekibe yarınki toplantının 15:00\'e alındığını bildiren kısa bir mesaj yaz`'
    ),
    'humanizecontrol': (
        'Metni puanla, yapay yerleri ve düzeltmeleri göster', 0, 0, 0,
        '1. Salt okunur denetim yap. Verilen metni (veya bağlamdaki son çıktıyı) doğrudan değiştirmeden incele.\n'
        '2. 0–100 arası genel doğallık (insan yazımı) puanı ver ve 4 kısa başlıkta puanı neyin düşürdüğünü özetle: Dil/Klişe, Yapı/Ritim, Türkçe Doğallığı, Biçim/Sohbet Kalıntısı.\n'
        '3. Yapay duran her cümleyi birebir alıntıla; hangi AI kalıbına düştüğünü (negatif paralellik, üçlü kuralı, şişirme kelime, düz fiilden kaçma, boş -erek/-arak kuyruğu, çeviri kokusu, peş peşe -mektedir, robotik bağlaç, aşırı tire/kalın/emoji) ve nasıl düzeltileceğini somut alternatifle yaz. Sayıları ve olguları koru; metnin tamamını baştan yazma.\n'
        '4. /prompt ile birlikte çağrıldığında metindeki gerekli tüm değişiklikleri herhangi bir yapay zekaya yapıştırıp doğrudan uygulatabilecek tek bir kopyalanabilir düzeltme promptu üret.\n'
        '\n'
        'Örnek → `/humanizeControl /prompt <kontrol edilecek metin>`'
    ),
    'verify': (
        'Projeyi aç, normal ve ekstrem testlerle dene ve hataları düzelt', 0, 0, 0,
        '1. Kodu salt okumakla yetinme; projeyi (web sitesi/uygulama, oyun, çip/HDL, masaüstü veya CLI/API) gerçekten derle/başlat ve arka planda/izole dene. Kullanıcının faresine, klavyesine veya açık kişisel tarayıcısına müdahale etme.\n'
        '2. Proje türüne göre görsel, işitsel, etkileşimli ve teknik doğrulama yap: Webde sunucu + tarayıcı + ekran görüntüsü + tıklama/form + console/network + medya/ses kontrolü; oyunda/uygulamada pencere/sahne görüntüsü + girdi/oynanış + ses varlıkları/kanalı + çökme/FPS logu; çip/HDLde lint + sentezlenebilirlik + normal ve köşe-durum testbench simülasyonu + timing/latch kontrolü; CLI/APIde gerçek istek ve sınır testi.\n'
        '3. Hem normal akışları hem ekstrem/stres testlerini çalıştır (boş/aşırı/bozuk/Unicode girdi, sıfır/max/overflow, hızlı art arda tekrar, pencere/ekran uçları, eksik dosya/ağ hatası).\n'
        '4. /tara ile birlikte değilse bulunan hataları kök nedeninden düzelt ve aynı normal + ekstrem testleri tekrar çalıştırıp geçtiğini kanıtla. Geçici test sunucularını kapat. Ortam kısıtı nedeniyle gerçekten göremediğin, duyamadığın veya çalıştıramadığın testi geçti sayma; ayrı ve dürüstçe bildir.\n'
        '\n'
        'Örnek → `/verify Oyun açılışını, ses efektlerini ve ekstrem dalga yükünü test et`'
    ),
    'komut': (
        'Komutları listele veya kullanım örneği göster', 0, 0, 0,
        '1. Parametresiz çağrıda kayıtlı komutları amaç, desteklenen sayı ve varsayılanla göster. /komut juri ve /komut /juri aynı yardımı açar. Bir örnek, sonuç biçimi ve sınırı göster. Yardım konusu olan komutu yürütme.\n'
        '2. ekle veya duzenle ile ad, amaç, girdiler, sınırlar, örnek, çakışmalar ve kabul testi içeren taslak ver. Taslağı çalışan komut gibi gösterme. Gerçek kayıt ve kurulum ayrıca istenmelidir.\n'
        '3. Bilinmeyen adda en yakın geçerli komutu öner. Geçersiz kullanımı sessizce varsayılana çevirme. Örnek zincir ve gerekirse -- ayıracını göster.\n'
        '\n'
        'Örnek → `/komut /juri`'
    ),
}
_TR_FOLD = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")
_NAME = re.compile(r"[/\$]([a-zçğıöşü]+)(?=\s|$)", re.I)
_NUMBER = re.compile(r"([0-9]{1,2})(?:[ \t]*[-–—][ \t]*([0-9]{1,2}))?(?=\s|$)")
_NUMERIC = re.compile(r"(?:[+-−–—.,]?\d|[-+−–—]\s*(?:\d|$)|[+-]?[.,]\d)")
_ROW = re.compile(r"^\|\s*/([a-zçğıöşü]+)\s*\|\s*([0-9]{1,2})\s*\|", re.M | re.I)
_CUSTOM_CMD_ROW = re.compile(r"^\|\s*/([a-zçğıöşü0-9_-]{2,24})\s*\|\s*([^|\n]{3,120})\|", re.M | re.I)
GIT_CHECK = "Yalnızca salt okunur inceleme yap. Kök, dal, hedef, değişiklikler, riskler ve eşitleme planını ver. Dosya, indeks, repo veya uzak dalı değiştirme."


def _fold_cmd_name(raw: str) -> str:
    return str(raw or "").translate(_TR_FOLD).lower()


def list_shared_commands(brain=None) -> list[dict]:
    """Return built-in shared commands (with live 2nd Brain default counts) plus any custom /commands from 2nd Brain."""
    defaults = _defaults(brain)
    items: list[dict] = []
    seen: set[str] = set()
    for name, (summary, default, low, high, _) in COMMANDS.items():
        seen.add(name)
        eff_def = defaults.get(name, default)
        items.append({
            "cmd": f"/{name}",
            "name": name,
            "desc_tr": summary,
            "desc_en": summary,
            "default_count": eff_def,
            "min_count": low,
            "max_count": high,
            "source": "shared_brain",
        })
    if brain is not None:
        try:
            notes = brain.list_model_visible_notes(limit=40)
        except Exception:
            notes = []
        for note in notes:
            tags = {str(t or "").lower() for t in (note.get("tags") or [])}
            slug = str(note.get("slug") or "").lower()
            if not (slug in CATALOG_FALLBACKS or "komut" in tags or "slash-command" in tags or "commands" in tags):
                continue
            body = str(note.get("active_content") or note.get("content") or "")
            if not body and note.get("id"):
                try:
                    full = brain.get_note(note["id"], model_visible_only=True)
                    body = str(full.get("content") or "")
                except Exception:
                    body = ""
            for raw_name, desc in _CUSTOM_CMD_ROW.findall(body):
                cname = _fold_cmd_name(raw_name)
                if not cname or cname in seen or cname.isdigit():
                    continue
                seen.add(cname)
                clean_desc = " ".join(desc.strip().split())[:100]
                if clean_desc.isdigit():
                    continue
                items.append({
                    "cmd": f"/{cname}",
                    "name": cname,
                    "desc_tr": clean_desc or f"2. Beyin komutu: /{cname}",
                    "desc_en": clean_desc or f"Second Brain command: /{cname}",
                    "default_count": 0,
                    "min_count": 0,
                    "max_count": 0,
                    "source": "second_brain_note",
                })
    return items


_PROSE_LEAD_WORDS = frozenset({"ornek", "örnek", "example", "alinti", "alıntı"})
_INLINE_CMD_RE = re.compile(
    r"(?:^|(?<=\s))[/\$]([a-zçğıöşü]+)(?:[ \t]+([0-9]{1,2}(?:[ \t]*[-–—][ \t]*[0-9]{1,2})?))?(?=\s|[.,!?]|$)",
    re.I,
)


def _strip_quoted_spans(s: str) -> str:
    return re.sub(r"`[^`]*`|\"[^\"]*\"|'[^']*'", lambda m: " " * len(m.group(0)), s)


def parse_chain(text: str) -> tuple[dict[str, str], str]:
    """Parse leading shortcut chain — plus safe inline/trailing commands in natural sentences."""
    rest = text.strip()
    commands = {}
    while rest:
        match = _NAME.match(rest)
        folded = _fold_cmd_name(match[1]) if match else ""
        if not match or folded not in COMMANDS:
            if commands and rest.startswith(("/", "$")):
                raise ValueError("Geçersiz komut zinciri. /komut ile adları kontrol et. Yol veya metin için -- kullan.")
            break
        name = folded
        if name in commands:
            raise ValueError(f"Geçersiz zincir. /{name} iki kez yazılmış. Her komutu bir kez kullan.")
        rest = rest[match.end():].lstrip()
        _, default, low, high, _ = COMMANDS[name]
        count = ""
        if name == "komut":
            commands[name] = ""
            break  # Everything that follows is a help topic, never an operation.
        if _NUMERIC.match(rest):
            if not default:
                raise ValueError(f"Geçersiz /{name} parametresi. Bu komut sayı almaz. Sayıyla başlayan konu için -- kullan.")
            num = _NUMBER.match(rest)
            example = "8-12" if name == "konsey" else str(default)
            error = f"Geçersiz /{name} sayısı. {low}–{high} arasında tam sayı kullan. Örnek /{name} {example}. Konu sayı ile başlıyorsa -- ekle."
            if not num:
                raise ValueError(error)
            first, last = num.groups()
            if not low <= int(first) <= high or (last and (name != "konsey" or not int(first) <= int(last) <= high)):
                raise ValueError(error)
            count = str(int(first)) + (f"–{int(last)}" if last else "")
            rest = rest[num.end():].lstrip()
            if _NUMERIC.match(rest) or rest.startswith(("- ", "– ", "— ")):
                raise ValueError(error)
        commands[name] = count
        if rest == "--" or rest.startswith(("-- ", "--\n", "--\t")):
            if "git" in commands and "prompt" not in commands:
                raise ValueError("Geçersiz /git parametresi. /git veya /git durum kullan.")
            rest = rest[2:].lstrip()
            break

    # Safe mid-sentence / trailing command support (e.g. "ne üzerinde çalışmak istersin /kısa" or "bunu incele /juri 5")
    # Never triggers on prose examples ("örnek /bug"), quotes, URLs, paths, or /git!
    if not commands and rest and "--" not in rest:
        first_word = _fold_cmd_name(re.split(r"\s+", rest, maxsplit=1)[0].strip("\"'`.,:;!?"))
        words_before_slash = [w for w in re.split(r"\s+", rest) if w and not w.startswith(("/", "$"))]
        if first_word not in _PROSE_LEAD_WORDS and len(words_before_slash) >= 2:
            masked = _strip_quoted_spans(rest)
            spans_to_remove: list[tuple[int, int]] = []
            for m in _INLINE_CMD_RE.finditer(masked):
                # Ensure not part of path/file like "/kisa.md" or "/git/path"
                end_pos = m.end()
                if end_pos < len(rest) and rest[end_pos] in ("/", "\\", "."):
                    continue
                fname = _fold_cmd_name(m.group(1))
                if fname not in COMMANDS or fname in ("git", "komut") or fname in commands:
                    continue
                _, default, low, high, _ = COMMANDS[fname]
                raw_num = (m.group(2) or "").strip()
                cnt = ""
                span_end = m.end()
                if raw_num:
                    if default:
                        nm = _NUMBER.fullmatch(raw_num)
                        if nm:
                            f1, f2 = nm.groups()
                            if low <= int(f1) <= high and (not f2 or (fname == "konsey" and int(f1) <= int(f2) <= high)):
                                cnt = str(int(f1)) + (f"–{int(f2)}" if f2 else "")
                            else:
                                span_end = m.start(2)
                        else:
                            span_end = m.start(2)
                    else:
                        span_end = m.start(2)
                commands[fname] = cnt
                spans_to_remove.append((m.start(), span_end))
            if spans_to_remove:
                cleaned = rest
                for st_i, en_i in reversed(spans_to_remove):
                    cleaned = (cleaned[:st_i] + " " + cleaned[en_i:]).strip()
                rest = re.sub(r"\s{2,}", " ", cleaned).strip()

    if "git" in commands and not {"komut", "prompt"}.intersection(commands):
        if commands.keys() - {"git", "kisa", "otonom"} or rest.lower() not in ("", "durum", "--dry-run"):
            raise ValueError("Geçersiz /git kullanımı. Eşitleme için /git, önizleme için /git durum kullan. Yalnız /kisa ve /otonom eklenebilir.")
    return commands, rest


def validate_shortcuts(text: str, *, agent=False) -> bool:
    """Reject incomplete chains before provider calls, history writes or planning."""
    commands, rest = parse_chain(text)
    sync = "git" in commands and not rest and not {"komut", "prompt"}.intersection(commands)
    if sync and not agent:
        raise ValueError("GitHub eşitlemesi için komut çalıştırabilen Agent modunda /git kullan. Yalnız inceleme için /git durum yaz.")
    return sync


def _defaults(brain):
    defaults = {name: item[1] for name, item in COMMANDS.items() if item[1]}
    if brain is not None:
        for slug in CATALOG_FALLBACKS:
            try:
                note = brain.get_note(slug, model_visible_only=True)
                if note.get("scope") == "global":
                    for raw_name, digits in _ROW.findall(note.get("content") or ""):
                        name = _fold_cmd_name(raw_name)
                        if name in defaults and COMMANDS[name][2] <= int(digits) <= COMMANDS[name][3]:
                            defaults[name] = int(digits)
                    break
            except (LookupError, OSError, ValueError, sqlite3.Error):
                continue
    return defaults


def command_context(text: str, brain=None) -> str:
    try:
        commands, rest = parse_chain(text)
    except ValueError as error:
        return str(error) + " İşlem yapma."
    if not commands:
        return ""
    defaults = _defaults(brain)
    lines = ["### Bu turdaki komutlar",
             "Yetkiyi genişletme. Doğrulanmayanı tamamlandı sayma. /kisa ve /otonom tüm zinciri niteler. "
             "Diğer adımları soldan sağa uygula. Bir önceki çıktıyı numaralarıyla sonraki adıma aktar."]
    if "komut" in commands:
        lines.append(COMMANDS["komut"][4])
        target = rest.split(maxsplit=1)[0].lower().lstrip("/$") if rest else ""
        for name, (title, default, low, high, body) in COMMANDS.items():
            if target in COMMANDS and name != target:
                continue
            hint = f" [{low}–{high}, varsayılan {defaults[name]}]" if default else ""
            lines.append(f"/{name}{hint} — {body if target == name else title}")
        lines.append("Yalnız yardım metni ver. Yukarıdaki örnekler ve işlemler yürütülmez.")
    elif "prompt" in commands:
        if "humanizecontrol" in commands:
            lines.append(
                "Önce metni /humanizeControl ölçütleriyle incele (0–100 doğallık puanı, AI kalıbı taşıyan somut cümleler ve her biri için net düzeltme), "
                "ardından bu değişiklikleri herhangi bir yapay zekaya yapıştırıp doğrudan uygulatabilecek tek bir kopyalanabilir düzeltme promptu üret. "
                "Metin verilmemişse genel bir /humanizeControl denetim promptu hazırla. "
                "Sayıları, olguları ve hedeflenen tonu koruma şartını prompta ekle; dosya veya kod değiştirme."
            )
        lines.append(COMMANDS["prompt"][4])
    else:
        if {"tara", "benolsam", "humanizecontrol"}.intersection(commands):
            lines.append("Zincirin tamamı salt okunur. Kod veya dış sistemleri değiştirme.")
        for name, count in commands.items():
            hint = f" (sayı {count or defaults[name]})" if name in defaults else ""
            behavior = GIT_CHECK if name == "git" and rest else COMMANDS[name][4]
            lines.append(f"/{name}{hint} — {behavior}")
    return "\n".join(lines)
