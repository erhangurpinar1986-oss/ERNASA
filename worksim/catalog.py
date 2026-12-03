"""CONTROL'e bağlı salt okunur katalog görünümü.

Fiyatlar, kapasiteler ve komisyon oranları burada TANIMLANMAZ; her çağrıda
``control.billing_catalog`` ve ``control.commission_policy`` modüllerinden okunur.
CONTROL'de yapılan bir değişiklik eğitim metinlerine, sınav sorularına ve simülasyon
tekliflerine bir sonraki açılışta kendiliğinden yansır.
"""
from decimal import Decimal

from control import billing_catalog as bc
from control import commission_policy as policy

PRODUCTS = {
    "hr_flow": "ERNASA HR FLOW",
    "education": "ERNASA Eğitim Platformu",
}
# Sales Hub'daki fırsat türleri (docs/sales/satis-temsilcisi-kullanim-kilavuzu.md §2).
OPPORTUNITY_TYPES = {
    "subscription": "Abonelik (ilk ürün veya yeniden abonelik)",
    "upgrade": "Paket yükseltmesi",
    "add_on": "Ek ürün/hizmet (ayrı ürün aboneliği)",
    "project": "Özel proje",
}
# Satış temsilcisinin yetki sınırları (sözleşme şablonu §3, kullanım kılavuzu §1).
AUTHORITY_LIMITS = (
    "Fiyat, indirim, IBAN, banka tahsilat onayı, abonelik etkinleştirme ve komisyon oranı yalnız ERNASA CONTROL kurucusundadır.",
    "Temsilci ERNASA adına sözleşme imzalayamaz; resmi fiyat ve indirim yalnız CONTROL onayıyla oluşur.",
    "Teklif taslağı CONTROL değerlendirmesine gönderilir; onaysız teklif resmi belgeye dönüşmez.",
    "Ödeme bağlantısı yalnız CONTROL onaylı teklif için oluşturulur ve CONTROL'de kayıtlı firma yetkilisine iletilir.",
    "Temsilci yalnız kendi müşteri kayıtlarına erişir; başka müşterilerin bilgisi paylaşılmaz ve kişisel veriler KVKK'ya uygun işlenir.",
    "Aynı müşteri ikinci kez kaydedilemez; sahiplik talebi CONTROL incelemesine gider.",
)


def plans(product):
    if product == "hr_flow":
        return bc.HR_FLOW
    if product == "education":
        return bc.EDUCATION
    raise KeyError(product)


def plan(product, name):
    for p in plans(product):
        if p.name == name:
            return p
    raise KeyError(f"{product}:{name}")


def plan_rank(product, name):
    return [p.name for p in plans(product)].index(name)


def plan_limits_text(product, p):
    if product == "hr_flow":
        return (f"aylık {p.capacity} aday işlem hakkı, {p.positions} aktif pozisyon, "
                f"{p.hr_users} İK kullanıcısı")
    return f"aylık {p.capacity} eğitim katılımcısı"


def plan_rows(product):
    """Ekran ve teklif için paket satırları (fiyatlar KDV hariç, aylık, USD)."""
    rows = []
    for p in plans(product):
        row = {"product": product, "product_label": PRODUCTS[product], "plan": p.name,
               "monthly_usd": str(p.monthly_usd), "monthly_text": policy.usd(p.monthly_usd),
               "capacity": p.capacity, "limits": plan_limits_text(product, p)}
        if product == "hr_flow":
            row.update(positions=p.positions, hr_users=p.hr_users)
        rows.append(row)
    return rows


def catalog_payload():
    return {"products": [{"id": k, "label": v, "plans": plan_rows(k)} for k, v in PRODUCTS.items()],
            "opportunity_types": OPPORTUNITY_TYPES, "authority_limits": AUTHORITY_LIMITS,
            "policy_id": policy.POLICY_ID, "policy_fingerprint": policy.fingerprint(),
            "policy_short": policy.POLICY_SHORT}


def smallest_fitting_plan(product, need):
    """Müşterinin ölçülebilir ihtiyacını karşılayan en küçük paket (CONTROL katalog sınırlarıyla)."""
    for p in plans(product):
        if p.capacity < need.get("capacity", 0):
            continue
        if product == "hr_flow":
            if p.positions < need.get("positions", 0) or p.hr_users < need.get("hr_users", 0):
                continue
        return p
    return None


def offer_lines(product, plan_name):
    """Teklif taslağının fiyat satırı: yalnız katalog fiyatı, değiştirilemez."""
    p = plan(product, plan_name)
    return {"product": PRODUCTS[product], "plan": p.name, "monthly_usd": str(p.monthly_usd),
            "monthly_text": policy.usd(p.monthly_usd), "limits": plan_limits_text(product, p),
            "vat_note": "Fiyatlar aylık, USD, KDV hariçtir. TL tutar CONTROL onaylı teklifte TCMB USD döviz satış kuruyla hesaplanır.",
            "approval_note": "Bu bir taslaktır; resmi fiyat ve ödeme bağlantısı yalnız ERNASA CONTROL onayıyla oluşur."}


def money_value(product, plan_name):
    return Decimal(str(plan(product, plan_name).monthly_usd))
