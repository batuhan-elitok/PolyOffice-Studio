---
name: superpowers-parallel-agents
description: "Use when facing two or more independent tasks, failures, or review domains without shared files or sequential dependencies."
category: management
---

# Superpowers — Parallel Agents (Paralel Ajan Koordinasyonu)
- Paralelleştirme kontrolü: Hatalar ilişkiliyse, ortak dosya/durum düzenlenecekse veya keşif aşamasında tam sistem görünümü gerekiyorsa paralel ajan başlatma; sıralı ilerle.
- Bağımsız görevlerde her alt ajana tekil sahiplik alanı, tüm gerekli hata/bağlam verisi, açık kapsam dışı sınırı ve beklenen çıktı sözleşmesi ver.
- Bağımlı adımları sıralı dalgalara (DAG) yerleştir; aynı dosyaya eşzamanlı yazma çakışması oluşturma.
- Tüm ajanlar döndüğünde çıktıları özetle birleştir, çelişkileri ve çakışmaları kontrol et, ardından tam test paketini tek elden çalıştır.
