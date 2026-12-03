"""Monthly success bonus (kurucu onayları 03.12.2026). SQLite + synthetic data only; nothing leaves the machine
(the TCMB rate is a fixed synthetic value).

Covers every tariff boundary, non-cumulative tiers, the final founder decisions (TCMB rate fixed at
finalisation, payment on the 1st–15th of the following month, second product and verified upgrade difference
included, special projects only with a founder decision, in force from 01.01.2027 without retroactive bonus),
eligibility, partial refunds, Istanbul month transitions, accrual idempotency and duplicate protection,
reversal / re-accrual without double payment, under- and overpayment with offsets, concurrent changes,
representative data isolation and the CONTROL / Sales Hub screens. Normal commission rows stay untouched.
"""
from datetime import date, datetime, timezone
from decimal import Decimal
import os
import re

import pytest

from control import app, sales, sales_http, success_bonus as sb
from tests.test_commission_fx import FOUNDER, REP_A, REP_B, MIG, cmd, pay_bank, sale

REP_C = sales.Actor("rep-c", 2)
RATE = Decimal("42.0000")


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("HR_PAYMENTS_ENABLED", "1")
    from control import tcmb_rates
    monkeypatch.setattr(tcmb_rates, "fetch_latest_usd_selling_rate",
                        lambda today, max_age_days=4: tcmb_rates.ExchangeRate(RATE, today))
    path = tmp_path / "c.sqlite3"
    app.init(path)
    con = app.connect(path)
    for name in ("004_billing_quotes.up.sql", "005_billing_payments.up.sql", "006_billing_test.up.sql",
                 "007_bank_transfer.up.sql", "008_payment_link_events.up.sql", "009_commission_fx.up.sql", "010_commission_policy.up.sql"):
        con.executescript(re.sub(r"CREATE OR REPLACE TRIGGER.*?;|DO \$\$.*?END \$\$;", "", (MIG / name).read_text()
                                 .replace("ernasa_control.", "").replace("ADD COLUMN IF NOT EXISTS", "ADD COLUMN")
                                 .replace("CHECK (iban ~ '^TR[0-9]{24}$')", ""), flags=re.S))
    con.executescript(sb.sqlite_ddl())
    con.executescript(sb.sqlite_ddl())  # idempotent
    con.execute("INSERT INTO companies VALUES(1,'ERNASA Bayi','Aktif')")
    con.execute("INSERT INTO companies VALUES(2,'İkinci Bayi','Aktif')")
    for cid, name in ((3, "Alfa Lojistik A.Ş."), (4, "Beta Gıda A.Ş."), (5, "Gama Tekstil A.Ş.")):
        con.execute("INSERT INTO companies VALUES(?,?,'Aktif')", (cid, name))
    con.execute("INSERT INTO users(id,email,name,secret,role) VALUES(1,'f@example.test','Kurucu','x','founder')")
    con.execute("INSERT INTO sales_accounts VALUES('rep-a',1,'Deniz Temsilci','a@example.test','x',1)")
    con.execute("INSERT INTO sales_accounts VALUES('rep-b',1,'Ece Temsilci','b@example.test','x',1)")
    con.execute("INSERT INTO sales_accounts VALUES('rep-c',2,'Can Temsilci','c@example.test','x',1)")
    con.commit()
    yield con
    con.close()


_n = [0]
TYPE_FOR_RATE = {25: "acquisition", 5: "second_product", 2: "upgrade", 0: "existing"}


def book(db, rep, basis, *, period=1, rate=25, day="2027-01-10", held=0, status="pending", fx=True, kind=None,
         sale_type=None, reference=None, net_minor=100000):
    """Synthetic verified collection + commission (+ USD snapshot + sale type) as the booking engine stores them."""
    _n[0] += 1
    n = _n[0]
    sale_type = sale_type or TYPE_FOR_RATE[rate]
    kind = kind or {"upgrade": "upgrade", "second_product": "addon"}.get(sale_type, "subscription")
    cu, op, pr, su, co, cm = (f"{x}{n}" for x in ("cu", "op", "pr", "su", "co", "cm"))
    db.execute("INSERT INTO sales_customers(id,company_id,owner_id,name,identity_key,classification) VALUES(?,?,?,?,?,?)",
               (cu, rep.company_id, rep.id, f"Sentetik Müşteri {n}", f"tax:{9000000000 + n}", "existing" if sale_type == "existing" else "new"))
    db.execute("INSERT INTO sales_opportunities VALUES(?,?,?,?,?,?)", (op, rep.company_id, rep.id, cu, "Sentetik", kind))
    db.execute("INSERT INTO sales_proposals(id,company_id,owner_id,opportunity_id,version,status,requested_minor,official_minor,brief) "
               "VALUES(?,?,?,?,1,'approved',100,100,'s')", (pr, rep.company_id, rep.id, op))
    db.execute("INSERT INTO sales_subscriptions VALUES(?,?,?,?)", (su, op, cu, int(sale_type == "acquisition")))
    if kind != "project" and sale_type != "none":
        db.execute("INSERT INTO sales_subscription_types VALUES(?,?,?,?,?,?,?)", (su, cu, "hr_flow", sale_type, day[:7], None, 0))
    db.execute("INSERT INTO sales_collections(id,proposal_id,subscription_id,period,reference,net_minor,cost_minor,collected_on,"
               "verified_by,reason,held) VALUES(?,?,?,?,?,?,0,?,1,'sentetik',?)",
               (co, pr, su, period, reference or f"REF-{n}", net_minor, day, held))
    usd = (Decimal(str(basis)) * rate / 100).quantize(Decimal("0.01"))
    db.execute("INSERT INTO sales_commissions(id,collection_id,amount_minor,rate,status) VALUES(?,?,?,?,?)",
               (cm, co, int(usd * 42 * 100), rate, status))
    if fx:
        db.execute("INSERT INTO sales_commission_fx VALUES(?,?,?,?,?,?,?,?,?)",
                   (cm, str(Decimal(str(basis))), rate, str(usd), "42.0", "2026-11-10", "TCMB", int(usd * 42 * 100), 0))
    db.commit()
    return cm


