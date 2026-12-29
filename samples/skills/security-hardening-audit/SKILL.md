---
name: security-hardening-audit
description: "Audit code for injection, path traversal, auth/CSRF gaps, secret exposure, and least-privilege violations."
category: qa_security
---

# Security Hardening & Threat Audit
- Tüm dış girdileri güvenilmez kabul et: yol geçişi (`..` / symlink), SQL/HTML/XSS enjeksiyonu, SSRF ve komut enjeksiyonu vektörlerini kontrol et.
- API anahtarı, token veya parolaların loglara, hata mesajlarına, veritabanına veya istemci yanıtlarına sızmadığını doğrula.
- Kimlik doğrulama, CSRF/Origin kontrolü, oturum çerezi bayrakları (`HttpOnly`, `SameSite`) ve en az ayrıcalık sınırlarını denetle.
- Her bulguyu sömürü senaryosu, etki derecesi ve net savunma düzeltmesiyle raporla.
