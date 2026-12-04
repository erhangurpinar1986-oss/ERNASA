"""ERNASA HR FLOW + ATS / Eğitim — BÖRÜ salt okunur toplam API testleri (SQLite)."""
import json
import sqlite3
import time
from contextlib import closing

import pytest

import boru_product_api as b
import database

TABLES = [
    "CREATE TABLE ats_jobs(id TEXT PRIMARY KEY, company_id BIGINT, position_id TEXT, title TEXT, summary TEXT, state TEXT, notice TEXT, notice_version TEXT, created_at TEXT)",
    "CREATE TABLE ats_candidates(id TEXT PRIMARY KEY, full_name TEXT, email TEXT, phone TEXT)",
    "CREATE TABLE ats_applications(id TEXT PRIMARY KEY, company_id BIGINT, candidate_id TEXT, position_id TEXT, job_id TEXT, stage TEXT, closure TEXT, created_at TEXT, changed_at TEXT)",
    "CREATE TABLE flow_screening_results(company_id BIGINT, application_id TEXT, position_id TEXT, document_id TEXT, cv_digest TEXT, criteria_digest TEXT, analysis_state TEXT, match_score REAL, coverage REAL, details_json TEXT, analyzed_at TEXT)",
    "CREATE TABLE flow_scheduled_interviews(token TEXT PRIMARY KEY, company_id BIGINT, schedule_id TEXT)",
    "CREATE TABLE ernasa_training_results(token_hash TEXT PRIMARY KEY, company_id BIGINT, report_no TEXT, status TEXT, finalized_at TEXT, snapshot_json TEXT)",
    "CREATE TABLE ernasa_training_exam_results(token_hash TEXT PRIMARY KEY, content_version INTEGER, answers_json TEXT, result_json TEXT, duration_seconds INTEGER, submitted_at TEXT)",
    "CREATE TABLE ernasa_training_activity_events(id TEXT PRIMARY KEY, token_hash TEXT, client_event_id TEXT, activity_id TEXT, kind TEXT, event TEXT, content_text TEXT, payload_json TEXT, created_at TEXT)",
]


@pytest.fixture()
def db(tmp_path, monkeypatch):
    path = tmp_path / 'ernasa.db'
    monkeypatch.setattr(database, 'DATABASE_PATH', path)
    monkeypatch.setattr(database, 'DATABASE_URL', None)
    monkeypatch.setenv('ERNASA_BORU_API_ENABLED', '1')
    b._hits.clear(); b._fails.clear()
    now = '2099-01-01T00:00:00+00:00'
    with closing(sqlite3.connect(path)) as c:
        for t in TABLES:
            c.execute(t)
        c.execute("INSERT INTO ats_jobs VALUES('j1',1,'p1','Muhasebe Uzmanı','x','open','n','1',?)", (now,))
        c.execute("INSERT INTO ats_jobs VALUES('j2',2,'p2','Satış','x','closed','n','1',?)", (now,))
        c.execute("INSERT INTO ats_candidates VALUES('c1','Ayşe Gizli','ayse@ornek.com','+905321112233')")
        c.execute("INSERT INTO ats_applications VALUES('a1',1,'c1','p1','j1','screening',NULL,?,?)", (now, now))
        c.execute("INSERT INTO ats_applications VALUES('a2',1,'c1','p2','j2','offer','hired',?,?)", (now, now))
        c.execute("INSERT INTO flow_screening_results VALUES(1,'a1','p1','d1','x','y','done',82.5,1,'{\"cv\":\"Ayşe Gizli özgeçmiş\"}',?)", (now,))
        c.execute("INSERT INTO flow_scheduled_interviews VALUES('t1',1,'s1')")
        c.execute("INSERT INTO ernasa_training_results VALUES('h1',1,'R1','finalized',?,'{\"ad\":\"Mehmet Gizli\"}')", (now,))
        c.execute("INSERT INTO ernasa_training_exam_results VALUES('h1',9,'{\"cevap\":\"gizli cevap\"}','{}',600,?)", (now,))
        c.execute("INSERT INTO ernasa_training_activity_events VALUES('e1','h1','c','a','k','completed','gizli metin','{}',?)", (now,))
        c.commit()
    with closing(database.get_connection()) as c:
        _, token = b.create_key(c, 'test', 30, ['hr_ats'])
    return {'auth': 'Bearer ' + token, 'path': path}


