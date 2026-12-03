"""ERNASA Akademi V9 · merkezi ticari kurallar, katalog, vaka soruları ve yeterlilik sınavı.

* Fiyatlar ve komisyon matrahları merkezi katalogdan (control/billing_catalog.py) okunur; Akademi
  metinleri ve hesaplayıcısı aynı kaynaktan üretilir. Katalogdaki "PRO" kodu adaylara "Enterprise"
  olarak gösterilir (katalog kodu ödeme eşleştirmesinde kullanıldığı için değiştirilmez).
* Komisyon kuralları kurucu talimatı (02.12.2026) ile tanımlıdır. CONTROL ödeme motorundaki
  (control/sales.py, 27.11.2026 politikası) farklılıklar `CATALOG_CONFLICTS` içinde raporlanır;
  bu modül ödeme hesaplamasını DEĞİŞTİRMEZ.
* Tekrarlayan genel sorular (22 + 7) ders içeriğine özgü vaka sorularıyla değiştirilmiştir.
"""
import hashlib
import json
from decimal import Decimal, ROUND_HALF_UP

from control.billing_catalog import EDUCATION, HR_FLOW

CONTENT_VERSION = 2
DISPLAY_NAMES = {"PRO": "Enterprise"}
CENT = Decimal("0.01")

RULES = (
    {"id": "new_first", "label": "Yeni müşteri · ilk uygun abonelik dönemi", "rate": 25},
    {"id": "new_next", "label": "Yeni müşteri · devam eden uygun dönemler", "rate": 5},
    {"id": "upgrade_month", "label": "Paket yükseltme ayı", "rate": 0},
    {"id": "upgrade_next", "label": "Yükseltme sonrası uygun dönemler (yeni paket matrahı)", "rate": 5},
    {"id": "second_first", "label": "İkinci ürün · ilk abonelik dönemi", "rate": 0},
    {"id": "second_next", "label": "İkinci ürün · sonraki uygun dönemler", "rate": 5},
    {"id": "resubscribe_rewon", "label": "Yeniden abonelik · önceki abonelik sona ermiş, farklı takvim ayında yeniden kazanım (ilk tahsilat)", "rate": 25},
    {"id": "resubscribe_same_month", "label": "Aynı takvim ayında iptal ve yeniden abonelik / aktif aboneliğin uzatılması", "rate": 5},
    {"id": "whatsapp", "label": "WhatsApp API modülleri", "rate": None},
    {"id": "project", "label": "Tek seferlik özel proje", "rate": None},
)
RULE_TEXT = ("Yeni müşteri: ilk uygun abonelik dönemi %25, devam eden uygun dönemler %5 · Paket yükseltme ayı %0, "
             "sonraki uygun dönemler yeni paket üzerinden %5 · İkinci ürün: ilk abonelik dönemi %0, sonraki uygun "
             "dönemler %5 · Gerçekten sona ermiş aboneliğin farklı takvim ayında yeniden kazanılması: ilk tahsilat %25, sonrası %5; "
             "aynı ay içinde iptal-yeniden abonelik %5 · WhatsApp API modülleri komisyon dışıdır · "
             "Tahsilat doğrulanmadan hak ediş oluşmaz.")
# Merkezi katalog / onaylı ödeme motoru ile Akademi kuralları arasındaki çelişkiler (raporlanır, otomatik düzeltilmez).
CATALOG_CONFLICTS = (
    "CONTROL ödeme motoru (control/sales.py, politika 27.11.2026) paket yükseltme ayında matrah farkının %2'sini "
    "hesaplıyor; Akademi kuralı %0.",
    "CONTROL ödeme motoru ayrı (ikinci) ürün aboneliğinde ilk dönemden itibaren %5 hesaplıyor; Akademi kuralı ilk "
    "dönem %0, sonraki dönemler %5.",
    "Merkezi katalogda (control/billing_catalog.py) ve CONTROL teklif metninde paket kodu hâlâ 'PRO'; Akademi "
    "adaylara 'Enterprise' gösteriyor. Katalog kodu ödeme eşleştirmesinde anahtar olduğu için değiştirilmedi.",
    "control/commission_report.py içindeki politika metni (%2 yükseltme, ayrı ürün %5) Akademi kurallarıyla çelişiyor.",
)


def money(value):
    return f"{Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def name(code):
    return DISPLAY_NAMES.get(code, code)


def catalog():
    """Adaya sunulan katalog: ad, aylık liste fiyatı ve komisyon matrahı (USD)."""
    return {
        "hr_flow": [{"code": p.name, "name": name(p.name), "monthly_usd": str(p.monthly_usd),
                     "basis_usd": str(p.commission_usd), "capacity": p.capacity} for p in HR_FLOW],
        "education": [{"code": p.name, "name": name(p.name), "monthly_usd": str(p.monthly_usd),
                       "basis_usd": str(p.monthly_usd), "capacity": p.capacity} for p in EDUCATION],
        "rules": [dict(r) for r in RULES], "rule_text": RULE_TEXT, "display_names": DISPLAY_NAMES,
        "faq": faq_entries(),
    }


