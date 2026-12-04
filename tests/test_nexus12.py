"""NEXUS 12: ajan çalışma zamanı, yetki matrisi, LARA (tarayıcı + telefon webhook'ları), NOVA→LARA kuyruğu,
maliyet/limit, onay ve acil durdurma — izole SQLite CONTROL veritabanı ve gerçek HTTP sunucusuyla.
Model çağrıları test arka ucuyla taklit edilir (ağ yok, ücret yok)."""
import json
import os
import threading
import time
import urllib.error
import urllib.request
from contextlib import closing
from datetime import datetime, timezone

import pytest

from control import app as c
from control.nexus import agents, labels, lara, leads, llm, runtime, simulation, store, telephony, tools

FOUNDER_TOKEN, CSRF = 'founder-token-nexus', 'csrf-nexus-123'
MONDAY_11 = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)  # Pazartesi 11:00 TSİ


@pytest.fixture()
def env(tmp_path, monkeypatch):
    import database
    monkeypatch.setattr(database, 'DATABASE_PATH', tmp_path / 'hr.db')
    for name in ('ERNASA_NEXUS_WEBHOOK_SECRET', 'ERNASA_NEXUS_BRIDGE_SECRET', 'ERNASA_NEXUS_TICK_SECRET', 'ERNASA_NEXUS_HASH_KEY'):
        monkeypatch.setenv(name, name.lower() + '-' + 'x' * 40)
    monkeypatch.delenv('ERNASA_NEXUS_VAPI_API_KEY', raising=False)
    path = tmp_path / 'control.db'
    c.init(path)
    store.ensure_schema(path)
    with closing(c.connect(path)) as db:
        db.execute("INSERT INTO users(email,name,secret,role) VALUES('kurucu@ernasa.com','Kurucu','x','founder')")
        db.execute('INSERT INTO sessions VALUES(?,?,?,?)', (c.token_hash(FOUNDER_TOKEN), 1, CSRF, 9999999999))
        db.commit()
    store.set_clock(lambda: MONDAY_11)
    server = c.server(path, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield type('Env', (), {'path': path, 'server': server, 'origin': server.origin})
    server.shutdown()
    store.set_clock(None)
    llm.set_backend(None)


def http(env, method, path, *, form=None, body=None, headers=None, cookie=True):
    data, hdrs = None, dict(headers or {})
    if cookie:
        hdrs['Cookie'] = 'control_session=' + FOUNDER_TOKEN
    if form is not None:
        from urllib.parse import urlencode
        data = urlencode({'csrf': CSRF, **form}).encode()
        hdrs.setdefault('Content-Type', 'application/x-www-form-urlencoded')
        hdrs.setdefault('Origin', env.origin)
    elif body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        hdrs.setdefault('Content-Type', 'application/json')
    request = urllib.request.Request(env.origin + path, data=data, method=method, headers=hdrs)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(request, timeout=20) as response:
            return response.status, dict(response.headers), response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode()


def api(env, path, payload, csrf=CSRF, origin=None):
    return http(env, 'POST', path, body=payload, headers={'X-CSRF-Token': csrf, 'Origin': origin or env.origin})


def db_of(env):
    return closing(c.connect(env.path))


class ScriptedLLM:
    """Son kullanıcı iletisine göre araç çağırır; araç sonucundan sonra metin yanıt verir."""

    def __init__(self, plan):
        self.plan, self.calls = plan, []

    def __call__(self, messages, tools_, data_class):
        self.calls.append({'tools': [t['function']['name'] for t in tools_ or []], 'data_class': data_class})
        last = messages[-1]
        if last['role'] == 'tool':
            return {'content': 'Tamam, hallettim: ' + last['content'][:80], 'tool_calls': [], 'provider': 'test', 'model': 'test'}
        user = last['content']
        for key, (name, args) in self.plan.items():
            if key in user:
                return {'content': '', 'tool_calls': [{'id': 'c1', 'name': name, 'arguments': args}], 'provider': 'test', 'model': 'test'}
        return {'content': 'Anladım, nasıl yardımcı olabilirim?', 'tool_calls': [], 'provider': 'test', 'model': 'test'}


NOVA_JSON = [
    {'category': 'A', 'legal_name': 'Örnek Lojistik A.Ş.', 'sector': 'Lojistik', 'city': 'Kocaeli', 'website': 'https://www.orneklojistik.test',
     'email': 'ik@orneklojistik.test', 'phone': '0262 555 10 10', 'phone_source_url': 'https://www.orneklojistik.test/iletisim',
     'sales_score': 82, 'hr_role_title': 'İK Asistanı', 'suggested_package': 'Growth', 'verified_on': '2026-12-04'},
    {'category': 'A', 'legal_name': 'Mobil Numaralı Ltd.', 'website': 'mobil.test', 'phone': '0532 111 22 33',
     'email': 'ahmet.yilmaz@mobil.test', 'sales_score': 70},
    {'category': 'B', 'legal_name': 'ÖRNEK LOJİSTİK', 'website': 'orneklojistik.test', 'sector': ''},
    {'category': 'C', 'legal_name': 'Gmail Firma', 'email': 'firma@gmail.com', 'website': 'gmailfirma.test'},
    'geçersiz',
]


# --------------------------------------------------------------------------- yapı ve ekranlar
def test_twelve_agents_with_complete_charters():
    assert len(agents.ORDER) == 12 and 'nova' in agents.AGENTS and 'selin' not in agents.AGENTS
    assert agents.resolve('Selin') == 'nova' and agents.resolve('Kaan') == 'kaan'
    for key, spec in agents.AGENTS.items():
        for field in ('expertise', 'duties', 'tools', 'data', 'autonomy', 'routines', 'reporting', 'success', 'approval'):
            assert field in spec, (key, field)
        assert spec['routines'] and all(r['id'] in tools.ROUTINES for r in spec['routines'])
    source = open('control/nexus/llm.py', encoding='utf-8').read().lower() + open('control/nexus/agents.py', encoding='utf-8').read().lower()
    assert 'ollama' not in source.replace('ollama veya yerel model yok', '').replace('ollama veya yerel model hiçbir ajanda yoktur', '')


def test_pages_require_founder_and_render(env):
    status, headers, _ = http(env, 'GET', '/nexus', cookie=False)
    assert status == 303 and headers['Location'].endswith('/giris')
    assert api(env, '/nexus/api/lara/basla', {}, csrf='x')[0] in (401, 403)
    for page in ('/nexus', '/nexus/lara', '/nexus/gorevler', '/nexus/matris', '/nexus/aramalar', '/nexus/maliyet', '/nexus/raporlar'):
        status, headers, body = http(env, 'GET', page)
        assert status == 200, page
        assert "connect-src 'self' https://api.openai.com" in headers['Content-Security-Policy']
        assert 'İşlem tamamlanamadı' not in body
    body = http(env, 'GET', '/nexus/matris')[2]
    for spec in agents.AGENTS.values():
        assert spec['name'] in body
    for label in ('Uzmanlık', 'Veri erişimi', 'Otonom çalışma sınırı', 'Günlük çalışma planı', 'Başarı kriterleri', 'Kurucu onayı gerektiren'):
        assert label in body
    assert 'NEXUS 12 Yönetim Merkezi' in http(env, 'GET', '/')[2]
    assert http(env, 'GET', '/nexus/nexus.js', cookie=False)[0] == 200


def test_form_actions_need_csrf_and_origin(env):
    status, _, _ = http(env, 'POST', '/nexus/islem/sistem', form={'islem': 'baslat', 'csrf': 'yanlis'})
    assert status == 403
    status, _, _ = http(env, 'POST', '/nexus/islem/sistem', form={'islem': 'baslat'}, headers={'Origin': 'https://kotu.example'})
    assert status == 403
    status, headers, _ = http(env, 'POST', '/nexus/islem/sistem', form={'islem': 'baslat'})
    assert status == 303
    with db_of(env) as db:
        assert store.settings(db)['running'] is True


# --------------------------------------------------------------------------- çalışma zamanı
def test_every_agent_routine_runs_and_reports(env):
    with db_of(env) as db:
        leads.import_records(db, NOVA_JSON, 'test')
        db.commit()
    for agent in agents.ORDER:
        for routine in agents.AGENTS[agent]['tools']:
            if routine not in tools.ROUTINES:
                continue
            task_id, (state, report_id) = runtime.run_routine_now(env.path, agent, routine, 'test')
            assert state == 'tamamlandi', (agent, routine, state)
    with db_of(env) as db:
        reported = {r[0] for r in db.execute('SELECT DISTINCT agent FROM nexus_reports').fetchall()}
        assert reported == set(agents.ORDER)
        failed = db.execute("SELECT agent,title,error FROM nexus_tasks WHERE status='basarisiz'").fetchall()
        assert not failed, [dict(r) for r in failed]
        sim = db.execute("SELECT data FROM nexus_reports WHERE agent='aras'").fetchone()
        assert all(case['ok'] for case in json.loads(sim['data'])['cases'])


def test_tick_schedules_daily_plan_and_agents_delegate(env):
    with db_of(env) as db:
        assert runtime.tick(env.path)['skipped'] == 'duraklatildi'
        store.save_setting(db, 'running', True, 'test')
        db.commit()
    store.set_clock(lambda: datetime(2026, 12, 7, 15, 30, tzinfo=timezone.utc))  # Pzt 18:30 TSİ: tüm günlükler vadeli
    first = runtime.tick(env.path)
    assert first['scheduled'] >= 10 and first['executed'] >= 10
    second = runtime.tick(env.path)  # aynı gün tekrar planlanmaz (idempotent)
    assert second['scheduled'] == 0
    with db_of(env) as db:
        kinds = {r[0] for r in db.execute("SELECT DISTINCT agent FROM nexus_reports").fetchall()}
        assert {'lara', 'nova', 'ada', 'aras', 'defne', 'deniz', 'emre', 'kaan', 'mert'} <= kinds
        delegated = db.execute("SELECT COUNT(*) FROM nexus_tasks WHERE agent='mert' AND kind='bulgu'").fetchone()[0]
        mert = db.execute("SELECT data FROM nexus_reports WHERE agent='mert' ORDER BY stamp DESC").fetchone()
        assert delegated >= 1 or mert  # Kaan/Ada bulguları Mert'e görev olarak düşer
        assert db.execute('SELECT COUNT(*) FROM nexus_messages').fetchone()[0] >= 1


def test_emergency_stop_and_agent_kill(env):
    with db_of(env) as db:
        store.save_setting(db, 'running', True, 'test')
        runtime.create_task(db, 'kaan', 'Güvenlik denetimi yap')
        db.commit()
    assert http(env, 'POST', '/nexus/islem/ajan', form={'ajan': 'kaan', 'islem': 'durdur'})[0] == 303
    with db_of(env) as db:
        assert db.execute("SELECT status FROM nexus_tasks WHERE agent='kaan'").fetchone()[0] == 'iptal'
        assert not agents.usable(db, 'kaan')
    assert http(env, 'POST', '/nexus/islem/sistem', form={'islem': 'acil_durdur'})[0] == 303
    assert runtime.tick(env.path)['skipped'] == 'acil_durdurma'
    assert api(env, '/nexus/api/lara/basla', {})[0] == 409
    assert http(env, 'POST', '/nexus/islem/sistem', form={'islem': 'acil_kaldir', 'onay': 'yanlış'})[0] == 303
    with db_of(env) as db:
        assert store.settings(db)['emergency_stop'] is True
    http(env, 'POST', '/nexus/islem/sistem', form={'islem': 'acil_kaldir', 'onay': 'ACİL DURDURMAYI KALDIR'})
    with db_of(env) as db:
        assert store.settings(db)['emergency_stop'] is False and store.settings(db)['running'] is False


def test_matrix_edit_disables_tool_and_limits_model_calls(env):
    form = {'ajan': 'ada', 'islem': 'matris', 'aktif': '1', 'otonomi': 'yalniz_rapor', 'llm': '1', 'butce': '5,00'}
    assert http(env, 'POST', '/nexus/islem/ajan', form=form)[0] == 303  # ai_health kutusu işaretsiz → kapalı
    with db_of(env) as db:
        value = agents.agent_settings(db, 'ada')
        assert value['disabled_tools'] == ['ai_health'] and value['budget_daily_minor'] == 500
        llm.set_backend(lambda m, t, d: {'content': 'ok', 'tool_calls': [], 'provider': 'test', 'model': 't'})
        llm.complete(db, 'ada', [{'role': 'user', 'content': 'x'}])
        with pytest.raises(llm.Unavailable):
            llm.complete(db, 'ada', [{'role': 'user', 'content': 'x'}])
        assert store.llm_calls_today(db, 'ada') == 1
        assert db.execute("SELECT COUNT(*) FROM nexus_audit WHERE action='ajan_ayari'").fetchone()[0] == 1


# --------------------------------------------------------------------------- NOVA → LARA
def test_nova_import_rules_and_suppression_is_permanent(env):
    with db_of(env) as db:
        result = leads.import_records(db, json.dumps(NOVA_JSON), 'test')
        assert result == {'added': 3, 'updated': 1, 'skipped': 1}
        rows = {r['legal_name']: r for r in db.execute('SELECT * FROM nexus_leads').fetchall()}
        assert rows['Örnek Lojistik A.Ş.']['category'] == 'A'  # B güncellemesi kategoriyi düşürmez
        assert rows['Mobil Numaralı Ltd.']['phone'] == '' and rows['Mobil Numaralı Ltd.']['email'] == ''
        assert rows['Gmail Firma']['email'] == ''
        lead = rows['Örnek Lojistik A.Ş.']
        assert leads.call_block_reason(db, lead, store.settings(db), for_queue=True) == 'İYS/ret kontrolü kurucu tarafından işaretlenmedi'
        leads.suppress(db, domain='orneklojistik.test', reason='test', source='test')
        db.commit()
        with pytest.raises(Exception):
            db.execute('DELETE FROM nexus_suppressions')
        db.rollback()
        assert leads.suppressed(db, domain='orneklojistik.test')


def test_queue_approval_simulated_call_demo_and_costs(env):
    llm.set_backend(ScriptedLLM({
        'demo': ('create_demo_request', {'contact_name': 'Deneme Yetkili', 'corporate_email': 'ik@orneklojistik.test',
                                         'phone': '0262 555 10 10', 'slot': None, 'product': 'hr_flow', 'kvkk_verbal_consent': True}),
        'fiyat': ('get_prices', {}),
        'sonuç': ('log_outcome', {'outcome': 'demo', 'summary': 'Demo planlandı'}),
    }))
    with db_of(env) as db:
        leads.import_records(db, NOVA_JSON, 'test')
        lead_id = db.execute("SELECT id FROM nexus_leads WHERE legal_name='Örnek Lojistik A.Ş.'").fetchone()[0]
        db.commit()
    http(env, 'POST', '/nexus/islem/aday', form={'id': lead_id, 'islem': 'iys'})
    runtime.run_routine_now(env.path, 'nova', 'build_call_queue', 'test')
    with db_of(env) as db:
        approval = db.execute("SELECT id FROM nexus_approvals WHERE action='arama_listesi'").fetchone()[0]
    assert http(env, 'POST', '/nexus/islem/onay', form={'id': approval, 'islem': 'onayla'})[0] == 303
    http(env, 'POST', '/nexus/islem/telefon', form={'islem': 'saglayici', 'saglayici': 'simulation'})
    # Politika onayı yokken LARA aramaz
    runtime.run_routine_now(env.path, 'lara', 'process_call_queue', 'test')
    with db_of(env) as db:
        assert 'politikası' in db.execute("SELECT body FROM nexus_reports WHERE agent='lara' ORDER BY stamp DESC").fetchone()[0]
    http(env, 'POST', '/nexus/islem/telefon', form={'islem': 'politika', 'onay': '1'})
    runtime.run_routine_now(env.path, 'lara', 'process_call_queue', 'test')
    with db_of(env) as db:
        call = db.execute("SELECT * FROM nexus_calls WHERE party='musteri'").fetchone()
        assert call and call['provider'] == 'simulation' and call['direction'] == 'giden'
        from control import demo
        slot = demo.slots(db)[0]
        slot = f"{slot['tarih']}T{slot['saatler'][0]}"
    backend = llm._backend['fn']
    backend.plan['demo'][1]['slot'] = slot
    for text in ('Merhaba, fiyat nedir?', 'Evet bir demo isterim, KVKK metnini onaylıyorum', 'sonuç'):
        assert http(env, 'POST', '/nexus/islem/benzetim', form={'id': call['id'], 'metin': text})[0] == 303
    assert http(env, 'POST', '/nexus/islem/benzetim', form={'id': call['id'], 'islem': 'bitir', 'saniye': '130'})[0] == 303
    with db_of(env) as db:
        demo_row = db.execute('SELECT * FROM demo_requests').fetchone()
        assert demo_row['source'] == 'lara-telefon' and demo_row['company'] == 'Örnek Lojistik A.Ş.'
        lead = db.execute('SELECT * FROM nexus_leads WHERE id=?', (lead_id,)).fetchone()
        assert lead['call_status'] == 'demo' and lead['attempts'] == 1
        done = db.execute('SELECT * FROM nexus_calls WHERE id=?', (call['id'],)).fetchone()
        assert done['status'] == 'tamamlandi' and done['seconds'] == 130 and done['cost_try_minor'] > 0
        assert done['outcome'] == 'demo'
        # Benzetim maliyeti yalnız tahmin olarak görüşmede görünür; harcama defterine ve limitlere girmez
        assert db.execute("SELECT COUNT(*) FROM nexus_costs WHERE kind='telefon'").fetchone()[0] == 0
        assert done['cost_estimated'] == 1 and store.spent(db) == 0
        assert db.execute("SELECT COUNT(*) FROM nexus_turns WHERE session_id=?", (call['session_id'],)).fetchone()[0] == 0  # metin saklanmaz
    body = http(env, 'GET', '/nexus/aramalar')[2]
    assert 'Örnek Lojistik' in body and '2:10' in body and 'Demo planlandı' in body
    real, simulated = body.split('Benzetim görüşmeleri', 1)
    assert 'Örnek Lojistik' not in real.split('Gerçek görüşmeler', 1)[1] and 'Örnek Lojistik' in simulated
    assert 'deftere işlenmedi' in simulated
    # İkinci arama: süreç kapandı (demo) → kuyruk aramaz
    runtime.run_routine_now(env.path, 'lara', 'process_call_queue', 'test')
    with db_of(env) as db:
        assert db.execute("SELECT COUNT(*) FROM nexus_calls WHERE party='musteri'").fetchone()[0] == 1


def test_outside_call_hours_and_daily_limit(env):
    with db_of(env) as db:
        store.save_setting(db, 'telephony_provider', 'simulation', 't')
        store.save_setting(db, 'call_policy_approved', True, 't')
        store.save_setting(db, 'daily_limit_try_minor', 1, 't')
        leads.import_records(db, NOVA_JSON[:1], 't')
        db.execute("UPDATE nexus_leads SET iys_checked=1, call_status='onayli'")
        db.commit()
        ctx = tools.Ctx(db, env.path, 'lara')
        store.set_clock(lambda: datetime(2026, 12, 6, 8, 0, tzinfo=timezone.utc))  # Pazar
        assert 'saatleri dışında' in telephony.process_queue(ctx)['body']
        store.set_clock(lambda: MONDAY_11)
        ctx = tools.Ctx(db, env.path, 'lara')
        out = telephony.process_queue(ctx)
        assert '1 arama' in out['body']  # benzetim ücretsizdir; ücretli limit benzetimi engellemez
        with pytest.raises(store.LimitReached):  # gerçek sağlayıcıda limit (kilit açıkken 0 TL) aramayı engeller
            store.check_budget(db, 1)
        store.save_setting(db, 'paid_lock', False, 't')
        with pytest.raises(store.LimitReached, match='Günlük'):
            store.check_budget(db, 2)


# --------------------------------------------------------------------------- LARA tarayıcı görüşmesi (kurucu)
def test_founder_browser_conversation_assigns_task_and_remembers(env):
    backend = ScriptedLLM({'Kaan': ('assign_task', {'agent': 'kaan', 'task': 'Güvenlik denetimi raporu hazırla', 'run_now': True}),
                           'Emre': ('ask_agent', {'agent': 'emre', 'question': 'Bugünkü harcama?'})})
    llm.set_backend(backend)
    status, _, body = api(env, '/nexus/api/lara/basla', {'motor': 'browser'})
    assert status == 200
    start = json.loads(body)
    assert 'LARA' in start['acilis'] and start['model_hazir']
    session = start['oturum']
    assert api(env, '/nexus/api/lara/soyle', {'oturum': session, 'metin': 'x'}, csrf='yanlis')[0] == 403
    assert api(env, '/nexus/api/lara/soyle', {'oturum': session, 'metin': 'x'}, origin='https://kotu.example')[0] == 403
    status, _, body = api(env, '/nexus/api/lara/soyle', {'oturum': session, 'metin': "Kaan'a güvenlik raporu hazırlat"})
    reply = json.loads(body)
    assert status == 200 and reply['actions'] == [{'tool': 'assign_task', 'ok': True, 'etiket': 'Ajana görev verdi'}] and 'sure_ms' in reply
    assert 'assign_task' in backend.calls[0]['tools'] and backend.calls[0]['data_class'] == 'internal'
    status, _, body = api(env, '/nexus/api/lara/soyle', {'oturum': session, 'metin': "Emre'ye sor"})
    assert json.loads(body)['actions'] == [{'tool': 'ask_agent', 'ok': True, 'etiket': 'Ajana danıştı'}]
    assert api(env, '/nexus/api/lara/bitir', {'oturum': session, 'saniye': 75})[0] == 200
    with db_of(env) as db:
        task = db.execute("SELECT * FROM nexus_tasks WHERE agent='kaan'").fetchone()
        assert task['title'] == 'Güvenlik denetimi raporu hazırla' and task['created_by'] == 'kurucu (LARA ile)'
        assert db.execute("SELECT COUNT(*) FROM nexus_memory WHERE scope='kurucu'").fetchone()[0] == 1
        call = db.execute("SELECT * FROM nexus_calls WHERE direction='tarayici'").fetchone()
        assert call['seconds'] == 75 and call['status'] == 'tamamlandi'
        assert db.execute("SELECT COUNT(*) FROM nexus_messages WHERE recipient='emre'").fetchone()[0] == 1
    # yeni görüşmede önceki görüşme hafızası sistem istemine girer
    with db_of(env) as db:
        sid = lara.start_session(db, 'tarayici', 'kurucu', founder_verified=True)
        assert 'Önceki görüşmelerden hatırladıkların' in lara.system_prompt(db, lara.session(db, sid))


def test_lara_reports_model_unavailability_honestly(env):
    llm.set_backend(None)
    with db_of(env) as db:
        store.save_setting(db, 'allow_free_tier_internal', False, 't')
        sid = lara.start_session(db, 'tarayici', 'kurucu', founder_verified=True)
        out = lara.respond(db, sid, 'Merhaba')
        assert out.get('unavailable') and out['durum'] in ('anahtar', 'izin', 'baglanti')
        assert out['reply'].startswith(('Yapay zekâ modeli için API anahtarı', 'Bu görüşme türü', 'Şu anda yapay zekâ'))


def test_realtime_secret_requires_paid_approval(env):
    session = json.loads(api(env, '/nexus/api/lara/basla', {'motor': 'realtime'})[2])['oturum']
    status, _, body = api(env, '/nexus/api/lara/gercek-zamanli', {'oturum': session})
    assert status == 409 and 'onaylanmadı' in json.loads(body)['hata']


# --------------------------------------------------------------------------- telefon webhook'ları
def test_vapi_webhook_auth_founder_pin_and_end_report(env):
    with db_of(env) as db:
        store.save_setting(db, 'telephony_provider', 'vapi', 't')
        store.save_setting(db, 'founder_phone', '+905321112233', 't')
        store.save_setting(db, 'founder_pin_hash', store.hash_pin('482913'), 't')
        db.commit()
    secret = os.environ['ERNASA_NEXUS_WEBHOOK_SECRET']
    request = {'message': {'type': 'assistant-request', 'call': {'id': 'vapi-1', 'customer': {'number': '+905321112233'}}}}
    assert http(env, 'POST', '/nexus/hook/vapi', body=request, cookie=False, headers={'x-vapi-secret': 'yanlis'})[0] == 401
    status, _, body = http(env, 'POST', '/nexus/hook/vapi', body=request, cookie=False, headers={'x-vapi-secret': secret})
    assert status == 200 and 'telefonla hizmet vermiyor' in body  # ön denetim + kurucu onayı olmadan kanal kapalı
    with db_of(env) as db:
        store.save_setting(db, 'telephony_enabled', True, 't')
        store.save_setting(db, 'telephony_preflight', {'passed': True, 'at': store.epoch()}, 't')
        db.commit()
    status, _, body = http(env, 'POST', '/nexus/hook/vapi', body=request, cookie=False, headers={'x-vapi-secret': secret})
    assistant = json.loads(body)['assistant']
    names = [t['function']['name'] for t in assistant['model']['tools']]
    assert names == ['verify_founder', 'get_product_info']  # doğrulanmadan şirket bilgisi yok
    assert 'PIN' in assistant['firstMessage'] and assistant['artifactPlan']['recordingEnabled'] is False
    assert assistant['voice']['voiceId'] == 'tr-TR-EmelNeural' and assistant['transcriber']['language'] == 'tr'

    def tool(name, args):
        payload = {'message': {'type': 'tool-calls', 'call': {'id': 'vapi-1'},
                               'toolCallList': [{'id': 't1', 'function': {'name': name, 'arguments': args}}]}}
        return json.loads(json.loads(http(env, 'POST', '/nexus/hook/vapi', body=payload, cookie=False,
                                           headers={'x-vapi-secret': secret})[2])['results'][0]['result'])
    assert 'hata' in tool('daily_brief', {})
    assert tool('verify_founder', {'pin': '111111'})['dogrulandi'] is False
    assert tool('verify_founder', {'pin': '4 8 2 9 1 3'})['dogrulandi'] is True
    assert 'brifing' in tool('daily_brief', {})
    end = {'message': {'type': 'end-of-call-report', 'call': {'id': 'vapi-1'}, 'endedReason': 'customer-ended-call',
                       'durationSeconds': 95, 'cost': 0.21, 'analysis': {'summary': 'Kurucu brifing aldı.'}}}
    assert http(env, 'POST', '/nexus/hook/vapi', body=end, cookie=False, headers={'x-vapi-secret': secret})[0] == 200
    with db_of(env) as db:
        call = db.execute("SELECT * FROM nexus_calls WHERE provider_call_id='vapi-1'").fetchone()
        assert call['direction'] == 'gelen' and call['party'] == 'kurucu' and call['seconds'] == 95
        assert call['cost_estimated'] == 0 and call['summary'] == 'Kurucu brifing aldı.'
        assert '5321112233' not in json.dumps([dict(r) for r in db.execute('SELECT * FROM nexus_calls').fetchall()])


def test_bridge_webhook_hmac_and_customer_scope(env):
    with db_of(env) as db:
        store.save_setting(db, 'telephony_provider', 'bridge', 't')
        store.save_setting(db, 'telephony_enabled', True, 't')
        store.save_setting(db, 'telephony_preflight', {'passed': True, 'at': store.epoch()}, 't')
        leads.import_records(db, NOVA_JSON[:1], 't')
        db.commit()

    def post(payload, key=None, stamp=None):
        raw = json.dumps(payload).encode()
        stamp = stamp or str(int(time.time()))
        return http(env, 'POST', '/nexus/hook/bridge', body=raw, cookie=False, headers={
            'X-Nexus-Timestamp': stamp, 'X-Nexus-Signature': telephony.bridge_sign(raw, stamp, key)})
    assert post({'event': 'incoming', 'from': '02625551010'}, key='y' * 40)[0] == 401
    assert post({'event': 'incoming', 'from': '02625551010'}, stamp=str(int(time.time()) - 900))[0] == 401
    status, _, body = post({'event': 'incoming', 'from': '0262 555 10 10', 'provider_call_id': 'b-1'})
    config = json.loads(body)
    assert status == 200 and config['accept'] and 'Örnek Lojistik' in config['instructions']
    names = [t['name'] for t in config['tools']]
    assert 'create_demo_request' in names and 'assign_task' not in names and 'daily_brief' not in names
    refused = json.loads(post({'event': 'tool', 'session_id': config['session_id'], 'name': 'assign_task',
                               'arguments': {'agent': 'kaan', 'task': 'x'}})[2])
    assert 'hata' in refused['result']
    dnc = json.loads(post({'event': 'tool', 'session_id': config['session_id'], 'name': 'mark_do_not_call', 'arguments': {}})[2])
    assert dnc['result']['ret_listesine_alindi'] is True
    assert post({'event': 'end', 'session_id': config['session_id'], 'seconds': 40, 'model_cost_usd': 0.05})[0] == 200
    with db_of(env) as db:
        assert db.execute("SELECT call_status FROM nexus_leads").fetchone()[0] == 'ret'
        assert leads.suppressed(db, phone='+902625551010')


def test_tick_hook_requires_bearer(env):
    assert http(env, 'POST', '/nexus/hook/tick', body={}, cookie=False)[0] == 401
    token = os.environ['ERNASA_NEXUS_TICK_SECRET']
    status, _, body = http(env, 'POST', '/nexus/hook/tick', body={}, cookie=False, headers={'Authorization': 'Bearer ' + token})
    assert status == 200 and json.loads(body)['skipped'] == 'duraklatildi'


def test_telephony_channel_needs_kaan_preflight(env, monkeypatch):
    http(env, 'POST', '/nexus/islem/telefon', form={'islem': 'saglayici', 'saglayici': 'vapi'})
    status, headers, _ = http(env, 'POST', '/nexus/islem/telefon', form={'islem': 'kanal_ac'})
    assert status == 303 and 'hata=' in headers['Location']
    http(env, 'POST', '/nexus/islem/telefon', form={'islem': 'on_denetim'})
    with db_of(env) as db:
        assert store.settings(db)['telephony_preflight']['passed'] is False
        assert db.execute("SELECT level FROM nexus_reports WHERE agent='kaan' AND kind='telefon_on_denetim'").fetchone()[0] == 'kritik'
    monkeypatch.setenv('ERNASA_NEXUS_VAPI_API_KEY', 'k' * 40)
    monkeypatch.setenv('ERNASA_NEXUS_VAPI_PHONE_NUMBER_ID', 'phone-number-id')
    http(env, 'POST', '/nexus/islem/telefon', form={'islem': 'kurucu', 'telefon': '0532 111 22 33', 'pin': '482913', 'numara': '0850 000 00 00'})
    http(env, 'POST', '/nexus/islem/telefon', form={'islem': 'on_denetim'})
    with db_of(env) as db:  # ücretli kullanım kilidi açıkken (limit 0 TL) telefon kanalı ön denetimi geçemez
        assert store.settings(db)['telephony_preflight']['passed'] is False
    # Kurucu bilinçli kararla kilidi kaldırıp limit tanımlar
    http(env, 'POST', '/nexus/islem/maliyet', form={'kilit_onay': 'ücretli kullanımı aç', 'gunluk': '200,00', 'aylik': '3000,00',
                                                     'sip': '1,10', 'gunluk_arama': '5', 'arama_dakika': '6', 'ucretsiz': '1'})
    http(env, 'POST', '/nexus/islem/telefon', form={'islem': 'on_denetim'})
    with db_of(env) as db:
        preflight = store.settings(db)['telephony_preflight']
        assert preflight['passed'] is True, preflight
    http(env, 'POST', '/nexus/islem/telefon', form={'islem': 'kanal_ac'})
    with db_of(env) as db:
        assert store.settings(db)['telephony_enabled'] is True and telephony.channel_open(db) is None
    status, headers, _ = http(env, 'POST', '/nexus/islem/telefon', form={'islem': 'kurucu', 'pin': '111111'})
    assert 'hata=' in headers['Location']  # basit PIN reddedilir


def test_simulation_suite_all_pass():
    report = simulation.run_suite()
    assert len(report) == 8 and all(case['ok'] for case in report), report



def test_overview_shows_duties_and_schedule_for_every_agent(env):
    body = http(env, 'GET', '/nexus')[2].replace('&#x27;', "'")
    for agent, spec in agents.AGENTS.items():
        for duty in spec['duties']:
            assert duty in body, duty
        for routine in spec['routines']:
            assert f"{labels.routine(routine['id'])}: {agents.schedule_text(routine)}" in body
    # Pzt 11.00: LARA brifingi ertesi gün 08.30; Ada haftaya değil ertesi gün 07.30
    assert 'Sonraki çalışma</dt><dd>07.12.2026 11.30 · Arama Kuyruğunu İşle' in body
    assert 'Sonraki çalışma</dt><dd>07.12.2026 12.00 · Kalite ve Tutarlılık Kontrolü' in body
    local = store.local_now()
    assert agents.next_run({'cadence': 'weekly', 'weekday': 0, 'at': '09:00'}, local).strftime('%d.%m %H:%M') == '14.12 09:00'
    assert agents.next_run({'cadence': 'tick', 'every': 30}, local).strftime('%H:%M') == '11:30'
    assert 'LARA ile Konuş' in body and 'data-lara-start' in body


def test_real_model_connection_tests_are_labelled_real(env, monkeypatch):
    import ai_providers
    monkeypatch.setattr(ai_providers, 'connection_test', lambda p: {'provider': p, 'model': 'm-' + p, 'ok': p == 'gemini',
                                                                     'detail': 'tamam' if p == 'gemini' else 'API anahtarı tanımlı değil',
                                                                     'latency_ms': 412})
    assert http(env, 'POST', '/nexus/islem/ai', form={'islem': 'baglanti'})[0] == 303
    llm.set_backend(ScriptedLLM({'durumunu': ('agent_status', {})}))
    assert http(env, 'POST', '/nexus/islem/ai', form={'islem': 'lara_test'})[0] == 303
    with db_of(env) as db:
        rows = {r['title']: r for r in db.execute("SELECT * FROM nexus_reports WHERE kind='gercek_test'").fetchall()}
        assert rows['Bulut model bağlantı testi (Gemini, Groq)']['level'] == 'uyari'
        assert 'gemini / m-gemini: BAŞARILI (412 ms' in rows['Bulut model bağlantı testi (Gemini, Groq)']['body']
        assert rows['LARA gerçek model testi']['body'].startswith('BAŞARILI') and 'agent_status' in rows['LARA gerçek model testi']['body']
        assert db.execute("SELECT COUNT(*) FROM nexus_memory").fetchone()[0] == 0  # test görüşmesi hafızaya yazılmaz
    body = http(env, 'GET', '/nexus/maliyet')[2]
    assert 'Gerçek test sonuçları' in body and 'Ollama/yerel model kullanılmaz' in body and 'GEMINI_API_KEY' in body
    reports = http(env, 'GET', '/nexus/raporlar')[2]
    assert 'Gerçek test' in reports
    runtime.run_routine_now(env.path, 'aras', 'simulation_suite', 't')
    assert 'Benzetim</span>' in http(env, 'GET', '/nexus/raporlar?ajan=aras')[2]


def test_browser_device_check_is_recorded_as_real_test(env):
    status, _, body = api(env, '/nexus/api/lara/tarayici-testi', {'konusma_tanima': True, 'turkce_ses': True, 'mikrofon': True,
                                                                  'ses_calindi': True, 'ses_adi': 'Google Türkçe <x>'})
    assert status == 200 and json.loads(body)['tamam'] is True
    with db_of(env) as db:
        row = db.execute("SELECT * FROM nexus_reports WHERE kind='gercek_test'").fetchone()
        assert 'TAMAM' in row['body'] and '<' not in row['body']
