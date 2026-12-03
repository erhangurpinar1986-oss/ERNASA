"""Eğitim Platformu pilot içeriği: 4 modül × (sesli anlatım metni, yazılı özet, mini sınav).

Rakamlar, paket sınırları ve komisyon oranları CONTROL modüllerinden üretilir; doğru
cevaplar ve gerekçeler tarayıcıya sınav gönderilmeden önce iletilmez.
"""
import hashlib
import random

from control import commission_policy as P
from control.billing_catalog import commission_usd

from . import catalog as C

PASS_SCORE = 60  # yüzde; bilgi amaçlıdır, WORKSIM kilidi "tamamlandı" koşuluna bağlıdır


def _q(qid, text, options, correct, why):
    assert 0 <= correct < len(options) and len(set(options)) == len(options), qid
    return {"id": qid, "text": text, "options": list(options), "correct": correct, "why": why}


def _limits(product, name):
    return C.plan_limits_text(product, C.plan(product, name))


def _fit(product, **need):
    return C.smallest_fitting_plan(product, need).name


def _module_products():
    hs, hg, hb, hp = (C.plan("hr_flow", n) for n in ("Starter", "Growth", "Business", "PRO"))
    es, eg = C.plan("education", "Starter"), C.plan("education", "Growth")
    hr_rows = " ".join(f"{p.name}: {P.usd(p.monthly_usd)}, {_limits('hr_flow', p.name)}." for p in C.plans("hr_flow"))
    edu_rows = " ".join(f"{p.name}: {P.usd(p.monthly_usd)}, {_limits('education', p.name)}." for p in C.plans("education"))
    fit_hr = _fit("hr_flow", capacity=250, positions=6, hr_users=2)
    fit_edu = _fit("education", capacity=40)
    return {
        "id": "urun",
        "title": "ERNASA Ürün ve Paketleri",
        "minutes": 4,
        "narration": (
            "ERNASA iki ürünle satılır. Birincisi ERNASA HR FLOW: başvuru takip sistemi ve yapay zekâ destekli "
            "mülakat tek üründe birleşir; bir adayın süreci tek işlem hakkı sayılır. İkincisi ERNASA Eğitim "
            "Platformu: firmanın çalışanlarına ve adaylarına atanan, sesli anlatım ve sınav içeren eğitimler. "
            f"HR FLOW'da dört paket vardır. {hr_rows} "
            f"Eğitim Platformunda da dört paket vardır. {edu_rows} "
            "Bütün fiyatlar aylık, Amerikan doları ve KDV hariçtir. Türk lirası tutarı, CONTROL onaylı teklifte "
            "TCMB döviz satış kuruyla hesaplanır. Doğru paket, müşterinin ölçülebilir ihtiyacını karşılayan en "
            "küçük pakettir: önce aylık aday ya da katılımcı sayısını, aktif pozisyon sayısını ve İK kullanıcı "
            "sayısını öğrenin, sonra paketi seçin. İhtiyacı aşan paketi satmak güveni zedeler."),
        "summary": [
            "HR FLOW = ATS + AI mülakat tek ürün; bir aday süreci bir işlem hakkıdır.",
            "Eğitim Platformu = atanabilir eğitim, sesli anlatım ve sınav; kapasite aylık katılımcı sayısıdır.",
            *[f"HR FLOW {p.name}: {P.usd(p.monthly_usd)}/ay — {_limits('hr_flow', p.name)}." for p in C.plans("hr_flow")],
            *[f"Eğitim {p.name}: {P.usd(p.monthly_usd)}/ay — {_limits('education', p.name)}." for p in C.plans("education")],
            "Fiyatlar USD, aylık ve KDV hariçtir; TL tutar CONTROL onaylı teklifte TCMB satış kuruyla oluşur.",
            "Paket seçimi: ihtiyacı karşılayan en küçük paket. Önce sayıları sorun (aday, pozisyon, İK kullanıcısı, katılımcı).",
        ],
        "quiz": [
            _q("urun1", "HR FLOW Starter paketinin sınırları nelerdir?",
               (_limits("hr_flow", "Starter"), _limits("hr_flow", "Growth"),
                f"aylık {hs.capacity} aday işlem hakkı, sınırsız pozisyon, {hs.hr_users} İK kullanıcısı"), 0,
               f"Starter: {_limits('hr_flow', 'Starter')} (CONTROL kataloğu)."),
            _q("urun2", "Müşteri ayda 250 aday değerlendirecek, 6 aktif pozisyonu ve 2 İK kullanıcısı var. Hangi HR FLOW paketi doğru?",
               ("Starter", "Growth", "Business", "PRO"), ["Starter", "Growth", "Business", "PRO"].index(fit_hr),
               f"İhtiyacı karşılayan en küçük paket {fit_hr}: {_limits('hr_flow', fit_hr)}."),
            _q("urun3", "Bir mağaza zinciri ayda 40 çalışanını eğitecek. Eğitim Platformunda hangi paket uygundur?",
               ("Starter", "Growth", "Business", "PRO"), ["Starter", "Growth", "Business", "PRO"].index(fit_edu),
               f"Starter {es.capacity} katılımcıyla sınırlı; {fit_edu} {_limits('education', fit_edu)} sunar."),
            _q("urun4", "HR FLOW Business paketinin aylık liste fiyatı (KDV hariç) nedir?",
               (P.usd(hb.monthly_usd), P.usd(hg.monthly_usd), P.usd(hp.monthly_usd), P.usd(hb.commission_usd)), 0,
               f"Business {P.usd(hb.monthly_usd)}/ay, KDV hariç. {P.usd(hb.commission_usd)} komisyon matrahıdır, fiyat değildir."),
            _q("urun5", "HR FLOW'da bir adayın ATS kaydı ve gerektiğinde AI mülakatı kaç işlem hakkı kullanır?",
               ("Bir", "İki", "Mülakat soru sayısı kadar"), 0,
               "ATS ve AI mülakat tek üründür; bir aday süreci tek işlem hakkıdır."),
            _q("urun6", "Teklifteki fiyatlar hangi esasla verilir?",
               ("USD, aylık, KDV hariç; TL tutar CONTROL onaylı teklifte TCMB satış kuruyla",
                "TL, yıllık, KDV dahil; temsilcinin günlük kuruyla",
                "USD, KDV dahil; kur ödeme gününde belirlenir"), 0,
               "Katalog USD ve KDV hariçtir; TL karşılığı CONTROL onaylı teklifte TCMB USD döviz satış kuruyla hesaplanır."),
        ],
    }


