"""ERNASA CONTROL · tek yetkili komisyon politikası (EK-1 Sürüm 2, 28.11.2026 · kurucu onayı 03.12.2026).

Bu modül ticari kuralların TEK tanımıdır. Ödeme motoru (sales._book), CONTROL/Sales Hub ekranları,
komisyon raporları ve ERNASA Akademi (ders, soru bankası, sınav, SSS, komisyon simülasyonu) oranları,
açıklamaları ve örnekleri buradan okur; başka bir modülde oran veya fiyat tanımlanmaz. Fiyatlar ve
komisyon matrahları merkezi katalogdadır (billing_catalog). Burada yapılan bir değişiklik bir sonraki
yayında bütün modüllere aynı anda yansır; kesinleşmiş hak edişler saklanan anlık görüntüden okunur ve
geriye dönük yeniden hesaplanmaz.
"""
from decimal import Decimal, ROUND_HALF_UP

from .billing_catalog import EDUCATION, HR_FLOW, commission_usd, fixed_try_minor, sale_price_usd  # noqa: F401

POLICY_ID = "2026-12-03b"
CONTRACT_ANNEX = "EK-1 Sürüm 2 (28.11.2026)"

# Oranlar (yüzde) — 28.11.2026 tarihli EK-1 Sürüm 2; kurucu onayı 03.12.2026 (önceki %0 talimatları iptal).
# Başka hiçbir modül oran tanımlamaz.
ACQUISITION_FIRST = 25      # temsilcinin kazandırdığı yeni müşterinin ilk ürünü, ilk tahsil edilen dönem
ACQUISITION_LATER = 5       # aynı aboneliğin sonraki uygun dönemleri
UPGRADE_MONTH = 2           # paket yükseltme ayı: eski → yeni paket komisyon matrahlarının POZİTİF FARKI üzerinden
UPGRADE_LATER = 5           # yükseltme sonrası uygun dönemler (yeni paketin matrahı); yükseltme ayında ayrıca ödenmez
SECOND_PRODUCT_FIRST = 5    # aynı müşterinin ikinci ürünü: ilk abonelik dönemi dahil
SECOND_PRODUCT_LATER = 5    # ikinci ürünün sonraki uygun dönemleri
REACQUISITION_FIRST = 25    # kurucu kuralı 03.12.2026: önceki abonelik gerçekten sona ermiş, müşteri farklı takvim ayında
                            # yeniden kazanılmış → ilk tahsilat; sonraki dönemler ACQUISITION_LATER
RESUBSCRIPTION = 5          # aynı takvim ayında iptal-yeniden abonelik, aktif aboneliğin uzatılması, kesintisiz devam
EXISTING_CUSTOMER = 0       # temsilcinin kazandırmadığı (mevcut) müşteri
EXCLUDED_MODULES = ("WhatsApp API modülleri",)

# Prim kampanyası (kurucu talimatı 03.12.2026). Tanım burada; ETKİNLEŞTİRME yalnız CONTROL'de kurucu onayıyla
# (control/campaigns.py). Satış tutarı KDV hariç USD satış fiyatıdır (doğrulanmış tahsilatlar); KDV dahil değildir.
CAMPAIGN_ID = "ilk-60-gun-5000"
CAMPAIGN_WINDOW_DAYS = 60
CAMPAIGN_THRESHOLD_USD = Decimal("5000")
CAMPAIGN_BONUS_USD = Decimal("500")
CAMPAIGN_CLOSED = True      # kurucu kararı 03.12.2026: eski 60 günlük kampanya kapalı; yerine aylık başarı primi
EXAMPLE_FX = Decimal("50.77")   # eğitim örneklerindeki temsilî TCMB satış kuru (kesin hak ediş değildir)


def pct_text(fraction):
    """0.0899 → '8,99' (oran metni katalog değerinden üretilir)."""
    value = (Decimal(fraction) * 100).quantize(Decimal("0.01")).normalize()
    return f"{value:f}".replace(".", ",")


def pct(rate):
    return f"%{rate}"


def usd(value):
    text = f"{Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"
    return "$" + text.replace(",", "X").replace(".", ",").replace("X", ".")


def tr_money(value):
    return f"{Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def try_text(minor):
    minor = int(minor)
    return f"{minor // 100:,}".replace(",", ".") + f",{minor % 100:02d} TL"


