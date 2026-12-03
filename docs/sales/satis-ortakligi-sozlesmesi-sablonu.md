# ERNASA Satış Ortaklığı Sözleşmesi — Şablon (Sürüm 2026-12-03b; komisyon oranları EK-1 Sürüm 2 (28.11.2026) ve kurucu kuralı 03.12.2026; aylık başarı primi Ek-2; ticari bölümler ERNASA CONTROL'den üretilir)

> **Kullanım notu:** Bu şablon yalnızca bu tarihten sonra imzalanacak **yeni** satış ortaklığı sözleşmelerinde
> kullanılır. Mevcut imzalı sözleşmeler tek taraflı olarak değiştirilmez; değişiklik ancak tarafların yazılı
> mutabakatıyla yapılabilir. İmza öncesinde hukuk danışmanı tarafından incelenmelidir. Köşeli parantez içindeki
> alanlar doldurulmalıdır.

## 1. Taraflar

- **ERNASA:** [Unvan], [Adres], [Vergi dairesi / VKN] ("ERNASA")
- **Satış Ortağı:** [Ad soyad / unvan], [Adres], [T.C. kimlik no / VKN], [IBAN] ("Satış Ortağı")

## 2. Konu

Satış Ortağı'nın ERNASA ürünlerini (ERNASA HR FLOW, ERNASA Eğitim Platformu) ERNASA Sales Hub üzerinden
tanıtması, müşteri ve fırsat kaydetmesi, CONTROL onaylı teklifler için ödeme bağlantısı iletmesi ve bu faaliyet
karşılığında komisyon hak edişinin esasları.

## 3. Yetki sınırları

Satış Ortağı ERNASA adına sözleşme imzalayamaz, fiyat, indirim, IBAN, banka tahsilat onayı, abonelik
etkinleştirme veya komisyon oranı belirleyemez. Resmi fiyat ve indirim yalnız ERNASA CONTROL onayıyla oluşur.
Satış Ortağı yalnızca kendi müşteri kayıtlarına erişir ve kişisel verileri KVKK'ya uygun işler.

## 4. Komisyon esasları

<!-- CONTROL:BEGIN oranlar -->
4.1. **Matrah.** Komisyon matrahı, ERNASA merkezi fiyat kataloğundaki (sürüm 2026-12-02) USD komisyon matrahıdır. Ödeme kuruluşu ve banka maliyetleri ile KDV matraha dahil değildir. Yürürlükteki HR FLOW + ATS matrahları: Starter 99,99 USD; Growth 249,99 USD; Business 499,99 USD; Enterprise 999,99 USD.

4.2. **Oranlar.** Oranlar ve örnekler Ek-1'dedir. ERNASA CONTROL politikası:
- Yeni müşterinin ilk ürün aboneliği: ilk tahsil edilen dönem %25, sonraki uygun dönemler %5.
- Paket yükseltme ayı: eski ve yeni paketin komisyon matrahları arasındaki pozitif fark üzerinden %2 (bu ay ayrıca %5 ödenmez); sonraki uygun dönemler yeni paketin matrahı üzerinden %5.
- Temsilcinin kazandırdığı müşteriye satılan ikinci ürün: ilk abonelik dönemi dahil her uygun dönem %5.
- Yeniden abonelik: önceki abonelik gerçekten sona ermiş ve müşteri farklı bir takvim ayında (Türkiye saati) yeniden kazanılmışsa ilk tahsilat %25, sonraki dönemler %5. Aynı takvim ayında iptal ve yeniden abonelik yeni satış sayılmaz (%5); aktif aboneliğin uzatılması ve kesintisiz yenileme %5. Bu gerçek yeniden kazanım dışında aynı müşteriye ikinci kez %25 uygulanmaz.
- Temsilcinin kazandırmadığı mevcut müşteri: %0. Özel projelerde komisyon CONTROL tarafından belirlenir.
- Komisyon matrahı merkezi katalogdaki USD tutarıdır; ödeme kuruluşu ve banka maliyetleri ile KDV matraha dahil değildir. WhatsApp API modülleri komisyon dışıdır. Tahsilat doğrulanmadan hak ediş oluşmaz.
- Kısmi iadede komisyon ve başarı primi matrahı gerçek tahsilat tutarına göre düzeltilir; önceki kayıtlar silinmez.
- Aylık başarı primi normal komisyondan bağımsız ek kazançtır (kilitli tarife, yürürlük 01.01.2027); kuralları CONTROL › Başarı primi sekmesindedir. Eski 60 günlük kampanya kapalıdır.
- kısmi dönem, indirimli veya aynı ay içinde birden fazla yükseltme gibi tahsilatla uyumu belirsiz durumlarda
  hak ediş ERNASA incelemesi sonucunda belirlenir.
