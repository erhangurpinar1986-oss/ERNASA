"""NEXUS 12 gerçek PostgreSQL'de: migration 013 tekrar çalıştırılabilir ve yalnız ekleme yapar; tüm ajan rutinleri,
LARA araçları, benzetim araması ve ret listesinin silinemezliği PG üzerinde çalışır. Down migration ÇALIŞTIRILMAZ."""
import os
import re
import secrets
from pathlib import Path

import pytest
from psycopg2.extensions import parse_dsn

from control import app as c, demo, postgres, render_gateway
from control.nexus import agents, lara, leads, runtime, store, telephony, tools

MIG = Path(__file__).resolve().parents[1] / 'migrations' / 'control_postgresql'


@pytest.fixture()
def target(monkeypatch, tmp_path):
    import database
    monkeypatch.setattr(database, 'DATABASE_PATH', tmp_path / 'hr.db')
    dsn = os.getenv('SALES_TEST_POSTGRES_DSN')
    if not dsn:
        pytest.skip('Disposable local PostgreSQL DSN not supplied')
    config = parse_dsn(dsn)
    assert config.get('host') in ('127.0.0.1', 'localhost') and config.get('dbname', '').startswith('sales_test_')
    target = postgres.Target(dsn)
    db = postgres.Connection(target)
    if not db.execute("SELECT to_regnamespace('ernasa_control')").fetchone()[0]:
        with db.raw, db.raw.cursor() as cursor:
            for migration in ('001_schema_draft.up.sql', '002_session_rules.up.sql'):
                cursor.execute((MIG / migration).read_text())
    render_gateway.ensure_sales_schema(db)
    render_gateway.ensure_billing_quote_schema(db)
    render_gateway.ensure_billing_payment_schema(db)
    db.close()
    store._ready.discard(store.db_key(target))
    yield target


def _fingerprint(db):
    rows = db.execute("SELECT tablename FROM pg_tables WHERE schemaname='ernasa_control' AND tablename NOT LIKE 'nexus%' "
                      'ORDER BY 1').fetchall()
    return {r[0]: db.execute(f"SELECT md5(COALESCE(string_agg(x::text, '|' ORDER BY x::text), '')) FROM ernasa_control.{r[0]} x").fetchone()[0]
            for r in rows}


def test_migration_013_is_additive_and_repeatable(target):
    up = re.sub(r'--[^\n]*', '', (MIG / '013_nexus.up.sql').read_text())
    shared = up.split('CREATE OR REPLACE FUNCTION', 1)[0]
    assert not re.search(r'\b(DROP|DELETE|UPDATE|ALTER|TRUNCATE)\b', shared, re.I)
    down = (MIG / '013_nexus.down.sql').read_text()
    assert down.index('RAISE EXCEPTION') < down.index('DROP TABLE')
    with c.connect(target) as db:
        before = _fingerprint(db)
    for _ in range(2):
        store._ready.discard(store.db_key(target))
        store.ensure_schema(target)
    with c.connect(target) as db:
        assert _fingerprint(db) == before
        tables = {r[0] for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname='ernasa_control' AND tablename LIKE 'nexus%'").fetchall()}
        assert tables == set(store.TABLES)
        triggers = db.execute("SELECT COUNT(*) FROM pg_trigger WHERE tgname IN ('nexus_suppressions_append_only','nexus_audit_no_delete')").fetchone()[0]
        assert triggers == 2


def test_agents_lara_and_suppression_on_postgres(target):
    store.ensure_schema(target)
    demo.ensure_schema(type('S', (), {'db_path': target})())
    suffix = secrets.token_hex(4)
    with c.connect(target) as db:
        before = _fingerprint(db)
        result = leads.import_records(db, [{'category': 'A', 'legal_name': f'PG Test Lojistik {suffix} A.Ş.',
                                             'website': f'pg{suffix}.test', 'phone': '0262 ' + str(secrets.randbelow(9_000_000) + 1_000_000),
                                             'sales_score': 77, 'sector': 'Lojistik', 'city': 'Kocaeli'}], 'pg-test')
        assert result['added'] == 1
        db.execute('UPDATE nexus_leads SET iys_checked=1 WHERE domain=?', (f'pg{suffix}.test',))
        db.commit()
    for agent in agents.ORDER:
        for routine in agents.AGENTS[agent]['tools']:
            if routine in tools.ROUTINES:
                _, (state, _) = runtime.run_routine_now(target, agent, routine, 'pg-test')
                assert state == 'tamamlandi', (agent, routine)
    with c.connect(target) as db:
        failed = db.execute("SELECT agent,error FROM nexus_tasks WHERE status='basarisiz' AND created_by='pg-test'").fetchall()
        assert not failed, [dict(r) for r in failed]
        approval = db.execute("SELECT id FROM nexus_approvals WHERE action='arama_listesi' AND status='bekliyor' ORDER BY created_at DESC").fetchone()
        assert approval
        runtime.decide(db, approval[0], 'onayla', 'pg-test')
        lead = db.execute('SELECT * FROM nexus_leads WHERE domain=?', (f'pg{suffix}.test',)).fetchone()
        assert lead['call_status'] == 'onayli'
        store.save_setting(db, 'telephony_provider', 'simulation', 'pg-test')
        call_id = telephony.place_call(db, lead=lead)
        call = db.execute('SELECT * FROM nexus_calls WHERE id=?', (call_id,)).fetchone()
        assert lara.dispatch(db, call['session_id'], 'get_prices', {})['paketler']
        lara.dispatch(db, call['session_id'], 'mark_do_not_call', {'reason': 'PG testi'})
        telephony.finish(db, call_id, status='tamamlandi', seconds=61)
        store.save_setting(db, 'telephony_provider', 'none', 'pg-test')
        db.commit()
        assert leads.suppressed(db, domain=f'pg{suffix}.test')
        assert db.execute('SELECT cost_try_minor FROM nexus_calls WHERE id=?', (call_id,)).fetchone()[0] > 0
        with pytest.raises(Exception):
            db.execute('DELETE FROM nexus_suppressions')
        db.raw.rollback()
        with pytest.raises(Exception):
            db.execute('UPDATE nexus_audit SET detail=?', ('x',))
        db.raw.rollback()
        assert _fingerprint(db) == before  # NEXUS dışındaki hiçbir tabloda satır değişmedi
