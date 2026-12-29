---
name: superpowers-verification-before-completion
description: "Superpowers methodology: require fresh, objective verification evidence before claiming any task is done."
category: qa_security
---

# Superpowers — Verification Before Completion (Kanıtsız Bitti Deme)
- Bir görevi "tamamlandı / düzeltildi / çalışıyor" diye raporlamadan önce doğrulama komutunu son düzenlemeden SONRA çalıştır.
- Eski veya önbellekteki sonuçlara güvenme; gerçek çıkış kodunu, geçen/kalan test sayısını ve kenar durumları kontrol et.
- Çalıştırılamayan kontrolleri açıkça `NOT RUN` olarak belirt; asla varsayımsal başarı iddiası sunma.
- Değişen tüm dosyaların kapsam içinde kaldığını ve mevcut işlevlerde regresyon oluşturmadığını doğrula.