def summary(db, month="2027-01", actor=None):
    return {s["owner_id"]: s for s in sb.summarize(sb.month_rows(db, month, actor))}


def commissions(db):
    return [tuple(r) for r in db.execute("SELECT * FROM sales_commissions ORDER BY id").fetchall()]


def accrue(db, month="2027-01", today=None):
    y, m = (int(x) for x in month.split("-"))
    return sb.accrue(db, FOUNDER, {"month": month, "reason": "ay sonu"}, today=today or date(y + (m == 12), m % 12 + 1, 1))


def approve(db, bid, today=date(2027, 2, 1)):
    return sb.action(db, FOUNDER, {"id": bid, "decision": "approved", "reason": "ok"}, today=today)


def active(db, owner="rep-a", month="2027-01"):
    return [b for b in sb.bonuses(db, FOUNDER, month) if b["owner_id"] == owner and b["status"] != "reversed"][0]


# ---------------------------------------------------------------- tariff
@pytest.mark.parametrize("basis,bonus", [
    ("0", 0), ("499.99", 0), ("500", 25), ("500.00", 25), ("999.99", 25), ("1000", 50), ("1999.99", 50), ("2000", 100),
    ("2999.99", 100), ("3000", 150), ("3999.99", 150), ("4000", 250), ("4999.99", 250), ("5000", 500), ("9999.99", 500),
    ("10000", 750), ("14999.99", 750), ("15000", 1000), ("19999.99", 1000), ("20000", 1500), ("125000", 1500)])
def test_every_tier_boundary(basis, bonus):
    assert sb.tier(Decimal(basis))["bonus"] == Decimal(bonus)


def test_tariff_is_locked_and_matches_founder_table():
    assert [(int(a), int(b)) for a, b in sb.TIERS] == [(0, 0), (500, 25), (1000, 50), (2000, 100), (3000, 150), (4000, 250),
                                                       (5000, 500), (10000, 750), (15000, 1000), (20000, 1500)]
    assert sb.TARIFF_VERSION == "2026-12-03" and sb.EFFECTIVE_MONTH == "2027-01"
    assert sb.tariff_rows()[0] == ("0,00 USD", "499,99 USD", "0,00 USD") and sb.tariff_rows()[-1][1] == "ve üzeri"
    t = sb.tier(Decimal("650"))
    assert (t["next_floor"], t["next_bonus"], t["remaining"], t["progress"]) == (Decimal("1000.00"), Decimal("50.00"), Decimal("350.00"), 30)
    top = sb.tier(Decimal("20000"))
    assert top["next_floor"] is None and top["remaining"] is None and top["progress"] == 100


# ---------------------------------------------------------------- calculation
def test_spec_example_650_usd(db):
    book(db, REP_A, "650")
    s = summary(db)["rep-a"]
    assert (s["eligible_basis"], s["commission"], s["bonus"], s["earning"]) == (Decimal("650"), Decimal("162.50"), Decimal("25"), Decimal("187.50"))
    assert s["ernasa"] == Decimal("650") - Decimal("187.50")


def test_highest_tier_only_not_cumulative(db):
    for _ in range(5):
        book(db, REP_A, "1000")
    s = summary(db)["rep-a"]
    assert s["eligible_basis"] == Decimal("5000") and s["bonus"] == Decimal("500")