def faq_entries():
    """İK Müdürü soru bankasındaki ticari sorular; merkezi katalog ve kurallardan üretilir."""
    s, g, p = (_basis(c) for c in ("Starter", "Growth", "PRO"))
    edu = _basis("Starter", "education")
    return [
        ["Yeni müşteri aboneliği için komisyon?",
         f"Yeni müşterinin ilk uygun abonelik döneminde USD komisyon matrahı üzerinden %25 (ör. Starter {money(s)} × %25 = "
         f"{money(pct(s, 25))} USD), devam eden uygun dönemlerde %5 ({money(pct(s, 5))} USD). TL hak ediş satıştaki TCMB "
         "kuruyla sabitlenir; gerçek yeniden kazanım (önceki abonelik sona ermiş, farklı takvim ayı) dışında aynı müşteriye "
         "ikinci kez %25 uygulanmaz."],
        ["Mevcut müşteriyi üst pakete çıkarınca komisyon?",
         f"Paket yükseltme ayında komisyon %0’dır. Sonraki uygun dönemlerde yeni paketin matrahı üzerinden %5 uygulanır "
         f"(ör. Starter → Enterprise: yükseltme ayı 0,00 USD, sonraki dönem {money(pct(p, 5))} USD)."],
        ["Mevcut müşteriye ikinci bir ürün satıldığında komisyon?",
         f"İkinci ürünün ilk abonelik döneminde komisyon %0, sonraki uygun dönemlerde %5’tir (ör. Eğitim Platformu Starter "
         f"{money(edu)} USD: ilk dönem 0,00 USD, sonra {money(pct(edu, 5))} USD). İlk ürünün %5 devam komisyonu ayrıca sürer."],
        ["Aylık başarı primi nasıl hesaplanır?", success_bonus_text()],
        ["WhatsApp API modülleri komisyona dahil mi?",
         "Hayır. WhatsApp API modülleri hiçbir dönemde komisyon matrahına girmez."],
        ["Enterprise paketi nedir?",
         f"Katalogdaki en kapsamlı HR FLOW paketidir (komisyon matrahı {money(p)} USD/ay). Fiyat ve kapsam her teklifte "
         "güncel onaylı katalogdan doğrulanır."],
    ]


def success_bonus_text():
    """Aylık başarı primi — tek kaynak CONTROL (control/success_bonus.py)."""
    from control import success_bonus as sb
    tiers = " · ".join(f"{money(floor)} USD → {money(bonus)} USD" for floor, bonus in sb.TIERS[1:])
    return ("Normal komisyondan bağımsız ek kazançtır; 01.01.2027'de yürürlüğe girer, bitiş tarihi yoktur ve geriye dönük "
            "prim oluşmaz. Her takvim ayında (Türkiye saati) sıfırlanır; yalnız ulaşılan en yüksek kademe ödenir. Matrah: "
            "tahsil edilmiş ve iade edilmemiş yeni müşteri, gerçek yeniden kazanım, ikinci ürün ve doğrulanmış yükseltme farkı "
            "(KDV hariç USD; yenilemeler hariç; özel projeler yalnız kurucu onayıyla). Kademeler: " + tiers + ". Prim CONTROL "
            "onayıyla kesinleşir, o günkü TCMB USD döviz satış kuruyla TL'ye sabitlenir ve takip eden ayın 1–15'i arasında "
            "ödenir. Eski 60 günlük kampanya kapalıdır.")


def _basis(code, product="hr_flow"):
    plans = HR_FLOW if product == "hr_flow" else EDUCATION
    plan = next(p for p in plans if p.name == code)
    return plan.commission_usd if product == "hr_flow" else plan.monthly_usd


def pct(basis, rate):
    return (Decimal(basis) * Decimal(rate) / 100).quantize(CENT, rounding=ROUND_HALF_UP)


def _q(prompt, answers, right, why):
    return {"prompt": prompt, "answers": list(answers), "right": right, "why": why}


