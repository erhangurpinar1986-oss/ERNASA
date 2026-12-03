# ERNASA CONTROL — BÖRÜ güvenli salt okunur API

ERNASA BÖRÜ (kurucunun kişisel yapay zekâ kontrol merkezi) CEO paneli ve satış asistanı için CONTROL'den **yalnızca okuma** yapar. Fiyat, paket limiti ve komisyon kuralları BÖRÜ'de tutulmaz; `billing_catalog` ve `commission_report` modüllerinden olduğu gibi okunur. Bu değişiklik o modülleri değiştirmez.

## Varsayılan durum: KAPALI
`ERNASA_BORU_API_ENABLED=1` tanımlanmadıkça her istek 404 alır. Bu PR birleştirilse bile Render'da bu değişken eklenene kadar hiçbir şey değişmez.

## Uç noktalar (yalnızca GET)
| Yol | Kapsam | İçerik |
|---|---|---|
| `/api/boru/v1/overview` | `overview` | Firma/abonelik sayıları, 30 günde bitecek abonelikler, satış hunisi, onaylı teklif toplamı, bu ay tahsilat, komisyon durumları (toplamlar) |
| `/api/boru/v1/catalog` | `catalog` | HR FLOW + ATS ve Eğitim paketleri (fiyat, kapasite, pozisyon, İK kullanıcı), komisyon politikası metni |
| `/api/boru/v1/pipeline` | `pipeline` | Fırsat başlığı, türü, müşteri firma adı, son teklif durumu |

Kişisel veri döndürülmez (aday, kullanıcı e-postası, telefon, şifre, oturum yok).

## Güvenlik
- **Süreli ve iptal edilebilir anahtar:** en fazla 90 gün; veritabanında yalnızca SHA-256 özeti; anında iptal.
- **Yetki kontrolü:** her anahtar yalnızca kendisine verilen kapsamları okur (403).
- **İstek sınırlaması:** anahtar başına dakikada 60 istek; istemci başına dakikada 10 hatalı kimlik denemesi (429).
- **Denetim kaydı:** her istek `boru_api_audit` tablosuna (anahtar kimliği, uç nokta, durum, istemci, zaman); anahtarın kendisi yazılmaz.
- POST/PUT/DELETE → 405. Mevcut Host denetimi aynen geçerli.

## Anahtar yönetimi (sunucuda, kurucu)
```bash
python -m control.boru_api create --label "BÖRÜ" --days 30 --scopes overview,catalog
python -m control.boru_api list
python -m control.boru_api revoke <anahtar_id>
```
PostgreSQL'de `ERNASA_CONTROL_DATABASE_URL` kullanılır. Anahtar yalnızca oluşturulurken bir kez gösterilir; BÖRÜ'de Güvenlik → API anahtarı kasası → `ERNASA_READ_KEY`.

## Veritabanı
Ek (additive) iki tablo: `boru_api_keys`, `boru_api_audit` — `migrations/control_postgresql/012_boru_api.up.sql` (geri alma: `.down.sql`). Mevcut hiçbir tabloya ya da satıra dokunmaz. Tablolar, API etkinleştirildikten sonraki ilk istekte `IF NOT EXISTS` ile de oluşturulur.

## Testler
`tests/test_boru_api.py` (15 test): varsayılan kapalı, salt okunur, geçersiz/süresi dolmuş/iptal edilmiş anahtar, en fazla 90 gün, kapsam, istek sınırı, hatalı deneme sınırı, denetim kaydı, katalog CONTROL ile birebir ve değişmeden, kişisel alan yok, komut satırı.
