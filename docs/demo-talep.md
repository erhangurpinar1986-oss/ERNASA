# Demo Talep Et modülü

Kurumsal sitedeki **Demo Talep Et** düğmeleri `/demo` sayfasına gider. Talepler CONTROL veritabanında tutulur
ve **CONTROL → Satış Yönetimi → Demo talepleri** ile **Sales Hub → Demo talepleri** ekranlarından takip edilir.

## Akış
1. `GET /api/demo/form` — CONTROL'den boş saatleri (hafta içi, 10:00/11:00/14:00/15:00/16:00, en az 18 saat sonrası,
   21 gün ileriye kadar) ve ürün listesini alır; imzalı form belirteci üretir.
2. `POST /api/demo/talep` — bal küpü alanı, imzalı zaman belirteci (4 sn – 2 sa), isteğe bağlı Cloudflare Turnstile,
   kaynak (Origin) kontrolü, 4 KB gövde sınırı.
3. CONTROL iç köprüsü (`/internal/ik`, `operation=demo_create`; yalnız 127.0.0.1 ve `ERNASA_IK_CONTROL_KEY`):
   alan doğrulama, kurumsal e-posta zorunluluğu (ücretsiz posta alan adları reddedilir), telefon biçimi,
   KVKK onayı, IP özeti başına 3/saat ve 8/gün sınırı.
   **Mükerrer kayıt engeli:** aynı e-posta, aynı telefon, aynı firma (ünvan ekleri ve büyük/küçük harf farkı yok sayılır)
   veya aynı kurumsal alan adından aynı ürün için ikinci açık talep alınmaz.
   **Randevu çakışması engeli:** aynı saate tek aktif talep (veritabanı benzersiz dizini; eş zamanlı isteklerde de geçerli).
4. Müşteriye “talebiniz alındı” e-postası ve kurucuya bildirim (kişisel iletişim bilgisi içermez) mevcut
   e-posta sağlayıcısıyla gönderilir. E-posta hatası talebi düşürmez.
5. Görüşme uzaktan yapılır: talep “Görüşme planlandı” durumuna alınırken Google Meet, Microsoft Teams, Zoom veya
   Jitsi bağlantısı zorunludur. CONTROL e-posta göndermez; onay e-postası taslağı tek tıkla hazırlanır ve
   sorumlu kişi tarafından gönderilir.

## BÖRÜ ile takip
- Yeni talep: kurucuya giden `[ERNASA DEMO]` e-postasını BÖRÜ duyurur (yalnız ERNASA göndericisinden).
- Durum takibi: `GET /api/demo/boru` — yalnız okunur; `ERNASA_DEMO_BORU_KEY` (≥32 karakter) ile `Authorization: Bearer` gerekir,
  anahtar tanımlı değilse uç kapalıdır (404). Yanıtta kişi adı, e-posta, telefon, not ve IP özeti **bulunmaz**; yalnız talep no,
  firma, ürün, zaman, durum. BÖRÜ bu ucu arka planda sürekli sorgulamaz; kurucu panelde açtığında veya sorduğunda okur.

## Yetkiler
- Kurucu: bütün talepler, temsilciye atama, durum, saklama süresi dolan kapalı talepleri anonimleştirme.
- Satış temsilcisi: yalnız kendisine atanan talepler; durum ve görüşme bağlantısı.
- Fiyat, teklif, indirim, komisyon ve tahsilat tablolarına dokunulmaz (test ile doğrulanır).

## Ortam değişkenleri
| Değişken | Zorunlu | Açıklama |
|---|---|---|
| `ERNASA_IK_CONTROL_KEY` | evet | Mevcut köprü anahtarı (≥32 karakter). Render ağ geçidi URL'yi kendisi ayarlar. |
| `ERNASA_DEMO_SECRET` | hayır | Form belirteci ve IP özeti anahtarı. Yoksa `IK_SESSION_SECRET` kullanılır. |
| `ERNASA_DEMO_NOTIFY_EMAIL` | önerilir | Yeni talep bildiriminin gideceği kurucu adresi. BÖRÜ bu konudaki `[ERNASA DEMO]` e-postalarını öncelikli bildirir. |
| `ERNASA_DEMO_ORIGINS` | hayır | İzinli kaynaklar (varsayılan `https://ernasa.com,https://www.ernasa.com`). |
| `ERNASA_DEMO_BORU_KEY` | hayır | BÖRÜ salt okunur özet ucu anahtarı; boşsa uç kapalı. |
| `ERNASA_DEMO_TATILLER` | hayır | Ek tatil günleri, `YYYY-AA-GG,...` (dinî bayramlar için). |
| `TURNSTILE_MODE` / `TURNSTILE_SITE_KEY` / `TURNSTILE_SECRET_KEY` | hayır | Mevcut ücretsiz Turnstile altyapısı; `off` iken kapalıdır. |

Ek ücretli servis gerekmez. Yeni tablolar (`demo_requests`, `demo_events`) eklemelidir ve ilk kullanımda
kendiliğinden kurulur; mevcut tablolar değişmez.

## Canlıya alma
Bu dal kurucu onayı olmadan birleştirilmez ve dağıtılmaz. Birleştirmeden önce KVKK metnindeki
“10. Demo talep formu” bölümünün hukuken gözden geçirilmesi önerilir.
