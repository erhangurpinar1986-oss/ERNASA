"""NEXUS 12: Türkçeleştirme denetimi, 12 ajanın ayrı ayrı görev testi, otomatik döngünün kalp atışı ve
sunucu yeniden başlatmasında görev kurtarma."""
import html
import re
from contextlib import closing

import pytest

from control import app as c
from control.nexus import agents, labels, leads, llm, runtime, store, tools
from tests.test_nexus12 import CSRF, NOVA_JSON, db_of, env, http  # noqa: F401 (pytest fixture)

TECH_CODES = set(tools.ROUTINES) | {'ask_agent', 'assign_task', 'verify_founder', 'company_overview', 'agent_reports',
                                     'rutin', 'uyari', 'arama_listesi', 'github_issue',
                                     'zamanlayici', 'onay_bekliyor', 'uygun_degil', 'simulation', 'browser'}
ENGLISH = re.compile(r'\b(daily|brief|queue|health|pipeline|report|audit|triage|watch|checks|suite|pending|running|failed|'
                     r'error|success|enabled|disabled|scheduler|tick|issue|webhook|provider|none)\b', re.I)


def visible_text(page):
    page = re.sub(r'<(script|style)\b.*?</\1>', ' ', page, flags=re.S)
    page = re.sub(r'<option[^>]*value="[^"]*"', '<option', page)
    text = re.sub(r'<[^>]+>', ' ', page)
    return html.unescape(text)


def test_every_code_has_a_turkish_label():
    for agent, spec in agents.AGENTS.items():
        for tool in spec['tools']:
            assert tool in labels.ROUTINES, (agent, tool)
            assert labels.routine(tool)[0].isupper()
    for name in ('daily_brief', 'process_call_queue', 'followups_due', 'pipeline_report', 'build_call_queue', 'ai_health'):
        assert labels.routine(name) == {'daily_brief': 'Günlük Yönetim Brifingi', 'process_call_queue': 'Arama Kuyruğunu İşle',
                                        'followups_due': 'Takip Zamanı Gelen Müşteriler', 'pipeline_report': 'Satış Fırsatları Raporu',
                                        'build_call_queue': 'Arama Listesi Oluştur', 'ai_health': 'Yapay Zekâ Sistem Kontrolü'}[name]
    from control.nexus import lara
    assert set(lara.TOOLS) <= set(labels.LARA_TOOLS)


def test_charters_follow_turkish_spelling_and_no_old_name():
    for agent, spec in agents.AGENTS.items():
        assert 'Selin' not in str(spec), agent
        for sentence in spec['duties'] + spec['success'] + [spec['autonomy'], spec['reporting']]:
            assert sentence[0].isupper() and sentence.endswith('.'), (agent, sentence)
        for field in ('title', 'expertise'):
            assert spec[field][0].isupper()


def test_all_screens_show_only_turkish_labels(env):
    with db_of(env) as db:
        leads.import_records(db, NOVA_JSON, 'test')
        store.save_setting(db, 'telephony_provider', 'simulation', 'test')
        db.commit()
    for agent in agents.ORDER:
        for routine in agents.AGENTS[agent]['tools']:
            if routine in tools.ROUTINES:
                runtime.run_routine_now(env.path, agent, routine, 'kurucu:1')
    for page in ('/nexus', '/nexus/canli', '/nexus/lara', '/nexus/gorevler', '/nexus/matris', '/nexus/aramalar', '/nexus/maliyet', '/nexus/raporlar'):
        text = visible_text(http(env, 'GET', page)[2])
        words = set(re.findall(r'[\w]+', text))
        leaked = sorted(words & TECH_CODES)
        assert not leaked, (page, leaked)
        english = sorted({m.group(0).lower() for m in ENGLISH.finditer(text)} - {'none'})
        assert not english, (page, english)
        assert '(eski adıyla Selin)' not in text and 'Selin' not in text
    overview = visible_text(http(env, 'GET', '/nexus')[2])
    for label in ('Günlük Yönetim Brifingi', 'Arama Kuyruğunu İşle', 'Satış Fırsatları Raporu', 'Yapay Zekâ Sistem Kontrolü'):
        assert label in overview