<!-- CONTROL:END oranlar -->

4.3. **USD hesaplama ve TL'ye sabitleme.** Komisyon USD olarak hesaplanır ve iki ondalık basamağa yuvarlanır
(yarım ve üzeri yukarı). TL hak ediş, müşterinin satış işleminde uygulanan TCMB USD döviz satış (gösterge) kuru
üzerinden, müşteri tahsilatı ERNASA tarafından doğrulandığında kesinleşir ve sabitlenir. Komisyon ödeme
günündeki kur kullanılmaz. Sonraki döviz kuru değişiklikleri kesinleşmiş TL hak ediş tutarını etkilemez; ERNASA
sonradan oluşan kur farkından sorumlu değildir.

*Örnek:* Starter, %25 → 25,00 USD. Satışta uygulanan kur 50,77 TL → kesinleşen hak ediş 1.269,25 TL. Ödeme
gününde kur 54 TL veya 48 TL olsa da ödenecek tutar 1.269,25 TL'dir.

4.3a. **Kısmi iade.** Kısmi iade halinde komisyon ve başarı primi matrahı gerçekten tahsil edilen tutara göre
orantılı düzeltilir; önceki finansal kayıtlar silinmez, ödenmiş tutardan geri alınacak kısım kayda geçirilir.
Abonelikler aylık ve peşindir; yenilenmeyen abonelik dönem sonunda sona erer, yalnız yenilememe nedeniyle
otomatik veya oransal iade yapılmaz; istisnai iadeler ERNASA (CONTROL) kararıyla yapılır, yasal iade hakları saklıdır.

4.3b. **Aylık başarı primi.** Satış Ortağı, normal komisyondan bağımsız olarak Ek-2'deki kilitli tarifeye göre aylık
başarı primi kazanır. Başarı primi 01.01.2027'de yürürlüğe girer, bitiş tarihi yoktur ve bu Sözleşme yürürlükte
olduğu sürece geçerlidir; geriye dönük prim oluşmaz. Prim, ay kapandıktan sonra ERNASA onayıyla kesinleşir;
kesinleşme tarihindeki TCMB USD döviz satış kuruyla TL'ye çevrilip sabitlenir ve takip eden ayın 1–15'i arasında
ödenir. Eski 60 günlük kampanya uygulanmaz.

4.4. **Hak edişin doğmaması.** Doğrulanmamış tahsilat, test ödemesi, iade veya iptal incelemesindeki tahsilat ve
kur bilgisi doğrulanamayan işlem için kesin hak ediş doğmaz. İade/iptal halinde ilgili hak ediş ERNASA kaydında
ters kayıtla kapatılır.

## 5. Ödeme

Kesinleşmiş hak edişler, tahsilatın doğrulandığı ayı takip eden ayın 1–15 günleri arasında, ERNASA CONTROL
onayıyla, Satış Ortağı'nın bildirdiği IBAN'a Türk lirası olarak ödenir. Yasal kesintiler ve belge (fatura /
serbest meslek makbuzu vb.) yükümlülükleri [doldurulacak] hükümlerine tabidir.

## 6. Kayıt ve itiraz

Hak ediş hesapları ERNASA Sales Hub'daki "Komisyonlarım" ekranında USD matrah, oran, USD komisyon, sabit kur, kur
tarihi ve kesinleşmiş TL tutarıyla gösterilir. Satış Ortağı ödeme döneminden önce yazılı olarak itiraz edebilir.

