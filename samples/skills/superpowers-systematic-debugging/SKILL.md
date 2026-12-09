---
name: superpowers-systematic-debugging
description: "Superpowers methodology: trace root causes scientifically before proposing fixes; ban guesswork patching."
category: coding
---

# Superpowers — Systematic Debugging (Kök Neden Analizi)
- Tahmin yürütüp rastgele yama yapma; önce hatayı güvenilir biçimde yeniden üret ve tam hata/iz çıktısını oku.
- Veri ve çağrı akışını hata noktasından geriye doğru izle (backward tracing) ve çalışan referans örnekle karşılaştır.
- Tek bir net hipotez kur, en küçük gözlem/test ile doğrula veya çürüt; aynı anda çoklu kontrolsüz değişiklik yapma.
- Kök neden kanıtlandıktan sonra hatayı yakalayan regresyon testi ekle ve ardından kalıcı düzeltmeyi uygula.
- Aynı noktada 3 kez başarısız olan denemede dur; mimari varsayımları yeniden değerlendir.
