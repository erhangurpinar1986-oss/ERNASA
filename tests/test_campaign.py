"""Eski 60 günlük prim kampanyası (5.000 USD → 500 USD): kurucu kararı 03.12.2026 ile KAPALI ve etkinleştirilemez.
Yerine aylık başarı primi (control/success_bonus.py) uygulanır; mükerrer prim ödemesi oluşmaz."""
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
def test_campaign_definition_is_kept_but_closed_by_founder_decision(academy):
    assert (policy.CAMPAIGN_WINDOW_DAYS, policy.CAMPAIGN_THRESHOLD_USD, policy.CAMPAIGN_BONUS_USD) == (60, Decimal("5000"), Decimal("500"))
    assert policy.CAMPAIGN_CLOSED is True
    assert "kapalıdır" in policy.campaign_text() and "mükerrer ödeme yapılmaz" in policy.campaign_text()


@pytest.mark.parametrize("academy", ["sqlite"], indirect=True)
def test_closed_campaign_cannot_be_activated_or_awarded_and_never_pays_twice(academy, db):
    start_rep(db, "rep-a", T0 - timedelta(days=1))
    for company in range(3, 8):                                # rep-a: 5 × Enterprise, eşik eski kampanyada aşılırdı
        pay(db, proposal(db, customer(db, company)), "Enterprise", start=month(0))
    commissions_before = [tuple(r) for r in db.execute("SELECT id, rate, amount_minor, status FROM sales_commissions ORDER BY id")]
    rows = {r["rep_id"]: r for r in campaigns.eligibility(db)["rows"]}
    assert campaigns.eligibility(db)["active"] is False and rows["rep-a"]["threshold_met"] and not rows["rep-a"]["can_award"]
    with pytest.raises(sales.Invalid, match="kapalı"):
        cmd(db, FOUNDER, "campaign_state", state="on", confirm="KAMPANYA AÇ")
    with pytest.raises(sales.Invalid, match="kapalı"):
        cmd(db, FOUNDER, "campaign_award", rep_id="rep-a")
    with pytest.raises(sales.Invalid):
        cmd(db, REP_A, "campaign_state", state="on", confirm="KAMPANYA AÇ")
    # an activation stored before the decision is ignored as well
    campaigns.set_active(True, "1")
    assert campaigns.state()["active"] is False
    with pytest.raises(ValueError, match="kapalı"):
        campaigns.award(db, "rep-a", "1")
    assert campaigns.state()["awards"] == []
    assert [tuple(r) for r in db.execute("SELECT id, rate, amount_minor, status FROM sales_commissions ORDER BY id")] == commissions_before
    from control import app, sales_http
    page = sales_http.content(app, db, (FOUNDER, "csrf", {"name": "K", "email": "k"}), "campaign")
    assert "KAPALI (kurucu kararı 03.12.2026)" in page and "campaign_state" not in page and "campaign_award" not in page
    assert "Kampanya kapalı" in page
    assert ("campaign", "Eski prim kampanyası (kapalı)") in sales_http.FOUNDER_TABS and ("bonus", "Başarı primi") in sales_http.FOUNDER_TABS
