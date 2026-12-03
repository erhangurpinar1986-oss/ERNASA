"""Migration 011 (başarı primi) ve 012 (BÖRÜ API) gerçek PostgreSQL'de birlikte: tekrar çalıştırılabilir, mevcut satırları
değiştirmez, birbirinin tablolarına dokunmaz; BÖRÜ'nün çalışma anında kurduğu şema 012 ile aynı kolonları üretir.
Geri alma (down) dosyaları ÇALIŞTIRILMAZ, yalnız içerikleri denetlenir. Sentetik veri; işlem sonunda geri alınır."""
import os
import re

import pytest
from psycopg2.extensions import parse_dsn

from control import boru_api, postgres, render_gateway

MIG = render_gateway.CONTROL_MIGRATIONS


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
                cursor.execute((MIG / migration).read_text())
    return db


def fingerprint(db):
    tables = [r[0] for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname='ernasa_control' ORDER BY tablename").fetchall()]
    return {t: db.execute(f"SELECT md5(COALESCE(string_agg(x::text, '|' ORDER BY x::text), '')) FROM ernasa_control.{t} x").fetchone()[0]
            for t in tables}


def columns(db, table):
    return [r[0] for r in db.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='ernasa_control' "
                                     "AND table_name=? ORDER BY ordinal_position", (table,)).fetchall()]


def test_011_and_012_are_repeatable_additive_and_independent():
    db = _db()
    try:
        render_gateway.ensure_sales_schema(db)
        render_gateway.ensure_billing_quote_schema(db)
        render_gateway.ensure_billing_payment_schema(db)          # 004–011
        with db.raw.cursor() as cursor:
            cursor.execute((MIG / "012_boru_api.up.sql").read_text())
        before = fingerprint(db)
        for _ in range(2):                                         # her açılışta yeniden çalışır
            render_gateway.ensure_billing_payment_schema(db)
            with db.raw.cursor() as cursor:
                cursor.execute((MIG / "012_boru_api.up.sql").read_text())
        assert fingerprint(db) == before
        assert {"sales_success_bonuses", "sales_success_bonus_payments", "boru_api_keys", "boru_api_audit"} <= set(before)
        # BÖRÜ'nün çalışma anındaki şeması (ensure_schema) 012 ile aynı kolonları üretir
        cols = {t: columns(db, t) for t in ("boru_api_keys", "boru_api_audit")}
        for stmt in boru_api.SCHEMA:
            table = re.search(r"CREATE TABLE IF NOT EXISTS (\w+)", stmt)
            if table and table.group(1) in cols:
                declared = [c.split()[0] for c in re.search(r"\((.*)\)", stmt, re.S).group(1).split(",")
                            if c.strip() and not c.strip().upper().startswith(("PRIMARY", "UNIQUE", "FOREIGN", "CHECK"))]
                assert [c.strip() for c in declared] == cols[table.group(1)], table.group(1)
    finally:
        db.raw.rollback()
        db.close()


def test_up_migrations_never_drop_or_delete_and_down_files_are_guarded_or_scoped():
    for name in ("011_success_bonus.up.sql", "012_boru_api.up.sql"):
        sql = re.sub(r"--[^\n]*", "", re.sub(r"CREATE OR REPLACE TRIGGER.*?;", "", (MIG / name).read_text(), flags=re.S))
        assert not re.search(r"\b(DROP|DELETE|TRUNCATE|UPDATE|ALTER TABLE)\b", sql), name
        assert set(re.findall(r"\b([a-z_]+)\.[a-z_]+", sql)) <= {"ernasa_control"}, name
    down11 = (MIG / "011_success_bonus.down.sql").read_text()
    assert down11.index("RAISE EXCEPTION") < down11.index("DROP TABLE")       # finansal kayıt varsa çalışmaz
    down12 = (MIG / "012_boru_api.down.sql").read_text()
    assert set(re.findall(r"DROP TABLE IF EXISTS ernasa_control\.(\w+)", down12)) == {"boru_api_keys", "boru_api_audit"}