@pytest.mark.parametrize('agent', agents.ORDER)
def test_each_agent_runs_its_own_tasks(env, agent):
    with db_of(env) as db:
        leads.import_records(db, NOVA_JSON, 'test')
        db.execute("UPDATE nexus_leads SET iys_checked=1 WHERE category='A'")
        db.commit()
    for routine in agents.AGENTS[agent]['tools']:
        if routine not in tools.ROUTINES:
            continue
        task_id, (state, report_id) = runtime.run_routine_now(env.path, agent, routine, 'kurucu:1')
        assert state == 'tamamlandi', (agent, routine)
        with db_of(env) as db:
            task = db.execute('SELECT * FROM nexus_tasks WHERE id=?', (task_id,)).fetchone()
            report = db.execute('SELECT * FROM nexus_reports WHERE id=?', (report_id,)).fetchone()
            assert task['title'] == f'Elle çalıştırma: {labels.routine(routine)}'
            assert report['agent'] == agent and report['body'] and (report['body'][0].isupper() or report['body'][0].isdigit())
            assert report['body'].rstrip()[-1] in '.!?)', report['body']
            assert report['level'] in labels.LEVEL


def test_scheduler_heartbeat_is_visible_and_tasks_survive_restart(env):
    body = visible_text(http(env, 'GET', '/nexus')[2])
    assert 'Otomatik döngü çalışmıyor' in body and 'ERNASA_NEXUS_SCHEDULER=0' in body
    assert runtime.tick(env.path)['skipped'] == 'duraklatildi'  # duraklatılmışken de kalp atışı yazılır
    body = visible_text(http(env, 'GET', '/nexus')[2])
    assert 'çalışıyor, sistem duraklatıldı' in body
    with db_of(env) as db:
        store.save_setting(db, 'running', True, 'test')
        # Yeniden başlatma öncesi yarım kalmış iki görev: biri yeniden denenir, üç kez denenmiş olan başarısız sayılır
        old = store.epoch() - 3600
        for task_id, attempts in (('T-yarim', 1), ('T-tukendi', 3)):
            db.execute("INSERT INTO nexus_tasks(id,agent,kind,title,payload,status,priority,created_by,due_at,attempts,created_at,updated_at) "
                       "VALUES(?, 'deniz', 'rutin', 'Altyapı Sağlık Kontrolü', '{\"routine\": \"infra_health\"}', 'calisiyor', 5, "
                       "'zamanlayici', ?, ?, ?, ?)", (task_id, old, attempts, old, old))
        db.commit()
    out = runtime.tick(env.path)
    assert out['recovered'] == 2 and out['executed'] >= 1
    with db_of(env) as db:
        assert db.execute("SELECT status FROM nexus_tasks WHERE id='T-yarim'").fetchone()[0] == 'tamamlandi'
        failed = db.execute("SELECT status,error FROM nexus_tasks WHERE id='T-tukendi'").fetchone()
        assert failed['status'] == 'basarisiz' and 'sunucu kesintisi' in failed['error']
        beat = store.settings(db)['scheduler_heartbeat']
        assert beat['executed'] >= 1 and beat['at'] == store.epoch()
        # Mükerrer görev engeli: aynı gün aynı düzenli görev ikinci kez planlanmaz
        assert runtime.tick(env.path)['scheduled'] == 0
        audit = db.execute("SELECT COUNT(*) FROM nexus_audit WHERE target='scheduler_heartbeat'").fetchone()[0]
        assert audit == 0  # kalp atışı denetim kaydını şişirmez
    body = visible_text(http(env, 'GET', '/nexus')[2])
    assert 'Otomatik döngü: çalışıyor' in body
    assert 'Başarısız' in visible_text(http(env, 'GET', '/nexus/gorevler')[2])


