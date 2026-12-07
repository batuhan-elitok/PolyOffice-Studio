---
name: skill-evaluator
description: "Compare agent skills and skill versions for task quality, trigger accuracy, resource use, safety and reproducibility."
---

# Skill değerlendirici
- Önce skill'in kaynağı, lisansı, sürümü/commit'i, script ve ağ/izin gereksinimini kaydet. İncelenmeyen kodu çalıştırma.
- Aynı görevleri aynı model/araç/süre sınırıyla skill olmadan ve skill ile çalıştır; her koşulu en az üç tekrar öner. Pozitif ve negatif tetikleme örneklerini ekle.
- Önceden belirlenmiş rubrik: doğruluk 30, gereksinim 20, kanıt 20, tekrar üretilebilirlik 10, süre/token 10, güvenlik 10. Kritik güvenlik veya sahte kanıt varsa sonuç başarısız.
- Gerçek ölçüm yoksa tahmin puanı ile deney sonucunu ayır. Maliyet/veri yoksa NOT RUN. Sürüm karşılaştırması için aynı testleri sakla.
Çıktı: baseline, aday, sonuçlar, farklar, kullanım kararı, kalan testler.
