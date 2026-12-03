"""Real PostgreSQL: migration 011 through the CONTROL startup path (repeatable, existing rows unchanged), sale
types, accrual, payment ledger, offsets, partial refunds, unique / check constraints and append-only triggers.
Synthetic data only; everything is rolled back."""
from datetime import date
from decimal import Decimal
import os
import re

import psycopg2
from psycopg2.extensions import parse_dsn
import pytest

from control import postgres, render_gateway, sales, success_bonus as sb


def _db():
    dsn = os.getenv("SALES_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Disposable local PostgreSQL DSN not supplied")
    config = parse_dsn(dsn)
    assert config.get("host") in ("127.0.0.1", "localhost") and config.get("dbname", "").startswith("sales_test_")
    db = postgres.Connection(postgres.Target(dsn))
    if not db.execute("SELECT to_regnamespace('ernasa_control')").fetchone()[0]:
        with db.raw, db.raw.cursor() as cursor:
            for migration in ("001_schema_draft.up.sql", "002_session_rules.up.sql"):
                cursor.execute((render_gateway.CONTROL_MIGRATIONS / migration).read_text())
    render_gateway.ensure_sales_schema(db)
    render_gateway.ensure_billing_quote_schema(db)
    render_gateway.ensure_billing_payment_schema(db)
    return db