def test_quota_and_fallback_messages_are_turkish(env):
    from control.nexus import lara
    for reason, expected in (('gemini: ücretsiz kota doldu; groq: ücretsiz kota doldu', 'kota'),
                             ('gemini: API anahtarı tanımlı değil; groq: API anahtarı tanımlı değil', 'anahtar'),
                             ('LARA günlük model çağrısı sınırına (200) ulaştı.', 'sinir'),
                             ('gemini: bağlantı hatası (APIConnectionError)', 'baglanti')):
        assert lara.unavailable_reason(reason) == expected

    def quota(messages, tools_, data_class):
        raise llm.Unavailable('gemini: ücretsiz kota doldu; groq: ücretsiz kota doldu')
    llm.set_backend(quota)
    with db_of(env) as db:
        sid = lara.start_session(db, 'tarayici', 'kurucu', founder_verified=True)
        out = lara.respond(db, sid, 'Merhaba')
        assert out['durum'] == 'kota' and 'Ücretsiz yapay zekâ kotası doldu' in out['reply'] and 'Ücretli modele otomatik geçilmez' in out['reply']


def test_free_provider_fallback_gemini_quota_then_groq(env, monkeypatch):
    """Gerçek sağlayıcı kodu yolu (ağ taklit edilir): Gemini 429 → Groq denenir; ücretli OpenAI'ye geçilmez."""
    import types
    import ai_providers
    llm.set_backend(None)
    config = {**ai_providers.DEFAULTS, 'openai_enabled': False}
    monkeypatch.setattr(ai_providers, 'settings', lambda fresh=False: config)
    monkeypatch.setattr(ai_providers, 'eligibility', lambda p, m, d, cfg=None, audio_seconds=0.0: None if p != 'openai' else 'OpenAI kapalı')
    calls = []

    class Quota(Exception):
        status_code = 429

    def client(provider):
        def create(**options):
            calls.append((provider, options['model'], [t['function']['name'] for t in options.get('tools', [])]))
            if provider == 'gemini':
                raise Quota('Resource has been exhausted (per day)')
            message = types.SimpleNamespace(content='Merhaba, ben LARA.', tool_calls=None)
            response = types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)],
                                             usage=types.SimpleNamespace(prompt_tokens=50, completion_tokens=8))
            return types.SimpleNamespace(parse=lambda: response, headers={})
        raw = types.SimpleNamespace(create=create)
        return types.SimpleNamespace(with_options=lambda **k: types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=types.SimpleNamespace(with_raw_response=raw))))
    monkeypatch.setattr(ai_providers, '_client', client)
    from control.nexus import lara
    with db_of(env) as db:
        sid = lara.start_session(db, 'tarayici', 'kurucu', founder_verified=True)
        out = lara.respond(db, sid, 'Merhaba')
        assert out['reply'] == 'Merhaba, ben LARA.' and out['model'].startswith('groq/')
        assert [c[0] for c in calls] == ['gemini', 'groq'] and 'company_overview' in calls[0][2]
        costs = db.execute("SELECT provider, paid FROM nexus_costs WHERE agent='lara'").fetchall()
        assert [(r[0], r[1]) for r in costs] == [('groq', 0)]