def test_eligibility_follows_the_final_founder_decisions_not_the_rate(db):
    book(db, REP_A, "400")                                              # first subscription
    book(db, REP_A, "300", rate=25, sale_type="reacquisition")          # genuine re-acquisition
    book(db, REP_A, "75", rate=5)                                       # second product to the same customer: included
    book(db, REP_A, "150", rate=2)                                      # verified upgrade difference: included
    book(db, REP_A, "999", rate=25, sale_type="resubscription")         # a %25 row alone does not qualify
    book(db, REP_A, "999", rate=5, sale_type="resubscription")          # same-month / continuous: not new
    book(db, REP_A, "999", period=2, rate=5, sale_type="acquisition")   # renewal
    book(db, REP_A, "999", rate=0)                                      # existing customer
    book(db, REP_A, "999", held=1)                                      # refund / cancellation review
    book(db, REP_A, "999", status="reversed")                           # reversed
    book(db, REP_A, "999", fx=False)                                    # manual, no USD snapshot
    book(db, REP_A, "999", sale_type="none")                            # no recorded sale type
    book(db, REP_A, "999", fx=False, kind="project", sale_type="none")  # special project: founder decision pending
    book(db, REP_A, "999", reference="TEST-shopier_hr:x")               # test payment reference: never counted
    rows = {r["commission_id"]: r for r in sb.month_rows(db, "2027-01")}
    cats = sorted(r["category"] for r in rows.values())
    assert [c for c in cats if c in sb.COUNTED] == ["acquisition", "reacquisition", "second_product", "upgrade"]
    assert {"renewal", "existing", "refunded", "no_usd", "no_type", "resubscription", "project"} <= set(cats)
    assert len(rows) == 13
    s = summary(db)["rep-a"]
    assert s["eligible_basis"] == Decimal("925.00") and s["bonus"] == Decimal("25")
    assert s["pending_decision"] == 1 and s["review"] == 2 and s["held"] == 1


def test_special_project_only_with_founder_decision(db):
    included = book(db, REP_A, "0", fx=False, kind="project", sale_type="none")
    excluded = book(db, REP_A, "0", fx=False, kind="project", sale_type="none")
    assert summary(db)["rep-a"]["pending_decision"] == 2 and summary(db)["rep-a"]["bonus"] == 0
    with pytest.raises(sales.Invalid):
        sb.project_decision(db, REP_A, {"commission_id": included, "decision": "included", "basis_usd": "800", "reason": "x"})
    with pytest.raises(sales.Invalid):
        sb.project_decision(db, FOUNDER, {"commission_id": included, "decision": "included", "reason": "matrah yok"})
    sb.project_decision(db, FOUNDER, {"commission_id": included, "decision": "included", "basis_usd": "800", "reason": "kurucu onayı"})
    sb.project_decision(db, FOUNDER, {"commission_id": excluded, "decision": "excluded", "reason": "kapsam dışı"})
    with pytest.raises(sales.Invalid, match="daha önce"):
        sb.project_decision(db, FOUNDER, {"commission_id": excluded, "decision": "included", "basis_usd": "1", "reason": "x"})
    s = summary(db)["rep-a"]
    assert s["pending_decision"] == 0 and s["eligible_basis"] == Decimal("800.00") and s["bonus"] == Decimal("25")
    with pytest.raises(sales.Invalid, match="bulunamadı"):
        sb.project_decision(db, FOUNDER, {"commission_id": book(db, REP_A, "10"), "decision": "excluded", "reason": "x"})


def test_partial_refund_corrects_commission_and_bonus_basis(db):
    cm = book(db, REP_A, "600")
    col = db.execute("SELECT collection_id FROM sales_commissions WHERE id=?", (cm,)).fetchone()[0]
    before = [tuple(r) for r in db.execute("SELECT * FROM sales_commissions")]
    out = sales.partial_refund(db, FOUNDER, {"collection_id": col, "refunded_minor": "25000", "reason": "kısmi iade"})
    assert out["commission_reduction_minor"] > 0 and not out["recover_from_paid"]
    r = sb.month_rows(db, "2027-01")[0]
    assert r["net_basis"] == Decimal("450.00") and r["net_commission"] == Decimal("112.50")
    assert summary(db)["rep-a"]["bonus"] == 0
    sales.partial_refund(db, FOUNDER, {"collection_id": col, "refunded_minor": "25000", "reason": "ikinci kısmi iade"})
    assert sb.month_rows(db, "2027-01")[0]["net_basis"] == Decimal("300.00")
    with pytest.raises(sales.Invalid, match="Tam iade"):
        sales.partial_refund(db, FOUNDER, {"collection_id": col, "refunded_minor": "50000", "reason": "tam"})
    with pytest.raises(sales.Invalid):
        sales.partial_refund(db, REP_A, {"collection_id": col, "refunded_minor": "1", "reason": "x"})
    assert [tuple(r) for r in db.execute("SELECT * FROM sales_commissions")] == before
    assert db.execute("SELECT COUNT(*) FROM sales_collection_refunds").fetchone()[0] == 2
    from control import commission_report as cr
    rep_rows = cr.rows(db, FOUNDER)
    assert rep_rows[0]["refund_minor"] > 0 and rep_rows[0]["net_minor"] == rep_rows[0]["amount_minor"] - rep_rows[0]["refund_minor"]