## 7. Sözleşme sonrası

Sözleşmenin sona ermesinden sonraki devam primi konusu ERNASA yönetimi tarafından henüz kesinleştirilmemiştir;
taraflar bu konuyu ayrıca yazılı olarak düzenler. [doldurulacak]

## 8. Süre, fesih, gizlilik, uyuşmazlık

[Süre] · [Fesih bildirimi] · [Gizlilik ve KVKK] · [Yetkili mahkeme / icra daireleri]

Tarih: [__/__/____]

ERNASA: ____________________  Satış Ortağı: ____________________


---

## Ek-1 — Komisyon tablosu ve hesaplama örnekleri (USD, satış kuruyla sabit TL)

<!-- CONTROL:BEGIN ek-1 -->
Satış fiyatlarına %8,99 ödeme maliyeti dahildir; KDV %20 ayrıca uygulanır. Komisyon matrahına ödeme maliyeti ve KDV dahil değildir.

| Paket | Pozisyon | Aylık CV | İK kullanıcısı | KDV hariç satış (USD) | KDV dahil (USD) | Komisyon matrahı (USD) | İlk dönem %25 | Sonraki dönem %5 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Starter | 1 | 10 | 1 | 108,98 | 130,78 | 99,99 | 25,00 | 5,00 |
| Growth | 2 | 100 | 3 | 272,46 | 326,95 | 249,99 | 62,50 | 12,50 |
| Business | 5 | 250 | 5 | 544,94 | 653,93 | 499,99 | 125,00 | 25,00 |
| Enterprise | 7 | 400 | 7 | 1.089,89 | 1.307,87 | 999,99 | 250,00 | 50,00 |

**Paket yükseltme (yükseltme ayı: eski ve yeni paketin komisyon matrahları arasındaki pozitif fark üzerinden %2 (bu ay ayrıca %5 ödenmez); sonraki dönemler yeni paket × %5):**

| Yükseltme | Yükseltme ayı · matrah farkı × %2 (USD) | Sonraki dönem (USD) |
|---|---:|---:|
| Starter → Growth | 3,00 | 12,50 |
| Starter → Business | 8,00 | 25,00 |
| Starter → Enterprise | 18,00 | 50,00 |
| Growth → Business | 5,00 | 25,00 |
| Growth → Enterprise | 15,00 | 50,00 |
| Business → Enterprise | 10,00 | 50,00 |

**Örnekler (satışta uygulanan kur 50,77 TL):**

| Durum | USD hesap | Kesinleşen TL |
|---|---|---:|
| Yeni müşteri, Starter, ilk ay | 99,99 × %25 = 25,00 | 1.269,25 |
| Aynı abonelik, sonraki ay | 99,99 × %5 = 5,00 | 253,85 |
| Starter → Growth yükseltme ayı (matrah farkı) | 150,00 × %2 = 3,00 | 152,31 |
| Yükseltmeden sonraki ay (Growth) | 249,99 × %5 = 12,50 | 634,63 |
| HR FLOW müşterisine ikinci ürün Eğitim Starter, ilk ay | 75,00 × %5 = 3,75 | 190,39 |
| İkinci ürün Eğitim Starter, sonraki ay | 75,00 × %5 = 3,75 | 190,39 |
| Aynı ay içinde iptal edip yeniden Starter | 99,99 × %5 = 5,00 | 253,85 |
| Aboneliği sona erdikten sonra farklı ayda yeniden Starter (ilk tahsilat) | 99,99 × %25 = 25,00 | 1.269,25 |
<!-- CONTROL:END ek-1 -->

USD komisyon iki ondalık basamağa yuvarlanır (yarım ve üzeri yukarı); TL karşılığı satıştaki TCMB USD döviz satış
kuru ile hesaplanıp kuruşa yuvarlanır. Ödeme günündeki kur değişikliği kesinleşen TL tutarını etkilemez.

## Ek-2 – Aylık başarı primi (kurucu onayları 03.12.2026, kilitli tarife, yürürlük 01.01.2027)

<!-- CONTROL:BEGIN ek-2 -->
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
<!-- CONTROL:END ek-2 -->