def _commission_lessons():
    s, g, b, p = (_basis(c) for c in ("Starter", "Growth", "Business", "PRO"))
    edu = _basis("Starter", "education")
    bases = " · ".join(f"{name(pl.name)} {money(pl.commission_usd)}" for pl in HR_FLOW)
    return {
        "komisyon-ilk": {
            "title": "Yeni müşteri ilk uygun abonelik dönemi: %25 (USD)",
            "summary": "Yeni müşterinin ilk uygun abonelik döneminde %25; devam eden uygun dönemlerde %5.",
            "learn": [
                "Temsilcinin kazandırdığı yeni müşterinin ilk uygun abonelik döneminde komisyon %25’tir; aynı aboneliğin "
                "devam eden uygun dönemlerinde %5 uygulanır. Matrah, merkezi katalogdaki USD komisyon matrahıdır "
                f"(KDV ve ödeme sistemi maliyeti hariç): {bases} USD.",
                f"Örnek: Starter ilk dönem {money(s)} × %25 = {money(pct(s, 25))} USD; ikinci dönem {money(s)} × %5 = "
                f"{money(pct(s, 5))} USD. TL tutarı satıştaki TCMB kuruyla sabitlenir; ödeme gününün kuru kullanılmaz.",
                "Aynı müşteriye ikinci kez %25 uygulanmaz: yeni kayıt, yeni fırsat veya yeni abonelik numarası geçmişi "
                "sıfırlamaz. WhatsApp API modülleri komisyon dışıdır; tahsilat doğrulanmadan hak ediş oluşmaz.",
            ],
            "steps": ["Müşterinin yeni olduğunu doğrula", "Tahsilatı doğrula", "USD matrah × %25 (ilk dönem) hesapla"],
            "scenario": "Örnek görüşmede: yeni müşterinin ilk uygun dönemi %25, devam eden dönemler %5. Aday müşteri sorusuna olgusal ve açık yanıt verir.",
            "questions": [
                _q("Growth paketiyle başlayan yeni müşterinin ilk uygun dönem komisyonu nedir?",
                   (f"{money(pct(g, 5))} USD", f"{money(pct(g, 25))} USD", f"{money(pct(g, 2))} USD"), 1,
                   f"Yeni müşterinin ilk uygun dönemi %25: {money(g)} × %25 = {money(pct(g, 25))} USD."),
                _q("Aynı Growth aboneliğinin ikinci uygun dönemi tahsil edildi. Komisyon nedir?",
                   (f"{money(pct(g, 25))} USD", "Komisyon yok", f"{money(pct(g, 5))} USD"), 2,
                   f"Devam eden uygun dönemler %5: {money(g)} × %5 = {money(pct(g, 5))} USD."),
                _q("Müşteri ilk dönemde yalnızca WhatsApp API modülü satın aldı. Komisyon nasıl hesaplanır?",
                   ("WhatsApp API modülleri komisyon dışıdır", "%25 uygulanır", "%5 uygulanır"), 0,
                   "WhatsApp API modülleri hiçbir dönemde komisyon matrahına girmez."),
            ],
        },
        "komisyon-devam": {
            "title": "Devam eden dönemler, ikinci ürün ve yeniden abonelik",
            "summary": "Devam eden uygun dönemler %5 · ikinci ürünün ilk dönemi %0, sonrası %5 · yeniden abonelik: "
                       "farklı ayda gerçek yeniden kazanım %25, aynı ay içinde %5.",
            "learn": [
                f"Aynı aboneliğin devam eden uygun dönemlerinde komisyon %5’tir. Örnek: Starter {money(s)} × %5 = "
                f"{money(pct(s, 5))} USD.",
                "Temsilcinin kazandırdığı müşteriye sonradan satılan ikinci ürünün ilk abonelik döneminde komisyon %0, "
                f"sonraki uygun dönemlerinde %5’tir. Örnek: HR FLOW kullanan müşteri Eğitim Platformu Starter ({money(edu)} USD) "
                f"alırsa ilk dönem 0,00 USD, ikinci dönemden itibaren {money(pct(edu, 5))} USD; HR FLOW’un %5 devam komisyonu ayrıca sürer.",
                "Yeniden abonelik: önceki abonelik gerçekten sona ermiş ve müşteri farklı bir takvim ayında (Türkiye saati) "
                f"yeniden kazanılmışsa ilk tahsilatta %25 (Starter {money(pct(s, 25))} USD), sonraki dönemlerde %5 uygulanır. "
                "Aynı takvim ayında iptal edilip yeniden başlatılan abonelik yeni satış sayılmaz: %5, ikinci %25 ve başarı primi "
                "hakkı yoktur. Aktif aboneliğin uzatılması yeniden abonelik değildir. WhatsApp API modülleri komisyon dışıdır.",
            ],
            "steps": ["İşlem türünü belirle (devam, ikinci ürün, yeniden abonelik)", "Dönemi ve tahsilatı doğrula",
                      "Kurala göre %0, %5 veya (gerçek yeniden kazanımda) %25 uygula"],
            "scenario": "Örnek görüşmede: devam eden dönem, ikinci ürün ve yeniden abonelik ayrımı. Aday müşteri sorusuna olgusal ve açık yanıt verir.",
            "questions": [
                _q("Starter aboneliği 5 Nisan’da sona erdi; müşteri 3 Haziran’da yeniden kazanıldı. İlk tahsilatın komisyonu nedir?",
                   (f"%5 · {money(pct(s, 5))} USD", f"%25 · {money(pct(s, 25))} USD", "%0"), 1,
                   "Önceki abonelik gerçekten sona ermiş ve müşteri farklı bir takvim ayında yeniden kazanılmış: ilk tahsilat %25, sonrası %5. "
                   "Aynı ay içinde (ör. 20 Nisan) yeniden abonelik olsaydı yeni satış sayılmaz, %5 uygulanırdı."),
                _q("HR FLOW müşterisine ikinci ürün olarak Eğitim Platformu Starter satıldı. İlk abonelik döneminin komisyonu nedir?",
                   (f"{money(pct(edu, 5))} USD (%5)", "0,00 USD (%0)", f"{money(pct(edu, 25))} USD (%25)"), 1,
                   "İkinci ürünün ilk abonelik döneminde komisyon %0’dır; %5 sonraki uygun dönemlerde başlar."),
                _q("Aynı ikinci ürünün üçüncü uygun dönemi tahsil edildi. Komisyon nedir?",
                   (f"{money(pct(edu, 5))} USD", "0,00 USD", f"{money(pct(edu, 25))} USD"), 0,
                   f"İkinci ürünün sonraki uygun dönemleri %5: {money(edu)} × %5 = {money(pct(edu, 5))} USD."),
            ],
        },
        "komisyon-sifir": {
            "title": "Paket yükseltme: yükseltme ayı %0, sonra %5",
            "summary": "Yükseltme ayında komisyon yok; sonraki uygun dönemlerde yeni paket matrahı × %5.",
            "learn": [
                "Paket yükseltme ayında komisyon %0’dır; ne fark ne de yeni paket tutarı üzerinden hak ediş oluşur. "
                "Yükseltmeden sonraki uygun dönemlerde yeni paketin USD komisyon matrahı üzerinden %5 uygulanır.",
                f"Örnekler: Starter → Growth: yükseltme ayı 0,00 USD, sonraki dönem {money(pct(g, 5))} USD · Starter → "
                f"Enterprise: yükseltme ayı 0,00 USD, sonraki dönem {money(pct(p, 5))} USD · Growth → Business: sonraki dönem "
                f"{money(pct(b, 5))} USD.",
                "İndirimli/kısmi dönem, aynı ay içinde birden fazla yükseltme veya önceki paketin belirlenemediği durumlar "
                "CONTROL incelemesine alınır. Tek seferlik özel projede otomatik komisyon yoktur.",
            ],
            "steps": ["Yükseltme ayını belirle", "Yükseltme ayında komisyon olmadığını kaydet",
                      "Sonraki uygun dönemlerde yeni matrah × %5 hesapla"],
            "scenario": "Örnek görüşmede: yükseltme ayı %0, sonraki uygun dönemler yeni paket üzerinden %5. Aday müşteri sorusuna olgusal ve açık yanıt verir.",
            "questions": [
                _q("Starter’dan Enterprise’a yükselten müşterinin yükseltme ayı komisyonu nedir?",
                   ("0,00 USD (%0)", f"{money(pct(p - s, 5))} USD (fark × %5)", f"{money(pct(p, 5))} USD (%5)"), 0,
                   "Paket yükseltme ayında komisyon %0’dır."),
                _q("Aynı müşterinin yükseltmeden sonraki ilk uygun dönemi tahsil edildi. Komisyon nedir?",
                   (f"{money(pct(p, 25))} USD", f"{money(pct(p, 5))} USD", "0,00 USD"), 1,
                   f"Yükseltme sonrası uygun dönemler yeni paket matrahı × %5: {money(p)} × %5 = {money(pct(p, 5))} USD."),
                _q("Aynı ay içinde iki kez paket yükseltildi. Temsilci ne yapmalı?",
                   ("Her yükseltme için %5 hesaplamalı", "Daha yüksek paketi esas alıp %25 uygulamalı",
                    "CONTROL incelemesine bırakmalı"), 2,
                   "Aynı ayda birden fazla yükseltme belirsiz bir durumdur; CONTROL incelemesine alınır."),
            ],
        },
    }


