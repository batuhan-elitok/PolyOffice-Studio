---
name: skill-evaluator
description: "Use when creating, editing, comparing, or auditing agent skills and SKILL.md versions for trigger accuracy, quality, and safety."
---

# Skill değerlendirici
- Önce skill'in kaynağı, lisansı, sürümü/commit'i, script ve ağ/izin gereksinimini kaydet. İncelenmeyen kodu çalıştırma.
- Tetikleme ve açıklama denetimi: `description` yalnız "ne zaman kullanılır" koşulunu yazmalı; iş akışını özetlememeli (özetlenen akış ajanın gövdeyi atlamasına yol açar). Ağır örnek/referanslar kısa ana metinden ayrılmalı.
- TDD disiplini: Aynı görevleri aynı model/araç/süre sınırıyla skill olmadan (baseline) ve skill ile çalıştır; her koşulu en az üç tekrar öner. Pozitif, negatif ve baskı/bahane senaryolarını ekleyip açık kalan kaçamakları kapat.
- Önceden belirlenmiş rubrik: doğruluk 30, gereksinim 20, kanıt 20, tekrar üretilebilirlik 10, süre/token 10, güvenlik 10. Kritik güvenlik veya sahte kanıt varsa sonuç başarısız.
- Gerçek ölçüm yoksa tahmin puanı ile deney sonucunu ayır. Maliyet/veri yoksa `NOT RUN`. Sürüm karşılaştırması için aynı testleri sakla.
Çıktı: baseline, aday, sonuçlar, farklar, kullanım kararı, kalan testler.