def call(name, auth='', method='GET', client='10.0.0.1'):
    return b.handle(method, b.PREFIX + name, auth, client)


def test_disabled_by_default(db, monkeypatch):
    monkeypatch.delenv('ERNASA_BORU_API_ENABLED')
    assert call('hr_ats', db['auth'])[0] == 404


def test_other_paths_untouched(db):
    assert b.handle('GET', '/api/jobs', '', 'x') is None
    assert b.handle('GET', b.PREFIX + 'adaylar', db['auth'], 'x') is None


def test_read_only_and_auth(db):
    assert call('hr_ats', db['auth'], method='POST')[0] == 405
    assert call('hr_ats', '')[0] == 401
    assert call('hr_ats', 'Bearer borup_x_y')[0] == 401
    assert call('hr_ats', db['auth'])[0] == 200


def test_scope_enforced(db):
    assert call('egitim', db['auth'])[0] == 403


def test_hr_ats_aggregates_without_personal_data(db):
    status, body = call('hr_ats', db['auth'])
    assert status == 200
    assert body['ilanlar_duruma_gore'] == {'open': 1, 'closed': 1}
    assert body['basvurular_asamaya_gore'] == {'screening': 1}
    assert body['kapanan_basvurular'] == {'hired': 1}
    assert body['cv_tarama'] == {'analiz_edilen': 1, 'ortalama_uyum': 82.5}
    assert body['planlanan_mulakat'] == 1 and body['ats_kullanan_firma'] == 2
    text = json.dumps(body, ensure_ascii=False)
    for secret in ('Ayşe', 'ayse@', '+90532', 'özgeçmiş', 'Muhasebe'):
        assert secret not in text


def test_egitim_aggregates_without_personal_data(db):
    with closing(database.get_connection()) as c:
        _, token = b.create_key(c, 'egitim', 10, ['egitim'])
    status, body = call('egitim', 'Bearer ' + token)
    assert status == 200 and body['sonuclar_duruma_gore'] == {'finalized': 1}
    assert body['ortalama_sinav_suresi_dk'] == 10.0 and body['sinav_gonderimi'] == 1
    text = json.dumps(body, ensure_ascii=False)
    for secret in ('Mehmet', 'gizli'):
        assert secret not in text


def test_expiry_revoke_and_limits(db):
    with closing(database.get_connection()) as c:
        key_id, token = b.create_key(c, 'kısa', 1, ['hr_ats'])
        with pytest.raises(ValueError):
            b.create_key(c, 'uzun', 365, ['hr_ats'])
        with pytest.raises(ValueError):
            b.create_key(c, 'yaz', 5, ['adaylar'])
        assert b.revoke_key(c, key_id) == 1
    assert call('hr_ats', 'Bearer ' + token)[0] == 401
    for _ in range(b.FAIL_PER_MIN):
        call('hr_ats', 'Bearer borup_bad_bad', client='10.9.9.9')
    assert call('hr_ats', db['auth'], client='10.9.9.9')[0] == 429
    assert call('hr_ats', db['auth'], client='10.1.1.1')[0] == 200
    for _ in range(b.RATE_PER_MIN - 1):
        call('hr_ats', db['auth'], client='10.1.1.2')
    assert call('hr_ats', db['auth'], client='10.1.1.3')[0] == 429


def test_only_hash_stored_and_audit_without_secret(db):
    call('hr_ats', db['auth']); call('hr_ats', 'Bearer borup_yanlis_anahtar')
    with closing(sqlite3.connect(db['path'])) as c:
        dump = json.dumps([list(r) for r in c.execute('SELECT * FROM boru_product_api_keys').fetchall()] + [list(r) for r in c.execute('SELECT * FROM boru_product_api_audit').fetchall()])
        statuses = {r[0] for r in c.execute('SELECT status FROM boru_product_api_audit')}
    assert db['auth'].split(' ')[1] not in dump and 200 in statuses and 401 in statuses


def test_existing_tables_unchanged(db):
    with closing(sqlite3.connect(db['path'])) as c:
        before = c.execute('SELECT COUNT(*) FROM ats_applications').fetchone()[0]
    call('hr_ats', db['auth'])
    with closing(sqlite3.connect(db['path'])) as c:
        assert c.execute('SELECT COUNT(*) FROM ats_applications').fetchone()[0] == before