def test_partial_refund_after_commission_paid_is_recovered_not_deleted(db):
    cm = book(db, REP_A, "600", status="paid")
    col = db.execute("SELECT collection_id FROM sales_commissions WHERE id=?", (cm,)).fetchone()[0]
    assert sales.partial_refund(db, FOUNDER, {"collection_id": col, "refunded_minor": "10000", "reason": "x"})["recover_from_paid"]
    from control import commission_report as cr
    assert cr.by_rep(cr.rows(db, FOUNDER))[0]["recover"] > 0


def test_refund_moves_basis_below_threshold(db):
    book(db, REP_A, "300")
    cm = book(db, REP_A, "250")
    assert summary(db)["rep-a"]["bonus"] == Decimal("25")
    db.execute("UPDATE sales_collections SET held=1 WHERE id=(SELECT collection_id FROM sales_commissions WHERE id=?)", (cm,))
    assert summary(db)["rep-a"]["bonus"] == Decimal("0")


def test_month_reset_and_istanbul_boundary(db):
    book(db, REP_A, "400", day="2027-01-31")
    book(db, REP_A, "400", day="2027-02-01")
    assert summary(db, "2027-01")["rep-a"]["bonus"] == 0 and summary(db, "2027-02")["rep-a"]["bonus"] == 0
    book(db, REP_A, "100", day="2027-12-31")
    book(db, REP_A, "400", day="2027-12-01")
    book(db, REP_A, "5000", day="2028-01-01")
    assert summary(db, "2027-12")["rep-a"]["bonus"] == Decimal("25")
    assert summary(db, "2028-01")["rep-a"]["bonus"] == Decimal("500")
    assert sb.month_of(date(2027, 12, 31)) == "2027-12" and sb.month_bounds("2027-12") == (date(2027, 12, 1), date(2028, 1, 1))


def test_real_bank_payment_counts_in_istanbul_month(db):
    """End-to-end booking engine: 30.11 21:30 UTC is already 01.12 in Istanbul."""
    _, prop = sale(db, 3)
    from control.billing_catalog import HR_FLOW
    top = next(p.name for p in HR_FLOW if p.commission_usd == Decimal("999.99"))      # catalog name differs per release
    pay_bank(db, prop, plan=top, now=datetime(2026, 11, 30, 21, 30, tzinfo=timezone.utc))
    assert "rep-a" not in summary(db, "2026-11")
    s = summary(db, "2026-12")["rep-a"]
    assert s["eligible_basis"] == Decimal("999.99") and s["commission"] == Decimal("250.00")
    assert [r["category"] for r in sb.month_rows(db, "2026-12")] == ["acquisition"]


# ---------------------------------------------------------------- in force from 01.01.2027 and accrual
def test_no_retroactive_bonus_before_01_01_2027(db):
    book(db, REP_A, "5000", day="2026-12-20")
    with pytest.raises(sales.Invalid, match="01.01.2027"):
        sb.accrue(db, FOUNDER, {"month": "2026-12", "reason": "x"}, today=date(2027, 1, 2))
    with pytest.raises(Exception, match="CHECK"):
        db.execute("INSERT INTO sales_success_bonuses(id,owner_id,company_id,month,revision,eligible_basis_usd,bonus_usd,tier_floor_usd,"
                   "eligible_count,tariff_version,status,accrued_by,accrued_at,reason) VALUES('x','rep-a',1,'2026-12',1,'5000','500','5000',1,'v','pending','1',0,'r')")
    card = sales_http.bonus_progress_card(app, db, REP_A, "2026-12")
    assert "Yürürlük öncesi: bu ay için prim oluşmaz" in card and "Tahmini toplam kazanç (kesinleşmemiş)" in card
    assert "1.250,00 USD" in card and "1.750,00 USD" not in card     # total = commission only