def upgrade_month_text():
    return (f"eski ve yeni paketin komisyon matrahları arasındaki pozitif fark üzerinden {pct(UPGRADE_MONTH)} "
            f"(bu ay ayrıca {pct(UPGRADE_LATER)} ödenmez)")


def second_product_text():
    if SECOND_PRODUCT_FIRST == SECOND_PRODUCT_LATER:
        return f"ilk abonelik dönemi dahil her uygun dönem {pct(SECOND_PRODUCT_LATER)}"
    return f"ilk abonelik dönemi {pct(SECOND_PRODUCT_FIRST)}, sonraki uygun dönemler {pct(SECOND_PRODUCT_LATER)}"


def upgrade_commission_usd(old_basis, new_basis):
    """Yükseltme ayı komisyonu: (yeni − eski) pozitif matrah farkı × UPGRADE_MONTH; fark yoksa 0 (CONTROL incelemesi)."""
    difference = Decimal(str(new_basis)) - Decimal(str(old_basis))
    return commission_usd(difference, UPGRADE_MONTH) if difference > 0 else Decimal("0.00")


# --------------------------------------------------------------------------- tek ifade (bütün ekranlar)
# Metinler her okunuşta güncel oranlardan üretilir (modül düzeyi __getattr__): POLICY_RULES, POLICY_SHORT,
# CONTRACT_RATES ve SIMULATION hiçbir yerde ayrıca yazılmaz.
def _rules():
    return (
        f"Yeni müşterinin ilk ürün aboneliği: ilk tahsil edilen dönem {pct(ACQUISITION_FIRST)}, sonraki uygun dönemler {pct(ACQUISITION_LATER)}.",
        f"Paket yükseltme ayı: {upgrade_month_text()}; sonraki uygun dönemler yeni paketin matrahı üzerinden {pct(UPGRADE_LATER)}.",
        f"Temsilcinin kazandırdığı müşteriye satılan ikinci ürün: {second_product_text()}.",
        f"Yeniden abonelik: önceki abonelik gerçekten sona ermiş ve müşteri farklı bir takvim ayında (Türkiye saati) yeniden "
        f"kazanılmışsa ilk tahsilat {pct(REACQUISITION_FIRST)}, sonraki dönemler {pct(ACQUISITION_LATER)}. Aynı takvim ayında iptal ve "
        f"yeniden abonelik yeni satış sayılmaz ({pct(RESUBSCRIPTION)}); aktif aboneliğin uzatılması ve kesintisiz yenileme "
        f"{pct(RESUBSCRIPTION)}. Bu gerçek yeniden kazanım dışında aynı müşteriye ikinci kez {pct(ACQUISITION_FIRST)} uygulanmaz.",
        f"Temsilcinin kazandırmadığı mevcut müşteri: {pct(EXISTING_CUSTOMER)}. Özel projelerde komisyon CONTROL tarafından belirlenir.",
        "Komisyon matrahı merkezi katalogdaki USD tutarıdır; ödeme kuruluşu ve banka maliyetleri ile KDV matraha dahil değildir. "
        f"{EXCLUDED_MODULES[0]} komisyon dışıdır. Tahsilat doğrulanmadan hak ediş oluşmaz.",
        "Kısmi iadede komisyon ve başarı primi matrahı gerçek tahsilat tutarına göre düzeltilir; önceki kayıtlar silinmez.",
        "Aylık başarı primi normal komisyondan bağımsız ek kazançtır (kilitli tarife, yürürlük 01.01.2027); kuralları "
        "CONTROL › Başarı primi sekmesindedir. Eski 60 günlük kampanya kapalıdır.",
    )


def _short():
    return (f"Komisyon (USD): ilk ürün {pct(ACQUISITION_FIRST)}, sonraki dönemler {pct(ACQUISITION_LATER)} · paket yükseltme ayı "
            f"matrah farkı × {pct(UPGRADE_MONTH)}, sonra yeni paket × {pct(UPGRADE_LATER)} · ikinci ürün {second_product_text()} · "
            f"farklı ayda gerçek yeniden kazanım {pct(REACQUISITION_FIRST)}, aynı ay içinde iptal-yeniden abonelik {pct(RESUBSCRIPTION)} · "
            f"{EXCLUDED_MODULES[0]} komisyon dışı.")