def _case_questions():
    """Tekrarlayan genel soruların yerine derse özgü vaka soruları: {ders: {soru_sırası: soru}}."""
    return {
        "kurulus": {1: _q("Müşteri ‘Excel’de adaylar kayboluyor, dönüşler gecikiyor’ diyor. İlk adım ne olmalı?",
                          ("Hemen en pahalı paketi önermek", "Sorunu ve mevcut iş akışını netleştiren sorular sormak",
                           "Gelecek Ar-Ge projelerini satışın parçası yapmak"), 1,
                          "Önce müşterinin problemi ölçülebilir hâle getirilir; çözüm buna göre eşleştirilir.")},
        "degerler": {1: _q("Müşteri ‘Raporunuz bizim için adayı kesin eler mi?’ diye soruyor. Hangi yanıt değerlere uygundur?",
                           ("Evet, AI kararı nihaidir", "Rapor karar desteğidir; açıklanabilir kanıt sunar, kararı yetkili İK verir",
                            "Hukuki sorumluluk tamamen ERNASA’dadır"), 1,
                           "Açıklanabilirlik ve insan gözetimi değerleri gereği nihai karar insandadır.")},
        "2036": {1: _q("Müşteri ERNASA NEXUS ajanlarını sözleşmeye eklemek istiyor. Doğru yaklaşım hangisi?",
                       ("Yol haritası olduğunu, doğrulanmış ürün kapsamından ayrı anlatıldığını söylemek",
                        "Gelecek yıl teslim edileceğini taahhüt etmek", "Ücretsiz deneme sözü vermek"), 0,
                       "2036 projeleri uzun vadeli yol haritasıdır; satılabilir ürün gibi sunulmaz.")},
        "workflow": {1: _q("İK müdürü güne başladı; 12 yeni başvuru var. Hangi sıra doğrudur?",
                           ("Raporları okumadan karar e-postası göndermek",
                            "Önce mülakat daveti, sonra pozisyon bağlama",
                            "Belge okunabilirliği ve mükerrerliği kontrol edip adayı doğru pozisyona bağlamak"), 2,
                           "Başvuru kaydında belge ve mükerrerlik kontrolü, ardından doğru pozisyon bağlantısı gelir.")},
        "uygulama-hatalar": {
            1: _q("Müşteri ‘Aynı aday ikinci kez başvurursa ne olur?’ diye soruyor. Doğru teknik yanıt hangisi?",
                  ("Başvuru ve belge tekilleştirme kuralları, firma ayrımıyla birlikte kontrol edilir",
                   "Sistem ikinci başvuruyu otomatik reddeder", "Tüm firmalar aynı aday havuzunu görür"), 0,
                  "Tekilleştirme kuralları uygulanır; firmaların verileri birbirinden ayrıdır."),
            2: _q("Müşteri ‘300 CV’yi 5 dakikada işler misiniz?’ diye soruyor; bu hız test edilmedi. Ne yapılmalı?",
                  ("‘Evet, garanti ederiz’ demek", "Rakiplerin daha yavaş olduğunu söylemek",
                   "Dosya, OCR ve kapasite koşullarıyla bir test planı önermek"), 2,
                  "Test edilmemiş performans taahhüt edilmez; ölçülebilir test planı önerilir."),
        },
        "satis-hesap": {1: _q("Eğitimini yeni tamamlayan aday gerçek müşteri kaydı oluşturmak istiyor. Ne gerekir?",
                              ("Akademi hesabıyla doğrudan giriş yapması", "CONTROL üzerinden rol bazlı aktif temsilci hesabı açılması",
                               "Başka bir temsilcinin parolasını kullanması"), 1,
                              "Gerçek satış paneli yalnız CONTROL’ün tanımladığı rol bazlı hesapla açılır.")},
        "musteri-kaydi": {1: _q("Görüşmede müşteri, adaylarının sağlık bilgilerini de CRM’e yazmanızı istiyor. Doğru davranış?",
                                ("Gerekli olmayan kişisel veriyi toplamamak ve yalnız iş ihtiyacını kaydetmek",
                                 "Her bilgiyi kayda geçirmek", "Bilgiyi kişisel telefonunda saklamak"), 0,
                                "KVKK gereği yalnızca işin gerektirdiği veri kaydedilir.")},
        "abonelik": {1: _q("Teklif CONTROL’de onaylandı ama müşteri henüz ödemedi. Satış panelinde durum nasıl izlenir?",
                           ("Aktif abonelik olarak", "Kazanıldı ve tahsil edildi olarak",
                            "Onaylı teklif; tahsilat ve aktivasyon ayrı bekleyen adımlar olarak"), 2,
                           "Onay, kabul, tahsilat ve aktivasyon ayrı durumlardır; onay ödeme demek değildir.")},
        "teklif-talep": {
            1: _q("Müşteri standart pakete ek olarak mobil uygulama istiyor. Temsilci ne yapmalı?",
                  ("‘Özel Proje ve Teklif Talebi’ formuyla kapsamı, hedefi ve takvimi CONTROL’e iletmek",
                   "Kendi tahminiyle fiyat ve teslim tarihi vermek", "Talebi reddetmek"), 0,
                  "Özel projeler formla CONTROL değerlendirmesine sunulur; temsilci tek başına fiyat vermez."),
            2: _q("Talep formunda hangi bilgi eksik olursa değerlendirme gecikir?",
                  ("Temsilcinin hobi bilgisi", "Kapsam ve hedef sonuç", "Rakip firmanın iç belgeleri"), 1,
                  "Kapsam ve hedef sonuç teknik/ticari değerlendirmenin temelidir."),
        },
        "control-teklif": {1: _q("CONTROL bir teklifi gerekçesiyle reddetti. Temsilci müşteriye ne söylemeli?",
                                 ("Teklifin onaylandığını", "Kendi yetkisiyle indirim yapabileceğini",
                                  "Talebin bu haliyle onaylanmadığını ve gerekirse revize edilerek yeniden sunulabileceğini"), 2,
                                 "Temsilci yönetim kararını dürüstçe aktarır; yetkisi dışında taahhüt vermez.")},
        "onayli-teklif": {
            1: _q("Müşteri onaylı teklifi kabul etti. İşin üretime alınmasından önce ne kontrol edilir?",
                  ("Sözleşme ve tahsilat koşulları", "Yalnızca sözlü onay", "Rakip teklifleri"), 0,
                  "Kabulden sonra sözleşme ve tahsilat kontrolleri tamamlanmadan üretim başlamaz."),
            2: _q("Müşteri onaylı teklifte teslim tarihini bir ay öne çekmek istiyor. Doğru adım?",
                  ("Hemen kabul etmek", "Değişikliği yazılı olarak yeniden yönetim onayına sunmak", "Teklifi iptal etmek"), 1,
                  "Onaylı teklifteki her değişiklik yeniden yönetim onayına sunulur."),
        },
        "komisyon-tahsil": {
            1: _q("Kasım ayında tahsil edilen ilk dönemin hak edişi ne zaman ve hangi kurla ödenir?",
                  ("Kasım’da ödeme günündeki kurla", "Aralık 1–15 arasında, satıştaki TCMB kuruyla sabitlenmiş TL olarak",
                   "Müşteri istediğinde"), 1,
                  "Hak ediş tahsilatı izleyen ayın 1–15’inde, satıştaki kurla sabitlenmiş TL olarak ödenir."),
            2: _q("Müşteri ödemesi ters ibraz (chargeback) edildi. Hak edişe ne olur?",
                  ("Değişmez", "İki katına çıkar", "Kayıt CONTROL incelemesine alınır; doğrulanmış tahsilat yoksa hak ediş oluşmaz"), 2,
                  "Hak edişin temeli doğrulanmış tahsilattır; iade/ters ibraz CONTROL incelemesine gider."),
        },
        "satis-panel-rapor": {1: _q("Temsilci komisyon raporunda başka bir temsilcinin müşterisini görüyor. Ne yapmalı?",
                                    ("Yetki hatası olarak CONTROL’e bildirmek ve veriyi kullanmamak",
                                     "Müşteriyi kendi listesine almak", "Raporu ekip grubunda paylaşmak"), 0,
                                    "Yetki dışı veri görüntülenmemelidir; durum hemen bildirilir.")},
        "rol-oyun": {1: _q("Lojistik firmasının İK müdürü demo sonunda ‘Pilot yapabilir miyiz?’ dedi. En doğru sonraki adım?",
                           ("Pilot sonucunu garanti etmek", "Pilot kapsamını, başarı ölçütlerini ve teknik/güvenlik incelemesini yazılı netleştirmek",
                            "Fiyatı hemen düşürmek"), 1,
                           "Sonraki adım ölçülebilir pilot kapsamı ve doğrulamalarla yazılı hale getirilir.")},
        "itiraz-guvenlik": {1: _q("Müşteri ‘Verilerimiz yurtdışına aktarılıyor mu, KVKK’ya %100 uygun musunuz?’ diye soruyor.",
                                  ("‘Kesinlikle %100 uygunuz’ demek", "Konuyu yazılı teknik/hukuki incelemeye taşımak",
                                   "Soruyu geçiştirmek"), 1,
                                  "Yüksek riskli hukuki sorular yazılı incelemeye taşınır; temsilci kesin hüküm vermez.")},
        "fiyat-deger": {1: _q("CFO ‘Bu fiyat bize pahalı’ diyor. Değer temelli ilk yanıt hangisi?",
                              ("Aday hacmi, işe alım süresi ve mevcut maliyetleri ölçerek karşılaştırma önermek",
                               "Rakibin güvenlik açığı olduğunu söylemek", "Onaysız indirim vermek"), 0,
                              "Fiyat itirazında ölçülebilir değer ve doğrulanmış karşılaştırma sunulur.")},
        "satis-kapat": {1: _q("Müşteri telefonda ‘Anlaştık’ dedi ama teklif henüz kabul edilmedi. Panelde durum?",
                              ("Kazanıldı", "İptal", "Teklif aşamasında; yazılı kabul ve ticari koşullar beklenir"), 2,
                              "Sözlü olumlu ifade ‘kazanıldı’ demek değildir; yazılı kabul gerekir.")},
        "prova-multi": {1: _q("Aynı toplantıda CFO maliyeti, BT müdürü SLA’yı soruyor. Doğru yaklaşım?",
                              ("Her paydaşın sorusunu kendi kriteriyle yanıtlamak; test edilmemiş SLA taahhüdü vermemek",
                               "Herkese aynı genel sunumu tekrarlamak", "SLA’yı sözlü olarak garanti etmek"), 0,
                              "Çok paydaşlı satışta her karar vericinin kriteri ayrı ele alınır; doğrulanmamış taahhüt verilmez.")},
        "prova-son": {1: _q("Aday kameraya çıkmak istemiyor. Final sunumu nasıl değerlendirilir?",
                            ("Aday değerlendirme dışı bırakılır", "Eşdeğer sesli veya yazılı sunumla aynı ölçütlerle değerlendirilir",
                             "Yalnızca görünüşü puanlanır"), 1,
                            "Kamera zorunlu değildir; eşdeğer alternatif aynı içerik ölçütleriyle değerlendirilir.")},
    }