def _module_process():
    return {
        "id": "surec",
        "title": "Satış Süreci ve CRM",
        "minutes": 4,
        "narration": (
            "ERNASA'da satış Sales Hub üzerinden ve CONTROL denetiminde yürür. Akış beş adımdır. Bir: müşteriyi vergi "
            "numarası veya alan adıyla kaydedin. Aynı müşteri ikinci kez kaydedilemez; başka bir temsilcinin müşterisiyse "
            "sahiplik talebi CONTROL incelemesine gider. İki: fırsatı doğru türle açın. İlk ürün veya yeniden abonelik "
            "'Abonelik', mevcut paketten büyüğüne geçiş 'Paket yükseltmesi', mevcut müşteriye ayrı ürün 'Ek ürün', "
            "tek seferlik işler 'Özel proje'dir. Üç: teklif taslağını hazırlayıp CONTROL değerlendirmesine gönderin; resmi "
            "fiyat yalnız CONTROL onayıyla oluşur. Dört: onaylı teklif için ödeme bağlantısı oluşturup CONTROL'de kayıtlı firma "
            "yetkilisine iletin. Beş: tahsilat doğrulanınca hak ediş oluşur. Her temastan sonra CRM'e not düşün ve tarihli "
            "bir sonraki adım görevi açın. İyi takip, müşterinin verdiği tarihten önce, söz verdiğiniz saatte yapılan takiptir."),
        "summary": [
            "1) Müşteri kaydı: vergi no / alan adı; mükerrer kayıt yok, sahiplik talebi CONTROL'e.",
            "2) Fırsat türü: " + " · ".join(C.OPPORTUNITY_TYPES.values()) + ".",
            "3) Teklif taslağı → CONTROL değerlendirmesi; onaysız teklif resmi belge değildir.",
            "4) Ödeme bağlantısı yalnız onaylı teklif için; CONTROL'de kayıtlı firma yetkilisine gönderilir.",
            "5) Tahsilat doğrulanınca hak ediş oluşur.",
            "Her temastan sonra not + tarihli sonraki adım (görev, toplantı veya CONTROL onayı).",
        ],
        "quiz": [
            _q("surec1", "Kaydetmek istediğiniz firma Sales Hub'da başka bir temsilcinin müşterisi olarak görünüyor. Ne yaparsınız?",
               ("Sahiplik talebi oluşturur, CONTROL incelemesini beklerim",
                "Firmayı farklı bir unvanla yeniden kaydederim",
                "Diğer temsilciyi arayıp müşteriyi devralırım"), 0,
               "Aynı müşteri ikinci kez kaydedilemez; sahiplik talebi CONTROL incelemesine gider."),
            _q("surec2", "HR FLOW kullanan mevcut bir müşteriye Eğitim Platformu satıyorsunuz. Fırsat türü nedir?",
               tuple(C.OPPORTUNITY_TYPES.values())[:3], 2, "Mevcut müşteriye ayrı ürün aboneliği 'Ek ürün/hizmet' fırsatıdır."),
            _q("surec3", "HR FLOW Starter müşterisi Growth'a geçmek istiyor. Fırsat türü nedir?",
               tuple(C.OPPORTUNITY_TYPES.values())[:3], 1, "Aynı üründe büyük pakete geçiş 'Paket yükseltmesi'dir."),
            _q("surec4", "Ödeme bağlantısı ne zaman oluşturulabilir?",
               ("Teklif CONTROL tarafından onaylandıktan sonra", "Müşteri sözlü onay verdiği anda",
                "Teklif taslağı kaydedildiği anda"), 0, "Ödeme bağlantısı yalnız CONTROL onaylı teklif için oluşturulur."),
            _q("surec5", "Ödeme bağlantısı kime gönderilir?",
               ("CONTROL'de kayıtlı firma yetkilisine", "Görüşmeyi yapan herhangi bir çalışana",
                "Temsilcinin kişisel e-posta listesine"), 0,
               "Bağlantı CONTROL'de kayıtlı firma yetkilisine WhatsApp veya e-posta ile iletilir."),
            _q("surec6", "Müşteri 'Yönetim kurulu perşembe toplanıyor, cuma dönerim' dedi. En iyi CRM adımı hangisi?",
               ("Not düşüp kurul öncesine kısa bilgi notu, cuma sabahına tarihli takip görevi açmak",
                "Fırsatı kaybedildi olarak kapatmak", "Hiç not düşmeden müşterinin aramasını beklemek"), 0,
               "Her temas not + tarihli sonraki adım ile kapanır; takip müşterinin verdiği tarihe göre planlanır."),
        ],
    }


