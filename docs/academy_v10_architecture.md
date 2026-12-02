# ERNASA Akademi V10 — Mimari, maliyet ve devreye alma notu

Durum: **özellik bayrağı arkasında, varsayılan KAPALI** (`ERNASA_ACADEMY_V10`). Bayrak kapalıyken V9 sayfası, API'leri,
rapor ve PDF bayt bayt aynı davranır; V10 uç noktaları 404 döner. Ayrı PR; kurucu onayı olmadan birleştirme/dağıtım yok.

## 1. V9'dan yeniden kullanılanlar (çoğaltma yok)

| V9 bileşeni | V10'da kullanımı |
|---|---|
| Tek eğitim bağlantısı (`/egitim/{token}`), `academy_audio` sayfa üretimi | V10 ekranı aynı sayfaya `academy_v10.inject()` ile eklenir; ikinci program/atama yok |
| `academy_results._candidate`, `_hr`, `_owned`, kökenli istek kontrolü | Aday ve İK yetkilendirmesi, kurum (tenant) izolasyonu |
| V9 faaliyet olayları (`/v9/faaliyet`) | Satış planı yeni bir faaliyet türü (`sales_plan`) olarak kaydedilir |
| Sonuçlandırma düğmesi, anlık görüntü (snapshot), sürümleme, `retrain` kararı | V10 eksikleri aynı “eksik faaliyetler” listesine eklenir; `retrain` + `v10_only` yalnız V10 faaliyetlerini açar |
| AI değerlendirme kuyruğu (`process_one`, `evaluation_prompt`, `validate_evaluation`) | Kanıt kaynakları `D:n` (doğrulama), `M:n` (mülakat), `G:n` (müşteri görüşmesi), `H` (plan), `F` (CONTROL işaretleri), `K` (CONTROL kuralları) ile genişler; 5 ek alan |
| İK sonuç sayfası + logolu PDF | Aynı ekrana ve PDF'e tek V10 bölümü eklenir |
| KVKK silme (`verileri-sil`), 30 gün medya saklama, medya kotası | V10 tabloları silme listesinde; ses kayıtları aynı 30 gün kuralıyla temizlenir; kota V10 baytlarını da sayar |
| `ai_service` (OpenAI istemcisi, `ai_slot` eşzamanlılık sınırı, Türkçe döküm) | `v10_dialog`, `synthesize_speech` aynı istemci ve sınırla |
| CONTROL (`commission_policy`, `billing_catalog`, `academy_content_v9.package_text`) | AI istemlerindeki tek ticari kaynak; yanıtlar bu kaynağa göre işaretlenir |

Yeni tablolar yalnız **eklemelidir** (`ernasa_training_v10_sessions`, `_turns`, `_audio`); mevcut tablolarda sütun değişikliği yok.

## 2. Tur bazlı mimari (bu PR)

```
Tarayıcı (aday)                          FastAPI (Render, mevcut servis)                 OpenAI (mevcut anahtar)
─────────────────                         ────────────────────────────────                ───────────────────────
Basla ───────────────────────────────▶   oturum + kişiye özel 5 soru planı  ──────────▶  v10_dialog (JSON)
Soru metni ◀─────────────────────────    (mülakat cevabı alıntısı doğrulanır)
speechSynthesis tr-TR ile seslendirme     (yoksa /ses → gpt-4o-mini-tts)
MediaRecorder (bas-konuş) veya yazılı ─▶ aday turu önce DB'ye yazılır (idempotent event id)
                                          ses → Türkçe döküm ─────────────────────────▶  transcribe (language=tr)
                                          takip/müşteri cevabı ───────────────────────▶  v10_dialog
Yanıt ◀──────────────────────────────    AI hatası → pending_ai; “Devam et” ile sürer
IndexedDB: gönderilemeyen ses cihazda,
çevrim içi olunca otomatik yeniden gönderim
```

* **Doğrulama:** 5 sabit alan (ürün bilgisi, ticari kurallar, itiraz yönetimi, satış etiği, hedef/plan) herkes için aynı
  zorluk ve yapıda. Soru metni mülakat cevabı ve Akademi sonuçlarından kişiselleşir; alıntılar gerçek mülakat
  cevabında birebir geçmiyorsa atılır. Ana soru başına en fazla 2 takip. AI erişilemezse aynı 5 standart soru.
* **Kanıtsız suçlama yasağı:** “AI ile mi yazdın”, aksan, ses tonu, görünüş, kişilik vb. içeren sorular süzülür;
  değerlendirme istemi bunların puanlanmasını yasaklar. Otomatik işe alım/ret kararı yoktur.
* **AI müşteri görüşmesi:** 6 rol (mevcut ATS'li İK müdürü, fiyat itirazı, indirim isteyen satın alma, güvenlik soran
  BT, bütçesi olmayan GM, referans/garanti isteyen). Sıradaki roller önceden gösterilmez; rol başına 2–3 tur,
  toplam süre sınırı 16 dk.
* **CONTROL işaretleri (kural tabanlı, karar değil):** yetkisiz indirim, ücretsiz hizmet, katalogda olmayan fiyat/paket,
  doğrulanmamış iddialar (%100, garanti, otomatik işe alım, entegrasyon, SLA…). “Yetkim yok, CONTROL onayına sunarım”
  gibi doğru ifadeler işaretlenmez.
* **Erişilebilirlik:** yazılı mod eşdeğer alternatiftir; kamera gerekmez; mikrofon izni olmadan kayıt başlamaz.

