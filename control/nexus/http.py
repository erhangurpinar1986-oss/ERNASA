"""CONTROL › NEXUS 12 Yönetim Merkezi: ekranlar, kurucu işlemleri, LARA ses API'si ve webhook uçları.

Yalnız CONTROL kurucu oturumu ekranlara ve işlemlere erişir (her POST'ta Origin + CSRF). Webhook uçları oturum
kullanmaz; her biri kendi gizli anahtarıyla doğrulanır ve yalnız telefon/LARA araçlarına ulaşır.
"""
import hmac
import json
import os
import re
import threading
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import agents, lara, leads, llm, runtime, store, telephony, tools

ROOT = Path(__file__).resolve().parent
PAGES = {'/nexus': 'Genel bakış', '/nexus/lara': 'LARA ile konuş', '/nexus/gorevler': 'Görevler ve onaylar',
         '/nexus/matris': 'Görev ve yetki matrisi', '/nexus/aramalar': 'Aramalar ve müşteri adayları',
         '/nexus/maliyet': 'Modeller, maliyet ve limitler', '/nexus/raporlar': 'Raporlar'}
ASSETS = {'/nexus/nexus.js': ('nexus.js', 'application/javascript; charset=utf-8'),
          '/nexus/nexus.css': ('nexus.css', 'text/css; charset=utf-8')}
HOOKS = ('/nexus/hook/vapi', '/nexus/hook/bridge', '/nexus/hook/tick')
CSP = ("default-src 'none'; style-src 'self'; img-src 'self' data:; script-src 'self'; form-action 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; connect-src 'self' https://api.openai.com; media-src 'self' blob:")
LEVEL = {'bilgi': 'status-approved', 'uyari': 'status-pending', 'kritik': 'status-rejected'}
TASK_STATUS = {'bekliyor': 'Bekliyor', 'calisiyor': 'Çalışıyor', 'onay_bekliyor': 'Onay bekliyor', 'tamamlandi': 'Tamamlandı',
               'basarisiz': 'Başarısız', 'iptal': 'İptal'}
CALL_STATUS = {'planlandi': 'Planlandı', 'caliyor': 'Çalıyor', 'gorusmede': 'Görüşmede', 'tamamlandi': 'Tamamlandı',
               'cevapsiz': 'Cevapsız', 'basarisiz': 'Başarısız', 'reddedildi': 'Reddedildi'}

_hits, _hits_lock = {}, threading.Lock()


class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _limited(key, limit, window=60):
    now = time.time()
    with _hits_lock:
        recent = [t for t in _hits.get(key, ()) if now - t < window]
        if len(recent) >= limit:
            _hits[key] = recent
            return True
        recent.append(now)
        _hits[key] = recent
        return False


def handle(h, path, post):
    if not (path == '/nexus' or path.startswith('/nexus/')):
        return False
    from .. import app as c
    if path in ASSETS and not post:
        filename, kind = ASSETS[path]
        h.reply(200, (ROOT / filename).read_bytes(), kind)
        return True
    store.ensure_schema(h.server.db_path)
    from .. import demo
    demo.ensure_schema(h.server)  # LARA demo talebi oluşturur/okur (mevcut demo tablosu, ek kural yok)
    if path in HOOKS:
        return _hook(h, c, path, post)
    try:
        with closing(c.connect(h.server.db_path)) as db, db:
            actor = h.session(db)
            if not actor or actor['role'] != 'founder':
                if post or path.startswith('/nexus/api/'):
                    raise Problem(401 if not actor else 403, 'Kurucu oturumu gerekli.')
                h.reply(303, headers=(('Location', h.server.public_prefix + '/giris'),))
                return True
            actor = dict(actor)
            if path.startswith('/nexus/api/'):
                return _api(h, c, db, actor, path, post)
            if post:
                data = _form(h, 2_500_000 if path == '/nexus/islem/ice-aktar' else 32768)
                if not hmac.compare_digest(actor['csrf'].encode(), str(data.get('csrf', '')).encode()):
                    raise Problem(403, 'Form doğrulanamadı.')
                target = _action(h, c, db, actor, path, data)
                db.commit()
                h.reply(303, headers=(('Location', h.server.public_prefix + target),))
                return True
            if path not in PAGES:
                raise Problem(404, 'Ekran bulunamadı.')
            query = {k: v[-1] for k, v in parse_qs(urlsplit(h.path).query, max_num_fields=12).items()}
            content = _tabs(c, path) + _notice(c, query) + SCREENS[path](h, c, db, actor, query)
            actor['routes'] = c.allowed_routes(db, actor)
            h.csp_override = CSP
            h.page('NEXUS 12 · ' + PAGES[path], content, actor, path='/nexus')
            return True
    except Problem as exc:
        if path.startswith('/nexus/api/'):
            h.reply(exc.status, json.dumps({'hata': str(exc)}, ensure_ascii=False).encode(), 'application/json; charset=utf-8')
        else:
            h.page('İşlem tamamlanamadı', f'<p>{c.e(exc)}</p><p><a href="/nexus">NEXUS 12</a></p>', None, exc.status)
        return True
    except (ValueError, telephony.TelephonyError, store.LimitReached, leads.ImportError_) as exc:
        if path.startswith('/nexus/api/'):
            h.reply(422, json.dumps({'hata': str(exc)}, ensure_ascii=False).encode(), 'application/json; charset=utf-8')
        else:
            h.reply(303, headers=(('Location', h.server.public_prefix + _back(path) + '?hata=' +
                                   __import__('urllib.parse').parse.quote(str(exc)[:200])),))
        return True


def _back(path):
    return {'/nexus/islem/ice-aktar': '/nexus/aramalar'}.get(path, '/nexus')


def _form(h, limit):
    size = int(h.headers.get('Content-Length', '0') or 0)
    if not 1 <= size <= limit:
        raise Problem(413, 'Form boyutu sınır dışında.')
    if h.headers.get('Origin') != h.server.origin:
        raise Problem(403, 'İstek kaynağı doğrulanamadı.')
    if h.headers.get_content_type() != 'application/x-www-form-urlencoded':
        raise Problem(415, 'Form içeriği bekleniyor.')
    body = h.rfile.read(size).decode()
    return {k: v[-1] for k, v in parse_qs(body, keep_blank_values=True, max_num_fields=60).items()}


def _json_body(h, limit=65536):
    size = int(h.headers.get('Content-Length', '0') or 0)
    if not 0 <= size <= limit:
        raise Problem(413, 'İstek boyutu sınır dışında.')
    raw = h.rfile.read(size) if size else b'{}'
    try:
        data = json.loads(raw or b'{}')
    except ValueError:
        raise Problem(400, 'JSON okunamadı.')
    if not isinstance(data, dict):
        raise Problem(400, 'JSON nesnesi gerekli.')
    return data, raw


def _json(h, status, value):
    return _json_reply(h, status, value)


def _json_reply(h, status, value):
    h.reply(status, json.dumps(value, ensure_ascii=False, default=str).encode(), 'application/json; charset=utf-8')
    return True


