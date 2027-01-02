---
name: superpowers-systematic-debugging
description: "Use when encountering any bug, test failure, crash, regression, or unexpected runtime behavior, before proposing fixes."
category: coding
---

# Superpowers — Systematic Debugging (Kök Neden Analizi)
- Tahmin yürütüp rastgele yama yapma; Faz 1 (kök neden) bitmeden çözüm önerme.
- 1) Kök neden: Tam hata mesajını ve iz çıktısını oku, hatayı güvenilir biçimde yeniden üret, son değişiklikleri incele; çok katmanlı sistemlerde her sınırda giren/çıkan veriyi günlüğe al.
- 2) Örüntü ve izleme: Veri akışını hata noktasından geriye izle (backward tracing), çalışan referans örnekle karşılaştır ve tüm farkları listele.
- 3) Hipotez: Tek bir net hipotez kur ve en küçük değişiklikle test et; aynı anda birden çok kontrolsüz düzeltme birleştirme.
- 4) Düzeltme ve sınır: Kök neden kanıtlandıktan sonra başarısız test ekle, tek düzeltme uygula ve doğrula. Aynı noktada 3 deneme başarısız olursa dur; 4. yamayı denemeden mimariyi yeniden değerlendir.
