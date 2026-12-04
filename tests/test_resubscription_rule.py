"""Re-subscription rule (kurucu kuralı 03.12.2026), real booking engine, SQLite, synthetic data, bank/Shopier
simulated. Dates are explicit (a future year) so the scenarios do not depend on the day the tests run.

* continuous renewal / extension of an active subscription: %5, not a new sale;
* cancel + re-subscribe in the same calendar month: %5, no second %25, no success bonus;
* previous subscription really ended and the customer re-won in another calendar month: %25 on the first
  collection, %5 afterwards, counted in the success bonus basis; at most one per customer, product and month;
* another active product means the customer was never lost: %5;
* reusing the old opportunity after a real end goes to CONTROL review instead of silently paying %5.
"""
from datetime import date, datetime, time, timezone
from decimal import Decimal
import re

import pytest

from control import app, sales, success_bonus as sb
from tests.test_commission_policy import FOUNDER, MIG, REP_A, cmd, customer, last, pay, proposal

Y = date.today().year + 1
S1 = date(Y, 3, 5)                       # first period 05.03 – 05.04


def at(day, hour=9):
    return datetime.combine(day, time(hour), tzinfo=timezone.utc)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("HR_PAYMENTS_ENABLED", "1")
    path = tmp_path / "c.sqlite3"
    app.init(path)
    con = app.connect(path)
    for name in ("004_billing_quotes.up.sql", "005_billing_payments.up.sql", "006_billing_test.up.sql",
                 "007_bank_transfer.up.sql", "008_payment_link_events.up.sql", "009_commission_fx.up.sql",
                 "010_commission_policy.up.sql"):
        con.executescript(re.sub(r"CREATE OR REPLACE TRIGGER.*?;|DO \$\$.*?END \$\$;", "", (MIG / name).read_text()
                                 .replace("ernasa_control.", "").replace("ADD COLUMN IF NOT EXISTS", "ADD COLUMN")
                                 .replace("CHECK (iban ~ '^TR[0-9]{24}$')", ""), flags=re.S))
    con.executescript(sb.sqlite_ddl())
    con.execute("INSERT INTO companies VALUES(1,'ERNASA Bayi','Aktif')")
    for cid in range(2, 12):
        con.execute("INSERT INTO companies VALUES(?,?,'Aktif')", (cid, f"Firma {cid}"))
    con.execute("INSERT INTO users(id,email,name,secret,role) VALUES(1,'f@example.test','Kurucu','x','founder')")
    con.execute("INSERT INTO sales_accounts VALUES('rep-a',1,'Deniz Temsilci','a@example.test','x',1)")
    con.commit()
    cmd(con, FOUNDER, "bank_settings", bank_name="B", account_holder="ERNASA", iban="TR330006100519786457841326", enabled="1")
    yield con
    con.close()


def types(db):
    return [r[0] for r in db.execute("SELECT sale_type FROM sales_subscription_types ORDER BY created_at, rowid")]


def rates(db):
    return [r[0] for r in db.execute("SELECT rate FROM sales_commissions ORDER BY rowid")]


def first_sale(db, company=2, plan="Business"):
    cust = customer(db, company)
    prop = proposal(db, cust)
    pay(db, prop, plan, start=S1, when=at(date(Y, 3, 4)))
    assert db.execute("SELECT MAX(period_end) FROM billing_periods").fetchone()[0] == f"{Y}-04-05"
    return cust, prop


def test_continuous_renewal_same_subscription_is_five_percent(db):
    _, prop = first_sale(db)
    pay(db, prop, "Business", start=date(Y, 4, 5), when=at(date(Y, 4, 3)))
    assert rates(db) == [25, 5] and types(db) == ["acquisition"]


def test_extension_through_new_opportunity_while_active_is_not_a_new_sale(db):
    cust, _ = first_sale(db)
    pay(db, proposal(db, cust), "Business", start=date(Y, 4, 5), when=at(date(Y, 4, 2)))
    assert rates(db) == [25, 5] and types(db) == ["acquisition", "resubscription"]


def test_cancel_and_resubscribe_in_the_same_calendar_month_is_not_a_new_sale(db):
    cust, _ = first_sale(db)
    db.execute("UPDATE billing_subscriptions SET status='cancelled'")
    db.commit()
    pay(db, proposal(db, cust), "Business", start=date(Y, 4, 10), when=at(date(Y, 4, 8)))
    assert rates(db) == [25, 5] and types(db) == ["acquisition", "resubscription"]
    rows = sb.month_rows(db, f"{Y}-04")
    assert [r["category"] for r in rows] == ["resubscription"] and not rows[0]["eligible"]