def test_accrual_only_after_month_close_idempotent_and_no_duplicates(db):
    book(db, REP_A, "650")
    book(db, REP_B, "5000")
    before = commissions(db)
    with pytest.raises(sales.Invalid, match="Ay kapanmadan"):
        accrue(db, today=date(2027, 1, 31))
    assert accrue(db) == {"month": "2027-01", "created": 2, "skipped_existing": 0, "blocked": []}
    again = accrue(db, today=date(2027, 2, 2))
    assert again["created"] == 0 and again["skipped_existing"] == 2
    rows = {b["owner_id"]: b for b in sb.bonuses(db, FOUNDER)}
    assert Decimal(str(rows["rep-a"]["bonus_usd"])) == 25 and Decimal(str(rows["rep-b"]["bonus_usd"])) == 500
    assert rows["rep-a"]["bonus_try_minor"] is None            # not finalised before approval
    with pytest.raises(Exception, match="UNIQUE"):
        db.execute("INSERT INTO sales_success_bonuses(id,owner_id,company_id,month,revision,eligible_basis_usd,bonus_usd,tier_floor_usd,"
                   "eligible_count,tariff_version,status,accrued_by,accrued_at,reason) VALUES('x','rep-a',1,'2027-01',2,'650','25','500',1,'v','pending','1',0,'r')")
    db.rollback()
    assert commissions(db) == before, "normal commission rows must stay untouched"
    with pytest.raises(sales.Invalid):
        sb.accrue(db, REP_A, {"month": "2027-01", "reason": "x"}, today=date(2027, 2, 1))
    with pytest.raises(sales.Invalid):
        sb.accrue(db, FOUNDER, {"month": "2027-13", "reason": "x"}, today=date(2028, 2, 1))


def test_accrual_blocked_by_project_decision_review_or_refund_hold(db):
    book(db, REP_A, "650")
    book(db, REP_A, "0", fx=False, kind="project", sale_type="none")   # project: founder decision pending
    book(db, REP_B, "650")
    book(db, REP_B, "100", held=1)                                     # refund review still open
    book(db, REP_C, "650")
    out = accrue(db)
    assert out["created"] == 1 and {b["owner_id"] for b in out["blocked"]} == {"rep-a", "rep-b"}


def test_zero_bonus_months_create_nothing(db):
    book(db, REP_A, "499.99")
    assert accrue(db)["created"] == 0


# ---------------------------------------------------------------- finalisation (TCMB), payments, reversals, offsets
def test_approval_fixes_the_tcmb_rate_and_try_amount(db, monkeypatch):
    from control import tcmb_rates
    book(db, REP_A, "650")
    accrue(db)
    b = active(db)
    monkeypatch.setattr(tcmb_rates, "fetch_latest_usd_selling_rate",
                        lambda today, max_age_days=4: (_ for _ in ()).throw(tcmb_rates.RateUnavailable("yok")))
    with pytest.raises(sales.Invalid, match="TCMB"):
        approve(db, b["id"])
    assert active(db)["status"] == "pending"                   # no fallback rate, nothing finalised
    monkeypatch.setattr(tcmb_rates, "fetch_latest_usd_selling_rate",
                        lambda today, max_age_days=4: tcmb_rates.ExchangeRate(Decimal("43.1234"), date(2027, 1, 29)))
    approve(db, b["id"], today=date(2027, 2, 1))
    b = active(db)
    assert (b["status"], Decimal(str(b["fx_rate"])), b["fx_date"], b["bonus_try_minor"]) == ("approved", Decimal("43.1234"), "2027-01-29", 107809)
    assert b["outstanding"] == 107809


def test_payment_window_is_1_to_15_of_the_following_month(db):
    book(db, REP_A, "2000")
    accrue(db)
    approve(db, active(db)["id"])
    bid = active(db)["id"]
    for day in (date(2027, 1, 31), date(2027, 2, 16), date(2027, 3, 1)):
        with pytest.raises(sales.Invalid, match="1–15"):
            sb.pay(db, FOUNDER, {"id": bid, "amount_try": "100", "reference": f"H-{day}", "reason": "x"}, today=day)
    sb.pay(db, FOUNDER, {"id": bid, "amount_try": "4.200,00", "reference": "H-1", "reason": "havale"}, today=date(2027, 2, 15))
    assert active(db)["status"] == "paid" and active(db)["paid_on"] == "2027-02-15"


def test_paid_bonus_reversed_and_reaccrued_is_not_paid_twice_and_keeps_the_rate(db, monkeypatch):
    from control import tcmb_rates
    book(db, REP_A, "2000")
    accrue(db)
    approve(db, active(db)["id"])
    bid = active(db)["id"]
    sb.pay(db, FOUNDER, {"id": bid, "amount_try": "4200", "reference": "H-1", "reason": "havale"}, today=date(2027, 2, 5))
    sb.action(db, FOUNDER, {"id": bid, "decision": "reversed", "reason": "hatalı ters kayıt"})
    monkeypatch.setattr(tcmb_rates, "fetch_latest_usd_selling_rate",
                        lambda today, max_age_days=4: tcmb_rates.ExchangeRate(Decimal("50.0000"), today))
    accrue(db, today=date(2027, 2, 6))
    approve(db, active(db)["id"], today=date(2027, 2, 6))
    rev2 = active(db)
    assert rev2["revision"] == 2 and Decimal(str(rev2["fx_rate"])) == RATE       # first fixed rate reused
    assert rev2["status"] == "paid" and rev2["outstanding"] == 0                  # settled by the first payment
    assert db.execute("SELECT COUNT(*) FROM sales_success_bonus_payments WHERE kind='payment'").fetchone()[0] == 1
    with pytest.raises(sales.Invalid):
        sb.pay(db, FOUNDER, {"id": rev2["id"], "amount_try": "100", "reference": "H-2", "reason": "ikinci"}, today=date(2027, 2, 7))