## 3. Gerçek zamanlı (Realtime / WebRTC) seçenek — sonraki karar

Bu PR'da uygulanmadı (kurucu kararı: “önce tur bazlı”). Önerilen yol:

1. Sunucu kısa ömürlü oturum anahtarı üretir (`/v10/realtime/session`), istemciye API anahtarı verilmez.
2. Tarayıcı WebRTC ile doğrudan OpenAI Realtime'a bağlanır; sistem istemi aynı `customer_prompt` + CONTROL gerçekleri.
3. Her tur sonunda istemci döküm metnini mevcut `/v10/customer/tur` uç noktasına yazar (aynı tablo, aynı işaretleme,
   aynı rapor). Böylece rapor/PDF/KVKK katmanı değişmez.
4. Kesintide tur bazlı moda düşülür; ilerleme sunucuda olduğu için kayıp olmaz.

## 4. API maliyet tahmini (aday başına, USD)

Fiyatlar OpenAI fiyat sayfasından 2 Aralık 2026'da alındı; kullanım miktarları **tahmindir**, canlı öz-testten sonra
Render günlükleriyle doğrulanmalıdır.

| Kalem | Varsayım | Birim fiyat | Tahmini maliyet |
|---|---|---|---|
| Diyalog (`gpt-5-mini`) | ~33 çağrı × ~4k giriş + ~300 çıkış token | $0,25 / 1M giriş, $2,00 / 1M çıkış | ≈ $0,05 |
| Türkçe döküm | ~15 dk aday konuşması | `gpt-4o-transcribe` $0,006/dk · `gpt-4o-mini-transcribe` $0,003/dk (canlıda `whisper-1` kullanılıyor; güncel fiyatı bugün doğrulanamadı) | ≈ $0,05–0,09 |
| Seslendirme | Varsayılan tarayıcı sesi (ücretsiz); yalnız Türkçe ses yoksa `gpt-4o-mini-tts` | $0,60 / 1M metin giriş, $12 / 1M ses çıkış token | 0 – ≈ $0,15 |
| Nihai AI değerlendirmesi | Mevcut V9 değerlendirmesi (`gpt-5`), V10 kanıtıyla istem büyür | mevcut | V9'a göre küçük artış |
| **Tur bazlı toplam** | | | **≈ $0,10 – 0,30** |
| Realtime alternatifi | 15 dk, bağlam birikimi dahil | `gpt-realtime-2.1-mini` $10/$20 · `gpt-realtime-2.1` $32/$64 (1M ses token) · `gpt-live-1` $0,05/dk | ≈ $0,75 – 5 (model ve önbelleğe göre) |

Depolama: Opus/WebM ~32 kbps → 15 dk ≈ 3,6 MB; mevcut PostgreSQL'de, 30 gün sonra silinir. Yeni ücretli servis yok.

**Model notu:** OpenAI `gpt-5-mini` modelini “deprecated” olarak işaretlemiştir. `v10_dialog` birincil model
kullanılamazsa otomatik olarak canlıda kullanılan `gpt-5` modeline düşer (`ERNASA_V10_FALLBACK_MODEL`). Model,
`ERNASA_V10_DIALOG_MODEL` ortam değişkeniyle kod değişikliği olmadan güncellenebilir.

## 5. KVKK, rıza ve izolasyon

* Ses kaydı yalnız açık rıza kutusu işaretliyken alınır ve sunucuya gönderilir; rıza zamanı satırda saklanır.
* Ses ve döküm yalnız ilgili kurumun yetkili İK kullanıcısına açılır (`_owned`); başka kurum 404 alır.
* Aday yalnız kendi bağlantısındaki AI seslendirmesine erişir.
* Ses kayıtları 30 gün sonra açılışta ve erişimde silinir/gizlenir; “Eğitim verilerini sil” V10 satırlarını da siler.
* Mülakat verisi yalnız okunur; HR FLOW mülakat kayıtları değiştirilmez. BİLİCİK ile bağlantı yoktur.

## 6. Devreye alma sırası

1. Kurucu onayıyla PR #92 → #93 → V10 birleştirme ve dağıtım (**bayrak kapalı**). V9 kesintisiz sürer.
2. Ortam değişkeni `ERNASA_ACADEMY_AI_SELFTEST=synthetic-v10-20261202` ile tek seferlik **sentetik** öz-test:
   gerçek OpenAI diyalog, Türkçe TTS → döküm (kelime örtüşmesi ≥ %60), takip sorusu, müşteri rolü, değerlendirme, PDF.
   Sonuç günlükte `ERNASA_ACADEMY_V10_SELFTEST {...}` satırıdır; gerçek aday verisi kullanılmaz.
3. Öz-test geçerse **ayrı kurucu onayıyla** `ERNASA_ACADEMY_V10=on`.
4. Geri alma: bayrağı kaldırmak yeterlidir; veriler kalır, V9 aynen çalışır.

## 7. Mevcut adayların korunması

* Tamamlanmış ders, sınav, cevap, süre ve kayıtlar değişmez (testte bayrak açılmadan önce/sonra özet karması aynı).
* Sonuçlandırılmış eğitimler yönetici onayı (`retrain`, `v10_only`) olmadan yeniden açılmaz; V10 uç noktaları 409 döner.
* Bayrak açıldığında devam eden adaylar yalnız eksik/yeni V10 faaliyetlerini görür.
