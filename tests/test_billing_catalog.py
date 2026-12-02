from decimal import Decimal

import pytest

from control.billing_catalog import (EDUCATION, HR_FLOW, HR_FLOW_PREVIOUS, PAYMENT_COST_RATE, VAT_RATE, QuoteAmounts,
                                     commission_basis_usd, gross_with_vat_usd, quote_amounts, sale_price_usd)


# Kurucu kararı 02.12.2026: (aylık CV, pozisyon, İK kullanıcısı)
@pytest.mark.parametrize("plan, price, limits", [
    (HR_FLOW[0], "108.98", (10, 1, 1)),
    (HR_FLOW[1], "272.46", (100, 2, 3)),
    (HR_FLOW[2], "544.94", (250, 5, 5)),
    (HR_FLOW[3], "1089.89", (400, 7, 7)),
    (EDUCATION[0], "75", (10, None, None)),
    (EDUCATION[1], "150", (50, None, None)),
    (EDUCATION[2], "300", (100, None, None)),
    (EDUCATION[3], "500", (250, None, None)),
])
def test_approved_prices_and_limits(plan, price, limits):
    assert plan.monthly_usd == Decimal(price)
    assert (plan.capacity, plan.positions, plan.hr_users) == limits


def test_quote_rounds_net_then_vat_to_kurus():
    assert quote_amounts(HR_FLOW[0], Decimal("48.1234"), Decimal("0.20")) == (
        QuoteAmounts(524449, 104890, 629339)
    )


@pytest.mark.parametrize("rate", [Decimal("NaN"), Decimal("0"), None, 48.12])
def test_quote_rejects_missing_or_invalid_rates(rate):
    with pytest.raises(ValueError):
        quote_amounts(HR_FLOW[0], rate, Decimal("0.20"))


def test_hr_flow_names_bases_and_price_formula():
    assert [p.name for p in HR_FLOW] == ["Starter", "Growth", "Business", "Enterprise"]
    assert [p.commission_usd for p in HR_FLOW] == [Decimal("99.99"), Decimal("249.99"), Decimal("499.99"), Decimal("999.99")]
    assert PAYMENT_COST_RATE == Decimal("0.0899") and VAT_RATE == Decimal("0.20")
    for plan in HR_FLOW:  # satış fiyatı = matrah + %8,99 ödeme maliyeti; KDV ayrıca
        assert sale_price_usd(plan.commission_usd) == plan.monthly_usd
    assert gross_with_vat_usd(Decimal("108.98")) == Decimal("130.78")


def test_previous_catalog_still_recognised_for_existing_quotes_only():
    """Geçmiş (2026-11-27) teklifler aynı matrahla tanınır; yeni katalogda yer almaz."""
    assert commission_basis_usd("hr_flow", "PRO", "1079.99") == Decimal("999.99")
    assert commission_basis_usd("hr_flow", "Starter", "109.99") == Decimal("99.99")
    assert commission_basis_usd("hr_flow", "Enterprise", "1089.89") == Decimal("999.99")
    assert commission_basis_usd("hr_flow", "PRO", "1089.89") is None
    assert "PRO" not in [p.name for p in HR_FLOW] and len(HR_FLOW_PREVIOUS) == 4