def test_overpayment_after_partial_refund_is_offset_against_next_month(db):
    cm = book(db, REP_A, "1200")
    accrue(db)
    approve(db, active(db)["id"])
    sb.pay(db, FOUNDER, {"id": active(db)["id"], "amount_try": "2100", "reference": "H-1", "reason": "havale"}, today=date(2027, 2, 5))
    col = db.execute("SELECT collection_id FROM sales_commissions WHERE id=?", (cm,)).fetchone()[0]
    sales.partial_refund(db, FOUNDER, {"collection_id": col, "refunded_minor": "50000", "reason": "kısmi iade"})
    jan = active(db)
    assert sb.review_needed(db, jan)
    sb.action(db, FOUNDER, {"id": jan["id"], "decision": "reversed", "reason": "iade sonrası düzeltme"})
    accrue(db, today=date(2027, 2, 6))
    approve(db, active(db)["id"], today=date(2027, 2, 6))
    jan2 = active(db)
    assert Decimal(str(jan2["bonus_usd"])) == 25 and jan2["outstanding"] == -105000         # 2.100 TL paid, 1.050 TL earned
    book(db, REP_A, "700", day="2027-02-10")
    accrue(db, "2027-02")
    feb = active(db, month="2027-02")
    approve(db, feb["id"], today=date(2027, 3, 1))
    with pytest.raises(sales.Invalid, match="fazla ödemeyi aşamaz"):
        sb.offset(db, FOUNDER, {"owner_id": "rep-a", "from_month": "2027-01", "to_month": "2027-02", "amount_try": "1050,01", "reason": "x"})
    sb.offset(db, FOUNDER, {"owner_id": "rep-a", "from_month": "2027-01", "to_month": "2027-02", "amount_try": "1050", "reason": "mahsup"},
              today=date(2027, 3, 2))
    assert sb.ledger(db, "rep-a", "2027-01")["outstanding"] == 0 and sb.ledger(db, "rep-a", "2027-02")["outstanding"] == 0
    assert active(db, month="2027-02")["status"] == "paid"
    assert db.execute("SELECT COUNT(*) FROM sales_success_bonus_payments WHERE kind='offset'").fetchone()[0] == 2


def test_underpayment_is_paid_as_difference_only_and_references_are_unique(db):
    book(db, REP_A, "2000")
    accrue(db)
    approve(db, active(db)["id"])
    bid = active(db)["id"]
    sb.pay(db, FOUNDER, {"id": bid, "amount_try": "2520", "reference": "H-1", "reason": "kısmi"}, today=date(2027, 2, 5))
    b = active(db)
    assert b["status"] == "approved" and b["outstanding"] == 168000
    db.commit()
    with pytest.raises(sales.Invalid, match="aşamaz"):
        sb.pay(db, FOUNDER, {"id": bid, "amount_try": "1680,01", "reference": "H-2", "reason": "x"}, today=date(2027, 2, 6))
    with pytest.raises(Exception, match="UNIQUE"):
        sb.pay(db, FOUNDER, {"id": bid, "amount_try": "1", "reference": "H-1", "reason": "mükerrer referans"}, today=date(2027, 2, 6))
    db.rollback()
    sb.pay(db, FOUNDER, {"id": bid, "amount_try": "1.680,00", "reference": "H-2", "reason": "fark"}, today=date(2027, 2, 6))
    assert active(db)["status"] == "paid"


def test_difference_after_a_later_revision_is_paid_in_a_later_window(db):
    book(db, REP_A, "999.99")
    accrue(db)
    approve(db, active(db)["id"])
    sb.pay(db, FOUNDER, {"id": active(db)["id"], "amount_try": "1050", "reference": "H-1", "reason": "x"}, today=date(2027, 2, 5))
    sb.action(db, FOUNDER, {"id": active(db)["id"], "decision": "reversed", "reason": "geç doğrulanan satış"})
    book(db, REP_A, "100", day="2027-01-20")
    accrue(db, today=date(2027, 3, 3))
    approve(db, active(db)["id"], today=date(2027, 3, 3))
    assert active(db)["outstanding"] == 105000                                    # 50 USD - 25 USD at the fixed rate
    sb.pay(db, FOUNDER, {"id": active(db)["id"], "amount_try": "1050", "reference": "H-2", "reason": "fark"}, today=date(2027, 3, 10))
    assert active(db)["status"] == "paid"


