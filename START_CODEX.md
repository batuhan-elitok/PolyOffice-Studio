# PolyOffice v0.9.9.11 geliştirme başlangıcı

AGENTS.md, POLYOFFICE_MASTER_SPEC.md ve docs/V0.9.9.11.md ve docs/SECURITY_INTEGRATION_REPORT.md dosyalarını çalışma bağlamı olarak kullan. Değişiklikleri ayrı geliştirme kopyasında doğrula.

Windows regresyonları için POLYOFFICE_UI_TEST=1 ve POLYOFFICE_LOOPBACK_TEST=1 ile python -B -m unittest discover -v çalıştır. Loopback entegrasyonunda yalnız yerel sentetik servis kullan. Politika veya kullanıcı onayını gerçek sağlayıcı yetkisi yerine kullanma. Canlı CLI, doğrudan SIWC ve App Server gönderimleri kapalı, Self-Development statik önizlemeyle sınırlıdır.
