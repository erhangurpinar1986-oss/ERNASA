"""ERNASA CONTROL · tek yetkili komisyon politikası (onaylı politika 2026-11-27).

Bu modül ticari kuralların TEK tanımıdır. Ödeme motoru (sales._book), CONTROL/Sales Hub ekranları,
komisyon raporları ve ERNASA Akademi (ders, soru bankası, sınav, SSS, komisyon simülasyonu) oranları,
açıklamaları ve örnekleri buradan okur; başka bir modülde oran veya fiyat tanımlanmaz. Fiyatlar ve
komisyon matrahları merkezi katalogdadır (billing_catalog). Burada yapılan bir değişiklik bir sonraki
yayında bütün modüllere aynı anda yansır; kesinleşmiş hak edişler saklanan anlık görüntüden okunur ve
geriye dönük yeniden hesaplanmaz.
"""
from decimal import Decimal, ROUND_HALF_UP

from .billing_catalog import EDUCATION, HR_FLOW, commission_usd, fixed_try_minor, sale_price_usd  # noqa: F401

POLICY_ID = "2026-12-02"

# Oranlar (yüzde) — kurucu kararı 02.12.2026. Başka hiçbir modül oran tanımlamaz.
ACQUISITION_FIRST = 25      # temsilcinin kazandırdığı yeni müşterinin ilk ürünü, ilk tahsil edilen dönem
ACQUISITION_LATER = 5       # aynı aboneliğin sonraki uygun dönemleri
UPGRADE_MONTH = 0           # paket yükseltme ayı
UPGRADE_LATER = 5           # yükseltme sonrası uygun dönemler (yeni paketin matrahı)
SECOND_PRODUCT_FIRST = 0    # ikinci (ayrı) ürünün ilk abonelik dönemi
SECOND_PRODUCT_LATER = 5    # ikinci ürünün sonraki uygun dönemleri
RESUBSCRIPTION = 5          # iptal sonrası yeniden abonelik (mevcut CONTROL kuralı; süre fark etmez)
EXISTING_CUSTOMER = 0       # temsilcinin kazandırmadığı (mevcut) müşteri
EXCLUDED_MODULES = ("WhatsApp API modülleri",)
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


# --------------------------------------------------------------------------- tek ifade (bütün ekranlar)
# Metinler her okunuşta güncel oranlardan üretilir (modül düzeyi __getattr__): POLICY_RULES, POLICY_SHORT,
# CONTRACT_RATES ve SIMULATION hiçbir yerde ayrıca yazılmaz.
def _rules():
    return (
        f"Yeni müşterinin ilk ürün aboneliği: ilk tahsil edilen dönem {pct(ACQUISITION_FIRST)}, sonraki uygun dönemler {pct(ACQUISITION_LATER)}.",
        f"Paket yükseltme ayı: {pct(UPGRADE_MONTH)}; sonraki uygun dönemler yeni paketin matrahı üzerinden {pct(UPGRADE_LATER)}.",
        f"Temsilcinin kazandırdığı müşteriye satılan ikinci ürün: ilk abonelik dönemi {pct(SECOND_PRODUCT_FIRST)}, "
        f"sonraki uygun dönemler {pct(SECOND_PRODUCT_LATER)}.",
        f"Aboneliğini iptal edip yeniden başlatan müşteri (süre fark etmez): {pct(RESUBSCRIPTION)}; aynı müşteriye ikinci kez "
        f"{pct(ACQUISITION_FIRST)} uygulanmaz.",
        f"Temsilcinin kazandırmadığı mevcut müşteri: {pct(EXISTING_CUSTOMER)}. Özel projelerde komisyon CONTROL tarafından belirlenir.",
        "Komisyon matrahı merkezi katalogdaki USD tutarıdır; ödeme kuruluşu ve banka maliyetleri ile KDV matraha dahil değildir. "
        f"{EXCLUDED_MODULES[0]} komisyon dışıdır. Tahsilat doğrulanmadan hak ediş oluşmaz.",
    )


def _short():
    return (f"Komisyon (USD): ilk ürün {pct(ACQUISITION_FIRST)}, sonraki dönemler {pct(ACQUISITION_LATER)} · paket yükseltme ayı "
            f"{pct(UPGRADE_MONTH)}, sonra {pct(UPGRADE_LATER)} · ikinci ürün ilk dönem {pct(SECOND_PRODUCT_FIRST)}, sonra "
            f"{pct(SECOND_PRODUCT_LATER)} · yeniden abonelik {pct(RESUBSCRIPTION)} · {EXCLUDED_MODULES[0]} komisyon dışı.")


