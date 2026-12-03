"""Monthly success bonus (kurucu onayı 03.12.2026). SQLite + synthetic data only; nothing leaves the machine.

Covers every tariff boundary, non-cumulative tiers, eligibility (renewal, existing customer, refund hold,
reversal, missing USD basis, upgrade difference), Istanbul month transitions, accrual idempotency and
duplicate protection, reversal and re-accrual, payment transitions, representative data isolation and the
CONTROL / Sales Hub screens. The normal commission rows are verified to stay untouched.
"""
from datetime import date, datetime, timezone
from decimal import Decimal
import os
import re

import pytest

from control import app, sales, sales_http, success_bonus as sb
from tests.test_commission_fx import FOUNDER, REP_A, REP_B, MIG, cmd, pay_bank, sale

REP_C = sales.Actor("rep-c", 2)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("HR_PAYMENTS_ENABLED", "1")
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


def book(db, rep, basis, *, period=1, rate=25, day="2026-11-10", held=0, status="pending", fx=True, kind=None,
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


def effective(db, month="2026-11"):
    return sb.set_effective(db, FOUNDER, {"month": month, "confirm": "YÜRÜRLÜK " + month, "reason": "kurucu kararı"})


def summary(db, month="2026-11", actor=None):
    return {s["owner_id"]: s for s in sb.summarize(sb.month_rows(db, month, actor))}


def commissions(db):
    return [tuple(r) for r in db.execute("SELECT * FROM sales_commissions ORDER BY id").fetchall()]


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
    assert sb.TARIFF_VERSION == "2026-12-03"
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


def test_eligibility_comes_from_the_sale_not_the_rate(db):
    book(db, REP_A, "400")                                              # first subscription, counted
    book(db, REP_A, "300", rate=25, sale_type="reacquisition")          # genuine re-acquisition, counted
    book(db, REP_A, "999", rate=25, sale_type="resubscription")         # a %25 row alone does not qualify
    book(db, REP_A, "999", rate=5, sale_type="resubscription")          # same-month / continuous: not new
    book(db, REP_A, "999", period=2, rate=5, sale_type="acquisition")   # renewal
    book(db, REP_A, "999", rate=0)                                      # existing customer
    book(db, REP_A, "999", held=1)                                      # refund / cancellation review
    book(db, REP_A, "999", status="reversed")                           # reversed
    book(db, REP_A, "999", fx=False)                                    # manual, no USD snapshot
    book(db, REP_A, "999", sale_type="none")                            # no recorded sale type
    book(db, REP_A, "75", rate=5)                                       # second product: founder decision pending
    book(db, REP_A, "150", rate=2)                                      # upgrade difference: founder decision pending
    book(db, REP_A, "999", reference="TEST-shopier_hr:x")               # test payment reference: never counted
    rows = {r["commission_id"]: r for r in sb.month_rows(db, "2026-11")}
    cats = sorted(r["category"] for r in rows.values())
    assert cats.count("acquisition") == 1 and cats.count("reacquisition") == 1 and cats.count("resubscription") == 2
    assert {"renewal", "existing", "refunded", "no_usd", "no_type", "second_product", "upgrade"} <= set(cats)
    assert len(rows) == 12
    s = summary(db)["rep-a"]
    assert s["eligible_basis"] == Decimal("700.00") and s["bonus"] == Decimal("25")
    assert s["pending_decision"] == 2 and s["review"] == 2 and s["held"] == 1


def test_partial_refund_corrects_commission_and_bonus_basis(db):
    cm = book(db, REP_A, "600")
    col = db.execute("SELECT collection_id FROM sales_commissions WHERE id=?", (cm,)).fetchone()[0]
    before = [tuple(r) for r in db.execute("SELECT * FROM sales_commissions")]
    out = sales.partial_refund(db, FOUNDER, {"collection_id": col, "refunded_minor": "25000", "reason": "kısmi iade"})
    assert out["commission_reduction_minor"] > 0 and not out["recover_from_paid"]
    r = sb.month_rows(db, "2026-11")[0]
    assert r["net_basis"] == Decimal("450.00") and r["net_commission"] == Decimal("112.50")
    assert summary(db)["rep-a"]["bonus"] == 0                            # 450 < 500: the tier follows the real collection
    sales.partial_refund(db, FOUNDER, {"collection_id": col, "refunded_minor": "25000", "reason": "ikinci kısmi iade"})
    assert sb.month_rows(db, "2026-11")[0]["net_basis"] == Decimal("300.00")
    with pytest.raises(sales.Invalid, match="Tam iade"):
        sales.partial_refund(db, FOUNDER, {"collection_id": col, "refunded_minor": "50000", "reason": "tam"})
    with pytest.raises(sales.Invalid):
        sales.partial_refund(db, REP_A, {"collection_id": col, "refunded_minor": "1", "reason": "x"})
    assert [tuple(r) for r in db.execute("SELECT * FROM sales_commissions")] == before    # nothing rewritten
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
    book(db, REP_A, "400", day="2026-11-30")
    book(db, REP_A, "400", day="2026-12-01")
    assert summary(db, "2026-11")["rep-a"]["bonus"] == 0 and summary(db, "2026-12")["rep-a"]["bonus"] == 0
    book(db, REP_A, "100", day="2026-12-31")
    book(db, REP_A, "5000", day="2027-01-01")
    assert summary(db, "2026-12")["rep-a"]["bonus"] == Decimal("25")
    assert summary(db, "2027-01")["rep-a"]["bonus"] == Decimal("500")
    assert sb.month_of(date(2026, 12, 31)) == "2026-12" and sb.month_bounds("2026-12") == (date(2026, 12, 1), date(2027, 1, 1))


def test_real_bank_payment_counts_in_istanbul_month(db):
    """End-to-end booking engine: 30.11 21:30 UTC is already 01.12 in Istanbul."""
    _, prop = sale(db, 3)
    pay_bank(db, prop, plan="PRO", now=datetime(2026, 11, 30, 21, 30, tzinfo=timezone.utc))
    assert "rep-a" not in summary(db, "2026-11")
    s = summary(db, "2026-12")["rep-a"]
    assert s["eligible_basis"] == Decimal("999.99") and s["commission"] == Decimal("250.00") and s["bonus"] == Decimal("25")
    assert [r["category"] for r in sb.month_rows(db, "2026-12")] == ["acquisition"]


# ---------------------------------------------------------------- effective month and accrual
def test_effective_month_is_a_recorded_founder_decision(db):
    book(db, REP_A, "650")
    with pytest.raises(sales.Invalid, match="yürürlük"):
        sb.accrue(db, FOUNDER, {"month": "2026-11", "reason": "x"}, today=date(2026, 12, 1))
    with pytest.raises(sales.Invalid, match="Onay metni"):
        sb.set_effective(db, FOUNDER, {"month": "2026-12", "confirm": "evet", "reason": "x"})
    with pytest.raises(sales.Invalid):
        sb.set_effective(db, REP_A, {"month": "2026-12", "confirm": "YÜRÜRLÜK 2026-12", "reason": "x"})
    effective(db, "2026-12")
    with pytest.raises(sales.Invalid, match="değiştirilemez"):
        effective(db, "2026-11")
    with pytest.raises(sales.Invalid, match="önce"):
        sb.accrue(db, FOUNDER, {"month": "2026-11", "reason": "x"}, today=date(2026, 12, 1))


def test_accrual_only_after_month_close_idempotent_and_no_duplicates(db):
    effective(db)
    book(db, REP_A, "650")
    book(db, REP_B, "5000")
    before = commissions(db)
    with pytest.raises(sales.Invalid, match="Ay kapanmadan"):
        sb.accrue(db, FOUNDER, {"month": "2026-11", "reason": "ay sonu"}, today=date(2026, 11, 30))
    out = sb.accrue(db, FOUNDER, {"month": "2026-11", "reason": "ay sonu"}, today=date(2026, 12, 1))
    assert out == {"month": "2026-11", "created": 2, "skipped_existing": 0, "blocked": []}
    again = sb.accrue(db, FOUNDER, {"month": "2026-11", "reason": "tekrar"}, today=date(2026, 12, 2))
    assert again["created"] == 0 and again["skipped_existing"] == 2
    rows = {b["owner_id"]: b for b in sb.bonuses(db, FOUNDER)}
    assert Decimal(str(rows["rep-a"]["bonus_usd"])) == 25 and Decimal(str(rows["rep-b"]["bonus_usd"])) == 500
    with pytest.raises(Exception, match="UNIQUE"):
        db.execute("INSERT INTO sales_success_bonuses(id,owner_id,company_id,month,revision,eligible_basis_usd,bonus_usd,tier_floor_usd,"
                   "eligible_count,tariff_version,status,accrued_by,accrued_at,reason) VALUES('x','rep-a',1,'2026-11',2,'650','25','500',1,'v','pending','1',0,'r')")
    db.rollback()
    assert commissions(db) == before, "normal commission rows must stay untouched"
    with pytest.raises(sales.Invalid):
        sb.accrue(db, REP_A, {"month": "2026-11", "reason": "x"}, today=date(2026, 12, 1))
    with pytest.raises(sales.Invalid):
        sb.accrue(db, FOUNDER, {"month": "2026-13", "reason": "x"}, today=date(2027, 2, 1))


def test_accrual_blocked_by_pending_decisions_review_or_refund_hold(db):
    effective(db)
    book(db, REP_A, "650")
    book(db, REP_A, "75", rate=5)                 # second product: founder decision pending
    book(db, REP_B, "650")
    book(db, REP_B, "100", held=1)                # refund review still open
    book(db, REP_C, "650")
    out = sb.accrue(db, FOUNDER, {"month": "2026-11", "reason": "x"}, today=date(2026, 12, 1))
    assert out["created"] == 1 and {b["owner_id"] for b in out["blocked"]} == {"rep-a", "rep-b"}


def test_zero_bonus_months_create_nothing(db):
    effective(db)
    book(db, REP_A, "499.99")
    assert sb.accrue(db, FOUNDER, {"month": "2026-11", "reason": "x"}, today=date(2026, 12, 1))["created"] == 0


# ---------------------------------------------------------------- payments, reversals, offsets
def accrue_and_approve(db, today=date(2026, 12, 1)):
    sb.accrue(db, FOUNDER, {"month": "2026-11", "reason": "x"}, today=today)
    b = [x for x in sb.bonuses(db, FOUNDER) if x["status"] == "pending"][0]
    sb.action(db, FOUNDER, {"id": b["id"], "decision": "approved", "reason": "ok"}, today=today)
    return b["id"]


def test_paid_bonus_reversed_and_reaccrued_is_not_paid_twice(db):
    effective(db)
    book(db, REP_A, "2000")
    bid = accrue_and_approve(db)
    sb.pay(db, FOUNDER, {"id": bid, "amount_usd": "100", "reference": "H-1", "reason": "havale"}, today=date(2026, 12, 5))
    assert sb.bonuses(db, FOUNDER)[0]["status"] == "paid"
    sb.action(db, FOUNDER, {"id": bid, "decision": "reversed", "reason": "hatalı ters kayıt"})
    accrue_and_approve(db, date(2026, 12, 6))
    rev2 = sb.bonuses(db, FOUNDER)[0]
    assert rev2["revision"] == 2 and rev2["status"] == "paid" and rev2["outstanding"] == 0    # settled by the first payment
    assert db.execute("SELECT COUNT(*) FROM sales_success_bonus_payments WHERE kind='payment'").fetchone()[0] == 1
    with pytest.raises(sales.Invalid):
        sb.pay(db, FOUNDER, {"id": rev2["id"], "amount_usd": "100", "reference": "H-2", "reason": "ikinci"}, today=date(2026, 12, 7))


def test_overpayment_after_partial_refund_is_offset_against_next_month(db):
    effective(db)
    cm = book(db, REP_A, "1200")
    bid = accrue_and_approve(db)
    sb.pay(db, FOUNDER, {"id": bid, "amount_usd": "50", "reference": "H-1", "reason": "havale"}, today=date(2026, 12, 5))
    col = db.execute("SELECT collection_id FROM sales_commissions WHERE id=?", (cm,)).fetchone()[0]
    sales.partial_refund(db, FOUNDER, {"collection_id": col, "refunded_minor": "50000", "reason": "kısmi iade"})
    nov = sb.bonuses(db, FOUNDER)[0]
    assert sb.review_needed(db, nov)
    sb.action(db, FOUNDER, {"id": nov["id"], "decision": "reversed", "reason": "iade sonrası düzeltme"})
    accrue_and_approve(db, date(2026, 12, 6))
    nov2 = [b for b in sb.bonuses(db, FOUNDER) if b["status"] != "reversed"][0]
    assert Decimal(str(nov2["bonus_usd"])) == 25 and nov2["outstanding"] == Decimal("-25.00")   # 50 paid, 25 earned
    book(db, REP_A, "700", day="2026-12-10")
    sb.accrue(db, FOUNDER, {"month": "2026-12", "reason": "x"}, today=date(2027, 1, 1))
    dec_b = [b for b in sb.bonuses(db, FOUNDER, month="2026-12")][0]
    sb.action(db, FOUNDER, {"id": dec_b["id"], "decision": "approved", "reason": "ok"}, today=date(2027, 1, 1))
    with pytest.raises(sales.Invalid, match="fazla ödemeyi aşamaz"):
        sb.offset(db, FOUNDER, {"owner_id": "rep-a", "from_month": "2026-11", "to_month": "2026-12", "amount_usd": "30", "reason": "x"})
    sb.offset(db, FOUNDER, {"owner_id": "rep-a", "from_month": "2026-11", "to_month": "2026-12", "amount_usd": "25", "reason": "mahsup"},
              today=date(2027, 1, 2))
    assert sb.ledger(db, "rep-a", "2026-11")["outstanding"] == 0 and sb.ledger(db, "rep-a", "2026-12")["outstanding"] == 0
    assert sb.bonuses(db, FOUNDER, month="2026-12")[0]["status"] == "paid"
    assert db.execute("SELECT COUNT(*) FROM sales_success_bonus_payments WHERE kind='offset'").fetchone()[0] == 2


def test_underpayment_is_paid_as_difference_only(db):
    effective(db)
    book(db, REP_A, "2000")
    bid = accrue_and_approve(db)
    sb.pay(db, FOUNDER, {"id": bid, "amount_usd": "60", "reference": "H-1", "reason": "kısmi"}, today=date(2026, 12, 5))
    b = sb.bonuses(db, FOUNDER)[0]
    assert b["status"] == "approved" and b["outstanding"] == Decimal("40.00")
    db.commit()
    with pytest.raises(sales.Invalid, match="aşamaz"):
        sb.pay(db, FOUNDER, {"id": bid, "amount_usd": "40.01", "reference": "H-2", "reason": "x"}, today=date(2026, 12, 6))
    with pytest.raises(Exception, match="UNIQUE"):
        sb.pay(db, FOUNDER, {"id": bid, "amount_usd": "1", "reference": "H-1", "reason": "mükerrer referans"}, today=date(2026, 12, 6))
    db.rollback()
    sb.pay(db, FOUNDER, {"id": bid, "amount_usd": "40,00", "reference": "H-2", "reason": "fark"}, today=date(2026, 12, 6))
    assert sb.bonuses(db, FOUNDER)[0]["status"] == "paid"


def test_refund_review_blocks_approval_and_payment_server_side(db):
    effective(db)
    cm = book(db, REP_A, "2000")
    sb.accrue(db, FOUNDER, {"month": "2026-11", "reason": "x"}, today=date(2026, 12, 1))
    b = sb.bonuses(db, FOUNDER)[0]
    db.execute("UPDATE sales_collections SET held=1 WHERE id=(SELECT collection_id FROM sales_commissions WHERE id=?)", (cm,))
    with pytest.raises(sales.Invalid, match="onaylanamaz"):
        sb.action(db, FOUNDER, {"id": b["id"], "decision": "approved", "reason": "x"})
    db.execute("UPDATE sales_collections SET held=0")
    sb.action(db, FOUNDER, {"id": b["id"], "decision": "approved", "reason": "x"})
    db.execute("UPDATE sales_collections SET held=1")
    with pytest.raises(sales.Invalid, match="ödeme yapılamaz"):
        sb.pay(db, FOUNDER, {"id": b["id"], "amount_usd": "100", "reference": "H", "reason": "x"}, today=date(2026, 12, 5))


def test_transitions_are_guarded_against_concurrent_changes(db):
    effective(db)
    book(db, REP_A, "2000")
    sb.accrue(db, FOUNDER, {"month": "2026-11", "reason": "x"}, today=date(2026, 12, 1))
    b = sb.bonuses(db, FOUNDER)[0]
    sb.action(db, FOUNDER, {"id": b["id"], "decision": "approved", "reason": "1"})
    with pytest.raises(sales.Invalid):                          # second approval of the same record
        sb.action(db, FOUNDER, {"id": b["id"], "decision": "approved", "reason": "2"})

    class Stale:                                                # a concurrent writer changed the row first
        rowcount = 0
    with pytest.raises(sales.Invalid, match="eş zamanlı"):
        sb._guard_row(Stale())
    with pytest.raises(sales.Invalid):
        sb.pay(db, FOUNDER, {"id": b["id"], "amount_usd": "10", "reference": "E", "reason": "erken"}, today=date(2026, 11, 30))
    events = [r[0] for r in db.execute("SELECT event FROM sales_audit WHERE target=? ORDER BY stamp", (b["id"],))]
    assert events == ["success_bonus_accrued", "success_bonus_approved"]


# ---------------------------------------------------------------- isolation and screens
def test_representative_isolation(db):
    effective(db)
    book(db, REP_A, "650")
    book(db, REP_B, "5000")
    book(db, REP_C, "20000")
    assert set(summary(db, actor=REP_A)) == {"rep-a"}
    assert set(summary(db, actor=REP_B)) == {"rep-b"}
    assert set(summary(db, actor=REP_C)) == {"rep-c"}
    assert set(summary(db, actor=FOUNDER)) == {"rep-a", "rep-b", "rep-c"}
    sb.accrue(db, FOUNDER, {"month": "2026-11", "reason": "x"}, today=date(2026, 12, 1))
    assert [b["owner_id"] for b in sb.bonuses(db, REP_A)] == ["rep-a"]
    assert sb.payments(db, REP_A) == []
    page = sales_http.bonus_section(app, db, REP_A, lambda *a, **k: "", lambda *a, **k: "", "2026-11")
    assert "Sentetik Müşteri" in page and "Ece" not in page and "Can Temsilci" not in page
    assert "162,50 USD" in page and "1.250,00" not in page and "5.000,00 USD</strong>" not in page


def test_sales_hub_and_control_screens(db):
    book(db, REP_A, "650", day=f"{sb.month_of()}-01")
    book(db, REP_B, "5000", day=f"{sb.month_of()}-01")
    rep_card = sales_http.bonus_progress_card(app, db, REP_A)
    for text in ("650,00 USD", "162,50 USD", "25,00 USD", "1.000,00 USD → 50,00 USD", "350,00 USD", "187,50 USD",
                 'role="progressbar"', 'aria-valuenow="30"', "Tahmini başarı primi (kesinleşmemiş)",
                 "Tahmini toplam kazanç (kesinleşmemiş)", "Bir sonraki prim kademesi"):
        assert text in rep_card, text
    assert "Kesinleşmiş başarı primi" not in rep_card and "5.000,00" not in rep_card
    f = lambda action, fields, button="Kaydet": f"<form data-action='{action}'>{fields}{button}</form>"
    inp = lambda *a, **k: ""
    control = sales_http.bonus_section(app, db, FOUNDER, f, inp)
    for text in ("Deniz Temsilci", "Ece Temsilci", "187,50 USD", "500,00 USD", "1.250,00 USD", "3.250,00 USD",
                 "ERNASA’ya kalan", "Toplam temsilci kazancı", "Ay devam ediyor (tahmini)", "Kesinleşmiş prim",
                 "Yürürlük (kurucu kararı bekliyor)", "bonus_effective", "Prim ödeme ve mahsup defteri"):
        assert text in control, text
    assert "bonus_accrue" not in control  # no effective month, current month
    assert ("bonus", "Başarı primi") in sales_http.FOUNDER_TABS


def test_accrued_bonus_is_shown_as_final_to_the_representative(db):
    effective(db)
    book(db, REP_A, "650")
    sb.accrue(db, FOUNDER, {"month": "2026-11", "reason": "x"}, today=date(2026, 12, 1))
    card = sales_http.bonus_progress_card(app, db, REP_A, "2026-11")
    assert "Kesinleşmiş başarı primi (CONTROL tahakkuku)" in card and "Toplam hak edilen kazanç" in card


def test_http_tabs_and_commands_are_wired():
    source = open(sales_http.__file__, encoding="utf-8").read()
    assert "('bonus','Başarı primim')" in source and "'finance','bonus','payments'" in source
    assert "action.startswith('bonus_')" in source
    assert set(sb.COMMANDS) == {"bonus_accrue", "bonus_action", "bonus_pay", "bonus_offset", "bonus_effective"}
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


def test_http_screens_founder_and_representative(store, web):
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