# Yeterlilik sınavı: beş yetkinlik alanı, alan başına 4 vaka sorusu (tek deneme).
EXAM_AREAS = (("urun", "Ürün bilgisi"), ("uygulama", "Uygulama"), ("ticari", "Ticari kurallar"),
              ("iletisim", "Müşteri iletişimi"), ("sunum", "Satış sunumu"))
EXAM_PASS_OVERALL = 70
EXAM_PASS_AREA = 50


def exam_questions():
    s, g, p = (_basis(c) for c in ("Starter", "Growth", "PRO"))
    edu = _basis("Growth", "education")
    q = _q
    bank = {
        "urun": [
            q("ERNASA İK’da yapay zekâ mülakat raporunun rolü nedir?", ("Adayı otomatik işe almak", "İK’ya kanıta dayalı karar desteği sunmak", "Adayın kişiliğini teşhis etmek"), 1, "Rapor karar desteğidir; nihai karar insandadır."),
            q("Mülakat bağlantısı hangi süre kuralıyla çalışır?", ("Seçilen saatten itibaren 8 saat erişime açık", "Süresiz açık", "Yalnız 15 dakika"), 0, "Bağlantı, seçilen saatten itibaren 8 saat kullanılabilir."),
            q("Firma A’nın İK personeli Firma B’nin adaylarını görebilir mi?", ("Evet, aynı sistemde oldukları için", "Yalnızca CV’lerini", "Hayır; firma kimliği ve rol bazlı yetkiyle ayrılır"), 2, "Firma verileri birbirinden ayrıdır."),
            q("ERNASA NÜVE için hangisi doğrudur?", ("Klinik onaylı üründür", "Araştırma hayalidir; satılabilir ürün değildir", "HR FLOW paketine dahildir"), 1, "NÜVE doğrulanmış ürün değildir."),
        ],
        "uygulama": [
            q("OCR ile okunamayan bir CV geldiğinde doğru işlem hangisi?", ("Adayı otomatik reddetmek", "CV’yi silmek", "Okunamadığını belirtip adaydan okunabilir belge istemek veya İK incelemesine almak"), 2, "Okunamayan belge otomatik ret sebebi değildir."),
            q("Aday randevusunu iptal etti ama adaylıktan çekilmedi. İK ne görür?", ("Aday çekildi", "Aday randevuyu iptal etti; başvuru açık", "Mülakata katılmadı"), 1, "Randevu iptali ile adaylıktan çekilme ayrı durumlardır."),
            q("Mülakat saatinden 3 saat sonra aday henüz bağlanmadı. Durum nedir?", ("8 saatlik süre dolmadığı için katılmadı sayılmaz", "Katılmadı olarak işaretlenir", "Bağlantı silinir"), 0, "Katılmadı ancak 8 saatlik süre dolunca gösterilir."),
            q("Eğitim atamasında aday raporunun gelişim alanları nasıl kullanılır?", ("Adayı elemek için", "Uygun dersleri önermek; atamayı İK onaylar", "Maaş belirlemek için"), 1, "Gelişim alanları ders önerisine dönüşür; İK onaylar."),
        ],
        "ticari": [
            q("Yeni müşteri Starter ile başladı; ilk uygun dönem tahsil edildi. Komisyon?", (f"{money(pct(s, 25))} USD", f"{money(pct(s, 5))} USD", "0,00 USD"), 0, "Yeni müşterinin ilk uygun dönemi %25."),
            q("Growth’tan Enterprise’a yükseltme ayında komisyon?", (f"{money(pct(p, 5))} USD", f"{money(pct(p - g, 5))} USD", "0,00 USD"), 2, "Yükseltme ayı %0."),
            q("Mevcut müşteriye ikinci ürün (Eğitim Growth) satıldı; ikinci uygun dönem tahsil edildi. Komisyon?", ("0,00 USD", f"{money(pct(edu, 5))} USD", f"{money(pct(edu, 25))} USD"), 1, "İkinci ürün: ilk dönem %0, sonraki uygun dönemler %5."),
            q("WhatsApp API modülü tahsilatında komisyon?", ("Komisyon dışıdır", "%5", "%25"), 0, "WhatsApp API modülleri komisyon dışıdır."),
        ],
        "iletisim": [
            q("Müşteri ‘Rakibiniz daha ucuz’ diyor. En iyi yanıt?", ("Rakibin güvensiz olduğunu iddia etmek", "Ölçülebilir ihtiyaç ve değer üzerinden karşılaştırma önermek", "Hemen indirim vermek"), 1, "Doğrulanmamış rakip iddiası yapılmaz; değer gösterilir."),
            q("İK müdürü ‘AI yanlış puanlarsa?’ diye soruyor.", ("‘Hata yapmaz’ demek", "Konuyu değiştirmek", "Kanıtların insan tarafından incelendiğini ve nihai kararın kurumda olduğunu açıklamak"), 2, "İnsan gözetimi ve açıklanabilirlik vurgulanır."),
            q("Müşteri teknik bir soruya kesin yanıt istiyor; bilgin yok. Ne yaparsın?", ("Teknik ekipten yazılı doğrulama alacağını söyleyip takip tarihi vermek", "Tahminle yanıt vermek", "Soruyu yok saymak"), 0, "Doğrulanmamış bilgi kesin bilgi gibi verilmez."),
            q("Görüşme sonunda müşteri ‘düşünelim’ dedi.", ("Görüşmeyi kazanıldı işaretlemek", "Karar kriterlerini ve takip tarihini netleştirmek", "Tekrar aramamak"), 1, "Sonraki adım ve tarih yazılı hale getirilir."),
        ],
        "sunum": [
            q("Üç dakikalık ürün sunumunun açılışı ne olmalı?", ("Fiyat listesi", "Müşteri ihtiyacının kısa özeti", "Şirket tarihçesi"), 1, "Sunum müşterinin sorunuyla başlar."),
            q("Sunumda hangi ifade kullanılmamalı?", ("‘Nihai kararı yetkili İK verir’", "‘Pilotla ölçelim’", "‘İşe alım sürenizi kesin %80 düşürürüz’"), 2, "Ölçülmemiş garanti verilmez."),
            q("Sunumun kapanışında ne yer almalı?", ("Net bir sonraki adım ve sorumlular", "Sadece teşekkür", "Rakip karşılaştırması"), 0, "Sunum açık bir sonraki adımla biter."),
            q("Sunum kaydı İK’ya nasıl iletilir?", ("Aday onayı olmadan otomatik", "Adayın açık izniyle güvenli sunucuya yüklenerek", "Sosyal medyada paylaşılarak"), 1, "Kayıt yalnız açık rızayla yüklenir ve yetkili İK inceler."),
        ],
    }
    out = []
    for area, _label in EXAM_AREAS:
        for index, item in enumerate(bank[area]):
            out.append(item | {"id": f"{area}-{index + 1}", "area": area})
    return out