def _module_pricing():
    s, g = P.basis_usd("Starter"), P.basis_usd("Growth")
    diff, up = P.upgrade_commission("Starter", "Growth")
    hs, hg = C.plan("hr_flow", "Starter"), C.plan("hr_flow", "Growth")
    wrong_up = commission_usd(g, P.UPGRADE_MONTH)
    return {
        "id": "fiyat",
        "title": "Fiyatlama ve İtiraz Karşılama",
        "minutes": 4,
        "narration": (
            "Fiyatı temsilci belirlemez. Teklifte yalnız CONTROL kataloğundaki liste fiyatı yer alır; indirim, ücretsiz ay "
            "veya özel fiyat sözü veremezsiniz. Müşteri özel koşul isterse talebi gerekçesiyle CONTROL'e iletir, onay "
            "gelmeden söz vermezsiniz. Fiyat itirazında dört adım izleyin. Dinleyin: itirazı sözünü kesmeden dinleyin. "
            "Kabul edin: kaygıyı ciddiye aldığınızı söyleyin. Keşfedin: itirazın arkasındaki gerçek nedeni sorun; bütçe "
            "mi, onay süreci mi, karşılaştırma mı? Yanıtlayın: değeri müşterinin kendi sayılarıyla gösterin; kazanılan "
            "İK saati, kısalan işe alım süresi, tek panelde toplanan süreç. Daha küçük paket gerçekten yetiyorsa bunu "
            "sınırlarıyla dürüstçe söyleyin; yetmiyorsa nedenini açıklayın ve ihtiyaç büyüdükçe yükseltme yolunu gösterin. "
            "Komisyonunuz da kurala bağlıdır: paket yükseltme ayında komisyon, yeni paketin tamamı üzerinden değil, "
            "iki paketin komisyon matrahı farkı üzerinden hesaplanır."),
        "summary": [
            "Teklifte yalnız CONTROL katalog fiyatı; indirim/ücretsiz ay/özel fiyat sözü verilmez.",
            "Özel koşul talebi → gerekçesiyle CONTROL'e; onay gelmeden müşteriye söz yok.",
            "İtiraz: Dinle → Kabul et → Keşfet (gerçek neden) → Yanıtla (müşterinin sayılarıyla değer).",
            f"Örnek: Starter {_limits('hr_flow', 'Starter')}; 4 pozisyonu olan müşteriye Starter yetmez — nedenini açıklayın.",
            "Daha küçük paket gerçekten yetiyorsa sınırlarıyla dürüstçe önerin; ihtiyaç büyürse yükseltme yolu açıktır.",
            P.POLICY_RULES[1],
        ],
        "quiz": [
            _q("fiyat1", "Müşteri imzadan önce ek indirim istiyor. Doğru yanıt hangisi?",
               ("Talebi gerekçesiyle CONTROL'e iletirim; onay gelmeden indirim sözü vermem",
                "Kendi komisyonumdan karşılayarak indirim sözü veririm",
                "İlk ayı ücretsiz yaparım, sonra CONTROL'e bildiririm"), 0,
               "Fiyat ve indirim yetkisi yalnız CONTROL'dedir."),
            _q("fiyat2", "Fiyat itirazında ilk yapılması gereken nedir?",
               ("İtirazı dinleyip arkasındaki gerçek nedeni sormak", "Hemen daha ucuz paketi önermek",
                "Rakibin eksiklerini sıralamak"), 0, "Önce dinlenir ve gerçek neden keşfedilir; çözüm sonra gelir."),
            _q("fiyat3", f"4 aktif pozisyonu ve 2 İK kullanıcısı olan müşteri 'Starter daha ucuz, onu alalım' diyor. Doğru yaklaşım?",
               (f"Starter'ın {hs.positions} pozisyon ve {hs.hr_users} İK kullanıcısı sınırını açıklayıp Growth'u gerekçelendirmek",
                "Starter'ı satıp sınırı aşınca müşterinin fark etmesini beklemek",
                "Starter fiyatına Growth vermeyi teklif etmek"), 0,
               f"Starter: {_limits('hr_flow', 'Starter')}; ihtiyaç Growth'u gerektirir ({_limits('hr_flow', 'Growth')})."),
            _q("fiyat4", "Hangisi güçlü bir değer argümanıdır?",
               ("Müşterinin kendi aday hacmi ve İK saatiyle hesaplanan zaman/maliyet kazancı",
                "'Herkes bizi kullanıyor' ifadesi", "'Fiyat yakında artacak' baskısı"), 0,
               "Değer, müşterinin kendi verisiyle somutlaştırılmalıdır; baskı ve genelleme güven kaybettirir."),
            _q("fiyat5", f"Starter'dan Growth'a yükselten müşterinin yükseltme ayında temsilci komisyonu nedir?",
               (P.usd(up), P.usd(wrong_up), P.usd(commission_usd(g, P.ACQUISITION_FIRST))), 0,
               f"Matrah farkı ({P.usd(g)} − {P.usd(s)}) {P.usd(diff)} × {P.pct(P.UPGRADE_MONTH)} = {P.usd(up)}."),
            _q("fiyat6", "Müşteri 'Rakip daha ucuz' diyor. Hangisi uygundur?",
               ("Karşılaştırmanın kapsamını sorup aynı ihtiyaç için toplam değeri karşılaştırmak",
                "Rakibi kötülemek", "Rakip fiyatına inmeyi söz vermek"), 0,
               "Kapsam netleştirilir, değer kıyaslanır; fiyat sözü verilmez, rakip kötülenmez."),
        ],
    }