def test_live_flow_shows_real_work_failures_and_handovers_without_ai(env, monkeypatch):
    """Canlı akış yalnız gerçek kayıtları gösterir; yapay zekâ kullanılamazken de yapay zekâ gerektirmeyen görevler çalışır."""
    import json as _json

    def no_model(messages, tools_, data_class):
        raise llm.Unavailable('gemini: ücretsiz kota doldu; groq: API anahtarı tanımlı değil')
    llm.set_backend(no_model)

    def broken(ctx):
        raise KeyError('kaynak_tablo')
    monkeypatch.setitem(tools.ROUTINES, 'tech_watch', broken)
    since = store.epoch() - 1
    snap = _json.loads(http(env, 'GET', f'/nexus/api/akis?son={since}')[2])
    assert snap['olaylar'] == [] and len(snap['ajanlar']) == 12  # sahte olay yok
    with db_of(env) as db:
        store.save_setting(db, 'running', True, 'test')
        db.commit()
    out = runtime.tick(env.path)
    assert out['executed'] >= 5 and out['failed'] >= 1, out
    snap = _json.loads(http(env, 'GET', f'/nexus/api/akis?son={since}')[2])
    kinds = {e['tur'] for e in snap['olaylar']}
    assert {'tamamlandi', 'basarisiz', 'rapor', 'aktarim'} <= kinds
    failed = [e for e in snap['olaylar'] if e['tur'] == 'basarisiz']
    assert failed and 'Beklenen bir kayıt alanı bulunamadı' in failed[0]['ayrinti'] and 'kaynak_tablo' in failed[0]['ayrinti']
    handover = [e for e in snap['olaylar'] if e['tur'] == 'aktarim']
    assert any('→ Mert' in e['metin'] for e in handover)
    with db_of(env) as db:
        failures = db.execute("SELECT agent FROM nexus_tasks WHERE status='basarisiz'").fetchall()
        assert db.execute("SELECT COUNT(*) FROM nexus_tasks WHERE status='tamamlandi' AND kind='rutin'").fetchone()[0] >= 5
    page = http(env, 'GET', '/nexus/canli')[2]
    assert 'Ajanlar şu anda ne yapıyor?' in page and 'nexus-live.js' in page and 'Görev başarısız' in page
    assert http(env, 'GET', '/nexus/nexus-live.js')[0] == 200


def test_client_provider_error_is_recorded_and_emergency_text_case_insensitive(env):
    status, _, body = http(env, 'POST', '/nexus/api/lara/istemci-hatasi',
                           body={'kaynak': 'openai-realtime', 'durum': '429', 'kod': 'insufficient_quota',
                                 'ileti': 'You exceeded your current quota sk-abcdefghijkl'},
                           headers={'X-CSRF-Token': CSRF, 'Origin': env.origin})
    with db_of(env) as db:
        rep = db.execute("SELECT body FROM nexus_reports WHERE kind='gercek_test' ORDER BY stamp DESC LIMIT 1").fetchone()
    assert status == 200, body
    assert 'HTTP 429' in rep['body'] and 'insufficient_quota' in rep['body'] and 'sk-abcdef' not in rep['body']
    http(env, 'POST', '/nexus/islem/sistem', form={'islem': 'acil_durdur'})
    http(env, 'POST', '/nexus/islem/sistem', form={'islem': 'acil_kaldir', 'onay': '  acil durdurmayı  kaldır '})
    with db_of(env) as db:
        assert store.settings(db)['emergency_stop'] is False


def test_cost_screen_explains_each_provider(env, monkeypatch):
    monkeypatch.delenv('GROQ_API_KEY', raising=False)
    body = visible_text(http(env, 'GET', '/nexus/maliyet')[2])
    assert 'GROQ_API_KEY' in body and 'Durum ve neden' in body and 'Son hata' in body


