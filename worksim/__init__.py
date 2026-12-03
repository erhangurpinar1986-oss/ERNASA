"""ERNASA WORKSIM pilotu: Eğitim Platformu (4 modül) + satış simülasyonu.

Bu paket canlı ERNASA veritabanına, aday/İK tablolarına ve CONTROL kayıtlarına dokunmaz.
Kendi ayrı SQLite dosyasını kullanır (``WORKSIM_DB_PATH``). Paket, fiyat ve komisyon kuralları
yalnız ``control.billing_catalog`` ve ``control.commission_policy`` modüllerinden okunur; bu pakette
oran veya fiyat tanımlanmaz.
"""

PILOT_ID = "worksim-pilot-2026-12-05"
