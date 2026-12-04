# ERNASA HR FLOW + ATS · Toplu Aday İletişim Modülü

## Ne yapar?
- **Aday Havuzu** ve **İK Karar Merkezi** listelerinde her adayın yanında seçim kutusu; tümünü seç,
  filtrelenen adayların tamamını seç, seçimi kaldır, seçilen sayı ve **Toplu Mesaj Gönder**.
- Mesaj penceresi: seçilen adaylar, konu, içerik, 8 hazır şablon, şablon oluştur / güncelle / kaldır
  (yalnız İK yöneticisi), kişiselleştirme değişkenleri, kişiye özel ön izleme ve açık gönderim onayı.
- Değişkenler: `{{first_name}}`, `{{last_name}}`, `{{full_name}}`, `{{position}}`, `{{company_name}}`.
  Tanımsız değişken (ör. `{{maas}}`) kaydedilmez/gönderilmez.
- Aday dosyasında **İletişim Geçmişi** (tarih-saat, gönderen İK kullanıcısı, konu ve içerik, durum,
  Brevo mesaj kimliği, hata açıklaması) ve otomatik süreç bildirimleri.

## Gönderim kuralları
- Mevcut `services.invite_email.send_notice` → mevcut Brevo yapılandırması. Yeni sağlayıcı yok.
- Her adaya ayrı istek, tek `to` alıcısı. CC / BCC yok. API anahtarı yalnız sunucuda.
- Gönderim veritabanı kuyruğundadır (`bulk_message_recipients`); arka plan işçisi tarayıcıdan bağımsızdır.
- Geçersiz adresler (ör. `kisi@hotmail.c`, boş adres) ön izlemede ve gönderimden önce ayrılır.
- Mükerrer engeli: aynı istek anahtarı (çift tıklama) tek gönderim; aynı aday bir gönderimde bir kez;
  aynı içerik aynı adaya 24 saat içinde tekrar gönderilmez.
- Hata yönetimi: 429/5xx/bağlantı kurulamadı → otomatik yeniden deneme (en fazla 4, üstel bekleme);
  alıcı reddi / yetki hatası → "Gönderilemedi" ve İK'nın **yeniden dene** düğmesi. 10 dakikadan uzun
  "gönderiliyor" kalan kayıt "Sonuç doğrulanamadı" olur ve yalnız yönetici açık onayla yeniden dener.
- "Başarılı" = Brevo kabul etti. **Teslim edildi** yalnız Brevo webhook'u `delivered` bildirince görünür.
- Mesaj gönderimi başvurunun aşamasını, kapanışını, değerlendirmesini veya kararını değiştirmez.

## Yetki ve izolasyon
- Tüm uçlar firma portalı oturumu + ATS aboneliği ister; yazma isteklerinde Origin kontrolü vardır.
- Her sorgu `company_id` ile sınırlıdır. İK personeli (`hr_staff`) yalnız oluşturduğu / kendisine atanmış
  başvurulara mesaj gönderebilir ve yalnız kendi gönderimlerini görür. Şablonları yönetici düzenler.
- Her kuyruğa alma, yeniden deneme ve şablon değişikliği `recruitment_audit` kaydına yazılır.
- Kalıcı aday silme (`ats_candidate_delete`, `ats_candidate_admin`) bu adayın mesaj kayıtlarını da siler.

## Ortam değişkenleri (isteğe bağlı)
| Değişken | Varsayılan | Açıklama |
|---|---|---|
| `ERNASA_BULK_EMAIL_PER_MINUTE` | 60 | İşçinin dakikadaki en fazla gönderimi (1–600). 429 gelirse 60 sn durur. |
| `ERNASA_BULK_EMAIL_MAX_RECIPIENTS` | 300 | Tek gönderimdeki en fazla aday (1–1000). Brevo günlük kotanıza göre ayarlayın. |
| `ERNASA_BREVO_WEBHOOK_TOKEN` | — | En az 24 karakter. Tanımlı değilse webhook ucu kapalıdır (404). |

Brevo webhook (teslim doğrulaması): Brevo → Transactional → Webhooks → URL
`https://ernasa.com/api/webhooks/brevo/email-events`, olaylar `delivered`, `hard_bounce`, `blocked`,
`invalid_email`, `error`; kimlik doğrulama **Bearer token** = `ERNASA_BREVO_WEBHOOK_TOKEN`.

## Veritabanı
Yalnız yeni tablolar: `bulk_message_templates`, `bulk_message_campaigns`, `bulk_message_recipients`
(+ indeksler). Uygulama açılışta `CREATE TABLE IF NOT EXISTS` ile oluşturur; elle uygulama/geri alma için
`migrations/bulk_messages/001_bulk_messages.{up,down}.sql`.

## Geri dönüş planı
1. Kod: `rollback/pre-bulk-messages-20261204` dalı, bu geliştirmeden önceki `main` (5fe09d9) commit'idir.
   Render'da önceki dağıtıma "Rollback" veya PR'ın revert commit'i yeterlidir.
2. Veritabanı: tablolar yalnız eklemedir; eski kod bunları yok sayar, bırakılabilir. Tamamen kaldırmak için
   önce yedek alıp `001_bulk_messages.down.sql` çalıştırın.
3. Kuyrukta bekleyen gönderimleri durdurmak (kodu geri almadan):
   `UPDATE bulk_message_recipients SET status='cancelled' WHERE status IN ('queued','retry');`
