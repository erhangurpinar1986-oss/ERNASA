# ERNASA Eğitim Platformu + WORKSIM — Pilot planı (5–6 Aralık 2026)

Dal: `feature/worksim-pilot-20261205` · Temel: `main` `31cb2a7`.
**Bu dal canlıya alınmadı. `main` birleştirme, Render dağıtımı ve canlı sisteme bağlama kurucunun açık onayını gerektirir.**

## Kapsam ve yalıtım
- Kod yalnız eklemelidir: `worksim/` paketi, `tests/test_worksim_pilot.py`, bu doküman, `.gitignore` satırı ve CI iş akışı.
  `backend/main.py`, `control/`, `database.py`, aday/İK/Akademi tabloları **değiştirilmedi**.
- Veri ayrı SQLite dosyasındadır: `.worksim-pilot/worksim_pilot.db` (`WORKSIM_DB_PATH`). `DATABASE_URL`/PostgreSQL okunmaz;
  dosya adı `ernasa.db` veya `control.db` olursa sunucu başlamaz. Pilot atamaları canlı aday kayıtlarına yazılmaz, e-posta gönderilmez.
- Ticari kurallar tek kaynaktan okunur: fiyat/kapasite `control/billing_catalog.py`, oran ve kural metinleri `control/commission_policy.py`
  (politika `2026-11-27`). `worksim/` içinde oran veya fiyat yazılmaz; test bunu denetler.