KAYIT_TEXT = ("Kişisel eğitim bağlantısında ses veya video kaydı yalnızca açık onayınla ERNASA eğitim sunucusuna yüklenir; "
              "onay vermezsen kayıt cihazında kalır. Tarayıcı izin vermiyorsa veya kamera/mikrofon kullanmak istemiyorsan "
              "yazılı sunum eşdeğer seçenektir ve aynı ölçütlerle değerlendirilir.")


def apply(lessons):
    """Ders listesine merkezi kuralları ve vaka sorularını uygular (idempotent); değişen soru sıralarını döndürür."""
    commission = _commission_lessons()
    cases = _case_questions()
    changed = {}
    for lesson in lessons:
        lid = lesson["id"]
        if lid == "kayit":
            lesson["learn"] = [KAYIT_TEXT if item.startswith(("Bu bağımsız HTML demosunda", "Kişisel eğitim bağlantısında ses"))
                               else item for item in lesson["learn"]]
        if lid in commission:
            override = commission[lid]
            for key in ("title", "summary", "learn", "steps", "scenario"):
                lesson[key] = override[key]
            old = [qq.get("prompt") for qq in lesson["questions"]]
            lesson["questions"] = [dict(qq) for qq in override["questions"]]
            changed[lid] = [i for i, qq in enumerate(lesson["questions"]) if i >= len(old) or old[i] != qq["prompt"]]
        for index, question in cases.get(lid, {}).items():
            if index < len(lesson["questions"]):
                if lesson["questions"][index].get("prompt") != question["prompt"]:
                    changed.setdefault(lid, []).append(index)
                lesson["questions"][index] = dict(question)
    return changed


