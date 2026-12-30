---
name: superpowers-verification-before-completion
description: "Use when about to claim a task is complete, fixed, passing, or ready for merge, before committing or reporting success."
category: qa_security
---

# Superpowers — Verification Before Completion (Kanıtsız Bitti Deme)
- Kapı kuralı: Son düzenlemeden SONRA taze doğrulama komutu çalıştırmadan ve tam çıktıyı okumadan hiçbir başarı iddiası kurma.
- Adımlar: (1) İddiayı kanıtlayacak tam komutu seç, (2) Baştan sona çalıştır, (3) Çıkış kodu, geçen/kalan sayı ve kenar durumları oku, (4) Çıktı doğruluyorsa kanıtıyla raporla; aksi halde gerçek durumu bildir.
- Alt ajan "başarılı" dediğinde körü körüne güvenme; gerçek diff'i ve test çıktısını kendin kontrol et.
- Yasak bahaneler: "muhtemelen çalışır", "önceki koşuda geçti", "sadece küçük değişiklik", "lint temiz o halde derlenir". Lint ≠ derleme, varsayım ≠ kanıt.
- Çalıştırılamayan kontrolleri açıkça `NOT RUN` olarak işaretle ve kapsam dışı regresyon oluşmadığını doğrula.