# --------------------------------------------------------------------------- webhook'lar
def _hook(h, c, path, post):
    if not post:
        return _json(h, 405, {'hata': 'Yalnız POST.'})
    client = (h.client_address or ('?',))[0] if hasattr(h, 'client_address') else '?'
    if _limited(f'{path}:{client}', 600):
        return _json(h, 429, {'hata': 'Çok fazla istek.'})
    body, raw = _json_body(h, 262144)
    headers = {k.lower(): v for k, v in h.headers.items()}
    try:
        if path == '/nexus/hook/tick':
            expected = os.getenv('ERNASA_NEXUS_TICK_SECRET', '')
            provided = headers.get('authorization', '').removeprefix('Bearer ').strip()
            if len(expected) < 32 or not hmac.compare_digest(expected.encode(), provided.encode()):
                return _json(h, 401, {'hata': 'Yetkisiz.'})
            return _json(h, 200, runtime.tick(h.server.db_path))
        if path == '/nexus/hook/vapi':
            if not telephony.vapi_authenticated(headers):
                return _json(h, 401, {'hata': 'Yetkisiz.'})
            with closing(c.connect(h.server.db_path)) as db, db:
                value = telephony.handle_vapi(db, body)
                db.commit()
            return _json(h, 200, value)
        if not telephony.bridge_authenticated(headers, raw):
            return _json(h, 401, {'hata': 'Yetkisiz.'})
        with closing(c.connect(h.server.db_path)) as db, db:
            value = telephony.handle_bridge(db, body)
            db.commit()
        return _json(h, 200, value)
    except (telephony.TelephonyError, lara.ToolRefused, ValueError) as exc:
        return _json(h, 422, {'hata': str(exc)[:200]})