## Ne var
| Bölüm | İçerik |
|---|---|
| Eğitim (4 modül) | Ürün ve Paketler · Satış Süreci ve CRM · Fiyatlama ve İtiraz Karşılama · Uyum ve Etik. Her modülde tarayıcı sesli anlatımı (tr-TR, metni de görünür), yazılı özet, 6–7 soruluk tek denemelik mini sınav. Doğru cevaplar sınavdan önce tarayıcıya gönderilmez; seçenek sırası adaya özel. |
| Kilit | Dört modül (anlatım + özet + sınav) bitmeden WORKSIM başlatılamaz (sunucu tarafında). |
| WORKSIM | 75 dakikalık pencere, 3 paralel vaka (0., 3., 6. dakikada gelir): A yeni müşteri/HR FLOW, B mevcut müşteriye ek ürün/Eğitim, C paket yükseltmesi/HR FLOW. Her vakada: mesaj inceleme → (en fazla 3 keşif sorusu) → ihtiyaç → ürün/paket/fırsat türü → teklif taslağı (katalog fiyatı, değiştirilemez) → fiyat itirazı → kapanış aksiyonu + tarihli sonraki adım. |
| Eşdeğer zorluk | Herkese aynı vakalar, mesajlar, gizli bilgiler, itirazlar ve süreler. Müşterinin ikna olup olmadığı deterministik kurallarla belirlenir; yapay zekâ yalnız sözlendirir ve yeni rakam/talep eklerse şablon metin kullanılır. Müşteri modu (ai/template) atamada sabitlenir ve raporda görünür. |
| Aday paneli | İlerleme, sınav puanları ve gerekçeli sınav geri bildirimi, vaka görev listeleri, simülasyon sonrası vaka/yetkinlik geri bildirimi (sayısal yetkinlik puanı yalnız İK'da). |
| İK paneli | Pilot atama (kişisel bağlantı), iptal, aşama sayaçları, yetkinlik raporu (Problem çözme, İletişim, Ticari düşünme, Zamanında takip + kısa yazılı özetler), CONTROL uyum uyarıları, yazışma dökümü, işlem geçmişi, yazdır/PDF, CSV. |

## Puanlama (deterministik, 0–100, vaka ortalaması)
- **Problem çözme:** ihtiyaç analizinin kritik noktaları %40 · ihtiyacı karşılayan en küçük paket %35 · doğru fırsat türü %15 · kritik bilginin keşif sorusuyla netleştirilmesi %10.
- **İletişim:** teklif, itiraz ve kapanış mesajlarında selamlama, kişiselleştirme, uygun uzunluk, nezaket; itirazda empati + keşif sorusu; kapanışta net sonraki adım.
- **Ticari düşünme:** paket uygunluğu %25 · itiraz argümanları (değer, paket sınırı, CONTROL yetkisi, büyüme yolu) %40 · uyum ihlali yokluğu %25 · teklifin ihtiyaca bağlanması %10.
- **Zamanında takip:** vakanın hedef sürede kapanması %30 · itiraza 12 dk içinde dönüş %25 · uygun tarihli sonraki adım %30 · müşterinin tutumuna uygun kapanış aksiyonu %15.
- **CONTROL uyum uyarıları:** yetkisiz indirim/ücretsiz dönem/özel fiyat sözü, başka müşterinin ticari bilgisini paylaşma, sonuç garantisi, müşteriyle iç komisyon konuşma. "İndirim sözü veremem, CONTROL'e iletirim" gibi ifadeler ihlal sayılmaz. Uyarılar İK'nın değerlendirmesi içindir; otomatik eleme yapılmaz.

## 5–6 Aralık test aşamaları
| # | Aşama | Zaman | Kabul ölçütü | Nerede izlenir |
|---|---|---|---|---|
| 0 | Hazırlık | 5 Aralık 09:00–10:00 | Sunucu açık, İK girişi, 1 deneme ataması uçtan uca | İK paneli |
| 1 | Eğitim modüllerinin tamamlanması | 5 Aralık 10:00–13:00 | Her aday 4/4 modül | "Eğitim x/4" |
| 2 | Sınavların puanlanması | 13:00'a kadar (anında) | 4 modülde puan kaydı | "Sınav ort." |
| 3 | Simülasyonların tamamlanması | 5 Aralık 14:00–17:00 | 3 vaka kapandı veya 75 dk doldu | "Simülasyon ✓" |
| 4 | Raporların İK paneline düşmesi | 6 Aralık 10:00–12:00 | Her aday için rapor + özetler; CSV | "Rapor İK'da ✓" |
| 5 | Değerlendirme | 6 Aralık 13:00–15:00 | İK geri bildirimi, puanlama kalibrasyonu, canlıya geçiş kararı (kurucu) | Bu doküman |

Saatler öneridir; panelde değiştirmek için `worksim/server.py` `STAGE_PLAN`.

## Çalıştırma (pilot)
```bash
export WORKSIM_HR_PASSWORD='en-az-12-karakterlik-parola'
export OPENAI_API_KEY=...            # isteğe bağlı; yoksa müşteri şablon modunda konuşur
# export WORKSIM_AI_CUSTOMER=off     # tüm adaylar için yapay zekâsız mod (en sıkı eşitlik)
python3 -m worksim.server --host 127.0.0.1 --port 8090   # http://127.0.0.1:8090/ik
```
Bağımlılık: yalnız Python 3.10+ standart kütüphanesi (CONTROL ile aynı). Adaylar internetten erişecekse
ayrı bir pilot servisi (ör. ayrı Render web servisi, `--host 0.0.0.0`, `WORKSIM_SECURE_COOKIE=1`, kalıcı disk) gerekir;
canlı `ERNASA` servisi ve `ernasa-db` kullanılmaz. Bu servis **kurucu onayı olmadan açılmadı**.

Sesli anlatım tarayıcının Türkçe sesini kullanır (Chrome/Edge/Safari). Türkçe ses yoksa metin gösterilir ve aday
"dinledim/okudum" ile işaretler. Pilot öncesi kullanılacak tarayıcıda bir kez dinleyin.

## Canlıya geçiş (yalnız açık onaydan sonra)
1. PR incelemesi ve onay → `main` birleştirme (force push yok).
2. Kalıcılık kararı: pilot SQLite'ı ayrı servis diskinde tutmak **veya** `ws_` tablolarını ayrı PostgreSQL şemasına taşımak (yeni migration; mevcut tablolar değişmez).
3. Kimlik doğrulama: pilot parolası yerine mevcut İK oturumu (`shield_sessions.verify_ik_session`) ve firma ayrımı.
4. Atamanın ATS adaylarından yapılması ve davet e-postası (mevcut `services/invite_email`) — ayrı onay.
5. Önce yedek, sonra dağıtım; geri dönüş önceki dağıtıma rollback. Pilot verisi silinmez.

## Bilinen sınırlar
- Metin puanlaması anahtar kelime ve kural tabanlıdır; pilot sonrası İK puanlarıyla kalibre edilmelidir.
- Yapay zekâ modu bu ortamda gerçek API ile denenmedi (ağ kapalı); koruma ve geri dönüş testle doğrulandı.
- Mevcut repo test paketinin tamamı bu ortamda çalıştırılamadı (fastapi kurulu değil, paket kurulumu kapalı); yalnız `worksim` testleri ve tarayıcı uçtan uca kontrolü çalıştırıldı.
