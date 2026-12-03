"""CONTROL prim kampanyası: ilk 60 günde KDV hariç 5.000 USD satış → 500 USD prim; varsayılan kapalı, kurucu onayıyla."""
from datetime import timedelta
from decimal import Decimal

import pytest

from control import campaigns, commission_policy as policy, sales
from tests.test_academy_results import academy  # noqa: F401 — ana veritabanı (kampanya durumu ve prim kayıtları)
from tests.test_commission_policy import FOUNDER, REP_A, REP_B, T0, cmd, customer, db, month, pay, proposal  # noqa: F401


def start_rep(db, rep_id, when):
    db.execute("INSERT INTO sales_audit VALUES(?,?,?,?,?,?,?)",
               (sales.uid(), 1, "1", "account_activated", rep_id, "", when.isoformat()))
    db.commit()


@pytest.mark.parametrize("academy", ["sqlite"], indirect=True)
def test_campaign_definition_comes_from_control(academy):
    assert (policy.CAMPAIGN_WINDOW_DAYS, policy.CAMPAIGN_THRESHOLD_USD, policy.CAMPAIGN_BONUS_USD) == (60, Decimal("5000"), Decimal("500"))
    assert "KDV hariç toplam $5.000,00" in policy.campaign_text() and "$500,00 prim" in policy.campaign_text()


@pytest.mark.parametrize("academy", ["sqlite"], indirect=True)
def test_campaign_threshold_window_founder_activation_and_single_award(academy, db):
    start_rep(db, "rep-a", T0 - timedelta(days=1))
    start_rep(db, "rep-b", T0 - timedelta(days=200))          # 60 günlük penceresi dolmuş temsilci
    for company in range(3, 8):                                # rep-a: 5 × Enterprise 1.089,89 = 5.449,45 USD (KDV hariç)
        pay(db, proposal(db, customer(db, company)), "Enterprise", start=month(0))
    pay(db, proposal(db, customer(db, 9, rep=REP_B), rep=REP_B), "Enterprise", start=month(0), rep=REP_B)
    commissions_before = [tuple(r) for r in db.execute("SELECT id, rate, amount_minor, status FROM sales_commissions ORDER BY id")]
    data = campaigns.eligibility(db)
    rows = {r["rep_id"]: r for r in data["rows"]}
    assert data["active"] is False                              # varsayılan kapalı
    assert rows["rep-a"]["sales_usd"] == "5449.45" and rows["rep-a"]["threshold_met"] and not rows["rep-a"]["can_award"]
    assert rows["rep-b"]["sales_usd"] == "0.00" and not rows["rep-b"]["threshold_met"]   # pencere dışı satış sayılmaz
    with pytest.raises(sales.Invalid):                          # kapalıyken prim onaylanamaz
        cmd(db, FOUNDER, "campaign_award", rep_id="rep-a")
    with pytest.raises(sales.Invalid):                          # onay metni zorunlu
        cmd(db, FOUNDER, "campaign_state", state="on")
    with pytest.raises(sales.Invalid):                          # temsilci kampanyayı açamaz
        cmd(db, REP_A, "campaign_state", state="on", confirm="KAMPANYA AÇ")
    cmd(db, FOUNDER, "campaign_state", state="on", confirm="KAMPANYA AÇ")
    assert campaigns.state()["active"] is True
    with pytest.raises(sales.Invalid):                          # eşik karşılanmayan temsilci
        cmd(db, FOUNDER, "campaign_award", rep_id="rep-b")
    result = cmd(db, FOUNDER, "campaign_award", rep_id="rep-a")
    assert result == {"awarded": True, "rep_id": "rep-a", "bonus_usd": "500"}
    with pytest.raises(sales.Invalid):                          # tek sefer
        cmd(db, FOUNDER, "campaign_award", rep_id="rep-a")
    award = campaigns.state()["awards"][0]
    assert (award["rep_id"], award["sales_usd"], award["bonus_usd"]) == ("rep-a", "5449.45", "500")
    # Prim komisyon satırlarını değiştirmez
    assert [tuple(r) for r in db.execute("SELECT id, rate, amount_minor, status FROM sales_commissions ORDER BY id")] == commissions_before
    events = [r[0] for r in db.execute("SELECT event FROM sales_audit WHERE event LIKE 'campaign_%' ORDER BY stamp")]
    assert events == ["campaign_enabled", "campaign_bonus_approved"]
    from control import app, sales_http
    page = sales_http.content(app, db, (FOUNDER, "csrf", {"name": "K", "email": "k"}), "campaign")
    assert "Prim kampanyası — ilk 60 gün" in page and "ETKİN" in page and "5449.45" in page and "Onaylandı" in page
    cmd(db, FOUNDER, "campaign_state", state="off")
    assert campaigns.state()["active"] is False and len(campaigns.state()["history"]) == 2
