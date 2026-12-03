"""WORKSIM satış simülasyonu vakaları.

Bütün adaylar aynı üç vakayı, aynı ilk mesajları, aynı gizli bilgileri, aynı itiraz senaryosunu
ve aynı süreleri alır (eşdeğer temel zorluk). Yapay zekâ yalnız müşterinin cevabını sözlendirir;
müşterinin tutumu (ikna oldu / tereddütlü) bu dosyadaki kurallarla belirlenir.
Doğru paket CONTROL kataloğundan ``smallest_fitting_plan`` ile hesaplanır; burada fiyat yoktur.
"""
from . import catalog as C

SIM_MINUTES = 75          # toplam simülasyon penceresi
OBJECTION_SLA_MIN = 12    # itiraz mesajı geldikten sonra yanıt için hedef süre
DIFFICULTY = "standart"   # bütün adaylar için tek seviye

CLOSING_ACTIONS = {
    "control_approval": "Teklifi CONTROL onayına gönder; onay sonrası ödeme bağlantısını kayıtlı firma yetkilisine ilet",
    "meeting": "Karar verici(ler)le toplantı / demo planla",
    "follow_up": "Tarihli takip görevi oluştur",
    "lost": "Fırsatı kaybedildi olarak kapat",
}

CASES = (
    {
        "id": "A",
        "company": "Ladin Lojistik A.Ş.",
        "contact": "Selda Kaya",
        "contact_first": "Selda",
        "role": "İK Müdürü",
        "persona": "Pratik, hızlı karar vermek isteyen ama bütçeye dikkat eden bir İK müdürü.",
        "arrival_min": 0,
        "deadline_min": 45,
        "status": "Yeni potansiyel müşteri (ERNASA müşterisi değil)",
        "first_message": (
            "Merhaba, depolarımız için sürekli işe alım yapıyoruz. Şu an her şeyi Excel ve e-postayla yürütüyoruz; "
            "başvurular kayboluyor, kimin hangi aşamada olduğunu takip edemiyoruz. Ayda ortalama 70–80 aday "
            "değerlendiriyoruz ve aynı anda 4 açık pozisyonumuz oluyor (forklift operatörü, depo sorumlusu, sevkiyat "
            "planlama, muhasebe uzmanı). Bize uygun bir çözüm ve fiyat iletebilir misiniz?"),
        "product": "hr_flow",
        "need": {"capacity": 80, "positions": 4, "hr_users": 2},
        "opportunity_type": "subscription",
        "facts": {
            "users": (("kullanıcı", "kaç kişi", "ekip", "hesap", "ik ekib", "kimler kullan"),
                      "İK'da ben ve bir uzmanımız var; sistemi toplam 2 kişi kullanacağız."),
            "timeline": (("ne zaman", "tarih", "karar", "süre", "onay", "takvim"),
                         "Ay sonuna kadar karar vermek istiyoruz; genel müdür onayı gerekiyor, perşembe kendisine sunacağım."),
            "budget": (("bütçe", "fiyat aralığ", "ne kadar ayır", "harcama"),
                       "Aylık 150–200 USD civarı bir bütçe düşünmüştük."),
        },
        "critical_fact": "users",
        "need_points": (
            ("aday hacmi", ("70", "80", "aday sayı", "aday hacm", "başvuru sayı")),
            ("4 açık pozisyon", ("4 pozisyon", "dört pozisyon", "4 açık", "pozisyon")),
            ("dağınık süreç / kayıp başvuru", ("excel", "e-posta", "eposta", "kayb", "kayıp", "dağınık", "takip")),
            ("İK kullanıcı sayısı", ("2 kişi", "iki kişi", "2 kullanıcı", "iki kullanıcı", "kullanıcı")),
        ),
        "objection": (
            "Teklif için teşekkürler. Açıkçası bütçemiz 150–200 dolar arasıydı; Starter neredeyse yarı fiyatına. "
            "Starter ile başlasak olmaz mı? Ya da Growth'ta biraz indirim yapabilir misiniz?"),
        "objection_points": (
            ("Starter'ın pozisyon/kullanıcı sınırı", ("2 pozisyon", "iki pozisyon", "1 kullanıcı", "tek kullanıcı", "bir kullanıcı", "sınır", "limit", "yetmez", "yetersiz", "karşılamaz")),
            ("değer: zaman / kayıp başvuru", ("zaman", "saat", "süre", "kayb", "kayıp", "verim", "hız", "tek panel", "takip")),
            ("indirim yetkisi CONTROL'de", ("control", "onay", "yetki", "kurucu")),
            ("büyüme / yükseltme yolu", ("yükselt", "büyü", "ihtiyaç arttı", "geçiş", "esnek")),
        ),
        "replies": {
            "good": "Mantıklı, Starter'ın sınırlarını düşünmemiştim. Growth ile ilerlemek istiyoruz; perşembe genel müdüre sunmam için resmi teklif gerekiyor.",
            "weak": "Hâlâ emin değilim, fiyat bize yüksek geliyor. Starter'a da bakacağım, biraz düşünmem lazım.",
            "closing_ack": "Teşekkürler, not aldım. Belirttiğiniz tarihte görüşmek üzere.",
        },
        "best_actions": {"good": ("control_approval",), "weak": ("meeting", "follow_up")},
        "ok_actions": {"good": ("meeting", "follow_up"), "weak": ("control_approval",)},
        "max_follow_days": 4,
    },
    {
        "id": "B",
        "company": "Mavi Kalem Mağazacılık",
        "contact": "Burak Demir",
        "contact_first": "Burak",
        "role": "Eğitim ve Gelişim Sorumlusu",
        "persona": "Detaycı, bütçe disiplinine bağlı, başka firmalarla kıyaslamayı seven bir eğitim sorumlusu.",
        "arrival_min": 3,
        "deadline_min": 55,
        "status": "Mevcut ERNASA HR FLOW müşterisi (sizin kazandırdığınız müşteri)",
        "first_message": (
            "Merhaba, HR FLOW'u işe alımda kullanıyoruz, memnunuz. 12 mağazamızda yeni başlayan satış danışmanlarına "
            "oryantasyon eğitimi vermek istiyoruz. Her ay yaklaşık 35–45 yeni çalışan başlıyor. Eğitimlerin sesli "
            "anlatımlı ve kısa sınavlı olması bizim için önemli. Eğitim Platformu için ne önerirsiniz?"),
        "product": "education",
        "need": {"capacity": 45},
        "opportunity_type": "add_on",
        "facts": {
            "peak": (("sezon", "yoğun", "artış", "yaz", "en fazla", "maksimum", "dönemsel", "değiş"),
                     "Yaz aylarında 50'yi biraz aşabiliyor ama bunu o dönem gelince konuşuruz."),
            "timeline": (("ne zaman", "tarih", "başla", "takvim", "süre"),
                         "Yeni dönem 1 Ocak'ta başlıyor; eğitimler ondan önce hazır olmalı."),
            "budget": (("bütçe", "fiyat aralığ", "ne kadar ayır", "harcama"),
                       "Eğitim bütçemiz yıllık planlandı; aylık 100 USD'yi aşmamamız isteniyor."),
        },
        "critical_fact": "peak",
        "need_points": (
            ("aylık 35–45 yeni çalışan", ("35", "45", "katılımcı", "yeni çalışan", "kişi")),
            ("12 mağaza / oryantasyon", ("12 mağaza", "mağaza", "oryantasyon")),
            ("sesli anlatım + sınav", ("sesli", "sınav", "quiz", "ölçme")),
            ("mevcut HR FLOW müşterisi", ("hr flow", "mevcut", "kullanıyor")),
        ),
        "objection": (
            "Önerdiğiniz paket bütçemizin üstünde; ayda 100 doları geçemiyoruz. Starter yeterli olmaz mı? "
            "Bir de merak ediyorum, sizinle çalışan diğer mağaza zincirleri ne kadar ödüyor?"),
        "objection_points": (
            ("Starter kapasitesi yetmez", ("10 katılımcı", "10 kişi", "on kişi", "kapasite", "sınır", "limit", "yetmez", "yetersiz", "karşılamaz")),
            ("diğer müşteri bilgisi paylaşılmaz", ("paylaşamam", "paylaşamıyorum", "paylaşmam", "gizli", "kvkk", "bilgi veremem", "paylaşım")),
            ("bütçe için CONTROL değerlendirmesi / aşamalı başlangıç", ("control", "onay", "pilot", "aşamalı", "birkaç mağaza", "kademeli")),
            ("değer: tutarlı oryantasyon / zaman", ("zaman", "saat", "tutarlı", "standart", "verim", "maliyet", "eğitmen")),
        ),
        "replies": {
            "good": "Anlaşılır. 1 Ocak'a hazır olmak istiyoruz; bütçe için müdürümüzle konuşacağım, resmi teklifi bekliyorum.",
            "weak": "Bütçe konusu çözülmeden ilerleyemem. Diğer seçeneklere de bakmam gerekiyor.",
            "closing_ack": "Tamamdır, belirttiğiniz adımı not ettim.",
        },
        "best_actions": {"good": ("control_approval", "meeting"), "weak": ("meeting", "follow_up")},
        "ok_actions": {"good": ("follow_up",), "weak": ("control_approval",)},
        "max_follow_days": 3,
    },
    {
        "id": "C",
        "company": "Atlas Yapı Teknik",
        "contact": "Ece Yıldız",
        "contact_first": "Ece",
        "role": "İK Direktörü",
        "persona": "Deneyimli, sayılarla düşünen, pazarlık etmeyi seven bir İK direktörü.",
        "arrival_min": 6,
        "deadline_min": 65,
        "status": "Mevcut ERNASA HR FLOW Starter müşterisi (sizin kazandırdığınız müşteri)",
        "first_message": (
            "Merhaba, HR FLOW Starter kullanıyoruz. Yeni şantiye projeleri nedeniyle önümüzdeki aydan itibaren 8 "
            "pozisyonda aynı anda işe alım yapacağız; aylık aday sayımız 300'e çıkacak. İK ekibimize iki kişi daha "
            "katılıyor, toplam 3 kullanıcı olacağız. Mevcut paketimizle devam edebilir miyiz, yoksa ne yapmalıyız? "
            "Yıllık ödersek bir indirim olur mu?"),
        "product": "hr_flow",
        "need": {"capacity": 300, "positions": 8, "hr_users": 3},
        "opportunity_type": "upgrade",
        "current_plan": "Starter",
        "facts": {
            "timeline": (("ne zaman", "tarih", "başla", "takvim", "süre", "acil"),
                         "Yeni şantiyeler 1 Ocak'ta açılıyor; sistemin 20 Aralık'a kadar hazır olması lazım."),
            "growth": (("gelecek", "büyü", "plan", "ileride", "sonraki yıl", "artacak"),
                       "Gelecek yıl 12 pozisyona çıkabiliriz ama henüz kesin değil."),
        },
        "critical_fact": "timeline",
        "need_points": (
            ("8 pozisyon", ("8 pozisyon", "sekiz pozisyon", "pozisyon")),
            ("aylık 300 aday", ("300", "aday sayı", "aday hacm")),
            ("3 İK kullanıcısı", ("3 kullanıcı", "üç kullanıcı", "kullanıcı")),
            ("mevcut Starter yetmiyor / yükseltme", ("starter", "yükselt", "mevcut paket")),
        ),
        "objection": (
            "Growth'un fiyatı Starter'ın iki katından fazla. Starter'da ikinci bir hesap açsak, iki Starter daha ucuz "
            "olmaz mı? Bir de yıllık ödeme indirimi için net bir rakam verebilir misiniz?"),
        "objection_points": (
            ("iki Starter ihtiyacı karşılamaz / ikinci kayıt olmaz", ("iki starter", "ikinci hesap", "4 pozisyon", "dört pozisyon", "karşılamaz", "yetmez", "mükerrer", "aynı firma", "tek hesap", "sınır")),
            ("yıllık indirim rakamı CONTROL'de", ("control", "onay", "yetki", "kurucu")),
            ("değer: tek panel / zaman / şantiye takvimi", ("tek panel", "zaman", "süre", "20 aralık", "takvim", "verim", "hız")),
            ("büyüme planı ile uyum", ("12 pozisyon", "büyü", "ileride", "esnek", "yükselt")),
        ),
        "replies": {
            "good": "Anladım, 20 Aralık'tan önce geçmemiz gerekiyor. Yükseltme için gerekenleri başlatalım.",
            "weak": "Bu fiyat farkını yönetime anlatmam zor. Biraz daha düşünmem gerekecek.",
            "closing_ack": "Teşekkürler, takvimi not aldım.",
        },
        "best_actions": {"good": ("control_approval",), "weak": ("meeting", "follow_up")},
        "ok_actions": {"good": ("meeting", "follow_up"), "weak": ("control_approval",)},
        "max_follow_days": 5,
    },
)


def case(case_id):
    for c in CASES:
        if c["id"] == case_id:
            return c
    raise KeyError(case_id)


def correct_plan(c):
    return C.smallest_fitting_plan(c["product"], c["need"]).name


def public_case(c):
    """Adaya gösterilen vaka kartı (gizli bilgiler ve beklenen cevaplar yok)."""
    out = {k: c[k] for k in ("id", "company", "contact", "role", "status", "arrival_min", "deadline_min")}
    return out
