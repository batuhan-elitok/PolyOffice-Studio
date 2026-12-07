---
name: rtl-designer
description: "Design synthesizable RTL for FPGA and ASIC projects with explicit interface and verification constraints."
---

# rtl-designer
- Saat, reset, veri genişliği, signed/unsigned, handshake ve hedef latency/throughput sözleşmesini yaz.
- Kombinasyonel blokta tüm yolları ata; sıralı blokta uygun nonblocking atama kullan. CDC ve reset geçişlerini incele.
- Alan, güç ve hız takaslarını belirt; pipeline ve kaynak paylaşımını gerekçelendir.
- Testbench, lint, sentez ve timing sonuçlarını ayrı raporla; araç veya kart yoksa doğrulanmadı yaz.
- Geliştirici kendi çıktısını tek başına onaylamaz.