def fingerprint(db):
    """md5 of every ernasa_control table's full content (existing data must survive a re-run unchanged)."""
    tables = [r[0] for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname='ernasa_control' ORDER BY tablename").fetchall()]
    return {t: db.execute(f"SELECT md5(COALESCE(string_agg(x::text, '|' ORDER BY x::text), '')) FROM ernasa_control.{t} x").fetchone()[0]
            for t in tables}


def test_migration_011_rerun_keeps_every_existing_row():
    db = _db()
    try:
        before = fingerprint(db)
        render_gateway.ensure_billing_payment_schema(db)
        render_gateway.ensure_billing_payment_schema(db)
        after = fingerprint(db)
        assert after == before
        sql = (render_gateway.CONTROL_MIGRATIONS / "011_success_bonus.up.sql").read_text()
        assert set(re.findall(r"\b([a-z_]+)\.[a-z_]+\s*\(", sql)) <= {"ernasa_control"}   # never touches HR / candidate schemas
        triggers = {r[0] for r in db.execute("SELECT tgname FROM pg_trigger WHERE tgname LIKE 'sales_%immutable'").fetchall()}
        assert {"sales_subscription_types_immutable", "sales_collection_refunds_immutable", "sales_success_bonus_items_immutable",
                "sales_success_bonus_payments_immutable", "sales_success_bonus_project_decisions_immutable"} <= triggers
    finally:
        db.raw.rollback()
        db.close()


def test_success_bonus_ledger_and_constraints_on_postgres(monkeypatch):
    from control import tcmb_rates
    monkeypatch.setattr(tcmb_rates, "fetch_latest_usd_selling_rate",
                        lambda today, max_age_days=4: tcmb_rates.ExchangeRate(Decimal("42.5000"), today))
    db = _db()
    try:
        founder = db.execute("SELECT id FROM users WHERE role='founder' ORDER BY id LIMIT 1").fetchone()
        if founder is None:
            founder = db.execute("INSERT INTO users(email,name,secret,role) VALUES(?,?,?,?) RETURNING id",
                                 ("synthetic-founder@example.test", "F", "x", "founder")).fetchone()
        fid = founder[0]
        company = db.execute("INSERT INTO companies (name, status) VALUES (?,?) RETURNING id", ("Sentetik bayi bonus", "Aktif")).fetchone()[0]
        tag = os.urandom(4).hex()
        rep = sales.Actor("rep-pg-" + tag, company)
        F = sales.Actor(str(fid), None, True)
        db.execute("INSERT INTO sales_accounts(id,company_id,name,email,secret,active) VALUES(?,?,?,?,?,1)",
                   (rep.id, company, "PG Temsilci", f"pg-{tag}@example.test", "x"))
        month = "2031-11"
        commissions = []
        for n, (basis, period, sale_type) in enumerate((("650", 1, "acquisition"), ("600", 1, "reacquisition"),
                                                        ("900", 2, "acquisition"), ("999", 1, "resubscription"))):
            k = f"{tag}{n}"
            db.execute("INSERT INTO sales_customers(id,company_id,owner_id,name,identity_key,classification) VALUES(?,?,?,?,?,'new')",
                       ("cu" + k, company, rep.id, "Sentetik " + k, "domain:b" + k + ".example"))
            db.execute("INSERT INTO sales_opportunities VALUES(?,?,?,?,?,'subscription')", ("op" + k, company, rep.id, "cu" + k, "s"))
            db.execute("INSERT INTO sales_proposals(id,company_id,owner_id,opportunity_id,version,status,requested_minor,official_minor,brief) "
                       "VALUES(?,?,?,?,1,'approved',100,100,'s')", ("pr" + k, company, rep.id, "op" + k))
            db.execute("INSERT INTO sales_subscriptions VALUES(?,?,?,?)", ("su" + k, "op" + k, "cu" + k, int(sale_type == "acquisition")))
            db.execute("INSERT INTO sales_subscription_types VALUES(?,?,?,?,?,?,?)", ("su" + k, "cu" + k, "hr_flow", sale_type, month, None, 0))
            if period == 2:
                db.execute("INSERT INTO sales_collections(id,proposal_id,subscription_id,period,reference,net_minor,cost_minor,collected_on,verified_by,reason) "
                           "VALUES(?,?,?,1,?,100000,0,'2031-10-10',?,'s')", ("c0" + k, "pr" + k, "su" + k, "R0-" + k, fid))
            db.execute("INSERT INTO sales_collections(id,proposal_id,subscription_id,period,reference,net_minor,cost_minor,collected_on,verified_by,reason) "
                       "VALUES(?,?,?,?,?,100000,0,'2031-11-15',?,'s')", ("co" + k, "pr" + k, "su" + k, period, "R-" + k, fid))
            rate = 25 if period == 1 and sale_type != "resubscription" else 5
            db.execute("INSERT INTO sales_commissions(id,collection_id,amount_minor,rate,status) VALUES(?,?,1000,?,'pending')", ("cm" + k, "co" + k, rate))
            db.execute("INSERT INTO sales_commission_fx VALUES(?,?,?,?,?,?,?,?,?)",
                       ("cm" + k, basis, rate, str(Decimal(basis) * rate / 100), "42.5", "2031-11-15", "TCMB", 1000, 0))
            commissions.append("co" + k)
        s = {x["owner_id"]: x for x in sb.summarize(sb.month_rows(db, month, rep))}[rep.id]
        assert s["eligible_basis"] == Decimal("1250.00") and s["bonus"] == Decimal("50.00")
        db.execute("SAVEPOINT reacq")
        db.execute("INSERT INTO sales_opportunities VALUES(?,?,?,?,?,'subscription')", ("opx" + tag, company, rep.id, "cu" + tag + "1", "s"))
        db.execute("INSERT INTO sales_subscriptions VALUES(?,?,?,0)", ("sux" + tag, "opx" + tag, "cu" + tag + "1"))
        with pytest.raises(psycopg2.IntegrityError, match="sales_one_reacquisition_per_month"):
            db.execute("INSERT INTO sales_subscription_types VALUES(?,?,?,?,?,?,?)", ("sux" + tag, "cu" + tag + "1", "hr_flow", "reacquisition", month, None, 0))
        db.execute("ROLLBACK TO SAVEPOINT reacq")
        assert sb.accrue(db, F, {"month": month, "reason": "pg"}, today=date(2031, 12, 1))["created"] >= 1
        assert sb.accrue(db, F, {"month": month, "reason": "pg"}, today=date(2031, 12, 1))["created"] == 0
        bonus = sb.bonuses(db, rep)[0]
        assert Decimal(str(bonus["bonus_usd"])) == 50 and bonus["eligible_count"] == 2
        sb.action(db, F, {"id": bonus["id"], "decision": "approved", "reason": "ok"}, today=date(2031, 12, 2))
        approved = sb.bonuses(db, rep)[0]
        assert approved["bonus_try_minor"] == 212500 and Decimal(str(approved["fx_rate"])) == Decimal("42.5000")
        sb.pay(db, F, {"id": bonus["id"], "amount_try": "2.125,00", "reference": "PG-" + tag, "reason": "havale"}, today=date(2031, 12, 3))
        assert sb.bonuses(db, rep)[0]["status"] == "paid"
        # partial refund: commission and basis follow the real collection; ledger shows the overpayment
        sales.partial_refund(db, F, {"collection_id": commissions[1], "refunded_minor": "50000", "reason": "pg kısmi iade"})
        assert sb.review_needed(db, sb.bonuses(db, rep)[0])
        sb.action(db, F, {"id": bonus["id"], "decision": "reversed", "reason": "iade"})
        sb.accrue(db, F, {"month": month, "reason": "iade sonrası"}, today=date(2031, 12, 4))
        rev2 = [b for b in sb.bonuses(db, rep) if b["status"] != "reversed"][0]
        assert Decimal(str(rev2["bonus_usd"])) == 25 and rev2["revision"] == 2
        sb.action(db, F, {"id": rev2["id"], "decision": "approved", "reason": "ok"}, today=date(2031, 12, 5))
        assert sb.ledger(db, rep.id, month)["outstanding"] == -106250
        pending_id = "pend" + tag
        db.execute("INSERT INTO sales_success_bonuses(id,owner_id,company_id,month,revision,eligible_basis_usd,bonus_usd,tier_floor_usd,"
                   "eligible_count,tariff_version,status,accrued_by,accrued_at,reason) VALUES(?,?,?,'2031-10',1,600,25,500,1,'v','pending','1',0,'r')",
                   (pending_id, rep.id, company))
        for sql, err, match in (
            ("INSERT INTO sales_success_bonuses(id,owner_id,company_id,month,revision,eligible_basis_usd,bonus_usd,tier_floor_usd,"
             "eligible_count,tariff_version,status,accrued_by,accrued_at,reason) VALUES('dup{t}','{r}',{c},'{m}',9,1050,50,1000,2,'v','pending','1',0,'r')",
             psycopg2.IntegrityError, "sales_success_bonus_one_active"),
            ("INSERT INTO sales_success_bonuses(id,owner_id,company_id,month,revision,eligible_basis_usd,bonus_usd,tier_floor_usd,"
             "eligible_count,tariff_version,status,accrued_by,accrued_at,reason) VALUES('bad{t}','{r}',{c},'2031-10',1,1050,60,1000,2,'v','pending','1',0,'r')",
             psycopg2.IntegrityError, "check"),
            ("INSERT INTO sales_success_bonuses(id,owner_id,company_id,month,revision,eligible_basis_usd,bonus_usd,tier_floor_usd,"
             "eligible_count,tariff_version,status,accrued_by,accrued_at,reason) VALUES('old{t}','{r}',{c},'2026-12',1,5000,500,5000,1,'v','pending','1',0,'r')",
             psycopg2.IntegrityError, "check"),
            ("INSERT INTO sales_success_bonus_payments VALUES('p{t}','{r}',{c},'{m}',NULL,'payment',-5,NULL,'NEG{t}','r','1',0)",
             psycopg2.IntegrityError, "check"),
            ("UPDATE sales_success_bonuses SET status='approved' WHERE id='{b}'", psycopg2.IntegrityError, "check"),
            ("DELETE FROM sales_success_bonus_items", psycopg2.DatabaseError, "append-only"),
            ("UPDATE sales_success_bonus_payments SET amount_minor=1", psycopg2.DatabaseError, "append-only"),
            ("DELETE FROM sales_collection_refunds", psycopg2.DatabaseError, "append-only"),
            ("UPDATE sales_subscription_types SET sale_type='acquisition'", psycopg2.DatabaseError, "append-only"),
        ):
            db.execute("SAVEPOINT attempt")
            with pytest.raises(err, match=match):
                db.execute(sql.format(t=tag, r=rep.id, c=company, m=month, b=pending_id))
            db.execute("ROLLBACK TO SAVEPOINT attempt")
        triggers = {r[0] for r in db.execute("SELECT tgname FROM pg_trigger WHERE tgname LIKE 'sales_%immutable'").fetchall()}
        assert {"sales_subscription_types_immutable", "sales_collection_refunds_immutable", "sales_success_bonus_items_immutable",
                "sales_success_bonus_payments_immutable", "sales_success_bonus_project_decisions_immutable"} <= triggers
    finally:
        db.raw.rollback()
        db.close()
