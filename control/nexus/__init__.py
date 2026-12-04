"""ERNASA NEXUS 12 — 12 ajanlı otonom yönetim sistemi (CONTROL içinde).

Modüller
- store:     şema (SQLite + PostgreSQL), ayarlar, denetim kaydı, maliyet defteri ve harcama limitleri
- agents:    12 ajanın görev tanımı ve varsayılan yetki matrisi
- tools:     ajanların gerçek iş yapan araçları (CONTROL/Sales Hub/demo verisi üzerinde)
- runtime:   görev kuyruğu, düzenli görevler, ajanlar arası mesaj/devir, onay ve acil durdurma
- llm:       bulut yapay zekâ modelleri (mevcut ai_providers altyapısı; Ollama/yerel model YOK)
- leads:     NOVA veri havuzu içe aktarma, mükerrer kontrol, iletişim izni ve ret listesi
- lara:      LARA konuşma motoru (kurucu ve müşteri), görüşme içi ajan danışma araçları
- telephony: telefon sağlayıcı bağdaştırıcıları (Vapi) ve sağlayıcısız benzetim
- http:      CONTROL › NEXUS 12 ekranları, JSON API ve webhook uçları

Varsayılanlar güvenli taraftadır: sistem duraklatılmış başlar, telefon sağlayıcısı yoktur,
arama politikası onaysızdır, ücretli model ve gerçek zamanlı ses kapalıdır.
"""
