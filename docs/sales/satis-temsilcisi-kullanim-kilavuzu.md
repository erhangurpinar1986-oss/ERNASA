# ERNASA Sales Hub — Satış Temsilcisi Kullanım Kılavuzu (2026-11-27)

## 1. Giriş ve yetki
- Sales Hub'a yalnız CONTROL tarafından etkinleştirilmiş temsilci hesabıyla `ernasa.com/control/sales` adresinden girilir.
  CONTROL (kurucu) oturumu ile Sales Hub oturumu ayrıdır.
- Temsilci yalnız kendi müşterilerini, tekliflerini, ödeme bağlantılarını ve komisyonlarını görür.
- Fiyat, indirim, IBAN, banka tahsilat onayı, abonelik etkinleştirme ve komisyon oranı CONTROL kurucusundadır.

## 2. Satış akışı
1. **Müşteriler:** Firmayı vergi numarası veya alan adıyla kaydedin. Aynı müşteri ikinci kez kaydedilemez; sahiplik
   talebi CONTROL incelemesine gider.
2. **Fırsatlar:** Türü doğru seçin — *Abonelik* (ilk ürün veya yeniden abonelik), *Paket yükseltmesi*, *Ek ürün/hizmet*
   (ayrı ürün aboneliği), *Özel proje*.
3. **Teklifler:** Taslağı CONTROL değerlendirmesine gönderin; resmi fiyat yalnız CONTROL onayıyla oluşur.
4. **Ödeme bağlantıları:** Onaylı teklif için bağlantı oluşturun (aynı dönem için tekrar basınca aynı bağlantı döner),
   kopyalayın, WhatsApp veya e-posta ile CONTROL'de kayıtlı firma yetkilisine gönderin, ödeme durumunu sorgulayın.
5. **Komisyonlarım:** Tahsilat doğrulanınca hak ediş oluşur.

## 3. Komisyon kuralları (USD bazlı)
<!-- CONTROL:BEGIN kurallar -->
- Yeni müşterinin ilk ürün aboneliği: ilk tahsil edilen dönem %25, sonraki uygun dönemler %5.
- Paket yükseltme ayı: eski ve yeni paketin komisyon matrahları arasındaki pozitif fark üzerinden %2 (bu ay ayrıca %5 ödenmez); sonraki uygun dönemler yeni paketin matrahı üzerinden %5.
- Temsilcinin kazandırdığı müşteriye satılan ikinci ürün: ilk abonelik dönemi dahil her uygun dönem %5.
- Yeniden abonelik: önceki abonelik gerçekten sona ermiş ve müşteri farklı bir takvim ayında (Türkiye saati) yeniden kazanılmışsa ilk tahsilat %25, sonraki dönemler %5. Aynı takvim ayında iptal ve yeniden abonelik yeni satış sayılmaz (%5); aktif aboneliğin uzatılması ve kesintisiz yenileme %5. Bu gerçek yeniden kazanım dışında aynı müşteriye ikinci kez %25 uygulanmaz.
- Temsilcinin kazandırmadığı mevcut müşteri: %0. Özel projelerde komisyon CONTROL tarafından belirlenir.
- Komisyon matrahı merkezi katalogdaki USD tutarıdır; ödeme kuruluşu ve banka maliyetleri ile KDV matraha dahil değildir. WhatsApp API modülleri komisyon dışıdır. Tahsilat doğrulanmadan hak ediş oluşmaz.
- Kısmi iadede komisyon ve başarı primi matrahı gerçek tahsilat tutarına göre düzeltilir; önceki kayıtlar silinmez.
- Aylık başarı primi normal komisyondan bağımsız ek kazançtır (kilitli tarife, yürürlük 01.01.2027); kuralları CONTROL › Başarı primi sekmesindedir. Eski 60 günlük kampanya kapalıdır.
- Komisyon USD olarak iki haneye yuvarlanır, TL hak ediş müşterinin satış işleminde uygulanan TCMB USD döviz satış
  kuruyla tahsilat doğrulandığında kesinleşir. Sonraki kur değişiklikleri tutarı değiştirmez.
