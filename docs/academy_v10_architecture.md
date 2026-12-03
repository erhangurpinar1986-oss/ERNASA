# ERNASA Akademi V10 — Mimari, AI sağlayıcıları, KVKK ve devreye alma

Durum: **varsayılan KAPALI**. V10 yalnız CONTROL › Satış Yönetimi › **AI Yönetimi** ekranından kurucu tarafından
("V10 AÇ" onay metniyle) açılır. `ERNASA_ACADEMY_V10` ortam değişkeni acil anahtardır: `off` her zaman kapatır, `on`
her zaman açar; tanımsızsa CONTROL ayarı geçerlidir. Kapalıyken V9 sayfası, API'leri, raporu ve PDF'i değişmez.

## 1. V9'dan yeniden kullanılanlar (çoğaltma yok)

| V9 bileşeni | V10'da kullanımı |
|---|---|
| Tek eğitim bağlantısı, `academy_audio` sayfa üretimi | V10 ekranı aynı sayfaya `academy_v10.inject()` ile eklenir |
| `academy_results` yetkilendirme, kurum izolasyonu, sonuçlandırma, `retrain` | Eksik faaliyetler aynı listede; `retrain` + `v10_only` yalnız V10'u açar |
| V9 faaliyet olayları | Satış planı `sales_plan` faaliyeti |
| AI değerlendirme kuyruğu (OpenAI, mevcut V9 altyapısı — korunur) | Kanıt kaynakları `D/M/G/H/F/K` ile genişler; 5 ek alan |
| İK sonuç ekranı + logolu PDF, KVKK silme, 30 gün medya saklama | V10 bölümü; V10 tabloları silme kapsamında |
| CONTROL (`commission_policy`, `billing_catalog`) | AI istemlerindeki ve satış planındaki tek ticari kaynak |

## 2. Çoklu AI sağlayıcı katmanı (`ai_providers.py`)

```
V10 uç noktası ──► ai_providers.context(aday özeti, veri sınıfı=real)
                     │
                     ├─ diyalog: [Gemini (birincil)] → [Groq (ikinci)] → [OpenAI yalnız açık + ücretli izin]
                     ├─ ses dökümü: [Groq Whisper (tr)] → [OpenAI whisper-1 yalnız açık + ücretli izin]
                     └─ her çağrı → kullanım defteri (ernasa_ai_usage) + kota gözlemi (ernasa_ai_quota)
```

* Gemini ve Groq, OpenAI uyumlu uç noktalarıyla mevcut `openai` paketi üzerinden çağrılır; **yeni paket veya ücretli
  servis yoktur**.
* **Ücretsiz kota dolunca ücretliye geçilmez.** 429 alan sağlayıcı/model, `retry-after` süresi ya da günlük kota
  iletisinde ertesi güne kadar beklemeye alınır; zincirdeki bir sonraki *ücretsiz* sağlayıcı denenir. Hiçbiri yoksa
  doğrulama standart sorularla sürer, AI müşteri görüşmesi "şu an kullanılamıyor" der; aday cevabı kaybolmaz.
* OpenAI yalnız CONTROL'de **"OpenAI'yi etkinleştir"** ve **"Ücretli API kullanımına izin ver"** birlikte işaretliyse
  çağrılır (ikisi de varsayılan kapalı). Birincil zincire OpenAI eklenemez.
* CONTROL'de ayrıca günlük yerel istek sınırları vardır (varsayılan Gemini 400, Groq 90, Groq ses 6.600 sn/gün).
* Sunucu seslendirmesi (TTS) yalnız OpenAI açık ve ücretli izinliyken çalışır; aksi hâlde tarayıcının Türkçe sesi
  kullanılır, yoksa metin ekranda okunur.
* Nihai eğitim değerlendirmesi (V9) mevcut OpenAI altyapısında kalır.

### Ücretsiz katman (2–3 Aralık 2026'da sağlayıcı sayfalarından doğrulandı)