def _contract_rates():
    return (f"ilk ürün aboneliğinin ilk dönemi {pct(ACQUISITION_FIRST)}, sonraki dönemler {pct(ACQUISITION_LATER)}; paket yükseltme ayı "
            f"{pct(UPGRADE_MONTH)}, sonrası {pct(UPGRADE_LATER)}; ikinci ürünün ilk dönemi {pct(SECOND_PRODUCT_FIRST)}, sonraki dönemler "
            f"{pct(SECOND_PRODUCT_LATER)}; yeniden abonelik {pct(RESUBSCRIPTION)}; özel projelerde CONTROL kararı.")


def _simulation():
    """Akademi komisyon simülasyonu için işlem türleri."""
    return (
        {"id": "acquisition_first", "label": "Yeni müşteri · ilk ürün, ilk dönem", "rate": ACQUISITION_FIRST, "basis": "plan"},
        {"id": "acquisition_later", "label": "Aynı aboneliğin sonraki uygun dönemi", "rate": ACQUISITION_LATER, "basis": "plan"},
        {"id": "upgrade_month", "label": "Paket yükseltme ayı", "rate": UPGRADE_MONTH, "basis": "plan"},
        {"id": "upgrade_later", "label": "Yükseltme sonrası uygun dönem (yeni paket)", "rate": UPGRADE_LATER, "basis": "plan"},
        {"id": "second_product_first", "label": "İkinci ürün · ilk abonelik dönemi", "rate": SECOND_PRODUCT_FIRST, "basis": "plan"},
        {"id": "second_product_later", "label": "İkinci ürün · sonraki uygun dönem", "rate": SECOND_PRODUCT_LATER, "basis": "plan"},
        {"id": "resubscription", "label": "İptal sonrası yeniden abonelik", "rate": RESUBSCRIPTION, "basis": "plan"},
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
    p = plan(name, product)
    return p.commission_usd if product == "hr_flow" else p.monthly_usd


def upgrade_examples():
    """Katalogdaki yukarı yönlü HR FLOW paket değişiklikleri: (eski, yeni, yükseltme ayı USD, sonraki dönem USD)."""
    out = []
    for i, old in enumerate(HR_FLOW):
        for new in HR_FLOW[i + 1:]:
            out.append((old.name, new.name, commission_usd(new.commission_usd, UPGRADE_MONTH),
                        commission_usd(new.commission_usd, UPGRADE_LATER)))
    return out


def calculation_examples(fx=EXAMPLE_FX):
    """Sales Hub ve Akademi'deki komisyon hesaplama örnekleri (USD → satış kuruyla sabit TL)."""
    s, g = basis_usd("Starter"), basis_usd("Growth")
    edu = basis_usd("Starter", "education")
    rows = (
        ("Yeni müşteri, Starter, ilk ay", s, ACQUISITION_FIRST),
        ("Aynı abonelik, sonraki ay", s, ACQUISITION_LATER),
        ("Starter → Growth yükseltme ayı", g, UPGRADE_MONTH),
        ("Yükseltmeden sonraki ay (Growth)", g, UPGRADE_LATER),
        ("HR FLOW müşterisine ikinci ürün Eğitim Starter, ilk ay", edu, SECOND_PRODUCT_FIRST),
        ("İkinci ürün Eğitim Starter, sonraki ay", edu, SECOND_PRODUCT_LATER),
        ("İptalden 1 yıl sonra yeniden Starter", s, RESUBSCRIPTION),
    )
    out = []
    for label, basis, rate in rows:
        value = commission_usd(basis, rate)
        out.append((label, f"{usd(basis)} × {pct(rate)} = {usd(value)}", f"{tr_money(fx)} TL", try_text(fixed_try_minor(value, fx))))
    return out


def catalog_bases_text():
    return " · ".join(f"{p.name} {usd(p.commission_usd)}" for p in HR_FLOW)


def fingerprint():
    """Politika + katalog parmak izi; içerik önbellekleri bu değer değişince yenilenir."""
    import hashlib
    raw = repr((POLICY_ID, ACQUISITION_FIRST, ACQUISITION_LATER, UPGRADE_MONTH, UPGRADE_LATER, SECOND_PRODUCT_FIRST,
                SECOND_PRODUCT_LATER, RESUBSCRIPTION, EXISTING_CUSTOMER, EXCLUDED_MODULES, HR_FLOW, EDUCATION))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]