def _contract_rates():
    return (f"ilk ürün aboneliğinin ilk dönemi {pct(ACQUISITION_FIRST)}, sonraki dönemler {pct(ACQUISITION_LATER)}; paket yükseltme ayı "
            f"{upgrade_month_text()}, sonrası yeni paketin matrahı üzerinden {pct(UPGRADE_LATER)}; ikinci ürün {second_product_text()}; "
            f"önceki aboneliği gerçekten sona ermiş müşterinin farklı takvim ayında yeniden kazanılmasında ilk tahsilat "
            f"{pct(REACQUISITION_FIRST)}, sonrası {pct(ACQUISITION_LATER)}; aynı ay içinde iptal-yeniden abonelik {pct(RESUBSCRIPTION)}; "
            f"kısmi iadede komisyon gerçek tahsilata göre düzeltilir; özel projelerde CONTROL kararı.")


def _simulation():
    """Akademi komisyon simülasyonu için işlem türleri."""
    return (
        {"id": "acquisition_first", "label": "Yeni müşteri · ilk ürün, ilk dönem", "rate": ACQUISITION_FIRST, "basis": "plan"},
        {"id": "acquisition_later", "label": "Aynı aboneliğin sonraki uygun dönemi", "rate": ACQUISITION_LATER, "basis": "plan"},
        {"id": "upgrade_month", "label": "Paket yükseltme ayı (matrah farkı)", "rate": UPGRADE_MONTH, "basis": "difference"},
        {"id": "upgrade_later", "label": "Yükseltme sonrası uygun dönem (yeni paket)", "rate": UPGRADE_LATER, "basis": "plan"},
        {"id": "second_product_first", "label": "İkinci ürün · ilk abonelik dönemi", "rate": SECOND_PRODUCT_FIRST, "basis": "plan"},
        {"id": "second_product_later", "label": "İkinci ürün · sonraki uygun dönem", "rate": SECOND_PRODUCT_LATER, "basis": "plan"},
        {"id": "reacquisition", "label": "Sona ermiş abonelik · farklı ayda yeniden kazanım (ilk tahsilat)", "rate": REACQUISITION_FIRST, "basis": "plan"},
        {"id": "resubscription", "label": "Aynı ay içinde iptal-yeniden abonelik / aktif aboneliğin uzatılması", "rate": RESUBSCRIPTION, "basis": "plan"},
        {"id": "existing_customer", "label": "Temsilcinin kazandırmadığı mevcut müşteri", "rate": EXISTING_CUSTOMER, "basis": "plan"},
        {"id": "excluded_module", "label": EXCLUDED_MODULES[0], "rate": None, "basis": "none"},
        {"id": "project", "label": "Tek seferlik özel proje (CONTROL kararı)", "rate": None, "basis": "none"},
    )


_DYNAMIC = {"POLICY_RULES": _rules, "POLICY_SHORT": _short, "CONTRACT_RATES": _contract_rates, "SIMULATION": _simulation}


def __getattr__(name):
    if name in _DYNAMIC:
        return _DYNAMIC[name]()
    raise AttributeError(name)


def plan(name, product="hr_flow"):
    plans = HR_FLOW if product == "hr_flow" else EDUCATION
    return next(p for p in plans if p.name == name)


def basis_usd(name, product="hr_flow"):
    return plan(name, product).commission_usd


def upgrade_examples():
    """Katalogdaki yukarı yönlü HR FLOW paket değişiklikleri: (eski, yeni, yükseltme ayı USD, sonraki dönem USD)."""
    out = []
    for i, old in enumerate(HR_FLOW):
        for new in HR_FLOW[i + 1:]:
            out.append((old.name, new.name, upgrade_commission_usd(old.commission_usd, new.commission_usd),
                        commission_usd(new.commission_usd, UPGRADE_LATER)))
    return out