@pytest.mark.parametrize("when,start", [((5, 1), (5, 2)), ((6, 20), (6, 21)), ((11, 3), (11, 3))])
def test_really_ended_and_rewon_in_another_month_is_25_then_5(db, when, start):
    cust, _ = first_sale(db)
    db.execute("UPDATE billing_subscriptions SET status='cancelled'")
    db.commit()
    again = proposal(db, cust)
    pay(db, again, "Business", start=date(Y, *start), when=at(date(Y, *when)))
    assert last(db)[:2] == (25, Decimal("125.00")) and types(db) == ["acquisition", "reacquisition"]
    nxt = date(Y, start[0] + 1, start[1])
    pay(db, again, "Business", start=nxt, when=at(date(Y, *start)))
    assert last(db)[:2] == (5, Decimal("25.00")) and rates(db) == [25, 25, 5]
    rows = sb.month_rows(db, f"{Y}-{when[0]:02d}")
    reac = [r for r in rows if r["category"] == "reacquisition"]
    assert len(reac) == 1 and reac[0]["eligible"] and reac[0]["net_basis"] == Decimal("499.99")


def test_month_boundary_uses_istanbul_time(db):
    """End 05.04; re-won on 30.04 21:30 UTC = 01.05 00:30 Istanbul -> another month -> %25."""
    cust, _ = first_sale(db)
    pay(db, proposal(db, cust), "Business", start=date(Y, 5, 2), when=datetime(Y, 4, 30, 21, 30, tzinfo=timezone.utc))
    assert types(db)[-1] == "reacquisition" and rates(db)[-1] == 25
    assert db.execute("SELECT collected_on FROM sales_collections ORDER BY rowid DESC LIMIT 1").fetchone()[0] == f"{Y}-05-01"


def test_same_day_month_but_utc_still_april_in_istanbul_stays_resubscription(db):
    """End 05.04, payment 30.04 20:00 UTC = 30.04 23:00 Istanbul, start 30.04 -> same month -> %5."""
    cust, _ = first_sale(db)
    pay(db, proposal(db, cust), "Business", start=date(Y, 4, 30), when=datetime(Y, 4, 30, 20, 0, tzinfo=timezone.utc))
    assert types(db)[-1] == "resubscription" and rates(db)[-1] == 5


def test_another_active_product_means_the_customer_was_not_lost(db):
    cust, _ = first_sale(db)
    edu = proposal(db, cust, "addon")
    pay(db, edu, "Starter", product="education", start=date(Y, 4, 1), when=at(date(Y, 3, 30)), method="shopier")
    pay(db, edu, "Starter", product="education", start=date(Y, 5, 1), when=at(date(Y, 4, 28)), method="shopier")
    pay(db, proposal(db, cust), "Business", start=date(Y, 5, 10), when=at(date(Y, 5, 8)))
    assert types(db)[-1] == "resubscription" and rates(db)[-1] == 5
    assert rates(db).count(25) == 1


def test_only_one_reacquisition_per_customer_product_and_month(db):
    cust, _ = first_sale(db)
    pay(db, proposal(db, cust), "Business", start=date(Y, 5, 2), when=at(date(Y, 5, 1)))
    assert types(db).count("reacquisition") == 1
    with pytest.raises(Exception):
        db.execute("INSERT INTO sales_subscription_types VALUES('x',?,'hr_flow','reacquisition',?,NULL,0)", (cust, f"{Y}-05"))
    db.rollback()
    # an artificial second cancel inside the same month is continuous coverage -> %5
    pay(db, proposal(db, cust), "Business", start=date(Y, 6, 2), when=at(date(Y, 5, 20)))
    assert types(db)[-1] == "resubscription" and rates(db).count(25) == 2


def test_reusing_the_old_opportunity_after_a_real_end_goes_to_control_review(db):
    _, prop = first_sale(db)
    before = rates(db)
    pay(db, prop, "Business", start=date(Y, 6, 2), when=at(date(Y, 6, 1)))
    assert rates(db) == before  # customer activated, no silent %5 booking
    event = db.execute("SELECT detail FROM billing_audit WHERE event='sales_review_required' ORDER BY rowid DESC LIMIT 1").fetchone()
    assert event and "yeni fırsat" in event[0]


def test_manual_entries_keep_the_existing_rule():
    assert sales.is_reacquisition(None, {"id": "c"}, {"prior_paid_periods": 0}, "2027-05-01") is False