def test_refund_review_blocks_approval_and_payment_server_side(db):
    cm = book(db, REP_A, "2000")
    accrue(db)
    b = active(db)
    db.execute("UPDATE sales_collections SET held=1 WHERE id=(SELECT collection_id FROM sales_commissions WHERE id=?)", (cm,))
    with pytest.raises(sales.Invalid, match="onaylanamaz"):
        approve(db, b["id"])
    db.execute("UPDATE sales_collections SET held=0")
    approve(db, b["id"])
    db.execute("UPDATE sales_collections SET held=1")
    with pytest.raises(sales.Invalid, match="ödeme yapılamaz"):
        sb.pay(db, FOUNDER, {"id": b["id"], "amount_try": "100", "reference": "H", "reason": "x"}, today=date(2027, 2, 5))


def test_transitions_are_guarded_against_concurrent_changes(db):
    book(db, REP_A, "2000")
    accrue(db)
    b = active(db)
    approve(db, b["id"])
    with pytest.raises(sales.Invalid):
        approve(db, b["id"])

    class Stale:
        rowcount = 0
    with pytest.raises(sales.Invalid, match="eş zamanlı"):
        sb._guard_row(Stale())
    events = [r[0] for r in db.execute("SELECT event FROM sales_audit WHERE target=? ORDER BY stamp", (b["id"],))]
    assert events == ["success_bonus_accrued", "success_bonus_approved"]


# ---------------------------------------------------------------- isolation and screens
def test_representative_isolation(db):
    book(db, REP_A, "650")
    book(db, REP_B, "5000")
    book(db, REP_C, "20000")
    assert set(summary(db, actor=REP_A)) == {"rep-a"}
    assert set(summary(db, actor=REP_B)) == {"rep-b"}
    assert set(summary(db, actor=REP_C)) == {"rep-c"}
    assert set(summary(db, actor=FOUNDER)) == {"rep-a", "rep-b", "rep-c"}
    accrue(db)
    assert [b["owner_id"] for b in sb.bonuses(db, REP_A)] == ["rep-a"]
    assert sb.payments(db, REP_A) == []
    page = sales_http.bonus_section(app, db, REP_A, lambda *a, **k: "", lambda *a, **k: "", "2027-01")
    assert "Sentetik Müşteri" in page and "Ece" not in page and "Can Temsilci" not in page
    assert "162,50 USD" in page and "1.250,00" not in page and "5.000,00 USD</strong>" not in page


def test_sales_hub_and_control_screens(db, monkeypatch):
    monkeypatch.setattr(sb, "month_of", lambda day=None: "2027-01")
    book(db, REP_A, "650")
    book(db, REP_B, "5000")
    rep_card = sales_http.bonus_progress_card(app, db, REP_A)
    for text in ("650,00 USD", "162,50 USD", "25,00 USD", "1.000,00 USD → 50,00 USD", "350,00 USD", "187,50 USD",
                 'role="progressbar"', 'aria-valuenow="30"', "Tahmini başarı primi (kesinleşmemiş)",
                 "Tahmini toplam kazanç (kesinleşmemiş)", "Bir sonraki prim kademesi", "takip eden ayın 1–15"):
        assert text in rep_card, text
    assert "Kesinleşmiş başarı primi" not in rep_card and "5.000,00" not in rep_card
    f = lambda action, fields, button="Kaydet": f"<form data-action='{action}'>{fields}{button}</form>"
    inp = lambda *a, **k: ""
    control = sales_http.bonus_section(app, db, FOUNDER, f, inp)
    for text in ("Deniz Temsilci", "Ece Temsilci", "187,50 USD", "500,00 USD", "1.250,00 USD", "3.250,00 USD",
                 "ERNASA’ya kalan", "Toplam temsilci kazancı", "Ay devam ediyor (tahmini)", "Kesinleşmiş prim",
                 "yürürlük 01.01.2027", "Prim ödeme ve mahsup defteri"):
        assert text in control, text
    assert "bonus_accrue" not in control
    assert ("bonus", "Başarı primi") in sales_http.FOUNDER_TABS


def test_finalised_bonus_is_shown_as_final_to_the_representative(db):
    book(db, REP_A, "650")
    accrue(db)
    assert "tahakkuk edildi, onay bekliyor" in sales_http.bonus_progress_card(app, db, REP_A, "2027-01")
    approve(db, active(db)["id"])
    card = sales_http.bonus_progress_card(app, db, REP_A, "2027-01")
    assert "Kesinleşmiş başarı primi" in card and "1.050,00 TL" in card and "Toplam hak edilen kazanç" in card


def test_http_tabs_and_commands_are_wired():
    source = open(sales_http.__file__, encoding="utf-8").read()
    assert "('bonus','Başarı primim')" in source and "'finance','bonus','payments'" in source
    assert "action.startswith('bonus_')" in source
    assert set(sb.COMMANDS) == {"bonus_accrue", "bonus_action", "bonus_pay", "bonus_offset", "bonus_project"}
    assert "partial_refund" in sales.COMMANDS