def calculation_examples(fx=EXAMPLE_FX):
    """Sales Hub ve Akademi'deki komisyon hesaplama örnekleri (USD → satış kuruyla sabit TL)."""
    s, g = basis_usd("Starter"), basis_usd("Growth")
    edu = basis_usd("Starter", "education")
    rows = (
        ("Yeni müşteri, Starter, ilk ay", s, ACQUISITION_FIRST),
        ("Aynı abonelik, sonraki ay", s, ACQUISITION_LATER),
        ("Starter → Growth yükseltme ayı (matrah farkı)", g - s, UPGRADE_MONTH),
        ("Yükseltmeden sonraki ay (Growth)", g, UPGRADE_LATER),
        ("HR FLOW müşterisine ikinci ürün Eğitim Starter, ilk ay", edu, SECOND_PRODUCT_FIRST),
        ("İkinci ürün Eğitim Starter, sonraki ay", edu, SECOND_PRODUCT_LATER),
        ("Aynı ay içinde iptal edip yeniden Starter", s, RESUBSCRIPTION),
        ("Aboneliği sona erdikten sonra farklı ayda yeniden Starter (ilk tahsilat)", s, REACQUISITION_FIRST),
    )
    out = []
    for label, basis, rate in rows:
        value = commission_usd(basis, rate)
        out.append((label, f"{usd(basis)} × {pct(rate)} = {usd(value)}", f"{tr_money(fx)} TL", try_text(fixed_try_minor(value, fx))))
    return out


def campaign_text():
    return (f"Eski {CAMPAIGN_WINDOW_DAYS} günlük kampanya ({usd(CAMPAIGN_THRESHOLD_USD)} satış → {usd(CAMPAIGN_BONUS_USD)} prim) "
            "kurucu kararıyla (03.12.2026) kapalıdır ve etkinleştirilemez; aylık başarı primiyle mükerrer ödeme yapılmaz.")


def success_bonus_plan(rows):
    """60 günlük plan için aylık başarı primi tahmini (CONTROL success_bonus kademeleri). Uygun matrah: planlanan ilk ürün
    ve ikinci ürün satışlarının komisyon matrahı (KDV hariç USD); 60 gün = 2 takvim ayı varsayımıyla aylık ortalama."""
    from . import success_bonus as sb
    basis = sum((Decimal(r["basis_usd"]) * int(r["count"]) for r in rows), Decimal("0"))
    monthly = (basis / 2).quantize(Decimal("0.01"))
    t = sb.tier(monthly)
    return {"text": "Aylık başarı primi: " + " ".join(sb.RULES[:4]) + " " + campaign_text(),
            "plan_basis_usd": str(basis), "monthly_average_basis_usd": str(monthly), "monthly_bonus_usd": str(t["bonus"]),
            "estimate_60_days_usd": str(t["bonus"] * 2), "effective_month": sb.EFFECTIVE_MONTH}


def plan_expectation(sales):
    """60 günlük plan için CONTROL hesabı. sales: [(ürün, paket, adet, 'first'|'second')].
    Gelir = KDV hariç ilk aylık satış fiyatı; komisyon = ilk ürün ilk dönem ACQUISITION_FIRST, ikinci ürün
    SECOND_PRODUCT_FIRST (her ikisi de komisyon matrahı üzerinden). Döner: (gelir USD, komisyon USD, satır ayrıntısı)."""
    revenue, commission, rows = Decimal("0"), Decimal("0"), []
    for product, name, count, mode in sales:
        p = plan(name, product)
        rate = SECOND_PRODUCT_FIRST if mode == "second" else ACQUISITION_FIRST
        line_rev = p.monthly_usd * count
        line_com = commission_usd(p.commission_usd, rate) * count
        revenue += line_rev
        commission += line_com
        rows.append({"product": product, "plan": name, "count": count, "mode": mode, "price_usd": str(p.monthly_usd),
                     "basis_usd": str(p.commission_usd), "rate": rate, "revenue_usd": str(line_rev), "commission_usd": str(line_com)})
    return revenue, commission, rows


def catalog_bases_text():
    return " · ".join(f"{p.name} {usd(p.commission_usd)}" for p in HR_FLOW)


def fingerprint():
    """Politika + katalog parmak izi; içerik önbellekleri bu değer değişince yenilenir."""
    import hashlib
    raw = repr((POLICY_ID, ACQUISITION_FIRST, ACQUISITION_LATER, UPGRADE_MONTH, UPGRADE_LATER, SECOND_PRODUCT_FIRST,
                SECOND_PRODUCT_LATER, REACQUISITION_FIRST, RESUBSCRIPTION, EXISTING_CUSTOMER, EXCLUDED_MODULES, HR_FLOW, EDUCATION))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]