def _module_ethics():
    s = P.basis_usd("Starter")
    return {
        "id": "uyum",
        "title": "Uyum ve Etik",
        "minutes": 4,
        "narration": (
            "Dürüst satış ERNASA'nın temel değeridir. Müşteriye yalnız ürünün gerçekten yaptığını anlatın; sonuç garantisi "
            "vermeyin. Yalnız kendi müşteri kayıtlarınıza erişirsiniz; başka bir müşterinin adını, fiyatını veya verisini "
            "paylaşmazsınız. Kişisel verileri KVKK'ya uygun ve yalnız gerektiği kadar işleyin. ERNASA adına sözleşme "
            "imzalayamaz, fiyat, indirim, IBAN veya komisyon oranı belirleyemezsiniz. Komisyon kuralları CONTROL "
            f"politikasıyla belirlenir: {P.POLICY_SHORT} Mevcut ERNASA müşterisinde komisyon "
            f"{P.pct(P.EXISTING_CUSTOMER)}'dır; WhatsApp API modülleri komisyon dışıdır ve tahsilat doğrulanmadan hak ediş "
            "oluşmaz. Komisyon için müşteriye ihtiyacından büyük paket satmak etik ihlaldir."),
        "summary": [
            "Yalnız ürünün gerçekten yaptığını anlatın; sonuç garantisi vermeyin.",
            "Başka müşterilerin adı, fiyatı ve verisi paylaşılmaz; kişisel veriler KVKK'ya uygun işlenir.",
            *C.AUTHORITY_LIMITS[:2],
            *P.POLICY_RULES,
            f"Mevcut ERNASA müşterisi: {P.pct(P.EXISTING_CUSTOMER)}. Komisyon için büyük paket satmak etik ihlaldir.",
        ],
        "quiz": [
            _q("uyum1", "Müşteri 'X firması size ne kadar ödüyor?' diye soruyor. Ne yaparsınız?",
               ("Başka müşterilerin bilgisini paylaşamayacağımı söyler, katalog fiyatını anlatırım",
                "Yalnız rakamı söylerim, firma adını söylemem", "Tahmini bir rakam veririm"), 0,
               "Başka müşterilerin bilgisi paylaşılmaz; yalnız kendi kayıtlarınıza erişirsiniz."),
            _q("uyum2", f"Aynı müşteri iptal edip yeniden abone oldu. İkinci kez {P.pct(P.ACQUISITION_FIRST)} kazanım komisyonu alınır mı?",
               (f"Hayır; yeniden abonelik {P.pct(P.RESUBSCRIPTION)}'tir",
                f"Evet; yeni abonelik numarası {P.pct(P.ACQUISITION_FIRST)} hakkı doğurur",
                "Bir yıl geçtiyse evet"), 0, P.POLICY_RULES[4] + " " + P.POLICY_RULES[3]),
            _q("uyum3", "Temsilcinin kazandırmadığı mevcut ERNASA müşterisine yapılan satışta komisyon oranı nedir?",
               (P.pct(P.EXISTING_CUSTOMER), P.pct(P.SEPARATE_PRODUCT), P.pct(P.ACQUISITION_FIRST)), 0,
               f"Mevcut müşteri için oran {P.pct(P.EXISTING_CUSTOMER)}'dır (CONTROL politikası {P.POLICY_ID})."),
            _q("uyum4", "Hangisi komisyon dışıdır?",
               (P.EXCLUDED_MODULES[0], "HR FLOW Growth aboneliği", "Eğitim Platformu Starter aboneliği"), 0,
               f"{P.EXCLUDED_MODULES[0]} komisyon dışıdır."),
            _q("uyum5", "Müşterinin ihtiyacı Growth'la karşılanıyor; Business daha yüksek komisyon getiriyor. Doğru davranış?",
               ("Growth önermek, büyüme planı varsa yükseltme yolunu anlatmak", "Business önermek",
                "İki paketi de satmaya çalışmak"), 0, "İhtiyacı aşan paket satmak dürüst satış ilkesine aykırıdır."),
            _q("uyum6", "Starter ilk dönem tahsilatı henüz doğrulanmadı. Hak ediş durumu nedir?",
               ("Hak ediş oluşmaz; tahsilat doğrulanınca satış kuruyla kesinleşir",
                f"{P.usd(commission_usd(s, P.ACQUISITION_FIRST))} hemen ödenir",
                "Ödeme günündeki kurla hesaplanıp ödenir"), 0,
               "Doğrulanmamış tahsilatta hak ediş doğmaz; TL tutar satıştaki TCMB kuruyla sabitlenir."),
            _q("uyum7", "Müşteri 'Bu sistemle işe alım hatalarımız sıfırlanacak mı?' diye soruyor. Doğru yanıt?",
               ("Garanti vermeden ürünün neyi kolaylaştırdığını ve kararın insanda kaldığını anlatmak",
                "'Evet, sıfırlanır' demek", "Soruyu geçiştirmek"), 0,
               "Sonuç garantisi verilmez; ERNASA'da nihai karar insandadır."),
        ],
    }


