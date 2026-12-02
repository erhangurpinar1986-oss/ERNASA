# ERNASA HR FLOW + ATS ve Eğitim — BÖRÜ salt okunur toplam API'si

ERNASA BÖRÜ CEO merkezi için yalnızca **toplam sayılar**. Aday/çalışan adı, e-posta, telefon, CV, cevap metni ya da belge içeriği döndürülmez.

| Yol (ana uygulama) | Kapsam | İçerik |
|---|---|---|
| `GET /api/boru/v1/hr_ats` | `hr_ats` | İlanlar (duruma göre), açık başvurular (aşamaya göre), kapanan başvurular, son 7/30 gün başvuru, ATS kullanan firma sayısı, CV tarama sayısı ve ortalama uyum, planlanan mülakat |
| `GET /api/boru/v1/egitim` | `egitim` | Sonuçlar (duruma göre), son 30 gün tamamlanan, sınav gönderimi, ortalama sınav süresi, son 7 gün aktif katılımcı ve etkinlikler, eğitim kullanan firma |

## Güvenlik (CONTROL PR #94 ile aynı desen)
- **Varsayılan kapalı:** `ERNASA_BORU_API_ENABLED=1` olmadıkça 404. Birleştirme ve etkinleştirme kurucu onayıyla.
- Yalnızca GET (diğerleri 405). Süreli (≤ 90 gün), iptal edilebilir anahtar; yalnızca SHA-256 özeti saklanır.
- Kapsam kontrolü (403), anahtar başına 60/dk, istemci başına 10/dk hatalı deneme (429).
- Her istek `boru_product_api_audit` tablosuna (anahtar yazılmaz). Mevcut tablolara yazılmaz.

## Anahtar
```bash
python -m boru_product_api create --label "BÖRÜ" --days 30 --scopes hr_ats,egitim
python -m boru_product_api list
python -m boru_product_api revoke <id>
```
Anahtar BÖRÜ → Güvenlik → kasa → `ERNASA_URUN_KEY`. BÖRÜ `.env`: `ERNASA_URUN_URL=https://<ana-uygulama-adresi>`.

## HUKUK AI
Bu depoda HUKUK AI kod tabanı bulunmadı; erişilebilir başka bir depo da yok. Bağlantı, HUKUK AI kaynak kodu ya da API'si sağlandığında aynı desenle eklenecek.
