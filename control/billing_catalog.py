"""Approved monthly list prices and deterministic TRY quote calculation."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP


@dataclass(frozen=True)
class Plan:
    name: str
    monthly_usd: Decimal
    capacity: int
    positions: int | None = None
    hr_users: int | None = None
    commission_usd: Decimal | None = None


# Kurucu kararı 02.12.2026 · HR FLOW + ATS paketleri (CATALOG_VERSION). Satış fiyatı = komisyon matrahı ×
# (1 + PAYMENT_COST_RATE), iki haneye yuvarlanır; KDV (VAT_RATE) ayrıca eklenir. Ödeme kuruluşu/banka maliyeti
# ve KDV komisyon matrahına dahil değildir. Plan(ad, KDV hariç aylık USD, aylık CV, pozisyon, İK kullanıcısı, matrah)
CATALOG_VERSION = "2026-12-02"
PAYMENT_COST_RATE = Decimal("0.0899")
VAT_RATE = Decimal("0.20")
HR_FLOW = (
    Plan("Starter", Decimal("108.98"), 10, 1, 1, Decimal("99.99")),
    Plan("Growth", Decimal("272.46"), 100, 2, 3, Decimal("249.99")),
    Plan("Business", Decimal("544.94"), 250, 5, 5, Decimal("499.99")),
    Plan("Enterprise", Decimal("1089.89"), 400, 7, 7, Decimal("999.99")),
)
# Önceki katalog sürümü (2026-11-27). YALNIZCA geçmiş tekliflerin/tahsilatların komisyon matrahını ve önceki
# paketini tanımak için tutulur; yeni teklifte, fiyat listesinde veya eğitimde kullanılmaz. Saklanan teklif
# anlık görüntüsü (fiyat, kapasite, kullanıcı) değişmez; kesinleşmiş hak edişler yeniden hesaplanmaz.
HR_FLOW_PREVIOUS = (
    Plan("Starter", Decimal("109.99"), 100, 2, 1, Decimal("99.99")),
    Plan("Growth", Decimal("269.99"), 500, 10, 3, Decimal("249.99")),
    Plan("Business", Decimal("539.99"), 1000, 20, 5, Decimal("499.99")),
    Plan("PRO", Decimal("1079.99"), 2500, 50, 15, Decimal("999.99")),
)


def sale_price_usd(basis_usd):
    """KDV hariç satış fiyatı: komisyon matrahı + %8,99 ödeme maliyeti (iki haneye yuvarlanır)."""
    return (Decimal(basis_usd) * (1 + PAYMENT_COST_RATE)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def gross_with_vat_usd(monthly_usd):
    return (Decimal(monthly_usd) * (1 + VAT_RATE)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# Kurucu kararı 02.12.2026 · ERNASA Eğitim Platformu. Komisyon matrahı 75 / 150 / 300 / 500 USD; satış fiyatı aynı kuralla
# matrah × (1 + %8,99 ödeme maliyeti), KDV ayrıca. Plan(ad, KDV hariç aylık USD, aylık eğitim katılımcısı, matrah)
EDUCATION = (
    Plan("Starter", Decimal("81.74"), 10, commission_usd=Decimal("75")),
    Plan("Growth", Decimal("163.49"), 50, commission_usd=Decimal("150")),
    Plan("Business", Decimal("326.97"), 100, commission_usd=Decimal("300")),
    Plan("PRO", Decimal("544.95"), 250, commission_usd=Decimal("500")),
)
# Önceki eğitim fiyatları (ödeme maliyeti eklenmeden). YALNIZCA mevcut tekliflerin/sözleşmelerin paketini ve komisyon
# matrahını tanımak için; yeni teklifte kullanılmaz. Mevcut müşterinin sözleşmesel fiyatı ve kazanılmış haklar değişmez.
EDUCATION_PREVIOUS = (
    Plan("Starter", Decimal("75"), 10, commission_usd=Decimal("75")),
    Plan("Growth", Decimal("150"), 50, commission_usd=Decimal("150")),
    Plan("Business", Decimal("300"), 100, commission_usd=Decimal("300")),
    Plan("PRO", Decimal("500"), 250, commission_usd=Decimal("500")),
)
CATALOGS = {"hr_flow": (HR_FLOW, HR_FLOW_PREVIOUS), "education": (EDUCATION, EDUCATION_PREVIOUS)}


@dataclass(frozen=True)
class QuoteAmounts:
    net_minor: int
    vat_minor: int
    gross_minor: int


def quote_amounts(plan: Plan, usd_try: Decimal, vat_rate: Decimal) -> QuoteAmounts:
    """Convert an approved price using the caller's verified rate and VAT fraction."""
    if not isinstance(usd_try, Decimal) or not usd_try.is_finite() or usd_try <= 0:
        raise ValueError("Geçerli USD/TRY kuru gerekiyor.")
    if not isinstance(vat_rate, Decimal) or not vat_rate.is_finite() or not 0 <= vat_rate <= 1:
        raise ValueError("Geçerli KDV oranı gerekiyor.")
    net = int((plan.monthly_usd * usd_try * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    if net < 1:
        raise ValueError("Teklif tutarı en az bir kuruş olmalı.")
    vat = int((net * vat_rate).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return QuoteAmounts(net, vat, net + vat)


def _matching_plan(product, plan_name, monthly_usd):
    """Teklifteki (paket, fiyat) çifti güncel veya önceki katalog sürümüyle birebir eşleşirse o paket."""
    current, previous = CATALOGS.get(product, ((), ()))
    price = Decimal(str(monthly_usd))
    return next((p for p in current + previous if p.name == plan_name and p.monthly_usd == price), None)


def _matching_hr_plan(plan_name, monthly_usd):
    return _matching_plan("hr_flow", plan_name, monthly_usd)


def commission_basis_for_quote(quote):
    """Geçmiş teklif fiyatı korunur; yeni tekliflerde fiyata dahil ödeme maliyeti komisyon matrahından çıkarılır."""
    net = int(quote["net_minor"])
    plan = _matching_plan(quote["product"], quote["plan_name"], quote["monthly_usd"])
    if plan is None or plan.commission_usd is None:
        return net
    basis = (plan.commission_usd * Decimal(str(quote["exchange_rate"])) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return min(net, int(basis))


CENT = Decimal("0.01")


def commission_usd(basis_usd: Decimal, rate: int) -> Decimal:
    """USD commission, rounded to cents first (ROUND_HALF_UP)."""
    return (Decimal(basis_usd) * Decimal(rate) / Decimal(100)).quantize(CENT, rounding=ROUND_HALF_UP)


def fixed_try_minor(amount_usd: Decimal, fx_rate: Decimal) -> int:
    """TRY entitlement in kuruş at the sale's TCMB rate: USD (2 dp) x rate, ROUND_HALF_UP to kuruş."""
    return int((Decimal(amount_usd) * Decimal(fx_rate) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def commission_basis_usd(product, plan_name, monthly_usd):
    """Approved USD commission basis from the central catalog; None if the quote does not match
    a current or previous catalog price (historical quotes keep their TRY rules)."""
    plan = _matching_plan(product, plan_name, monthly_usd)
    return plan.commission_usd if plan else None


def commission_fx_for_quote(quote):
    """USD basis + the TCMB rate fixed in the sale's quote (never a later rate)."""
    basis = commission_basis_usd(quote["product"], quote["plan_name"], quote["monthly_usd"])
    if basis is None:
        return None
    return {"basis_usd": basis, "fx_rate": Decimal(str(quote["exchange_rate"])),
            "fx_date": str(quote["rate_date"])[:10], "fx_source": quote["rate_source"],
            "rate_type": quote["rate_type"]}