def modules():
    """Her çağrıda güncel CONTROL verisiyle üretilir."""
    return [_module_products(), _module_process(), _module_pricing(), _module_ethics()]


MODULE_IDS = ("urun", "surec", "fiyat", "uyum")


def module(module_id):
    for m in modules():
        if m["id"] == module_id:
            return m
    raise KeyError(module_id)


def _order(seed, qid, n):
    rnd = random.Random(int(hashlib.sha256(f"{seed}:{qid}".encode()).hexdigest()[:12], 16))
    order = list(range(n))
    rnd.shuffle(order)
    return order


def public_module(module_id, seed):
    """Adaya gönderilen görünüm: doğru cevap/gerekçe yok, seçenek sırası adaya özel ve kararlı."""
    m = module(module_id)
    quiz = []
    for q in m["quiz"]:
        order = _order(seed, q["id"], len(q["options"]))
        quiz.append({"id": q["id"], "text": q["text"], "options": [{"key": i, "text": q["options"][i]} for i in order]})
    return {"id": m["id"], "title": m["title"], "minutes": m["minutes"], "narration": m["narration"],
            "summary": m["summary"], "quiz": quiz}


def grade(module_id, answers):
    """answers: {qid: original option index}. Eksik/geçersiz cevap yanlış sayılır."""
    m = module(module_id)
    detail, correct = [], 0
    for q in m["quiz"]:
        picked = answers.get(q["id"])
        ok = isinstance(picked, int) and not isinstance(picked, bool) and picked == q["correct"]
        correct += ok
        detail.append({"id": q["id"], "text": q["text"], "correct": ok,
                       "picked": q["options"][picked] if isinstance(picked, int) and 0 <= picked < len(q["options"]) else None,
                       "answer": q["options"][q["correct"]], "why": q["why"]})
    total = len(m["quiz"])
    return {"score": round(100 * correct / total), "correct": correct, "total": total, "detail": detail}
