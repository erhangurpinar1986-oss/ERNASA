# ERNASA Akademi V9 · Eğitim Sonuçlandırma ve Raporlama — Canlıya Geçiş Planı

Bu sürüm **kurucu onayı olmadan canlıya alınmaz.** Render `ERNASA` servisinde otomatik dağıtım kapalıdır.

## 1. Değişikliğin veritabanı etkisi
- Yalnızca **ek** tablolar: `ernasa_training_answer_attempts`, `ernasa_training_activity_events`,
  `ernasa_training_media_meta`, `ernasa_training_results`, `ernasa_training_reviews`.
- `ernasa_training_v9_activity` tablosuna yalnızca **ek** sütunlar: `active_seconds` (varsayılan 0), `heartbeat_at`.
- Mevcut aday, CV, ATS, mülakat ve eğitim satırları değiştirilmez/silinmez. DDL uygulama açılışında
  idempotent olarak çalışır (`academy_results.initialize_schema()`); aynı DDL `migrations/academy_v9/001_training_results.up.sql`.
- Ses ve video kayıtları mevcut kalıcı depolamada (PostgreSQL `ernasa_training_audio` / `ernasa_training_video`)
  kalır; Render geçici diskine yazılmaz. Toplam eğitim kaydı kotası `ERNASA_TRAINING_MEDIA_QUOTA_MB` (varsayılan 350 MB;
  veritabanı diski 1 GB, şu an ~30 MB kullanımda). Mevcut 30 günlük otomatik saklama süresi aynen geçerlidir.

## 2. Dağıtım öncesi yedek (zorunlu)
1. Render panelinde `ernasa-db` → **Recovery / Backups** bölümünden manuel yedeğin (veya en son günlük yedeğin) zamanını not edin.
2. Ek olarak mantıksal yedek (kurucunun yetkili bilgisayarından, bağlantı dizesi Render panelindeki *External Database URL*):
   ```bash
   pg_dump --format=custom --no-owner --file=ernasa_db_pre_academy_results_$(date +%Y%m%d_%H%M).dump "$EXTERNAL_DATABASE_URL"
   pg_restore --list ernasa_db_pre_academy_results_*.dump | head   # yedeğin okunabildiğini doğrulayın
   ```
3. Yedek dosyasını şirket içi güvenli depoya kopyalayın; yedekler silinmez/üzerine yazılmaz.

## 3. Dağıtım
1. PR'ı `main` dalına birleştirin (force push yok).
2. Render → `ERNASA` → **Manual Deploy → Deploy latest commit**.
3. Doğrulama (salt okunur):
   - Log'larda `Academy evaluation worker unavailable` veya şema hatası olmamalı.
   - `SELECT count(*) FROM ernasa_training_results;` → 0 (yeni tablo oluştu).
   - Mevcut aktif V9 eğitim bağlantısı açılabilmeli; İK → Eğitim Takip ekranında "Eğitim Sonuç Raporu" bağlantısı görünmeli.
   - Rapor ekranında eski kayıt için "geçmiş veri mevcut değil" uyarısı görünmeli (sahte veri yok).

## 4. Geri dönüş
- **Uygulama geri dönüşü (önerilen, veri kaybı yok):** Render → `ERNASA` → Deploys → bir önceki canlı dağıtım → **Rollback**.
  Eski kod yeni tabloları kullanmaz; ek sütunlar eski sorguları etkilemez. Yeni tablolardaki kayıtlar korunur.
- **Şema geri dönüşü (yalnız kurucu kararıyla):** önce yeni bir yedek alın, sonra
  `migrations/academy_v9/001_training_results.down.sql`. Bu adım yeni deneme/rapor kayıtlarını **siler**.
- **Tam geri yükleme (son çare):** 2. adımdaki yedekten `pg_restore` veya Render nokta-zamanlı geri yükleme.

## 5. Yapılandırma (isteğe bağlı ortam değişkenleri)
| Değişken | Varsayılan | Açıklama |
|---|---|---|
| `ERNASA_TRAINING_MEDIA_QUOTA_MB` | 350 | Toplam eğitim ses/video kotası |
| `ERNASA_TRAINING_EVAL_MODEL` | gpt-5 | Eğitim değerlendirme modeli |
| `ERNASA_TRANSCRIBE_MODEL` | whisper-1 | Konuşma dökümü modeli (25 MB üzeri kayıtlar dökülmez) |

## 6. Son kalite kontrolü (02.12.2026) eklemeleri

* **Ticari kurallar — tek kaynak ERNASA CONTROL (kurucu kararı 02.12.2026 14:34):** oranlar
  `control/commission_policy.py` (EK-1 Sürüm 2, 28.11.2026: ilk ürün %25 → %5 · yükseltme ayı pozitif matrah farkı × %2, sonra yeni paket × %5 · ikinci ürün ilk dönem dahil %5 ·
  yeniden abonelik %5 · mevcut müşteri %0 · WhatsApp API komisyon dışı · özel proje CONTROL kararı), paketler ve
  fiyatlar `control/billing_catalog.py` (Starter/Growth/Business/Enterprise; satış = matrah × 1,0899; KDV %20 ayrı;
  ödeme maliyeti ve KDV matraha dahil değil). Ödeme motoru, teklif/ödeme ekranları, Sales Hub, komisyon raporu,
  Akademi (ders, soru bankası, sınav, SSS, simülasyon) ve yeni sözleşme şablonu/temsilci kılavuzunun ticari
  bölümleri (`python -m control.sales_documents --write`) buradan üretilir. Önceki katalog (2026-11-27) yalnızca
  geçmiş tekliflerin matrahını tanımak için tutulur; kesinleşmiş hak edişler yeniden hesaplanmaz.
* **Ölçme:** doğru cevap ve gerekçe sayfaya gönderilmez; seçenek sırası adaya özel (belirteçten türetilmiş,
  kararlı) karıştırılır; `/v9/deneme` sunucuda değerlendirir. 22 + 7 tekrarlayan soru derse özgü vaka
  sorularıyla değiştirildi. 20 soruluk, tek denemelik genel yeterlilik sınavı (`/v9/sinav`) ve beş yetkinlik
  alanı İK raporunda ve PDF'te ayrı gösterilir. İçeriği değişen soruların eski denemeleri güncel orana sayılmaz.
* **Güvenilirlik:** kuyruk kaydı yalnız sunucu onayıyla silinir; 4xx kayıtlar görünür "kabul edilmeyen" listesinde
  kalır; sayı sınırıyla silme yok; ilerleme sunucuda kilitli birleşimle kaydedilir (eski sekme yenisini silemez);
  tarayıcı deposunda belirteç yerine türetilmiş kimlik (eski anahtar taşınır); depolama hatası uyarısı;
  gönderilmemiş onaylı ses/video IndexedDB'de; durum kontrolü başarısızsa sonuçlandırma durur; sonuçlandırmadan
  sonra yeni cevap/faaliyet/sınav kabul edilmez.
* **Veritabanı:** yalnız `ernasa_training_exam_results` tablosu eklenir (`002_exam_results.up.sql`).