def question_hash(question):
    return hashlib.sha256((question["prompt"] + "|" + "|".join(question["answers"])).encode()).hexdigest()[:12]


CHANGED_SINCE_V1 = {
    "kurulus": [1], "degerler": [1], "2036": [1], "workflow": [1], "uygulama-hatalar": [1, 2], "satis-hesap": [1],
    "musteri-kaydi": [1], "abonelik": [1], "teklif-talep": [1, 2], "control-teklif": [1], "onayli-teklif": [1, 2],
    "komisyon-ilk": [0, 1, 2], "komisyon-devam": [0, 1, 2], "komisyon-sifir": [0, 1, 2], "komisyon-tahsil": [1, 2],
    "satis-panel-rapor": [1], "rol-oyun": [1], "itiraz-guvenlik": [1], "fiyat-deger": [1], "satis-kapat": [1],
    "prova-multi": [1], "prova-son": [1],
}


# --------------------------------------------------------------------------- yetkinlik alanları
AREA_LABELS = dict(EXAM_AREAS)
LESSON_AREAS = {
    "urun": ("ernasa", "kurulus", "degerler", "urunharita", "2036", "hakkaniyet", "control", "roller", "dashboard",
             "sorular", "adaydeneyim", "analiz", "guvenlik"),
    "uygulama": ("workflow", "pozisyon", "basvuru", "cv", "ats", "eslestirme", "davet", "ikinciasama", "pdf", "karar",
                 "gelisim", "atama", "katilimci", "kayit", "olcme", "teknik", "uygulama-hatalar", "satis-hesap",
                 "musteri-kaydi", "teklif-talep", "control-teklif", "onayli-teklif", "satis-panel-rapor"),
    "ticari": ("abonelik", "komisyon-ilk", "komisyon-devam", "komisyon-sifir", "komisyon-tahsil"),
    "iletisim": ("musteri", "kesif", "crm", "muzakere", "kurumsal", "itiraz-guvenlik", "fiyat-deger", "satis-kapat"),
    "sunum": ("demo", "rol-oyun", "prova-multi", "prova-son"),
}
AREA_OF_LESSON = {lesson: area for area, ids in LESSON_AREAS.items() for lesson in ids}


