# ERNASA NEXUS 12 — Otonom Ajan Yönetim Sistemi (teknik devir)

Tarih: 4 Aralık 2026 · Dal: `feature/nexus12-agents-20261204` (taban: `integration/final-20261203`, PR #101)

## 1. Ne çalışıyor (kodlandı ve test edildi)
| Bileşen | Durum |
|---|---|
| 12 ajan: görev tanımı, araçlar, veri erişimi, otonom sınır, günlük plan, raporlama, başarı kriteri, onay gerektiren işler | Çalışıyor (CONTROL › NEXUS 12 › Görev ve yetki matrisi; düzenlenebilir) |
| Görev kuyruğu, düzenli görevler (zamanlayıcı), ajanlar arası mesaj ve görev devri, onay mekanizması | Çalışıyor |
| Ajan bazında ve tüm sistemde acil durdurma | Çalışıyor |
| Ajan bazında model çağrısı sınırı ve maliyet defteri; günlük/aylık TL limiti | Çalışıyor |
| LARA tarayıcı sesli görüşme (mikrofon → konuşma tanıma → LARA araçları → Türkçe ses; söz kesme) | Çalışıyor; gerçek mikrofon ve gerçek model yanıtıyla **sınanmadı** (bu ortamda ağ/mikrofon yok) |
| LARA gerçek zamanlı ses (OpenAI Realtime/WebRTC) | Kodlandı; ücretli olduğu için kapalı, **gerçek API ile sınanmadı** |
| NOVA → LARA: içe aktarma, mükerrer engeli, iletişim uygunluğu, kurucu onaylı arama listesi, kalıcı ret listesi | Çalışıyor |
| Telefon: sağlayıcıdan bağımsız katman (benzetim / Netgsm+Vapi / Netgsm+ERNASA köprüsü) | Benzetim uçtan uca çalışıyor; Vapi ve köprü **gerçek hatla sınanmadı** |
| Demo randevusu oluşturma, satış temsilcisine yönlendirme, Sales Hub fırsatına not | Çalışıyor (benzetim aramasıyla) |
| Arama geçmişi, süre, sonuç, özet ve maliyet CONTROL'de | Çalışıyor |

Mevcut NOVA zamanlanmış görevleri ("NOVA Veri Havuzu Araştırması", "Nova Müşteri Araştırması") **değiştirilmedi**.
NEXUS, havuzun ürettiği JSON'u NEXUS › Aramalar › İçe aktar ile alır.

## 2. 12 ajan ve düzenli görevleri
| Ajan | Rol | Düzenli görev (TSİ) | Gerçek iş |
|---|---|---|---|
| LARA | Yönetici asistanı, telefon merkezi | Brifing 08:30, takip 09:45, arama kuyruğu 30 dk'da bir | Brifing, görev dağıtımı, aramalar |
| NOVA (eski Selin) | Müşteri kazanımı | Huni raporu 11:45, kuyruk önerisi 12:00 | Uygunluk denetimi, onaya sunma |
| Ada | Yapay zekâ | 07:30 | Sağlayıcı anahtar/kota/hata, fiyat tablosu yaşı |
| Aras | Otonom sistemler | 06:30 | 8 güvenlik senaryosu benzetimi (geçici DB) |
| Atlas | Ar-Ge | Pzt 09:00 | Kullanımdan kalkan model izleme |
| Defne | Kalite | Saatlik | Takılı görev, sonuçsuz görüşme, bekleyen demo |
| Deniz | Altyapı | Saatlik | DB gecikmesi, tablo boyutları, ortam değişkeni varlığı |
| Emre | Finans | 18:00 | Ajan bazında maliyet, limit uyarısı, ay sonu tahmini |
| Eylül | UI/UX | Çrş 10:00 | Erişilebilirlik taraması, aday deneyimi puanı |
| Kaan | Siber güvenlik | 07:00 + telefon ön denetimi | Anahtar uzunlukları, 2FA, ret listesi/denetim silinemezliği |
| Mert | Yazılım | 17:00 | Bulguları birleştirip mühendislik kaydı taslağı (GitHub onayla) |
| Zeynep | Strateji | Cum 16:00 | Sektör/il dağılımı, huni, odak sektör önerisi → NOVA |

## 3. Telefon altyapısı — Netgsm araştırması
Kaynak: Netgsm bilgi bankası ve sözleşmeleri (4 Aralık 2026'da okundu).
- Netgsm'in Vapi, Retell AI ve ElevenLabs için resmî entegrasyon rehberleri var. SIP sunucusu `sip.netgsm.com.tr`
  (185.88.7.189), port 5060; Netgsm panelinde SIP Trunk hedefi girilir, arayan prefix `0`, aranan prefix `+90`.
- ElevenLabs rehberine göre giden arama Netgsm SIP kullanıcı adı/şifresiyle yapılır; taşıma TCP, medya şifreleme kapalı.
- Netgsm düz ses hizmeti (santralsiz) **TLS, SRTP ve SIP REFER desteklemiyor**; görüşmeler 90 dakikayla sınırlı.
- 0850 ve 81 ilde coğrafi numara (0216 dahil) veriliyor; SIP Trunk düz ses hizmetine ek ücretsiz dahil.
- Ücret: standart tarife sabit ve GSM yönü 1,10 TL/dk (sözleşme özeti); paketler vergiler dahil 1.000 dk 500 TL,
  3.000 dk 1.027 TL, 5.000 dk 1.581 TL.
- Abonelik: şahıs işletmesi vergi levhasıyla, limited/anonim şirket imza sirküleri ve ticaret sicil belgesiyle açılır.
  Bireysel sözleşmenin 5.9 maddesi aboneliğin ticari amaçla kullanıldığının tespitinde sonradan ücretlendirme
  yapılabileceğini söylüyor → **ERNASA için kurumsal (veya şahıs işletmesi) abonelik önerilir**. Otomatik/yapay zekâ
  araması sözleşmelerde açıkça düzenlenmemiş; Netgsm'den yazılı teyit alınmalı.
- Kişisel GSM hattı (2.000 dk) yapay zekâ aramalarında kullanılmaz; yalnız kurucu → LARA araması ve isteğe bağlı
  cevapsız çağrı yönlendirmesi için (operatör teyidiyle).

### Sağlayıcı seçenekleri (dakika başına, KDV hariç tahmini)
| Seçenek | Ses/model | Aracı platform | Netgsm ile | Not |
|---|---|---|---|---|
| **A. Netgsm + ERNASA SIP köprüsü + OpenAI Realtime 2.1 mini** | ≈ $0,02–0,03/dk (ses token: $10 / $20 per 1M) | Yok | Asterisk üzerinden | En düşük maliyet; küçük bir sunucu gerekir; en çok bakım |
| B. Netgsm + Vapi (BYO SIP) | STT+LLM+TTS sağlayıcı fiyatıyla | $0,05/dk | Resmî rehber var | En hızlı kurulum; toplam ≈ $0,08–0,13/dk |
| C. Netgsm + ElevenLabs Agents | Dahil (LLM ayrı) | $0,08/dk | Resmî rehber var | Plan ücreti $0–990/ay |
| D. OpenAI GPT-Live doğrudan SIP | — | $0,05/dk + model | **Doğrudan olmaz** (TLS+SRTP şart) | Netgsm düz hizmetle uyumsuz |
| E. Gemini Live (3.8 Live) | ≈ $0,005 giriş / $0,018 çıkış dk | Yok | Köprü gerekir | Değerlendirildi; bu sürümde uygulanmadı |
Netgsm dakika ücreti (0,34–1,10 TL/dk) tüm seçeneklere eklenir. Önerim: **pilot için B (Vapi)**, hacim artınca **A**.

## 4. Ortam değişkenleri (değerleri kod/rapora yazılmaz)
| Değişken | Ne için |
|---|---|
| `ERNASA_NEXUS_SCHEDULER=1` | Ajan döngüsünü başlatır (ayrıca CONTROL'de "Sistemi başlat") |
| `ERNASA_NEXUS_HASH_KEY` (≥32) | Telefon numarası özetleri |
| `ERNASA_NEXUS_WEBHOOK_SECRET` (≥32) | Vapi webhook doğrulaması |
| `ERNASA_NEXUS_VAPI_API_KEY`, `ERNASA_NEXUS_VAPI_PHONE_NUMBER_ID`, `ERNASA_NEXUS_VAPI_API_BASE` | Seçenek B |
| `ERNASA_NEXUS_NETGSM_SIP_USERNAME/_PASSWORD` | Yalnız `python -m control.nexus.telephony provision-vapi` sırasında |
| `ERNASA_NEXUS_BRIDGE_URL`, `ERNASA_NEXUS_BRIDGE_SECRET` (≥32) | Seçenek A |
| `ERNASA_NEXUS_TICK_SECRET` (≥32) | Dış zamanlayıcı ile `/control/nexus/hook/tick` (isteğe bağlı) |
| `ERNASA_NEXUS_GITHUB_TOKEN`, `ERNASA_NEXUS_GITHUB_REPO` | Mert'in onaylı issue açması (isteğe bağlı) |
| `ERNASA_NEXUS_TRADE_NAME` | Aramalarda söylenen ticari unvan |

## 5. Gerçek telefona geçiş adımları (kurucu onayıyla)
1. Netgsm kurumsal sabit telefon aboneliği, 0850 veya 0216 numarası; operatörden yapay zekâ ile arama için yazılı teyit.
2. İYS kaydı ve KVKK yurt dışı aktarım (standart sözleşme + 5 iş günü içinde bildirim); hukuki kontrol.
3. Seçenek B: Vapi hesabı → ortam değişkenleri → `provision-vapi` → Netgsm panelinde SIP Trunk hedefi.
   Seçenek A: `telephony_bridge/README.md`.
4. CONTROL › NEXUS › Aramalar: kurucu telefonu + PIN, sağlayıcı seç, **KAAN ön denetimi**, kanalı aç.
5. Önce "LARA beni arasın" ile kendi numaranızda test; sonra politika onayı ve tek tek onaylı firmalar.

## 6. Gerçek test ve benzetim ayrımı
- **Benzetim:** telefon sağlayıcısı "Benzetim" iken yapılan aramalar CONTROL'de ayrı tabloda gösterilir; tahmini maliyetleri
  harcama defterine ve limitlere işlenmez. Aras'ın günlük güvenlik raporu "Benzetim" etiketlidir.
- **Gerçek test:** NEXUS › Modeller, maliyet ve limitler ekranındaki "Gemini ve Groq bağlantısını test et" ve "LARA'yı gerçek
  modelle sına" düğmeleri gerçek sağlayıcıya sentetik istek gönderir; sonuç "Gerçek test" etiketli rapor olur.
  NEXUS › LARA ile konuş › "Tarayıcı ses testi" kurucu cihazında mikrofon, Türkçe konuşma tanıma ve Türkçe sesi sınar ve kaydeder.

## 7. Canlıya geçiş sonrası doğrulama (sırasıyla)
1. CONTROL › NEXUS 12 açılıyor; 12 ajan kartı, görev tanımları ve çalışma zamanları görünüyor.
2. Modeller ekranı: Gemini/Groq anahtarı "tanımlı" → "bağlantıyı test et" → iki sağlayıcı BAŞARILI.
3. "LARA'yı gerçek modelle sına" → BAŞARILI (araç çağrısı ve yanıt süresi raporda).
4. LARA ile konuş → "Tarayıcı ses testi" (Chrome/Edge) → TAMAM; ardından mikrofonla kısa bir görüşme.
5. Telefon sağlayıcısı "Kapalı", gerçek zamanlı (ücretli) ses kapalı kalır. Sistem duraklatılmış başlar; ajan döngüsü için
   `ERNASA_NEXUS_SCHEDULER=1` + "Sistemi başlat".

## 8. Otomatik döngü için Render ayarları
- Döngü artık varsayılan olarak başlar; ek ortam değişkeni gerekmez. Kapatmak için `ERNASA_NEXUS_SCHEDULER=0`. Döngü her
  dakika çalışır, her döngüde veritabanına kalp atışı yazar; Genel bakış ve Canlı görev akışı "Otomatik döngü: çalışıyor" gösterir.
- Render'da birden çok örnek (instance) çalışıyorsa her biri döngü başlatır; görevler koşullu güncellemeyle sahiplenildiği ve
  düzenli görevler tekil anahtarla planlandığı için aynı görev iki kez çalışmaz.
- Ardından CONTROL'de "Sistemi başlat". Ajanlar planlı saatlerinde (TSİ) çalışır; aynı gün aynı görev ikinci kez planlanmaz.
- Sunucu yeniden başlarsa yarım kalan görevler 15 dakika sonra yeniden kuyruğa alınır (en çok 3 deneme); görev ve rapor
  kayıtları veritabanında kalıcıdır.
- Gemini/Groq için mevcut `GEMINI_API_KEY` ve `GROQ_API_KEY` kullanılır; Ollama yoktur. Ücretsiz kota dolarsa LARA Türkçe
  bildirir ve ücretli modele geçmez.

## 9. Canlı görev akışı ve hata teşhisi
- CONTROL › NEXUS 12 › Canlı görev akışı: her ajanın şu anki görevi, son görevi ve gerçek hata nedeni, sıradaki işi;
  görev başlangıç/bitişleri, ajanlar arası aktarımlar, raporlar ve onaylar. Kaynak yalnız veritabanı; 5 saniyede bir yenilenir.
- Düzenli görevlerin hiçbiri yapay zekâ modeli kullanmaz; model kotası dolsa da çalışır. Yalnız elle verilen serbest görevler
  ve LARA modele ihtiyaç duyar.
- Modeller ekranı her sağlayıcı için anahtar durumu, kullanılamama nedeni, bugünkü istek/hata/kota sayısı ve son hatayı gösterir.
  Bağlantı testi sonucu Render kayıtlarına `NEXUS_AI_TEST` satırı olarak da yazılır.
- OpenAI Realtime bağlantısı tarayıcıda reddedilirse sağlayıcının hata kodu (ör. `insufficient_quota`) Türkçe gösterilir,
  `NEXUS_CLIENT_ERROR` kaydı ve "Gerçek test" raporu oluşur; görüşme ücretsiz tarayıcı motoruyla sürer.

## 10. Ücretli kullanım kilidi ve maliyet kayıtları
- Varsayılan: **ücretli kullanım kilitli**. Günlük ve aylık ücretli limit 0 TL; OpenAI Realtime kapalı; ücretsiz kota (Gemini/Groq)
  bitince ücretli modele geçilmez. Daha önce kaydedilmiş limitler silinmez, kilit kalkana kadar uygulanmaz.
- Kilidi yalnız kurucu, Modeller ekranında "ÜCRETLİ KULLANIMI AÇ" onay metniyle kaldırabilir.
- Maliyet kayıtları üç türe ayrılır: **gerçek ücretli**, **tahmini** (süreden hesaplanan, sağlayıcıdan doğrulanmamış) ve
  **ücretsiz katman** (0 TL; ücretli olsaydı eşdeğeri yalnız bilgi amaçlı USD). Kayıtlar silinmez.
- OpenAI Realtime maliyeti yalnız ses kanalı gerçekten açık kaldığı süre için yazılır; bağlantı reddedilirse yazılmaz.
- Anahtar teşhisi: açılışta Render kayıtlarına `NEXUS_KEYS` satırı (yalnız değişken adı ve durumu; değer yazılmaz); model
  kullanılamadığında `NEXUS_LLM_UNAVAILABLE` satırı.

## 11. Bilinen sınırlar
- Gerçek telefon görüşmesi, gerçek Vapi/OpenAI Realtime/Netgsm bağlantısı yapılmadı.
- Tarayıcı motoru Chrome/Edge konuşma tanımasını kullanır (ses tarayıcı sağlayıcısında işlenir); kurucu kullanımına uygundur.
- KVKK metnindeki "SELİN" ifadeleri hukuki metin olduğu için değiştirilmedi (kurucu kararı gerekir).
