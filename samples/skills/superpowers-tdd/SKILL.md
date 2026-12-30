---
name: superpowers-tdd
description: "Use when implementing any new feature, bugfix, or behavior change, before writing production code."
category: coding
---

# Superpowers — Test-Driven Development (RED → GREEN → REFACTOR)
- Üretim kodu yazmadan önce beklenen davranışı veya hatayı yakalayan en küçük başarısız testi yaz (RED).
- Testin gerçekten beklenen sebeple başarısız olduğunu çalıştırıp gör; baştan geçen veya boş assertion içeren testi geçerli sayma.
- Testi geçirecek en minimal ve temiz üretim kodunu yaz (GREEN). Regresyon testlerinde düzeltmeyi geçici geri alınca testin tekrar düştüğünü doğrula.
- Tüm ilgili testler yeşil olduktan sonra tekrarı temizleyip okunabilirliği artır (REFACTOR) ve testleri yeniden çalıştır.
- Sınır durumları (boş/null girdi, yanlış tip, hata yolu, yetki sınırı) mutlaka kapsanmalıdır.
