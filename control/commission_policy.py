"""ERNASA CONTROL · tek yetkili komisyon politikası (onaylı politika 2026-11-27).

Bu modül ticari kuralların TEK tanımıdır. Ödeme motoru (sales._book), CONTROL/Sales Hub ekranları,
komisyon raporları ve ERNASA Akademi (ders, soru bankası, sınav, SSS, komisyon simülasyonu) oranları,
açıklamaları ve örnekleri buradan okur; başka bir modülde oran veya fiyat tanımlanmaz. Fiyatlar ve
komisyon matrahları merkezi katalogdadır (billing_catalog). Burada yapılan bir değişiklik bir sonraki
yayında bütün modüllere aynı anda yansır; kesinleşmiş hak edişler saklanan anlık görüntüden okunur ve
geriye dönük yeniden hesaplanmaz.
"""
from decimal import Decimal, ROUND_HALF_UP

from .billing_catalog import EDUCATION, HR_FLOW, commission_usd, fixed_try_minor

POLICY_ID = "2026-11-27"

# Oranlar (yüzde). Değerler onaylı CONTROL politikasıdır; Akademi veya başka modül bunları değiştiremez.
ACQUISITION_FIRST = 25      # temsilcinin kazandırdığı yeni müşterinin ilk ürün aboneliği, ilk tahsil edilen dönem
ACQUISITION_LATER = 5       # aynı aboneliğin sonraki uygun dönemleri
UPGRADE_MONTH = 2           # paket yükseltme ayı: eski → yeni paket USD matrah FARKI üzerinden
UPGRADE_LATER = 5           # yükseltme sonrası uygun dönemler: yeni paket matrahı üzerinden
SEPARATE_PRODUCT = 5        # ayrı ürün / ek ürün aboneliği: ilk tahsil edilen dönemden itibaren
RESUBSCRIPTION = SEPARATE_PRODUCT  # iptal sonrası yeniden abonelik: ödeme motoru ayrı ürünle aynı kuralı uygular
EXISTING_CUSTOMER = 0       # temsilcinin kazandırmadığı (mevcut) müşteri
EXCLUDED_MODULES = ("WhatsApp API modülleri",)
EXAMPLE_FX = Decimal("50.77")   # eğitim örneklerindeki temsilî TCMB satış kuru (kesin hak ediş değildir)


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
        f"Yeni müşterinin ilk uygun ürün aboneliği: ilk tahsil edilen dönem {pct(ACQUISITION_FIRST)}, sonraki uygun dönemler {pct(ACQUISITION_LATER)}.",
        f"Paket yükseltme ayı: eski ve yeni paketin USD komisyon matrahı farkı üzerinden {pct(UPGRADE_MONTH)} (yeni paketin tamamı üzerinden değil); "
        f"sonraki uygun dönemler yeni paketin matrahı üzerinden {pct(UPGRADE_LATER)}.",
        f"Temsilcinin kazandırdığı müşteriye sonradan satılan ayrı ürün abonelikleri: ilk tahsil edilen dönemden itibaren {pct(SEPARATE_PRODUCT)}.",
        f"Aboneliğini iptal edip yeniden başlatan müşteri (30 gün, 60 gün, 6 ay, 1 yıl… süre fark etmez): {pct(RESUBSCRIPTION)}.",
        f"Aynı müşteriye ikinci kez {pct(ACQUISITION_FIRST)} müşteri kazanım komisyonu uygulanmaz.",
        "Komisyon matrahları ve oranları USD bazındadır; KDV ve fiyata dahil ödeme sistemi maliyetleri matraha dahil değildir. "
        f"{EXCLUDED_MODULES[0]} komisyon dışıdır. Tahsilat doğrulanmadan hak ediş oluşmaz.",
    )


def _short():
    return (f"Komisyon (USD): ilk ürün aboneliği {pct(ACQUISITION_FIRST)}, sonraki dönemler {pct(ACQUISITION_LATER)} · "
            f"paket yükseltme ayı matrah farkının {pct(UPGRADE_MONTH)}'si, sonra {pct(UPGRADE_LATER)} · ayrı ürün ve yeniden "
            f"abonelik {pct(SEPARATE_PRODUCT)} · aynı müşteriye ikinci kez {pct(ACQUISITION_FIRST)} yok.")


def _contract_rates():
    return (f"ilk ürün aboneliği {pct(ACQUISITION_FIRST)} ve devamı {pct(ACQUISITION_LATER)}; paket yükseltme ayı matrah "
            f"farkının {pct(UPGRADE_MONTH)}’si, sonrası {pct(UPGRADE_LATER)}; ayrı ürün ve yeniden abonelik {pct(SEPARATE_PRODUCT)}.")


