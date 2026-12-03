"""Real PostgreSQL: migration 011 installs through the CONTROL startup path, is repeatable, keeps one active
bonus per representative and month, snapshots are immutable and the month query runs with psycopg2.
Synthetic data only; the transaction is rolled back."""
from datetime import date
from decimal import Decimal
import os

import psycopg2
from psycopg2.extensions import parse_dsn
import pytest

from control import postgres, render_gateway, sales, success_bonus as sb


def test_migration_011_and_accrual_on_postgres():
    dsn = os.getenv("SALES_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Disposable local PostgreSQL DSN not supplied")
    config = parse_dsn(dsn)
    assert config.get("host") in ("127.0.0.1", "localhost") and config.get("dbname", "").startswith("sales_test_")
    db = postgres.Connection(postgres.Target(dsn))
    try:
        if not db.execute("SELECT to_regnamespace('ernasa_control')").fetchone()[0]:
            with db.raw, db.raw.cursor() as cursor:
                for migration in ("001_schema_draft.up.sql", "002_session_rules.up.sql"):
                    cursor.execute((render_gateway.CONTROL_MIGRATIONS / migration).read_text())
        render_gateway.ensure_sales_schema(db)
        render_gateway.ensure_billing_quote_schema(db)
        render_gateway.ensure_billing_payment_schema(db)
        render_gateway.ensure_billing_payment_schema(db)  # repeatable, existing rows untouched
        assert sb.ready(db)
        founder = db.execute("SELECT id FROM users WHERE role='founder' ORDER BY id LIMIT 1").fetchone()
        if founder is None:
            founder = db.execute("INSERT INTO users(email,name,secret,role) VALUES(?,?,?,?) RETURNING id",
                                 ("synthetic-founder@example.test", "F", "x", "founder")).fetchone()
        fid = founder[0]
        company = db.execute("INSERT INTO companies (name, status) VALUES (?,?) RETURNING id", ("Sentetik bayi bonus", "Aktif")).fetchone()[0]
        tag = os.urandom(4).hex()
        rep = sales.Actor("rep-pg-" + tag, company)
        db.execute("INSERT INTO sales_accounts(id,company_id,name,email,secret,active) VALUES(?,?,?,?,?,1)",
                   (rep.id, company, "PG Temsilci", f"pg-{tag}@example.test", "x"))
        for n, (basis, period) in enumerate((("650", 1), ("400", 1), ("900", 2))):
            k = f"{tag}{n}"
            db.execute("INSERT INTO sales_customers(id,company_id,owner_id,name,identity_key,classification) VALUES(?,?,?,?,?,'new')",
                       ("cu" + k, company, rep.id, "Sentetik " + k, "domain:b" + k + ".example"))
            db.execute("INSERT INTO sales_opportunities VALUES(?,?,?,?,?,'subscription')", ("op" + k, company, rep.id, "cu" + k, "s"))
            db.execute("INSERT INTO sales_proposals(id,company_id,owner_id,opportunity_id,version,status,requested_minor,official_minor,brief) "
                       "VALUES(?,?,?,?,1,'approved',100,100,'s')", ("pr" + k, company, rep.id, "op" + k))
            db.execute("INSERT INTO sales_subscriptions VALUES(?,?,?,0)", ("su" + k, "op" + k, "cu" + k))
            if period == 2:
                db.execute("INSERT INTO sales_collections(id,proposal_id,subscription_id,period,reference,net_minor,cost_minor,collected_on,verified_by,reason) "
                           "VALUES(?,?,?,1,?,100,0,'2026-10-10',?,'s')", ("c0" + k, "pr" + k, "su" + k, "R0-" + k, fid))
            db.execute("INSERT INTO sales_collections(id,proposal_id,subscription_id,period,reference,net_minor,cost_minor,collected_on,verified_by,reason) "
                       "VALUES(?,?,?,?,?,100,0,'2026-11-15',?,'s')", ("co" + k, "pr" + k, "su" + k, period, "R-" + k, fid))
            rate = 25 if period == 1 else 5
            db.execute("INSERT INTO sales_commissions(id,collection_id,amount_minor,rate,status) VALUES(?,?,1,?,'pending')", ("cm" + k, "co" + k, rate))
            db.execute("INSERT INTO sales_commission_fx VALUES(?,?,?,?,?,?,?,?,?)",
                       ("cm" + k, basis, rate, str(Decimal(basis) * rate / 100), "42.5", "2026-11-15", "TCMB", 1, 0))
        s = {x["owner_id"]: x for x in sb.summarize(sb.month_rows(db, "2026-11", rep))}[rep.id]
        assert s["eligible_basis"] == Decimal("1050.00") and s["bonus"] == Decimal("50.00")
        assert s["commission"] == Decimal("262.50") + Decimal("45.00")
        founder_actor = sales.Actor(str(fid), None, True)
        out = sb.accrue(db, founder_actor, {"month": "2026-11", "reason": "pg"}, today=date(2026, 12, 1))
        assert out["created"] >= 1
        assert sb.accrue(db, founder_actor, {"month": "2026-11", "reason": "pg"}, today=date(2026, 12, 1))["created"] == 0
        bonus = [b for b in sb.bonuses(db, rep)][0]
        assert Decimal(str(bonus["bonus_usd"])) == 50 and bonus["eligible_count"] == 2
        db.execute("SAVEPOINT dup")
        with pytest.raises(psycopg2.IntegrityError, match="sales_success_bonus_one_active"):
            db.execute("INSERT INTO sales_success_bonuses(id,owner_id,company_id,month,revision,eligible_basis_usd,bonus_usd,tier_floor_usd,"
                       "eligible_count,tariff_version,status,accrued_by,accrued_at,reason) VALUES(?,?,?,'2026-11',9,1050,50,1000,2,'v','pending','1',0,'r')",
                       ("dup" + tag, rep.id, company))
        db.execute("ROLLBACK TO SAVEPOINT dup")
        db.execute("SAVEPOINT bad")
        with pytest.raises(psycopg2.IntegrityError, match="check"):
            db.execute("INSERT INTO sales_success_bonuses(id,owner_id,company_id,month,revision,eligible_basis_usd,bonus_usd,tier_floor_usd,"
                       "eligible_count,tariff_version,status,accrued_by,accrued_at,reason) VALUES(?,?,?,'2026-10',1,1050,60,1000,2,'v','pending','1',0,'r')",
                       ("bad" + tag, rep.id, company))
        db.execute("ROLLBACK TO SAVEPOINT bad")
        db.execute("SAVEPOINT imm")
        with pytest.raises(psycopg2.DatabaseError):
            db.execute("DELETE FROM sales_success_bonus_items WHERE bonus_id=?", (bonus["id"],))
        db.execute("ROLLBACK TO SAVEPOINT imm")
    finally:
        db.raw.rollback()
        db.close()