def test_migration_is_additive_and_rollback_refuses_financial_data():
    sql = re.sub(r"CREATE OR REPLACE TRIGGER.*?;", "", (MIG / "011_success_bonus.up.sql").read_text(), flags=re.S)
    assert "IF NOT EXISTS" in sql and not re.search(r"\b(DROP|DELETE|UPDATE|ALTER TABLE)\b", sql)
    down = (MIG / "011_success_bonus.down.sql").read_text()
    assert down.index("RAISE EXCEPTION") < down.index("DROP TABLE")
    gateway = open(os.path.join(os.path.dirname(sales.__file__), "render_gateway.py"), encoding="utf-8").read()
    assert gateway.index("010_commission_policy") < gateway.index("011_success_bonus")


# ---------------------------------------------------------------- real HTTP handler (founder + representative)
from tests.test_sales_hub import A, B, F, execute, http, sign_in, store, web  # noqa: E402,F401


def _install(db):
    for name in ("004_billing_quotes.up.sql", "005_billing_payments.up.sql", "006_billing_test.up.sql",
                 "007_bank_transfer.up.sql", "008_payment_link_events.up.sql", "009_commission_fx.up.sql", "010_commission_policy.up.sql"):
        db.executescript(re.sub(r"CREATE OR REPLACE TRIGGER.*?;|DO \$\$.*?END \$\$;", "", (MIG / name).read_text()
                                .replace("ernasa_control.", "").replace("ADD COLUMN IF NOT EXISTS", "ADD COLUMN")
                                .replace("CHECK (iban ~ '^TR[0-9]{24}$')", ""), flags=re.S))
    db.executescript(sb.sqlite_ddl())


def test_http_screens_founder_and_representative(store, web, monkeypatch):
    monkeypatch.setattr(sb, "month_of", lambda day=None: "2027-01")
    db, _ = store
    _install(db)
    book(db, A, "650", day=f"{sb.month_of()}-01")
    book(db, B, "5000", day=f"{sb.month_of()}-01")
    status, _, page = http(web, "/satis?tab=bonus", cookie="control_session=founder-cookie")
    page = page.decode()
    assert status == 200 and "Başarı primi tarifesi" in page and "Temsilci bazında aylık özet" in page
    assert "187,50 USD" in page and "ERNASA’ya kalan" in page and 'href="/control/satis?tab=bonus"' in page
    assert "Tahmini" in page or "tahmini" in page
    assert http(web, "/satis?tab=bonus&month=2026-11", cookie="control_session=founder-cookie")[0] == 200
    assert http(web, "/satis?tab=bonus&month=2026-1x", cookie="control_session=founder-cookie")[0] == 422
    cookie, _ = sign_in(web, "rep-a")
    status, _, mine = http(web, "/sales?tab=bonus", cookie=cookie)
    mine = mine.decode()
    assert status == 200 and "Başarı primim" in mine and "Aylık başarı primi" in mine and "187,50 USD" in mine
    assert "rep-b" not in mine and "Temsilci bazında aylık özet" not in mine
    status, _, home = http(web, "/sales", cookie=cookie)
    assert status == 200 and 'role="progressbar"' in home.decode()
    assert http(web, "/satis?tab=bonus", cookie=cookie)[0] == 303
    with pytest.raises(sales.Invalid) as error:
        execute(db, A, "bonus_accrue", month="2026-11", reason="x")
    assert error.value.status == 403


def test_academy_contract_and_guide_follow_the_control_rules():
    import pathlib
    import academy_content_v9 as academy
    root = pathlib.Path(sb.__file__).resolve().parents[1]
    faq = dict(academy.faq_entries())["Aylık başarı primi nasıl hesaplanır?"]
    for text in ("01.01.2027", "ikinci ürün", "yükseltme farkı", "kurucu onayıyla", "TCMB", "1–15", "60 günlük kampanya kapalıdır",
                 "20.000,00 USD → 1.500,00 USD"):
        assert text in faq, text
    assert "Aylık başarı primi nasıl hesaplanır?" in (root / "academy_portal_v9.html").read_text(encoding="utf-8")
    for doc in ("docs/sales/satis-ortakligi-sozlesmesi-sablonu.md", "docs/sales/satis-temsilcisi-kullanim-kilavuzu.md"):
        text = (root / doc).read_text(encoding="utf-8")
        assert all(rule in text for rule in sb.RULES), doc
        assert all(f"| {x} |" in text for _, _, x in sb.tariff_rows()), doc
    contract = (root / "docs/sales/satis-ortakligi-sozlesmesi-sablonu.md").read_text(encoding="utf-8")
    assert "4.3b. **Aylık başarı primi.**" in contract and "Ek-2" in contract
    assert "Mevcut imzalı sözleşmeler tek taraflı olarak değiştirilmez" in contract