# --------------------------------------------------------------------------- kişiye özel sunum
def _order(seed, size):
    """Belirteç + soru kimliğine bağlı, tekrar üretilebilir karışık seçenek sırası (orijinal indeksler)."""
    keyed = sorted(range(size), key=lambda i: hashlib.sha256(f"{seed}|{i}".encode()).hexdigest())
    if keyed == list(range(size)) and size > 1:  # karıştırma hiç değişiklik üretmezse bir adım kaydır
        keyed = keyed[1:] + keyed[:1]
    return keyed


def storage_id(token):
    return hashlib.sha256(("ernasa-v9-storage|" + token).encode()).hexdigest()[:32]


def candidate_lessons(lessons, token):
    """Adaya gönderilecek dersler: doğru cevap ve gerekçe çıkarılır, seçenek sırası kişiye özel karıştırılır.
    İstemci her zaman ORİJİNAL seçenek indeksini gönderir; doğruluk yalnızca sunucuda hesaplanır."""
    out = []
    for lesson in lessons:
        copy = dict(lesson)
        copy["questions"] = [{"prompt": q["prompt"], "answers": list(q["answers"]),
                              "order": _order(f"{token}|{lesson['id']}|{i}|{question_hash(q)}", len(q["answers"]))}
                             for i, q in enumerate(lesson["questions"])]
        out.append(copy)
    return out


def candidate_exam(token):
    return [{"id": q["id"], "area": q["area"], "prompt": q["prompt"], "answers": list(q["answers"]),
             "order": _order(f"{token}|exam|{q['id']}|{question_hash(q)}", len(q["answers"]))}
            for q in exam_questions()]


def _replace_json_const(html, name, value):
    marker = f"const {name}="
    start = html.index(marker) + len(marker)
    _, size = json.JSONDecoder().raw_decode(html[start:])
    return html[:start] + json.dumps(value, ensure_ascii=False).replace("</", "<\\/") + html[start + size:]


def read_lessons(html):
    marker = "const LESSONS="
    start = html.index(marker) + len(marker)
    lessons, _ = json.JSONDecoder().raw_decode(html[start:])
    return lessons


# Kişisel (canlı) eğitimde demo/önizleme ifadeleri gösterilmez.
LIVE_TEXT = (
    ("● Eğitim önizlemesi · Gerçek müşteri verisi yok", "● Kişisel eğitim · Simülasyonlarda yalnız sentetik müşteri verisi"),
    ("Bu bağımsız HTML dosyasından sunucuya kayıt gönderimi yapılamaz. Gönderim ancak ERNASA'nın yetkili eğitim sunucusuna "
     "bağlanıp sınandığında açılacaktır. Demo, gerçek gönderim yapmaz.",
     "Kaydın yalnızca açık onayınla ERNASA eğitim sunucusuna yüklenir ve yalnızca yetkili İK personeli tarafından incelenir."),
    ("ERNASA AKADEMİ · ADAY YEREL EĞİTİM ÖNİZLEME RAPORU", "ERNASA AKADEMİ · ADAY EĞİTİM İLERLEME ÖZETİ"),
    ("Kişisel eğitim verileri yalnızca bu tarayıcıda tutuldu.",
     "Doğrulanmış sonuçlar ERNASA sunucusundaki Eğitim Sonuç Raporu’nda yer alır."),
    ('<button class="btn warn" id="resetState">Demo ilerlemesini sıfırla</button>',
     '<button class="btn warn" id="resetState" hidden>İlerlemeyi sıfırla</button>'),
    ("Önceki İK mülakat raporu bu demo tarafından değiştirilmez.", "Önceki İK mülakat raporu bu eğitim tarafından değiştirilmez."),
    ("Gerçek sunum gönderimi kişisel davet ve sunucu yetkilendirmesi gerektirir.",
     "Gönderim yalnızca açık onayınla yapılır."),
)


def render_page(html, token=None):
    """Yayınlanan HTML'i merkezi içerikle günceller. token verilirse kişiye özel (cevapsız) sürüm üretir."""
    lessons = read_lessons(html)
    apply(lessons)
    exam = exam_questions()
    if token:
        lessons = candidate_lessons(lessons, token)
        exam = candidate_exam(token)
    html = _replace_json_const(html, "LESSONS", lessons)
    html = _replace_json_const(html, "CATALOG", catalog())
    html = _replace_json_const(html, "EXAM", {"areas": [{"id": a, "label": l} for a, l in EXAM_AREAS],
                                              "pass_overall": EXAM_PASS_OVERALL, "pass_area": EXAM_PASS_AREA,
                                              "questions": exam})
    if token:
        for demo, live in LIVE_TEXT:
            html = html.replace(demo, live)
    return html
