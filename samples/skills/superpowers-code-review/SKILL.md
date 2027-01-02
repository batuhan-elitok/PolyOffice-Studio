---
name: superpowers-code-review
description: "Use when completing a feature, reviewing diffs or pull requests, merging branches, or evaluating received review comments."
category: qa_security
---

# Superpowers — Code Review (Yapılandırılmış Kod İnceleme)
- İnceleyici ajana tüm sohbet geçmişini değil yalnız net bağlamı (amaç, gereksinim, ilgili diff) ver; böylece bağlam bütçesi korunur.
- Öncelik sırası: doğruluk, güvenlik, veri bütünlüğü ve geriye dönük uyumluluk; stil tercihleri en sona bırakılır.
- Her bulguyu önem derecesiyle sınıflandır: Kritik (veri kaybı / güvenlik açığı), Yüksek (mantık hatası / yarış durumu), Orta (bakım / performans), Düşük (okunabilirlik); dosya/konum, etki ve kısa düzeltme önerisi ekle.
- İnceleme yorumlarını alırken savunmacı olma ama körü körüne de uygulama: her maddeyi teknik kanıtla doğrula, hatalı veya bozucu öneriye gerekçeyle itiraz et.