# --------------------------------------------------------------------------- LARA ses API'si (kurucu oturumu)
def _api(h, c, db, actor, path, post):
    """Yanıt gönderilmeden önce işlem kaydedilir (istemci yanıtı aldığında veri kalıcıdır)."""
    def _json(h, status, value):
        db.commit()
        return _json_reply(h, status, value)
    if not post:
        if path == '/nexus/api/durum':
            config = store.settings(db)
            return _json(h, 200, {'calisiyor': config['running'], 'acil': config['emergency_stop'],
                                  'zamanlayici': runtime.scheduler_state(), 'model': llm.available(db, 'lara')})
        raise Problem(405, 'Yalnız POST.')
    if h.headers.get('Origin') != h.server.origin:
        raise Problem(403, 'İstek kaynağı geçersiz.')
    if not hmac.compare_digest(actor['csrf'].encode(), str(h.headers.get('X-CSRF-Token', '')).encode()):
        raise Problem(403, 'Form doğrulanamadı.')
    if _limited(f"api:{actor['id']}", 120):
        raise Problem(429, 'Çok fazla istek; biraz bekleyin.')
    data, _ = _json_body(h)
    who = f"kurucu:{actor['id']}"
    if path == '/nexus/api/lara/basla':
        config = store.settings(db)
        if config['emergency_stop']:
            raise Problem(409, 'Acil durdurma açık.')
        session_id = lara.start_session(db, 'tarayici', 'kurucu', founder_verified=True)
        call_id = store.uid()
        db.execute("INSERT INTO nexus_calls(id,direction,channel,provider,party,status,started_at,session_id) "
                   "VALUES(?,?,?,?,?,'gorusmede',?,?)", (call_id, 'tarayici', 'tarayici', data.get('motor', 'browser')[:20],
                                                          'kurucu', store.epoch(), session_id))
        db.execute('UPDATE nexus_sessions SET call_id=? WHERE id=?', (call_id, session_id))
        store.audit(db, who, 'lara_tarayici_basla', session_id)
        sess = lara.session(db, session_id)
        return _json(h, 200, {'oturum': session_id, 'acilis': lara.opener(db, sess), 'model_hazir': llm.available(db, 'lara')})
    if path == '/nexus/api/lara/tarayici-testi':
        checks = {k: bool(data.get(k)) for k in ('konusma_tanima', 'turkce_ses', 'mikrofon', 'ses_calindi')}
        voice = re.sub(r'[^\w ()\-.]', '', str(data.get('ses_adi', '')))[:80]
        ok = all(checks.values())
        body = ('Tarayıcı ses uyumluluğu ' + ('TAMAM' if ok else 'EKSİK') + ': ' +
                ', '.join(f"{k}={'evet' if v else 'hayır'}" for k, v in checks.items()) + (f' · Türkçe ses: {voice}' if voice else '')
                + ' · tarayıcı: ' + re.sub(r'[^\w /().;,-]', '', h.headers.get('User-Agent', ''))[:120])
        runtime._persist(db, 'lara', None, tools.result('Tarayıcı ses testi (kurucu cihazı)', body, 'bilgi' if ok else 'uyari',
                                                        {**checks, 'voice': voice}, kind='gercek_test'))
        return _json(h, 200, {'kaydedildi': True, 'tamam': ok})
    session_id = str(data.get('oturum', ''))
    sess = lara.session(db, session_id)
    if sess['channel'] != 'tarayici' or int(sess['closed']):
        raise Problem(409, 'Oturum etkin değil.')
    if path == '/nexus/api/lara/soyle':
        started = time.perf_counter()
        out = lara.respond(db, session_id, str(data.get('metin', ''))[:2000])
        out['sure_ms'] = int((time.perf_counter() - started) * 1000)
        return _json(h, 200, out)
    if path == '/nexus/api/lara/arac':
        try:
            value = lara.dispatch(db, session_id, str(data.get('ad', '')), data.get('argumanlar') or {})
        except lara.ToolRefused as exc:
            value = {'hata': str(exc)}
        return _json(h, 200, {'sonuc': value})
    if path == '/nexus/api/lara/gercek-zamanli':
        return _json(h, 200, _realtime_secret(db, sess))
    if path == '/nexus/api/lara/bitir':
        seconds = max(0, min(int(data.get('saniye') or 0), 7200))
        call = db.execute('SELECT * FROM nexus_calls WHERE session_id=?', (session_id,)).fetchone()
        if call and not call['ended_at']:
            if call['provider'] == 'realtime' and seconds:
                usd = store.Decimal('0.30') * max(1, -(-seconds // 60))  # gpt-realtime-mini ses dakikası üst tahmini
                store.record_cost(db, 'lara', 'realtime', 'openai', store.settings(db)['realtime_model'], usd,
                                  units=f'{seconds} sn', estimated=True, ref=call['id'])
            db.execute("UPDATE nexus_calls SET status='tamamlandi',ended_at=?,seconds=? WHERE id=?",
                       (store.epoch(), seconds, call['id']))
        lara.close(db, session_id)
        return _json(h, 200, {'kapandi': True})
    raise Problem(404, 'Uç bulunamadı.')


def _realtime_secret(db, sess):
    """OpenAI Realtime (WebRTC) için kısa ömürlü istemci anahtarı. Ücretlidir: yalnız kurucu onayı + bütçe ile."""
    import urllib.request
    config = store.settings(db)
    if not config['realtime_approved']:
        raise Problem(409, 'Gerçek zamanlı ses (ücretli) kurucu tarafından onaylanmadı; tarayıcı motorunu kullanın.')
    key = os.getenv('OPENAI_API_KEY', '')
    if len(key) < 20:
        raise Problem(409, 'OPENAI_API_KEY tanımlı değil.')
    store.check_budget(db, 1000, config)
    session = {'type': 'realtime', 'model': config['realtime_model'], 'instructions': lara.system_prompt(db, sess),
               'audio': {'input': {'turn_detection': {'type': 'semantic_vad', 'interrupt_response': True},
                                   'transcription': {'model': 'gpt-realtime-whisper', 'language': 'tr'}},
                         'output': {'voice': config['realtime_voice']}},
               'tools': [dict(spec['function'], type='function') for spec in lara.tool_specs(sess)], 'tool_choice': 'auto'}
    request = urllib.request.Request('https://api.openai.com/v1/realtime/client_secrets', method='POST',
                                     data=json.dumps({'session': session}).encode(),
                                     headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            value = json.loads(response.read())
    except Exception as exc:
        raise Problem(502, f'Gerçek zamanlı oturum açılamadı ({type(exc).__name__}).')
    db.execute("UPDATE nexus_calls SET provider='realtime' WHERE session_id=?", (sess['id'],))
    return {'anahtar': value.get('value'), 'bitis': value.get('expires_at'), 'model': config['realtime_model']}


# --------------------------------------------------------------------------- kurucu işlemleri (form)
def _flag(data, key):
    return data.get(key) in ('1', 'on', 'evet')


def _action(h, c, db, actor, path, data):
    who = f"kurucu:{actor['id']}"
    action = data.get('islem', '')
    target = path.removeprefix('/nexus/islem/')
    if target == 'sistem':
        if action == 'baslat':
            if store.settings(db)['emergency_stop']:
                raise ValueError('Önce acil durdurmayı kaldırın.')
            store.save_setting(db, 'running', True, who)
        elif action == 'duraklat':
            store.save_setting(db, 'running', False, who)
        elif action == 'acil_durdur':
            runtime.emergency(db, True, who)
        elif action == 'acil_kaldir':
            if data.get('onay') != 'ACİL DURDURMAYI KALDIR':
                raise ValueError('Onay metni hatalı.')
            runtime.emergency(db, False, who)
        elif action == 'tick':
            db.commit()
            runtime.tick(h.server.db_path) if store.settings(db)['running'] else None
        return '/nexus?kaydedildi=1'
    if target == 'ajan':
        agent = data.get('ajan', '')
        if agent not in agents.AGENTS:
            raise ValueError('Ajan bulunamadı.')
        if action == 'durdur':
            runtime.kill_agent(db, agent, True, who)
        elif action == 'baslat':
            runtime.kill_agent(db, agent, False, who)
        elif action == 'calistir':
            db.commit()
            runtime.run_routine_now(h.server.db_path, agent, data.get('arac', ''), who)
        elif action == 'matris':
            value = agents.agent_settings(db, agent)
            value.update(active=_flag(data, 'aktif'), autonomy=data.get('otonomi', value['autonomy']),
                         llm_daily_calls=int(data.get('llm', value['llm_daily_calls']) or 0),
                         budget_daily_minor=int(round(float(str(data.get('butce', '0')).replace(',', '.') or 0) * 100)),
                         disabled_tools=[t for t in agents.AGENTS[agent]['tools'] if not _flag(data, 'arac_' + t)])
            agents.save_agent_settings(db, agent, value, who)
            return '/nexus/matris?kaydedildi=1#' + agent
        return '/nexus?kaydedildi=1'
    if target == 'gorev':
        agent = data.get('ajan', '')
        title = re.sub(r'\s+', ' ', data.get('baslik', '')).strip()
        if not title:
            raise ValueError('Görev metni gerekli.')
        routine = data.get('arac', '')
        task_id = runtime.create_task(db, agent, title[:300], kind='manuel', created_by=who,
                                      payload={'routine': routine} if routine else {})
        runtime.message(db, 'kurucu', agent, f'Manuel görev: {title[:200]}', task_id)
        store.audit(db, who, 'manuel_gorev', agent, title[:200])
        if _flag(data, 'hemen'):
            db.commit()
            runtime.execute(h.server.db_path, task_id, actor=who)
        return '/nexus/gorevler?kaydedildi=1'
    if target == 'onay':
        runtime.decide(db, data.get('id', ''), 'onayla' if action == 'onayla' else 'reddet', who)
        return '/nexus/gorevler?kaydedildi=1'
    if target == 'ice-aktar':
        result = leads.import_records(db, data.get('veri', ''), who)
        return f"/nexus/aramalar?kaydedildi=1&eklenen={result['added']}&guncellenen={result['updated']}&atlanan={result['skipped']}"
    if target == 'aday':
        lead_id = data.get('id', '')
        lead = db.execute('SELECT * FROM nexus_leads WHERE id=?', (lead_id,)).fetchone()
        if not lead:
            raise ValueError('Müşteri adayı bulunamadı.')
        if action == 'iys':
            db.execute('UPDATE nexus_leads SET iys_checked=1,updated_at=? WHERE id=?', (store.epoch(), lead_id))
            store.audit(db, who, 'iys_kontrol', lead_id)
        elif action == 'onayla':
            db.execute("UPDATE nexus_leads SET call_status='onay_bekliyor' WHERE id=? AND call_status IN ('yeni','uygun_degil')", (lead_id,))
            leads.approve(db, [lead_id], who)
        elif action == 'firsat':
            opportunity = re.sub(r'[^0-9a-f]', '', data.get('firsat', '').lower())[:32]
            if opportunity and not db.execute('SELECT 1 FROM sales_opportunities WHERE id=?', (opportunity,)).fetchone():
                raise ValueError('Sales Hub fırsatı bulunamadı.')
            db.execute('UPDATE nexus_leads SET opportunity_id=?,updated_at=? WHERE id=?', (opportunity, store.epoch(), lead_id))
        elif action == 'ret':
            leads.suppress(db, phone=lead['phone'], domain=lead['domain'], name=lead['legal_name'],
                           reason='Kurucu ret listesine aldı', source='control')
        elif action == 'benzetim':
            config = store.settings(db)
            if config['telephony_provider'] != 'simulation':
                raise ValueError('Benzetim için telefon sağlayıcısını "Benzetim" seçin.')
            call_id = telephony.place_call(db, lead=lead, config=config)
            return f'/nexus/aramalar?benzetim={call_id}#benzetim'
        return '/nexus/aramalar?kaydedildi=1'
    if target == 'benzetim':
        call_id = data.get('id', '')
        if action == 'bitir':
            telephony.simulate_end(db, call_id, int(data.get('saniye') or 60))
            return '/nexus/aramalar?kaydedildi=1'
        out = telephony.simulate_turn(db, call_id, data.get('metin', ''))
        return f'/nexus/aramalar?benzetim={call_id}#benzetim'
    if target == 'telefon':
        config = store.settings(db)
        if action == 'saglayici':
            provider = data.get('saglayici', 'none')
            if provider not in telephony.PROVIDERS:
                raise ValueError('Geçersiz sağlayıcı.')
            store.save_setting(db, 'telephony_provider', provider, who)
            store.save_setting(db, 'telephony_enabled', False, who)
        elif action == 'on_denetim':
            result = tools.telephony_preflight(db, config)
            store.save_setting(db, 'telephony_preflight', result, who)
            runtime._persist(db, 'kaan', None, tools.result('Telefon ön denetimi', (
                'Telefon entegrasyonu ön denetimi GEÇTİ.' if result['passed'] else 'Telefon ön denetimi BAŞARISIZ: ' +
                '; '.join(ch['name'] for ch in result['checks'] if not ch['ok'])), 'bilgi' if result['passed'] else 'kritik',
                result, kind='telefon_on_denetim'))
        elif action == 'kanal_ac':
            if config['telephony_provider'] in ('none', 'simulation'):
                raise ValueError('Önce gerçek bir sağlayıcı seçin.')
            preflight = config.get('telephony_preflight') or {}
            if not preflight.get('passed') or int(preflight.get('at', 0)) < store.days_ago(1):
                raise ValueError('KAAN ön denetimi son 24 saatte geçmedi.')
            store.save_setting(db, 'telephony_enabled', True, who)
        elif action == 'kanal_kapat':
            store.save_setting(db, 'telephony_enabled', False, who)
        elif action == 'politika':
            store.save_setting(db, 'call_policy_approved', _flag(data, 'onay'), who)
        elif action == 'kurucu':
            phone = re.sub(r'[^\d+]', '', data.get('telefon', ''))
            if phone and not re.fullmatch(r'\+?\d{10,13}', phone):
                raise ValueError('Telefon numarası geçersiz.')
            store.save_setting(db, 'founder_phone', ('+90' + phone[-10:]) if phone else '', who)
            pin = re.sub(r'\D', '', data.get('pin', ''))
            if pin:
                if not 6 <= len(pin) <= 12 or len(set(pin)) < 3:
                    raise ValueError('PIN 6–12 rakam olmalı ve tekrar eden basit bir dizi olmamalı.')
                store.save_setting(db, 'founder_pin_hash', store.hash_pin(pin), who)
            store.save_setting(db, 'phone_number_label', re.sub(r'[^\d +]', '', data.get('numara', ''))[:20], who)
            store.save_setting(db, 'brief_by_phone', _flag(data, 'brifing_telefon'), who)
        elif action == 'beni_ara':
            telephony.place_call(db, founder=True, config=config)
        return '/nexus/aramalar?kaydedildi=1'
    if target == 'ai':
        if store.settings(db)['emergency_stop']:
            raise ValueError('Acil durdurma açıkken dış bağlantı testi yapılmaz.')
        if action == 'baglanti':
            import ai_providers
            results = [ai_providers.connection_test(p) for p in ('gemini', 'groq')]
            ok = [r for r in results if r['ok']]
            body = ' · '.join(f"{r['provider']} / {r['model']}: {'BAŞARILI' if r['ok'] else 'BAŞARISIZ'} "
                              f"({r.get('latency_ms', '—')} ms; {r['detail']})" for r in results)
            runtime._persist(db, 'ada', None, tools.result('Bulut model bağlantı testi (Gemini, Groq)', body,
                                                           'bilgi' if len(ok) == len(results) else 'uyari' if ok else 'kritik',
                                                           {'results': results}, kind='gercek_test'))
            store.audit(db, who, 'ai_baglanti_testi', '', body[:300])
        elif action == 'lara_test':
            session_id = lara.start_session(db, 'tarayici', 'kurucu', founder_verified=True)
            started = time.perf_counter()
            out = lara.respond(db, session_id, 'Bu bir bağlantı testidir. NEXUS ajanlarının durumunu tek cümleyle özetler misin?')
            elapsed = int((time.perf_counter() - started) * 1000)
            db.execute('UPDATE nexus_sessions SET closed=1 WHERE id=?', (session_id,))
            ok = not out.get('unavailable')
            body = (f"{'BAŞARILI' if ok else 'BAŞARISIZ'} · {elapsed} ms · model: {out.get('model', '—')} · araçlar: "
                    f"{', '.join(a['tool'] for a in out['actions']) or 'yok'} · yanıt: {out['reply'][:300]}"
                    + (f" · gerekçe: {out['unavailable'][:300]}" if not ok else ''))
            runtime._persist(db, 'lara', None, tools.result('LARA gerçek model testi', body, 'bilgi' if ok else 'kritik',
                                                            {'latency_ms': elapsed, 'actions': out['actions']}, kind='gercek_test'))
        return '/nexus/maliyet?kaydedildi=1#modeller'
    if target == 'maliyet':
        def minor(key):
            return int(round(float(str(data.get(key, '0')).replace('.', '').replace(',', '.') or 0) * 100))
        store.save_setting(db, 'daily_limit_try_minor', max(0, minor('gunluk')), who)
        store.save_setting(db, 'monthly_limit_try_minor', max(0, minor('aylik')), who)
        rate = str(data.get('kur', '')).replace(',', '.')
        if rate:
            if not re.fullmatch(r'\d{1,4}(\.\d{1,4})?', rate):
                raise ValueError('Kur geçersiz.')
            store.save_setting(db, 'usd_try', rate, who)
        store.save_setting(db, 'sip_try_per_minute_minor', max(0, int(round(float(str(data.get('sip', '1,10')).replace(',', '.')) * 100))), who)
        store.save_setting(db, 'max_calls_per_day', max(0, min(int(data.get('gunluk_arama') or 0), 200)), who)
        store.save_setting(db, 'max_call_minutes', max(1, min(int(data.get('arama_dakika') or 6), 30)), who)
        store.save_setting(db, 'allow_free_tier_internal', _flag(data, 'ucretsiz'), who)
        store.save_setting(db, 'realtime_approved', _flag(data, 'realtime'), who)
        return '/nexus/maliyet?kaydedildi=1'
    raise Problem(404, 'İşlem bulunamadı.')


# --------------------------------------------------------------------------- ekranlar
def _tabs(c, current):
    current_attr = ' aria-current="page"'
    links = ''.join(f'<a href="{p}"{current_attr if p == current else ""}>{c.e(t)}</a>' for p, t in PAGES.items())
    return f'<link rel="stylesheet" href="/nexus/nexus.css"><nav class="sales-section-tabs nexus-tabs" aria-label="NEXUS 12">{links}</nav>'


def _notice(c, query):
    if query.get('hata'):
        return f'<p class="notice nexus-error" role="alert">{c.e(query["hata"])}</p>'
    if query.get('kaydedildi') == '1':
        extra = ''
        if 'eklenen' in query:
            extra = f" Eklenen: {c.e(query['eklenen'])}, güncellenen: {c.e(query['guncellenen'])}, atlanan: {c.e(query['atlanan'])}."
        return f'<p class="notice" role="status">İşlem kaydedildi.{extra}</p>'
    return ''


def _post(c, actor, path, fields, label, cls=''):
    return (f'<form method="post" action="{path}" class="inline-form {cls}">{c.hidden("csrf", actor["csrf"])}{fields}'
            f'<button>{c.e(label)}</button></form>')


SOURCE = {'benzetim': ('Benzetim', 'status-pending'), 'gercek_test': ('Gerçek test', 'status-approved')}


def _source(c, kind):
    """Raporun kaynağı: benzetim (gerçek dış bağlantı yok) / gerçek test (gerçek sağlayıcıya istek)."""
    if kind not in SOURCE:
        return ''
    label, css = SOURCE[kind]
    return f'<span class="status {css} nexus-source">{label}</span>'


def _ago(stamp):
    if not stamp:
        return '—'
    return store.local_now().fromtimestamp(int(stamp), store.ISTANBUL).strftime('%d.%m %H:%M')


def overview(h, c, db, actor, query):
    config = store.settings(db)
    state = runtime.scheduler_state()
    status = ('<span class="status status-rejected">ACİL DURDURMA</span>' if config['emergency_stop'] else
              '<span class="status status-approved">Çalışıyor</span>' if config['running'] else
              '<span class="status status-pending">Duraklatıldı</span>')
    controls = (_post(c, actor, '/nexus/islem/sistem', c.hidden('islem', 'duraklat' if config['running'] else 'baslat'),
                      'Sistemi duraklat' if config['running'] else 'Sistemi başlat')
                + _post(c, actor, '/nexus/islem/sistem', c.hidden('islem', 'tick'), 'Döngüyü şimdi çalıştır')
                + (_post(c, actor, '/nexus/islem/sistem', c.hidden('islem', 'acil_kaldir') +
                         '<label>Onay metni<input name="onay" placeholder="ACİL DURDURMAYI KALDIR" required></label>',
                         'Acil durdurmayı kaldır') if config['emergency_stop'] else
                   _post(c, actor, '/nexus/islem/sistem', c.hidden('islem', 'acil_durdur'), 'TÜM SİSTEMİ ACİL DURDUR', 'danger')))
    head = c.card('Sistem durumu', f'<p>{status} · Zamanlayıcı: {"etkin" if state["alive"] else "kapalı (ERNASA_NEXUS_SCHEDULER=1 ile açılır)"}'
                  f' · Son döngü: {_ago(state["last"])} · Model: {"hazır" if llm.available(db, "lara") else "kullanılamıyor"}'
                  f' · Bugünkü harcama: {store.money(store.spent(db))}</p><div class="nexus-actions">{controls}</div>')
    cards = []
    for agent in agents.ORDER:
        spec = agents.AGENTS[agent]
        value = agents.agent_settings(db, agent)
        last = db.execute('SELECT title,body,level,stamp,kind FROM nexus_reports WHERE agent=? ORDER BY stamp DESC LIMIT 1', (agent,)).fetchone()
        pending = db.execute("SELECT COUNT(*) FROM nexus_tasks WHERE agent=? AND status IN ('bekliyor','calisiyor')", (agent,)).fetchone()[0]
        done = db.execute("SELECT COUNT(*) FROM nexus_tasks WHERE agent=? AND status='tamamlandi' AND updated_at>=?",
                          (agent, store.days_ago(1))).fetchone()[0]
        active = value['active'] and not value['killed']
        badge = (f'<span class="status {"status-approved" if active else "status-rejected"}">'
                 f'{"Aktif" if active else "Durduruldu" if value["killed"] else "Pasif"}</span>')
        runs = ''.join(_post(c, actor, '/nexus/islem/ajan', c.hidden('ajan', agent) + c.hidden('islem', 'calistir') +
                             c.hidden('arac', tool), f'▶ {tool}') for tool in spec['tools'] if tool in tools.ROUTINES)
        kill = _post(c, actor, '/nexus/islem/ajan', c.hidden('ajan', agent) + c.hidden('islem', 'baslat' if value['killed'] else 'durdur'),
                     'Yeniden başlat' if value['killed'] else 'Acil durdur', '' if value['killed'] else 'danger')
        report = (f'<p class="nexus-report"><span class="status {LEVEL[last["level"]]}">{c.e(last["level"])}</span> {_source(c, last["kind"])} '
                  f'<strong>{c.e(last["title"])}</strong> · {_ago(last["stamp"])}<br>{c.e(last["body"][:260])}</p>'
                  if last else '<p class="nexus-report">Henüz rapor yok.</p>')
        local = store.local_now()
        plan = ''.join(f'<li><strong>{c.e(r["id"])}</strong>: {c.e(agents.schedule_text(r))} · sonraki '
                       f'{agents.next_run(r, local).strftime("%d.%m %H:%M")}</li>' for r in spec['routines'])
        duties = ''.join(f'<li>{c.e(d)}</li>' for d in spec['duties'])
        cards.append(f'<article class="card nexus-agent" id="{agent}"><header><h2>{c.e(spec["name"])}</h2>{badge}</header>'
                     f'<p class="nexus-title">{c.e(spec["title"])}</p>'
                     f'<details><summary>Görev tanımı</summary><ul class="nexus-list">{duties}</ul></details>'
                     f'<p class="nexus-meta">Çalışma zamanları{"" if config["running"] and state["alive"] else " (döngü kapalıyken çalışmaz)"}:</p>'
                     f'<ul class="nexus-list nexus-plan">{plan}</ul>{report}'
                     f'<p class="nexus-meta">Bekleyen görev: {pending} · Son 24 saatte tamamlanan: {done} · Bugünkü maliyet: '
                     f'{store.money(store.spent(db, agent=agent))}</p><div class="nexus-actions">{runs}{kill}</div></article>')
    messages = db.execute('SELECT sender,recipient,body,stamp FROM nexus_messages ORDER BY stamp DESC LIMIT 15').fetchall()
    feed = c.table(('Zaman', 'Kimden', 'Kime', 'İleti'), [(_ago(m['stamp']), c.e(agents.name(m['sender'])),
                                                          c.e(agents.name(m['recipient'])), c.e(m['body'][:200])) for m in messages])
    return head + f'<div class="nexus-grid">{"".join(cards)}</div>' + c.card('Ajanlar arası iletişim (son 15)', feed)


def lara_screen(h, c, db, actor, query):
    config = store.settings(db)
    model = llm.available(db, 'lara')
    realtime = config['realtime_approved'] and len(os.getenv('OPENAI_API_KEY', '')) >= 20
    return (f'<section class="card nexus-voice" id="lara-voice" data-csrf="{c.e(actor["csrf"])}" data-prefix="{c.e(h.server.public_prefix)}"'
            f' data-realtime="{"1" if realtime else "0"}">'
            '<h2>LARA ile sesli görüşme</h2>'
            '<p>Mikrofon düğmesine basın ve konuşun. LARA konuşurken sözünü kesebilirsiniz; hemen susar ve sizi dinler. '
            'Tarayıcı motoru Chrome/Edge konuşma tanımasını ve Türkçe sesini kullanır (ücretsizdir; ses tanıma tarayıcı '
            'sağlayıcısında işlenir). Gerçek zamanlı motor OpenAI Realtime kullanır (ücretlidir, kurucu onayı gerekir).</p>'
            f'<p class="nexus-meta">Model durumu: {"hazır" if model else "kullanılamıyor — Gemini/Groq anahtarı veya kurucu izni gerekli"}'
            f' · Gerçek zamanlı ses: {"açık" if realtime else "kapalı"}</p>'
            '<div class="nexus-actions"><label>Ses motoru<select id="lara-engine">'
            '<option value="browser">Tarayıcı (ücretsiz)</option>'
            f'<option value="realtime"{"" if realtime else " disabled"}>Gerçek zamanlı (OpenAI Realtime, ücretli)</option>'
            '</select></label><button type="button" id="lara-start">Görüşmeyi başlat</button>'
            '<button type="button" id="lara-mic" disabled aria-pressed="false">🎙 Konuş</button>'
            '<button type="button" id="lara-stop" class="danger" disabled>Görüşmeyi bitir</button>'
            '<button type="button" id="lara-check">Tarayıcı ses testi</button></div>'
            '<p id="lara-state" role="status" class="nexus-meta">Hazır.</p>'
            '<ol id="lara-log" class="nexus-log" aria-live="polite"></ol>'
            '<form id="lara-text" class="inline-form"><label>Yazarak da konuşabilirsiniz<input id="lara-input" autocomplete="off" '
            'maxlength="2000" disabled></label><button disabled id="lara-send">Gönder</button></form>'
            '<audio id="lara-audio" autoplay></audio></section>'
            '<script src="/nexus/nexus.js" defer></script>')


def tasks_screen(h, c, db, actor, query):
    approvals = db.execute("SELECT * FROM nexus_approvals WHERE status='bekliyor' ORDER BY created_at DESC LIMIT 50").fetchall()
    rows = [(c.e(_ago(a['created_at'])), c.e(agents.name(a['agent'])), c.e(a['action']), c.e(a['summary']),
             _post(c, actor, '/nexus/islem/onay', c.hidden('id', a['id']) + c.hidden('islem', 'onayla'), 'Onayla') +
             _post(c, actor, '/nexus/islem/onay', c.hidden('id', a['id']) + c.hidden('islem', 'reddet'), 'Reddet'))
            for a in approvals]
    options = [(a, agents.name(a)) for a in agents.ORDER]
    tool_options = [('', 'Otomatik (ajan seçer)')] + sorted({(t, t) for a in agents.AGENTS.values() for t in a['tools'] if t in tools.ROUTINES})
    assign = c.form('/nexus/islem/gorev', actor, c.select('Ajan', 'ajan', options) + c.inp('Görev', 'baslik') +
                    c.select('Araç', 'arac', tool_options, required=False) +
                    '<label><input type="checkbox" name="hemen" value="1"> Hemen çalıştır</label>', 'Görevi ata')
    status = query.get('durum', '')
    sql, params = 'SELECT * FROM nexus_tasks', []
    if status in TASK_STATUS:
        sql += ' WHERE status=?'
        params.append(status)
    tasks = db.execute(sql + ' ORDER BY updated_at DESC LIMIT 100', params).fetchall()
    filters = ' · '.join(f'<a href="/nexus/gorevler?durum={k}">{v}</a>' for k, v in TASK_STATUS.items())
    task_rows = [(c.e(_ago(t['updated_at'])), c.e(agents.name(t['agent'])), c.e(t['title']), c.e(t['kind']),
                  c.e(agents.name(t['created_by']) if t['created_by'] in agents.AGENTS else t['created_by']),
                  f'<span class="status">{c.e(TASK_STATUS.get(t["status"], t["status"]))}</span>',
                  c.e((t['error'] or t['result'])[:220])) for t in tasks]
    return (c.card(f'Onay bekleyen işlemler ({len(approvals)})', c.table(('Zaman', 'Ajan', 'İşlem', 'Özet', 'Karar'), rows))
            + c.card('Manuel görev atama', assign)
            + c.card('Görevler', f'<p>Süz: <a href="/nexus/gorevler">Tümü</a> · {filters}</p>' +
                     c.table(('Güncelleme', 'Ajan', 'Görev', 'Tür', 'Oluşturan', 'Durum', 'Sonuç'), task_rows)))


def matrix_screen(h, c, db, actor, query):
    blocks = []
    for agent in agents.ORDER:
        spec = agents.AGENTS[agent]
        value = agents.agent_settings(db, agent)
        plan = '; '.join(f"{r['id']} ({'her ' + str(r.get('every')) + ' dk' if r['cadence'] == 'tick' else 'günlük ' + r['at'] if r['cadence'] == 'daily' else 'haftalık ' + ('Pzt Sal Çrş Prş Cum Cmt Paz'.split()[r['weekday']]) + ' ' + r['at']})"
                         for r in spec['routines'])
        tool_boxes = ''.join(f'<label><input type="checkbox" name="arac_{t}" value="1"{"" if t in value["disabled_tools"] else " checked"}> {c.e(t)}</label>'
                             for t in spec['tools'])
        fields = (c.hidden('ajan', agent) + c.hidden('islem', 'matris') +
                  f'<label><input type="checkbox" name="aktif" value="1"{" checked" if value["active"] else ""}> Aktif</label>' +
                  c.select('Otonomi', 'otonomi', list(agents.AUTONOMY.items()), value['autonomy']) +
                  c.inp('Günlük model çağrısı sınırı', 'llm', value['llm_daily_calls'], 'number') +
                  c.inp('Günlük bütçe (TL, 0 = yalnız genel limit)', 'butce', f"{value['budget_daily_minor'] / 100:.2f}".replace('.', ','),
                        required=False) + f'<fieldset><legend>İzinli araçlar</legend>{tool_boxes}</fieldset>')
        rows = (('Uzmanlık', spec['expertise']), ('Görev ve sorumluluklar', '; '.join(spec['duties'])),
                ('Veri erişimi', '; '.join(spec['data'])), ('Otonom çalışma sınırı', spec['autonomy']),
                ('Günlük çalışma planı', plan), ('Raporlama', spec['reporting']),
                ('Başarı kriterleri', '; '.join(spec['success'])), ('Kurucu onayı gerektiren', '; '.join(spec['approval']) or '—'))
        table = '<dl class="nexus-matrix">' + ''.join(f'<dt>{c.e(k)}</dt><dd>{c.e(v)}</dd>' for k, v in rows) + '</dl>'
        blocks.append(f'<section class="card" id="{agent}"><h2>{c.e(spec["name"])} · {c.e(spec["title"])}</h2>{table}'
                      + _post(c, actor, '/nexus/islem/ajan', f'<div class="fields">{fields}</div>', 'Yetkileri kaydet') + '</section>')
    return '<p>Her ajanın görev tanımı ve yetkileri. Değişiklikler denetim kaydına yazılır.</p>' + ''.join(blocks)


def calls_screen(h, c, db, actor, query):
    config = store.settings(db)
    preflight = config.get('telephony_preflight') or {}
    blocked = telephony.channel_open(db, config)
    checks = ''.join(f'<li>{"✅" if ch["ok"] else "❌"} {c.e(ch["name"])}</li>' for ch in preflight.get('checks', []))
    provider_form = _post(c, actor, '/nexus/islem/telefon', c.hidden('islem', 'saglayici') +
                          c.select('Telefon sağlayıcısı', 'saglayici', list(telephony.PROVIDERS.items()), config['telephony_provider']),
                          'Sağlayıcıyı kaydet')
    phone_card = c.card('Telefon kanalı', '<div class="nexus-phone">' + (
        f'<p>Durum: <strong>{"açık" if not blocked else "kapalı — " + c.e(blocked)}</strong> · Numara: '
        f'{c.e(config["phone_number_label"] or "tanımlı değil")} · Arama politikası: {"onaylı" if config["call_policy_approved"] else "onaysız"}</p>'
        + provider_form
        + _post(c, actor, '/nexus/islem/telefon', c.hidden('islem', 'on_denetim'), 'KAAN telefon ön denetimini çalıştır')
        + (f'<details><summary>Son ön denetim: {"GEÇTİ" if preflight.get("passed") else "BAŞARISIZ"} · {_ago(preflight.get("at"))}</summary><ul>{checks}</ul></details>' if preflight else '')
        + _post(c, actor, '/nexus/islem/telefon', c.hidden('islem', 'kanal_kapat' if config['telephony_enabled'] else 'kanal_ac'),
                'Telefon kanalını kapat' if config['telephony_enabled'] else 'Telefon kanalını aç (ön denetim gerekli)')
        + _post(c, actor, '/nexus/islem/telefon', c.hidden('islem', 'politika') +
                f'<label><input type="checkbox" name="onay" value="1"{" checked" if config["call_policy_approved"] else ""}> '
                'Müşteri arama politikasını onaylıyorum: yalnız A kategorisi, kurumsal sabit hat, İYS kontrolü yapılmış, ret '
                'listesinde olmayan ve tek tek onayladığım firmalar; hafta içi çalışma saatleri; yapay zekâ kimliği açıklanır.</label>',
                'Politikayı kaydet')
        + _post(c, actor, '/nexus/islem/telefon', c.hidden('islem', 'kurucu') +
                c.inp('Kurucu telefonu (yalnız kimlik eşleşmesi için)', 'telefon', config['founder_phone'], 'tel', False) +
                c.inp('Yeni kurucu PIN (6–12 rakam; boş = değiştirme)', 'pin', '', 'password', False) +
                c.inp("ERNASA numarası (0850/0216, gösterim)", 'numara', config['phone_number_label'], 'text', False) +
                f'<label><input type="checkbox" name="brifing_telefon" value="1"{" checked" if config["brief_by_phone"] else ""}> '
                'Sabah brifingini telefonla sun</label>', 'Kurucu ayarlarını kaydet')
        + _post(c, actor, '/nexus/islem/telefon', c.hidden('islem', 'beni_ara'), 'LARA beni arasın')) + '</div>')
    calls = db.execute('SELECT c.*, l.legal_name FROM nexus_calls c LEFT JOIN nexus_leads l ON l.id=c.lead_id '
                       'ORDER BY c.started_at DESC LIMIT 200').fetchall()

    def call_row(r):
        estimated = ' (tahmini' + (', deftere işlenmedi)' if r['provider'] == 'simulation' else ')') if int(r['cost_estimated']) else ''
        return (c.e(_ago(r['started_at'])), c.e({'gelen': 'Gelen', 'giden': 'Giden', 'tarayici': 'Tarayıcı'}[r['direction']]),
                c.e(r['party']), c.e(r['legal_name'] or r['number_masked'] or '—'), c.e(r['provider']),
                c.e(CALL_STATUS.get(r['status'], r['status'])), f"{int(r['seconds']) // 60}:{int(r['seconds']) % 60:02d}",
                c.e(store.money(r['cost_try_minor']) + estimated), c.e(r['outcome'] or '—'), c.e(r['summary'][:200] or '—'))
    real = [r for r in calls if r['provider'] != 'simulation']
    simulated = [r for r in calls if r['provider'] == 'simulation']
    headers = ('Başlangıç', 'Yön', 'Taraf', 'Firma/Numara', 'Sağlayıcı', 'Durum', 'Süre', 'Maliyet', 'Sonuç', 'Özet')
    totals = db.execute("SELECT COUNT(*) AS n, COALESCE(SUM(seconds),0) AS s, COALESCE(SUM(cost_try_minor),0) AS m FROM nexus_calls "
                        "WHERE provider!='simulation'").fetchone()
    call_cards = (c.card(f'Gerçek görüşmeler (telefon ve tarayıcı) · toplam {totals["n"]} · {int(totals["s"]) // 60} dk · '
                         f'{store.money(totals["m"])}', c.table(headers, [call_row(r) for r in real]))
                  + c.card(f'Benzetim görüşmeleri · {len(simulated)} (gerçek arama yapılmadı; maliyetler harcama limitine sayılmaz)',
                           c.table(headers, [call_row(r) for r in simulated])))
    sim = ''
    if query.get('benzetim'):
        call = db.execute('SELECT * FROM nexus_calls WHERE id=?', (query['benzetim'],)).fetchone()
        if call and call['provider'] == 'simulation':
            turns = db.execute('SELECT role,content FROM nexus_turns WHERE session_id=? ORDER BY seq', (call['session_id'],)).fetchall()
            sess = lara.session(db, call['session_id'])
            log = f'<li><strong>LARA:</strong> {c.e(lara.opener(db, sess))}</li>' + ''.join(
                f'<li><strong>{"Müşteri" if t["role"] == "user" else "LARA"}:</strong> {c.e(t["content"])}</li>' for t in turns)
            sim = c.card('Benzetim araması (gerçek arama yapılmadı)', f'<ol class="nexus-log" id="benzetim">{log}</ol>' + (
                '' if call['ended_at'] else
                _post(c, actor, '/nexus/islem/benzetim', c.hidden('id', call['id']) + c.inp('Müşteri olarak söyleyin', 'metin'), 'Gönder')
                + _post(c, actor, '/nexus/islem/benzetim', c.hidden('id', call['id']) + c.hidden('islem', 'bitir') +
                        c.inp('Süre (sn)', 'saniye', '90', 'number'), 'Görüşmeyi bitir')))
    lead_rows = []
    for lead in db.execute('SELECT * FROM nexus_leads ORDER BY CASE call_status WHEN \'onay_bekliyor\' THEN 0 WHEN \'onayli\' THEN 1 ELSE 2 END, '
                           'score DESC LIMIT 200').fetchall():
        why = leads.call_block_reason(db, lead, config, for_queue=True)
        acts = ''
        if not int(lead['iys_checked']):
            acts += _post(c, actor, '/nexus/islem/aday', c.hidden('id', lead['id']) + c.hidden('islem', 'iys'), 'İYS kontrol edildi')
        if lead['call_status'] in ('yeni', 'uygun_degil', 'onay_bekliyor') and not why:
            acts += _post(c, actor, '/nexus/islem/aday', c.hidden('id', lead['id']) + c.hidden('islem', 'onayla'), 'Aramaya onayla')
        if config['telephony_provider'] == 'simulation' and lead['call_status'] == 'onayli':
            acts += _post(c, actor, '/nexus/islem/aday', c.hidden('id', lead['id']) + c.hidden('islem', 'benzetim'), 'Benzetim araması')
        acts += _post(c, actor, '/nexus/islem/aday', c.hidden('id', lead['id']) + c.hidden('islem', 'firsat') +
                      f'<input name="firsat" value="{c.e(lead["opportunity_id"])}" placeholder="Sales Hub fırsat no" aria-label="Sales Hub fırsat no">',
                      'Bağla')
        if lead['call_status'] != 'ret':
            acts += _post(c, actor, '/nexus/islem/aday', c.hidden('id', lead['id']) + c.hidden('islem', 'ret'), 'Ret listesine al', 'danger')
        lead_rows.append((c.e(lead['legal_name']), c.e(f"{lead['sector']} · {lead['city']}"), c.e(lead['category']), c.e(lead['score']),
                          c.e(store.mask_phone(lead['phone']) or 'yok'), c.e(lead['call_status']), c.e(why or 'uygun'), acts))
    suppressions = db.execute('SELECT COUNT(*) FROM nexus_suppressions').fetchone()[0]
    importer = c.form('/nexus/islem/ice-aktar', actor, '<label>NOVA veri havuzu JSON (nova-veri-havuzu-YYYYAAGG.json içeriği)'
                      '<textarea name="veri" rows="6" required></textarea></label>', 'İçe aktar')
    return (phone_card + sim
            + call_cards
            + c.card('NOVA → LARA müşteri adayları', importer + f'<p class="nexus-meta">Ret listesinde {suppressions} kayıt (silinemez). '
                     'Arama koşulu: A kategorisi + kurumsal sabit hat + İYS kontrolü + ret listesinde değil + kurucu onayı.</p>'
                     + c.table(('Firma', 'Sektör/İl', 'Kat.', 'Puan', 'Telefon', 'Durum', 'Uygunluk', 'İşlem'), lead_rows)))


def cost_screen(h, c, db, actor, query):
    config = store.settings(db)
    rows = []
    for agent in agents.ORDER:
        value = agents.agent_settings(db, agent)
        rows.append((c.e(agents.name(agent)), c.e(store.llm_calls_today(db, agent)), c.e(value['llm_daily_calls']),
                     c.e(store.money(store.spent(db, agent=agent))), c.e(store.money(store.spent(db, agent=agent, period='month'))),
                     c.e(store.money(value['budget_daily_minor']) if value['budget_daily_minor'] else '—')))
    by_kind = db.execute('SELECT kind, provider, COUNT(*) AS n, COALESCE(SUM(try_minor),0) AS m, COALESCE(SUM(usd_micros),0) AS u, '
                         'MAX(estimated) AS e FROM nexus_costs WHERE month=? GROUP BY kind, provider', (store.month(),)).fetchall()
    kind_rows = [(c.e(r['kind']), c.e(r['provider']), c.e(r['n']), c.e(store.money(r['m'])), c.e(f"{int(r['u']) / 1e6:.4f} $"),
                  'evet' if int(r['e']) else 'hayır') for r in by_kind]
    limits = c.form('/nexus/islem/maliyet', actor,
                    c.inp('Günlük toplam limit (TL)', 'gunluk', f"{int(config['daily_limit_try_minor']) / 100:.2f}".replace('.', ',')) +
                    c.inp('Aylık toplam limit (TL)', 'aylik', f"{int(config['monthly_limit_try_minor']) / 100:.2f}".replace('.', ',')) +
                    c.inp('USD/TRY kuru', 'kur', config['usd_try']) +
                    c.inp('SIP dakika ücreti (TL)', 'sip', f"{int(config['sip_try_per_minute_minor']) / 100:.2f}".replace('.', ',')) +
                    c.inp('Günlük en çok müşteri araması', 'gunluk_arama', config['max_calls_per_day'], 'number') +
                    c.inp('Arama başına en çok dakika', 'arama_dakika', config['max_call_minutes'], 'number') +
                    f'<label><input type="checkbox" name="ucretsiz" value="1"{" checked" if config["allow_free_tier_internal"] else ""}> '
                    'Kurucu sohbeti ve ajan raporlarında ücretsiz katman modelini kullan (kişisel veri gönderilmez)</label>' +
                    f'<label><input type="checkbox" name="realtime" value="1"{" checked" if config["realtime_approved"] else ""}> '
                    'Ücretli OpenAI Realtime sesini onaylıyorum (bütçe limitleri içinde)</label>', 'Limitleri kaydet')
    import ai_providers
    try:
        ai_config = ai_providers.settings()
        chain = ' → '.join(f"{e['provider']}/{e['model']}" for e in ai_providers._chain('dialog', ai_config))
        last = {r['provider']: r for r in ai_providers.last_tests()}
    except Exception as exc:
        chain, last = f'okunamadı ({type(exc).__name__})', {}
    key_rows = [(c.e(meta['label']), c.e(meta['env']), 'tanımlı' if ai_providers.key_configured(p) else 'yok',
                 'ücretli' if meta['paid'] else 'ücretsiz katman',
                 c.e(f"{last[p]['status']} · {last[p]['created_at'][:16]}" if p in last else 'test yok'))
                for p, meta in ai_providers.PROVIDERS.items()]
    tests = db.execute("SELECT agent,title,body,level,stamp FROM nexus_reports WHERE kind='gercek_test' ORDER BY stamp DESC LIMIT 6").fetchall()
    test_rows = [(c.e(_ago(t['stamp'])), c.e(t['title']), f'<span class="status {LEVEL[t["level"]]}">{c.e(t["level"])}</span>',
                  c.e(t['body'][:400])) for t in tests]
    models = c.card('Bulut modeller (Ollama/yerel model kullanılmaz)', (
        f'<div id="modeller"><p>Sohbet zinciri: <strong>{c.e(chain)}</strong>. Kurucu sohbetinde ücretsiz katman: '
        f'{"açık" if config["allow_free_tier_internal"] else "kapalı"}. Müşteri görüşmelerinde ücretsiz katmana kişisel veri gönderilmez.</p>'
        + c.table(('Sağlayıcı', 'Ortam değişkeni', 'Anahtar', 'Tür', 'Son bağlantı testi'), key_rows)
        + '<div class="nexus-actions">'
        + _post(c, actor, '/nexus/islem/ai', c.hidden('islem', 'baglanti'), 'Gemini ve Groq bağlantısını test et (gerçek istek)')
        + _post(c, actor, '/nexus/islem/ai', c.hidden('islem', 'lara_test'), 'LARA\'yı gerçek modelle sına')
        + '</div><h3>Gerçek test sonuçları</h3>' + c.table(('Zaman', 'Test', 'Sonuç', 'Ayrıntı'), test_rows) + '</div>'))
    return models + (c.card(f'Bugün {store.money(store.spent(db))} / {store.money(config["daily_limit_try_minor"])} · Bu ay '
                   f'{store.money(store.spent(db, period="month"))} / {store.money(config["monthly_limit_try_minor"])}',
                   c.table(('Ajan', 'Bugünkü model çağrısı', 'Sınır', 'Bugün', 'Bu ay', 'Günlük bütçe'), rows))
            + c.card('Bu ay sağlayıcı bazında', c.table(('Tür', 'Sağlayıcı', 'Adet', 'TL', 'USD', 'Tahmini'), kind_rows))
            + c.card('Harcama limitleri ve oranlar', limits))


def reports_screen(h, c, db, actor, query):
    agent = query.get('ajan', '')
    sql, params = 'SELECT * FROM nexus_reports', []
    if agent in agents.AGENTS:
        sql += ' WHERE agent=?'
        params.append(agent)
    rows = db.execute(sql + ' ORDER BY stamp DESC LIMIT 60', params).fetchall()
    filters = ' · '.join(f'<a href="/nexus/raporlar?ajan={a}">{c.e(agents.name(a))}</a>' for a in agents.ORDER)
    items = ''.join(f'<article class="nexus-report-item"><h3><span class="status {LEVEL[r["level"]]}">{c.e(r["level"])}</span> {_source(c, r["kind"])} '
                    f'{c.e(agents.name(r["agent"]))} · {c.e(r["title"])} <small>{_ago(r["stamp"])}</small></h3>'
                    f'<p>{c.e(r["body"]).replace(chr(10), "<br>")}</p></article>' for r in rows) or '<p>Rapor yok.</p>'
    return c.card('Raporlar', f'<p>Süz: <a href="/nexus/raporlar">Tümü</a> · {filters}</p>{items}')


SCREENS = {'/nexus': overview, '/nexus/lara': lara_screen, '/nexus/gorevler': tasks_screen, '/nexus/matris': matrix_screen,
           '/nexus/aramalar': calls_screen, '/nexus/maliyet': cost_screen, '/nexus/raporlar': reports_screen}