- Ödeme: tahsilatı izleyen ayın 1–15'i arasında, TL olarak, CONTROL onayıyla.
- Belirsiz durumlar (indirimli/kısmi dönem, aynı ay içinde birden fazla yükseltme) CONTROL incelemesine alınır.
- Sona ermiş aboneliği farklı bir ayda yeniden kazandığınızda yeni fırsat ve teklif açın; eski fırsatın ödeme bağlantısıyla
  yapılan yeniden kazanım otomatik hak ediş oluşturmaz, CONTROL incelemesine gider.
<!-- CONTROL:END kurallar -->

## Aylık başarı primi (kurucu onayları 03.12.2026, kilitli tarife, yürürlük 01.01.2027)
<!-- CONTROL:BEGIN basari-primi -->
| Aylık uygun satış matrahı | Başarı primi |
|---|---:|
| 0,00 USD – 499,99 USD | 0,00 USD |
| 500,00 USD – 999,99 USD | 25,00 USD |
| 1.000,00 USD – 1.999,99 USD | 50,00 USD |
| 2.000,00 USD – 2.999,99 USD | 100,00 USD |
| 3.000,00 USD – 3.999,99 USD | 150,00 USD |
| 4.000,00 USD – 4.999,99 USD | 250,00 USD |
| 5.000,00 USD – 9.999,99 USD | 500,00 USD |
| 10.000,00 USD – 14.999,99 USD | 750,00 USD |
| 15.000,00 USD – 19.999,99 USD | 1.000,00 USD |
| 20.000,00 USD ve üzeri | 1.500,00 USD |

- Başarı primi kalıcı bir kazanç modelidir: bitiş tarihi yoktur, satış ortaklığı sözleşmesi yürürlükte olduğu sürece geçerlidir.
- Yürürlük tarihi 01.01.2027'dir; önceki dönemler için geriye dönük başarı primi oluşturulmaz.
- Normal komisyonlardan bağımsız ek kazançtır; normal komisyon kuralları değişmez.
- Her takvim ayında sıfırlanır (Türkiye saati); yalnız ulaşılan en yüksek kademe uygulanır, primler birikimli değildir.
- Matrah: ay içinde tahsil edilmiş ve iade edilmemiş uygun satışların USD komisyon matrahı (KDV, banka ve ödeme sağlayıcısı maliyetleri hariç; kısmi iadede gerçek tahsilata göre düzeltilir). Yenilemeler dahil değildir.
- Uygun satışlar: yeni müşterinin ilk aboneliği, önceki aboneliği gerçekten sona ermiş müşterinin farklı bir takvim ayında yeniden kazanılması, aynı müşteriye ikinci ürün satışı ve paket yükseltmesinde doğrulanmış, KDV hariç tahsil edilen fark. Aynı ay içinde iptal ve yeniden abonelik yeni satış sayılmaz.
- Özel projeler yalnız kurucu onayıyla başarı primi kapsamına alınır.
- Prim ay kapandıktan sonra CONTROL tarafından tahakkuk ettirilir; kesinleşme (CONTROL onayı) tarihindeki TCMB USD döviz satış kuruyla TL'ye çevrilir ve kur sabitlenir. Ödeme takip eden ayın 1–15'i arasında yapılır.
- Aynı ay için ikinci prim ödenmez; eski 60 günlük kampanya kapalıdır, aylık başarı primiyle mükerrer ödeme yapılmaz. Sözleşme süresince usulüne uygun kazanılmış hak edişler korunur.
- Örnek: Ocak 2027'de 650 USD uygun satış yapan temsilci 162,50 USD normal komisyon ve 25 USD başarı primi kazanır.
  Prim Şubat başında CONTROL onayıyla kesinleşir; onay günündeki TCMB USD döviz satış kuru (ör. 42,00) ile 1.050,00 TL
  olarak sabitlenir ve 1–15 Şubat arasında ödenir.
- Sales Hub'da ay içindeki prim **tahminidir**; yalnız CONTROL onayıyla kesinleşen prim kesinleşmiş kazanç olarak gösterilir.
- İade veya kısmi iade sonrası prim yeniden incelenir; fazla ödeme silinmez, sonraki aylara mahsup edilir.
<!-- CONTROL:END basari-primi -->

Tablolar ve örnekler: `docs/sales/satis-ortakligi-sozlesmesi-sablonu.md` Ek-1 ve Sales Hub › Satış kaynakları.