def _simulation():
    """Akademi komisyon simülasyonu için işlem türleri (basis: plan | difference | none)."""
    return (
        {"id": "acquisition_first", "label": "Yeni müşteri · ilk ürün aboneliği, ilk dönem", "rate": ACQUISITION_FIRST, "basis": "plan"},
        {"id": "acquisition_later", "label": "Aynı aboneliğin sonraki uygun dönemi", "rate": ACQUISITION_LATER, "basis": "plan"},
        {"id": "upgrade_month", "label": "Paket yükseltme ayı (matrah farkı üzerinden)", "rate": UPGRADE_MONTH, "basis": "difference"},
        {"id": "upgrade_later", "label": "Yükseltme sonrası uygun dönem (yeni paket)", "rate": UPGRADE_LATER, "basis": "plan"},
        {"id": "separate_product", "label": "Ayrı ürün aboneliği (ilk dönemden itibaren)", "rate": SEPARATE_PRODUCT, "basis": "plan"},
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


def upgrade_commission(old_name, new_name):
    """Yükseltme ayı komisyonu: pozitif USD matrah farkı × UPGRADE_MONTH (ödeme motoruyla aynı hesap)."""
    diff = basis_usd(new_name) - basis_usd(old_name)
    return diff, commission_usd(diff, UPGRADE_MONTH)


def upgrade_examples():
    """Katalogdaki bütün yukarı yönlü HR FLOW paket değişiklikleri: (eski, yeni, fark USD, komisyon USD)."""
    out = []
    for i, old in enumerate(HR_FLOW):
        for new in HR_FLOW[i + 1:]:
            diff, value = upgrade_commission(old.name, new.name)
            out.append((old.name, new.name, diff, value))
    return out


def calculation_examples(fx=EXAMPLE_FX):
    """Sales Hub ve Akademi'deki komisyon hesaplama örnekleri (USD → satış kuruyla sabit TL)."""
    s, g = basis_usd("Starter"), basis_usd("Growth")
    edu = basis_usd("Starter", "education")
    diff, up = upgrade_commission("Starter", "Growth")
    rows = (
        ("Yeni müşteri, Starter, ilk ay", f"{usd(s)} × {pct(ACQUISITION_FIRST)} = {usd(commission_usd(s, ACQUISITION_FIRST))}", commission_usd(s, ACQUISITION_FIRST)),
        ("Aynı abonelik, sonraki ay", f"{usd(s)} × {pct(ACQUISITION_LATER)} = {usd(commission_usd(s, ACQUISITION_LATER))}", commission_usd(s, ACQUISITION_LATER)),
        ("Starter → Growth yükseltme ayı", f"({usd(g)} − {usd(s)}) {usd(diff)} × {pct(UPGRADE_MONTH)} = {usd(up)}", up),
        ("Yükseltmeden sonraki ay (Growth)", f"{usd(g)} × {pct(UPGRADE_LATER)} = {usd(commission_usd(g, UPGRADE_LATER))}", commission_usd(g, UPGRADE_LATER)),
        ("HR FLOW müşterisine Eğitim Starter, ilk ay", f"{usd(edu)} × {pct(SEPARATE_PRODUCT)} = {usd(commission_usd(edu, SEPARATE_PRODUCT))}", commission_usd(edu, SEPARATE_PRODUCT)),
        ("İptalden 1 yıl sonra yeniden Starter", f"{usd(s)} × {pct(RESUBSCRIPTION)} = {usd(commission_usd(s, RESUBSCRIPTION))}", commission_usd(s, RESUBSCRIPTION)),
    )
    return [(label, text, f"{tr_money(fx)} TL", try_text(fixed_try_minor(value, fx))) for label, text, value in rows]


def catalog_bases_text():
    return " · ".join(f"{p.name} {usd(p.commission_usd)}" for p in HR_FLOW)


def fingerprint():
    """Politika + katalog parmak izi; içerik önbellekleri bu değer değişince yenilenir."""
    import hashlib
    raw = repr((POLICY_ID, ACQUISITION_FIRST, ACQUISITION_LATER, UPGRADE_MONTH, UPGRADE_LATER, SEPARATE_PRODUCT,
                RESUBSCRIPTION, EXISTING_CUSTOMER, EXCLUDED_MODULES, HR_FLOW, EDUCATION))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]