| Sağlayıcı | Ücretsiz modeller (V10'da seçilebilir) | Kota | Kalan kota bilgisi |
|---|---|---|---|
| Google Gemini | `gemini-3.1-flash-lite` (varsayılan), `gemini-3.5-flash`, `gemini-2.5-flash`, `gemini-2.5-flash-lite` | Proje başına; değerler yayımlanmıyor, AI Studio › Rate limits'te görünür. Günlük kota gece yarısı (Pasifik) sıfırlanır | API'de yok → yerel sayaç |
| Groq | `openai/gpt-oss-120b` (varsayılan), `openai/gpt-oss-20b`, `qwen/qwen3.8-27b` (önizleme) | Bugün model başına 1.000 istek/gün; Groq'un 01.12.2026 e-postasına göre **14.12.2026'dan itibaren 100 istek/gün, 10 istek/dk** | `x-ratelimit-remaining-requests` başlığı → CONTROL'de gösterilir |
| Groq Whisper | `whisper-large-v3-turbo` (varsayılan), `whisper-large-v3`; `language="tr"`, WebM destekli, ücretsizde dosya ≤ 25 MB | 14.12.2026'dan itibaren 30 dk/saat, 2 saat/gün ses (e-posta bildirimi) | aynı başlıklar |

**Kapasite tahmini (ücretsiz):** bir aday ≈ 33 diyalog çağrısı + ≈ 25 ses dökümü. Groq'un 14.12 sınırlarıyla ses
dökümü günde ≈ 3–4 adayı, Gemini ise kendi proje kotası kadarını taşır. Bu sınırlar gerçek kullanımda CONTROL kullanım
tablosundan izlenmelidir.

### Maliyet (liste fiyatı, ücretsiz katmanda ödenmez)

| Kalem | Fiyat | Aday başına eşdeğer |
|---|---|---|
| `gemini-3.1-flash-lite` | 0,25 / 1,50 USD (1M giriş/çıkış token) | ≈ 0,05 USD |
| `whisper-large-v3-turbo` | 0,04 USD/saat (en az 10 sn faturalanır) | ≈ 0,005 USD (≈ 25 cevap × 15 sn) |
| Groq sohbet modelleri | fiyat bu çalışmada doğrulanmadı → maliyete katılmaz | — |

CONTROL ekranı "ücretli (gerçek) maliyet" ile "liste fiyatıyla eşdeğer" tutarı ayrı gösterir.

## 3. Gerçek aday verisi — KVKK ve veri işleme kuralları (kodla zorunlu)

| Sağlayıcı | Gerçek aday verisi | Gerekçe |
|---|---|---|
| Gemini (ücretsiz) | **Asla** — CONTROL'den açılamaz | Google ücretsiz katman koşulları: içerik ürün geliştirmede kullanılabilir, insan incelemesi olabilir; kişisel veri gönderilmemesi istenir |
| Groq | Yalnız kurucu (1) ZDR'nin açık olduğunu, (2) KVKK m.9 aktarım dayanağını, (3) gerçek veri onayını CONTROL'de kaydedince | Groq varsayılan olarak çıkarım verisini saklamaz; yalnız güvenilirlik/kötüye kullanım için 30 güne kadar kayıt tutabilir, ZDR bunu da kapatır (Data Controls). Veri ABD'deki Google Cloud depolarında |
| OpenAI | Yalnız CONTROL'de açık + ücretli izin + gerçek veri onayı | Mevcut V9 altyapısı |

KVKK m.9 (01.06.2024'ten itibaren): yeterlilik kararı yoksa uygun güvence (Kurul'un standart sözleşmesi, BCR, taahhütname)
gerekir; **standart sözleşme imzadan itibaren 5 iş günü içinde Kurum'a bildirilir** (KEP veya Standart Sözleşme
Bildirim Modülü). Groq'un sayfası AB standart sözleşmelerine (SCC) atıf yapar; KVKK'nın kendi standart sözleşmesinin
Groq ile imzalanıp imzalanamayacağı **hukuk danışmanı tarafından doğrulanmalıdır**. Bu doğrulama tamamlanmadan Groq gerçek
veri onayı verilmemelidir. Kullanım defteri aday metnini saklamaz; yalnız eğitim bağlantısı özetini, sağlayıcıyı,
token/ses süresini ve sonucu tutar.

## 4. Render ortam değişkenleri (anahtarlar yalnız burada)

| Değişken | Değer | Not |
|---|---|---|
| `GEMINI_API_KEY` | Google AI Studio API anahtarı | **Faturalandırması kapalı** bir Google Cloud projesinde oluşturun; faturalı projede kullanım ücretli olur |
| `GROQ_API_KEY` | GroqCloud API anahtarı | Ücretsiz plan (kart tanımsız); gerçek veri düşünülüyorsa önce Data Controls › Zero Data Retention |
| `OPENAI_API_KEY` | (mevcut) | Değişmez; V10'da varsayılan kapalı |
| `ERNASA_ACADEMY_AI_SELFTEST` | `synthetic-v10-free-20261203` | Yalnız sentetik öz-test için, bir dağıtımda; sonra kaldırın |
| `ERNASA_ACADEMY_V10` | tanımlamayın | Acil durumda `off` |

## 5. Gerçek zamanlı (Realtime) seçenek — sonraki karar