def test_paid_lock_zero_limits_and_real_vs_estimated_costs(env, monkeypatch):
    """Ücretli kullanım kilidi: limit 0 TL, Realtime kapalı, ücretli modele geçilmez; gerçek/tahmini/ücretsiz ayrı gösterilir."""
    with db_of(env) as db:
        # Kayıtlı eski limitler korunur ama kilit açıkken etkin limit 0 TL'dir
        store.save_setting(db, 'daily_limit_try_minor', 20000, 't')
        store.save_setting(db, 'realtime_approved', True, 't')
        db.commit()
        config = store.settings(db)
        assert config['paid_lock'] and config['daily_limit_try_minor'] == 0 and config['monthly_limit_try_minor'] == 0
        assert config['realtime_approved'] is False and config['saved_daily_limit_try_minor'] == 20000
        with pytest.raises(store.LimitReached, match='kilitli'):
            store.check_budget(db, 1)
        # Groq ücretsiz katman: 0 TL; eski Realtime tahmini (9 dk × 0,30 $ × 50,84) tahmini olarak ayrı
        store.record_cost(db, 'ada', 'llm', 'groq', 'openai/gpt-oss-120b', store.Decimal('0.004'), units='900+300 token', paid=False)
        store.record_cost(db, 'lara', 'realtime', 'openai', 'gpt-realtime-2.1-mini', store.Decimal('2.70'), units='533 sn',
                          estimated=True, ref='C1')
        db.commit()
        assert store.spent(db, basis='gercek') == 0 and store.spent(db, basis='tahmini') == 13727
        assert store.money_split(db) == '0,00 TL gerçek · 137,27 TL tahmini'
    body = ' '.join(visible_text(http(env, 'GET', '/nexus/maliyet')[2]).split())
    assert 'Kilitli · günlük 0,00 TL / aylık 0,00 TL' in body
    assert 'Gerçek ücretli harcama Bugün 0,00 TL' in body and 'Tahmini (doğrulanmamış) Bugün 137,27 TL' in body
    assert 'Ücretsiz katman (ücret yok)' in body and '533 sn' in body and 'Tahmini (sağlayıcıdan doğrulanmadı)' in body
    # Realtime anahtarı verilmez; kilit yanlış onay metniyle kaldırılamaz
    with db_of(env) as db:
        from control.nexus import lara
        sid = lara.start_session(db, 'tarayici', 'kurucu', founder_verified=True)
        db.commit()
    status, _, _ = http(env, 'POST', '/nexus/api/lara/gercek-zamanli', body={'oturum': sid},
                        headers={'X-CSRF-Token': CSRF, 'Origin': env.origin})
    assert status == 409
    status, headers, _ = http(env, 'POST', '/nexus/islem/maliyet', form={'kilit_onay': 'evet', 'gunluk': '50', 'aylik': '500'})
    with db_of(env) as db:
        assert store.settings(db)['paid_lock'] is True


def test_paid_provider_skipped_when_locked_and_realtime_cost_only_when_connected(env, monkeypatch):
    import ai_providers
    llm.set_backend(None)
    monkeypatch.setattr(ai_providers, 'settings', lambda fresh=False: {**ai_providers.DEFAULTS, 'openai_enabled': True, 'paid_allowed': True})
    monkeypatch.setattr(ai_providers, '_chain', lambda kind, cfg: [{'provider': 'openai', 'model': 'gpt-5-mini'}])
    monkeypatch.setattr(ai_providers, 'eligibility', lambda *a, **k: None)
    monkeypatch.setattr(ai_providers, '_client', lambda p: (_ for _ in ()).throw(AssertionError('ücretli sağlayıcı çağrıldı')))
    with db_of(env) as db:
        with pytest.raises(llm.Unavailable, match='ücretli model kilitli'):
            llm.complete(db, 'ada', [{'role': 'user', 'content': 'test'}], data_class='internal')
    # Realtime görüşmesi bağlanamadıysa (bagli_saniye=0) maliyet yazılmaz
    from control.nexus import lara
    with db_of(env) as db:
        sid = lara.start_session(db, 'tarayici', 'kurucu', founder_verified=True)
        db.execute("INSERT INTO nexus_calls(id,direction,channel,provider,party,status,started_at,session_id) "
                   "VALUES('C9','gelen','tarayici','realtime','kurucu','gorusmede',?,?)", (store.epoch(), sid))
        db.commit()
    http(env, 'POST', '/nexus/api/lara/bitir', body={'oturum': sid, 'saniye': 533, 'bagli_saniye': 0},
         headers={'X-CSRF-Token': CSRF, 'Origin': env.origin})
    with db_of(env) as db:
        assert db.execute("SELECT COUNT(*) FROM nexus_costs WHERE kind='realtime'").fetchone()[0] == 0


def test_key_report_never_reveals_values(monkeypatch):
    monkeypatch.delenv('GROQ_API_KEY', raising=False)
    monkeypatch.setenv('GROQ_KEY', 'gsk_' + 'x' * 40)
    monkeypatch.setenv('GEMINI_API_KEY', 'AIza' + 'y' * 35)
    report = llm.key_report()
    assert 'tanımlı değil' in report['groq']['durum'] and report['groq']['benzer'] == ['GROQ_KEY']
    assert report['gemini']['durum'] == 'GEMINI_API_KEY tanımlı (39 karakter)'
    assert 'xxxx' not in str(report) and 'yyyy' not in str(report)