Tur bazlı mimari korunur. Gemini Live / OpenAI Realtime ileride değerlendirilirse sunucu kısa ömürlü oturum anahtarı
üretir, tarayıcı doğrudan bağlanır ve her tur metni mevcut `/v10/{tur}` uç noktasına yazılır; rapor/KVKK katmanı aynı kalır.

## 6. Devreye alma sırası (her adım ayrı kurucu onayı)

1. PR birleştirme ve dağıtım (V10 kapalı). V9 kesintisiz sürer.
2. Render'a `GEMINI_API_KEY`, `GROQ_API_KEY` ve tek seferlik `ERNASA_ACADEMY_AI_SELFTEST=synthetic-v10-free-20261203`.
3. Açılışta **yalnız sentetik** öz-test: Gemini TTS → Groq Whisper Türkçe döküm, kişiye özel sorular, takip sorusu,
   müşteri rolü/geçişi, CONTROL işaretleri, PDF. Sonuç günlükte `ERNASA_ACADEMY_V10_SELFTEST {...}`.
4. CONTROL › AI Yönetimi'nde bağlantı testleri ve kota görünümü.
5. Gerçek aday verisi için Groq KVKK/ZDR kararı (hukuk). Onay yoksa V10 açılırsa AI müşteri görüşmesi çalışmaz.
6. Ayrı kurucu onayıyla V10 açılır. Geri alma: CONTROL'de kapat veya `ERNASA_ACADEMY_V10=off`.

## 7. Mevcut adayların korunması

Tamamlanmış ders, sınav, cevap ve kayıtlar değişmez; sonuçlandırılmış eğitimler yönetici onayı olmadan açılmaz; yeni
tablolar yalnız eklemelidir (`ernasa_training_v10_*`, `ernasa_ai_settings`, `ernasa_ai_usage`, `ernasa_ai_quota`).

## 8. Çevrimdışı tanıtım dosyası

`python scripts/build_academy_v10_demo.py çıktı.html` — gerçek V9 sayfası + gerçek V10 eklentisi; sunucu yanıtları
tarayıcıda örnek senaryoyla taklit edilir (AI yok, veri gönderilmez). Yalnız tanıtım/arayüz incelemesi içindir.

## 9. Nihai V10 kapsamı (03.12.2026 talimatı)

| Özellik | Uygulama | Doğrulama |
|---|---|---|
| Müşteri kazanma laboratuvarı | `academy_v10_lab.py`: 12 sıralı aşama, sentetik pazar (4 firma, kurgusal LinkedIn benzeri profiller). Her aşama: CONTROL'e dayalı kural kontrolleri (paket limitleri, fiyat/KDV, yetkisiz vaat) + AI geri bildirimi (hatalar, geliştirilecek yönler). CONTROL ihlali varken AI puanı kural puanını en fazla 15 aşar. AI yoksa "yalnız kural" olarak açıkça işaretlenir. Aşama başına en fazla 3 deneme; bütün denemeler ve ihlaller raporda | Sahte AI + kural testleri, tarayıcı |
| AI müşteri | 8 gizli profilli sentetik müşteri (ayrı görüşmeler); adaya yalnız unvan + sentetik firma; ikna düzeyi (0–100, tur başına en fazla ±20) adayın cevabına göre değişir; sonuç: satın alma / teklif / demo / ret + gerekçe (AI vermezse kural, işaretli) | Sahte AI testleri |
| 60 günlük plan | Yapılandırılmış hedefler; huni tutarlılığı, paket toplamı, CONTROL fiyatıyla gelir ve komisyon kontrolü. Adaya hatanın varlığı söylenir, doğru tutar yalnız İK raporunda | API + tarayıcı |
| Prim kampanyası / başarı primi | Eski 60 günlük kampanya (5.000 USD → 500 USD) kurucu kararıyla (03.12.2026) KAPALI ve etkinleştirilemez (`commission_policy.CAMPAIGN_CLOSED`); yerine aylık başarı primi (`control/success_bonus.py`, yürürlük 01.01.2027). 60 günlük plan, plandaki uygun matrahtan aylık başarı primi kademesini tahmin eder | SQLite CONTROL + V10 plan testleri |
| Sonuçlandırma koşulu | V10 açıkken dersler, sınav, sunum, V9 laboratuvarları, doğrulama, müşteri kazanma laboratuvarı, AI müşteri görüşmeleri ve hatasız 60 günlük plan tamamlanmadan 409 | API testi |
| İK raporu | 11 yetkinlik (0–100, kanıta dayalı), bütün sorular ve denemeler, sunum/medya, tam dökümler, laboratuvar, plan, ihlaller; PDF | API + PDF testi |
