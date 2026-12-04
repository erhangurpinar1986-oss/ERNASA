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

from . import agents, labels, lara, leads, llm, runtime, store, telephony, tools

ROOT = Path(__file__).resolve().parent
PAGES = {'/nexus': 'Genel bakış', '/nexus/canli': 'Canlı görev akışı', '/nexus/lara': 'LARA ile Konuş', '/nexus/gorevler': 'Görevler ve onaylar',
         '/nexus/matris': 'Görev ve yetki matrisi', '/nexus/aramalar': 'Aramalar ve müşteri adayları',
         '/nexus/maliyet': 'Modeller, maliyet ve limitler', '/nexus/raporlar': 'Raporlar'}
ASSETS = {'/nexus/nexus.js': ('nexus.js', 'application/javascript; charset=utf-8'),
          '/nexus/nexus-live.js': ('nexus-live.js', 'application/javascript; charset=utf-8'),
          '/nexus/nexus.css': ('nexus.css', 'text/css; charset=utf-8')}
HOOKS = ('/nexus/hook/vapi', '/nexus/hook/bridge', '/nexus/hook/tick')
CSP = ("default-src 'none'; style-src 'self'; img-src 'self' data:; script-src 'self'; form-action 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; connect-src 'self' https://api.openai.com; media-src 'self' blob:")
LEVEL = {'bilgi': 'status-approved', 'uyari': 'status-pending', 'kritik': 'status-rejected'}
TASK_STATUS = labels.TASK_STATUS
CALL_STATUS = labels.CALL_STATUS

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
        if path == '/nexus/api/akis':
            query = {k: v[-1] for k, v in parse_qs(urlsplit(h.path).query, max_num_fields=4).items()}
            since = int(query['son']) if str(query.get('son', '')).isdigit() else store.epoch() - 7200
            return _json(h, 200, live_snapshot(db, since))
        if path == '/nexus/api/durum':
            config = store.settings(db)
            return _json(h, 200, {'calisiyor': config['running'], 'acil': config['emergency_stop'],
                                  'zamanlayici': scheduler_health(db, config)['state'], **model_status(db)})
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
    if path == '/nexus/api/lara/istemci-hatasi':
        source = re.sub(r'[^a-z\-]', '', str(data.get('kaynak', '')))[:30]
        code = re.sub(r'[^\w\-.]', '', str(data.get('kod', '')))[:60]
        status = int(data.get('durum') or 0) if str(data.get('durum', '')).isdigit() else 0
        message = re.sub(r'(sk-|Bearer\s+)[A-Za-z0-9_\-]{6,}', r'\1***', str(data.get('ileti', '')))[:300]
        print(f'NEXUS_CLIENT_ERROR source={source} status={status} code={code} message={message!r}', flush=True)
        runtime._persist(db, 'lara', None, tools.result(
            'Sağlayıcı bağlantı hatası (kurucu tarayıcısı)', f'{source}: HTTP {status} · {code or "kod yok"} · {message or "ileti yok"}.',
            'kritik', {'source': source, 'status': status, 'code': code}, kind='gercek_test'))
        return _json(h, 200, {'kaydedildi': True})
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
        # Ücretli süre: yalnız OpenAI ses kanalının gerçekten açık kaldığı süre (tarayıcı bildirir). Bağlantı reddedildiyse
        # (ör. 429 kredi yok) ya da görüşme ücretsiz tarayıcı motoruyla sürdüyse maliyet yazılmaz.
        connected = max(0, min(int(data.get('bagli_saniye') or 0), seconds))
        call = db.execute('SELECT * FROM nexus_calls WHERE session_id=?', (session_id,)).fetchone()
        if call and not call['ended_at']:
            if call['provider'] == 'realtime' and connected:
                usd = store.Decimal('0.30') * max(1, -(-connected // 60))  # gpt-realtime-mini ses dakikası üst tahmini
                store.record_cost(db, 'lara', 'realtime', 'openai', store.settings(db)['realtime_model'], usd,
                                  units=f'{connected} sn bağlı (tahmin)', estimated=True, ref=call['id'])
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
            typed = re.sub(r'\s+', ' ', str(data.get('onay', ''))).strip().replace('i', 'İ').replace('ı', 'I').upper()
            if typed not in ('ACİL DURDURMAYI KALDIR', 'ACIL DURDURMAYI KALDIR'):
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
            for r in results:  # Render kayıtlarından teşhis için (anahtar veya içerik yazılmaz)
                print(f"NEXUS_AI_TEST provider={r['provider']} model={r['model']} ok={r['ok']} detail={r['detail']}", flush=True)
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
        if not _flag(data, 'kilit'):
            typed = re.sub(r'\s+', ' ', str(data.get('kilit_onay', ''))).strip().replace('i', 'İ').replace('ı', 'I').upper()
            if typed not in ('ÜCRETLİ KULLANIMI AÇ', 'UCRETLI KULLANIMI AC'):
                raise ValueError('Ücretli kullanım kilidini kaldırmak için onay metni "ÜCRETLİ KULLANIMI AÇ" yazılmalı.')
        store.save_setting(db, 'paid_lock', _flag(data, 'kilit'), who)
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


WINDOW = {'daily': 26 * 3600, 'weekly': 8 * 86400}
WORK = {'aktif': ('Aktif · görev yürütüyor', 'status-approved'), 'calisiyor': ('Çalışıyor', 'status-new'),
        'bekliyor': ('Bekliyor', 'status-pending'), 'duraklatildi': ('Duraklatıldı', 'status-submitted'),
        'hata': ('Hata', 'status-rejected')}


def scheduler_health(db, config):
    """Otomatik döngü gerçekten çalışıyor mu? (Bu sunucudaki iş parçacığı + veritabanındaki ortak kalp atışı.)"""
    beat = config.get('scheduler_heartbeat') or {}
    age = store.epoch() - int(beat.get('at', 0)) if beat.get('at') else None
    local = runtime.scheduler_state()
    alive = age is not None and age <= 300
    if config['emergency_stop']:
        state, text = 'durdu', 'Acil durdurma açık; hiçbir ajan çalışmaz.'
    elif not alive:
        state, text = 'kapali', ('Otomatik döngü çalışmıyor: bu sunucuda döngü başlamadı (Render ortamında ERNASA_NEXUS_SCHEDULER=0 '
                                 'olmamalı; servis yeniden başlatılmalı).' if not local['alive'] else
                                 'Döngü bu sunucuda başladı; ilk kalp atışı bekleniyor (en geç 1 dakika).')
    elif not config['running']:
        state, text = 'duraklatildi', 'Döngü çalışıyor ama sistem duraklatıldı; ajanlar düzenli görev yürütmez. "Sistemi başlat" ile açılır.'
    else:
        state, text = 'calisiyor', 'Otomatik döngü çalışıyor; ajanlar planlı saatlerinde görevlerini yürütüyor.'
    return {'state': state, 'text': text, 'age': age, 'beat': beat, 'local': local}


def agent_state(db, agent, config, health):
    value = agents.agent_settings(db, agent)
    spec = agents.AGENTS[agent]
    enabled = 'Durduruldu' if value['killed'] else 'Etkin' if value['active'] else 'Pasif'
    running = db.execute("SELECT COUNT(*) FROM nexus_tasks WHERE agent=? AND status='calisiyor'", (agent,)).fetchone()[0]
    pending = db.execute("SELECT COUNT(*) FROM nexus_tasks WHERE agent=? AND status='bekliyor'", (agent,)).fetchone()[0]
    last = db.execute("SELECT title,status,error,result,updated_at FROM nexus_tasks WHERE agent=? AND status IN ('tamamlandi','basarisiz') "
                      'ORDER BY updated_at DESC LIMIT 1', (agent,)).fetchone()
    last_routine = db.execute("SELECT updated_at FROM nexus_tasks WHERE agent=? AND kind='rutin' AND status='tamamlandi' "
                              'ORDER BY updated_at DESC LIMIT 1', (agent,)).fetchone()
    window = min(WINDOW.get(r['cadence'], int(r.get('every', 60)) * 180) for r in spec['routines'])
    recent = bool(last_routine and store.epoch() - int(last_routine['updated_at']) <= window)
    if running:
        work, why = 'calisiyor', f'{running} görev şu anda çalışıyor.'
    elif last and last['status'] == 'basarisiz':
        work, why = 'hata', 'Son görev başarısız: ' + (last['error'] or 'neden kaydedilmedi')[:180]
    elif enabled != 'Etkin':
        work, why = 'duraklatildi', 'Ajan ' + enabled.lower() + '.'
    elif health['state'] != 'calisiyor':
        work, why = 'duraklatildi', {'kapali': 'Otomatik döngü çalışmıyor (sistem durumu bölümüne bakın).',
                                     'duraklatildi': 'Sistem duraklatıldı; planlı görevler çalışmaz.',
                                     'durdu': 'Acil durdurma açık.'}.get(health['state'], health['text'])
    elif recent:
        work, why = 'aktif', 'Planlı görevini zamanında yürüttü.'
    else:
        work, why = 'bekliyor', (f'{pending} görev sırada.' if pending else 'Henüz planlı çalışma zamanı gelmedi.')
    local = store.local_now()
    upcoming = min(((agents.next_run(r, local), r) for r in spec['routines']), key=lambda x: x[0])
    return {'enabled': enabled, 'work': work, 'why': why, 'pending': pending, 'last': last, 'next': upcoming,
            'settings': value, 'tasks_today': db.execute(
                "SELECT COUNT(*) FROM nexus_tasks WHERE agent=? AND status IN ('tamamlandi','basarisiz') AND updated_at>=?",
                (agent, int(local.replace(hour=0, minute=0, second=0).timestamp()))).fetchone()[0]}


def provider_diagnostics():
    """Her sağlayıcının neden kullanılabildiği/kullanılamadığı: anahtar, uygunluk gerekçesi, bugünkü istek ve son hata.
    Kaynak: ai_providers kullanım defteri (aday metni ve anahtar değeri içermez)."""
    import ai_providers
    from contextlib import closing as _closing
    from database import get_connection
    config = ai_providers.settings()
    models = {e['provider']: e['model'] for e in ai_providers._chain('dialog', config)}
    out = []
    usage = {}
    keys = llm.key_report()
    try:
        ai_providers._ensure()
        with _closing(get_connection()) as hr:
            cur = hr.cursor()
            cur.execute("SELECT provider,status,COUNT(*) AS n FROM ernasa_ai_usage WHERE day=? GROUP BY provider,status",
                        (ai_providers._day(),))
            for row in cur.fetchall():
                usage.setdefault(row['provider'], {})[row['status']] = int(row['n'])
            cur.execute("SELECT provider,status,error,created_at,purpose FROM ernasa_ai_usage u WHERE status!='ok' AND created_at="
                        "(SELECT MAX(created_at) FROM ernasa_ai_usage v WHERE v.provider=u.provider AND v.status!='ok')")
            last_error = {r['provider']: dict(r) for r in cur.fetchall()}
    except Exception:
        last_error = {}
    for provider, meta in ai_providers.PROVIDERS.items():
        model = models.get(provider) or ai_providers.DIALOG_MODELS[provider][0]
        why = ai_providers.eligibility(provider, model, 'synthetic', config)
        counts = usage.get(provider, {})
        err = last_error.get(provider)
        env = keys.get(provider, {})
        if not ai_providers.key_configured(provider) and env:
            why = (why or '') + ' — ' + env['durum'] + (f"; benzer adlı değişken: {', '.join(env['benzer'])}" if env['benzer'] else '')
        out.append({'provider': provider, 'label': f"{meta['label']} · {meta['env']}", 'model': model, 'key': ai_providers.key_configured(provider),
                    'ready': why is None, 'why': why or 'Kullanılabilir', 'paid': meta['paid'],
                    'today': f"{sum(counts.values())} istek · {counts.get('ok', 0)} başarılı · {counts.get('error', 0)} hata · "
                             f"{counts.get('quota', 0)} kota",
                    'last_error': (f"{err['created_at'][:16].replace('T', ' ')} · {err['status']} · {err['error'] or '—'} · "
                                   f"{err['purpose']}") if err else '—'})
    return out


def _clock(stamp):
    return store.local_now().fromtimestamp(int(stamp), store.ISTANBUL).strftime('%d.%m %H.%M.%S')


def live_snapshot(db, since):
    """Canlı görev akışı: yalnız veritabanındaki gerçek görev, rapor, ileti ve onay kayıtları (benzetim/animasyon yok)."""
    config = store.settings(db)
    health = scheduler_health(db, config)
    since = max(int(since), store.epoch() - 6 * 3600)
    now = store.epoch()
    local = store.local_now()
    agent_rows = []
    for agent in agents.ORDER:
        st = agent_state(db, agent, config, health)
        running = db.execute("SELECT title,updated_at FROM nexus_tasks WHERE agent=? AND status='calisiyor' ORDER BY updated_at LIMIT 1",
                             (agent,)).fetchone()
        last = st['last']
        next_at, next_routine = st['next']
        agent_rows.append({
            'ajan': agents.name(agent), 'kod': agent, 'durum': WORK[st['work']][0], 'durum_kod': st['work'], 'neden': st['why'],
            'simdi': (f"{running['title']} ({now - int(running['updated_at'])} sn)" if running else 'Boşta'),
            'son': (f"{_clock(last['updated_at'])} · {last['title']} · {'tamamlandı' if last['status'] == 'tamamlandi' else 'başarısız'}"
                    if last else 'Henüz çalışmadı'),
            'hata': (last['error'] if last and last['status'] == 'basarisiz' else ''),
            'sonraki': f"{next_at.strftime('%d.%m %H.%M')} · {labels.routine(next_routine['id'])}",
            'bekleyen': st['pending']})
    events = []
    for t in db.execute('SELECT id,agent,kind,title,status,created_by,error,result,updated_at,created_at FROM nexus_tasks '
                        'WHERE updated_at>? ORDER BY updated_at DESC LIMIT 120', (since,)).fetchall():
        who = labels.actor(t['created_by'])
        delegated = t['created_by'] in agents.AGENTS
        text = {'tamamlandi': 'Görev tamamlandı', 'basarisiz': 'Görev başarısız', 'calisiyor': 'Görev çalışıyor',
                'bekliyor': 'Görev aktarıldı' if delegated else 'Görev kuyruğa alındı', 'iptal': 'Görev iptal edildi',
                'onay_bekliyor': 'Görev onay bekliyor'}[t['status']]
        detail = t['error'] if t['status'] == 'basarisiz' else (t['result'] or '')[:220] if t['status'] == 'tamamlandi' else ''
        events.append({'id': f"t:{t['id']}:{t['status']}", 'zaman': int(t['updated_at']), 'saat': _clock(t['updated_at']),
                       'tur': 'aktarim' if delegated and t['status'] == 'bekliyor' else t['status'],
                       'ajan': agents.name(t['agent']),
                       'metin': f"{text}: {t['title']}" + (f" ({who} → {agents.name(t['agent'])})" if delegated else f" · {who}"),
                       'ayrinti': detail, 'seviye': 'kritik' if t['status'] == 'basarisiz' else 'bilgi'})
    for r in db.execute('SELECT id,agent,title,level,kind,body,stamp FROM nexus_reports WHERE stamp>? ORDER BY stamp DESC LIMIT 80',
                        (since,)).fetchall():
        events.append({'id': f"r:{r['id']}", 'zaman': int(r['stamp']), 'saat': _clock(r['stamp']), 'tur': 'rapor',
                       'ajan': agents.name(r['agent']), 'metin': f"Rapor üretildi: {r['title']} ({labels.LEVEL[r['level']]}"
                       + (f", {labels.REPORT_KIND[r['kind']]}" if r['kind'] in ('benzetim', 'gercek_test') else '') + ')',
                       'ayrinti': r['body'].splitlines()[0][:220], 'seviye': r['level']})
    for m in db.execute('SELECT id,sender,recipient,body,stamp FROM nexus_messages WHERE stamp>? ORDER BY stamp DESC LIMIT 60',
                        (since,)).fetchall():
        events.append({'id': f"m:{m['id']}", 'zaman': int(m['stamp']), 'saat': _clock(m['stamp']),
                       'tur': 'aktarim' if m['body'].startswith('Görev devredildi') else 'ileti',
                       'ajan': labels.actor(m['sender']), 'metin': f"{labels.actor(m['sender'])} → {labels.actor(m['recipient'])}",
                       'ayrinti': m['body'][:220], 'seviye': 'bilgi'})
    for a in db.execute('SELECT id,agent,action,summary,status,created_at,decided_at FROM nexus_approvals WHERE created_at>? OR '
                        'decided_at>? ORDER BY created_at DESC LIMIT 40', (since, since)).fetchall():
        stamp = int(a['decided_at'] or a['created_at'])
        events.append({'id': f"a:{a['id']}:{a['status']}", 'zaman': stamp, 'saat': _clock(stamp), 'tur': 'onay',
                       'ajan': agents.name(a['agent']),
                       'metin': f"Onay {'istendi' if a['status'] == 'bekliyor' else labels.APPROVAL_STATUS.get(a['status'], a['status']).lower()}: "
                                f"{labels.get(labels.APPROVAL, a['action'])}", 'ayrinti': a['summary'][:220], 'seviye': 'uyari'})
    events.sort(key=lambda e: e['zaman'], reverse=True)
    beat = health['beat']
    return {'simdi': now, 'saat': _clock(now), 'dongu': {'durum': health['state'], 'aciklama': health['text'],
                                                         'son': _clock(beat['at']) if beat.get('at') else 'hiç çalışmadı',
                                                         'son_calisan': int(beat.get('executed', 0)) if beat else 0},
            'ajanlar': agent_rows, 'olaylar': events[:150]}


def live_screen(h, c, db, actor, query):
    snap = live_snapshot(db, store.epoch() - 7200)
    rows = ''.join(f'<tr data-agent="{c.e(a["kod"])}"><td data-label="Ajan"><strong>{c.e(a["ajan"])}</strong></td>'
                   f'<td data-label="Durum"><span class="status nexus-w-{c.e(a["durum_kod"])}">{c.e(a["durum"])}</span></td>'
                   f'<td data-label="Şu anda">{c.e(a["simdi"])}</td><td data-label="Son görev">{c.e(a["son"])}'
                   + (f'<br><small class="nexus-err">{c.e(a["hata"])}</small>' if a['hata'] else '') +
                   f'</td><td data-label="Sırada">{a["bekleyen"]}</td><td data-label="Sonraki çalışma">{c.e(a["sonraki"])}</td></tr>'
                   for a in snap['ajanlar'])
    events = ''.join(f'<li class="nexus-ev nexus-ev-{c.e(e["tur"])}" data-id="{c.e(e["id"])}"><time>{c.e(e["saat"])}</time> '
                     f'<strong>{c.e(e["ajan"])}</strong> {c.e(e["metin"])}'
                     + (f'<br><span>{c.e(e["ayrinti"])}</span>' if e['ayrinti'] else '') + '</li>' for e in snap['olaylar'])
    return (f'<section class="card" id="nexus-live" data-since="{snap["simdi"]}" data-prefix="{c.e(h.server.public_prefix)}">'
            f'<h2>Ajanlar şu anda ne yapıyor?</h2><p class="nexus-meta" id="live-loop">{c.e(snap["dongu"]["aciklama"])} '
            f'Son döngü: {c.e(snap["dongu"]["son"])}.</p>'
            '<p class="nexus-meta">Bu ekran yalnız veritabanındaki gerçek kayıtları gösterir ve 5 saniyede bir yenilenir. '
            f'Son güncelleme: <span id="live-time">{c.e(snap["saat"])}</span>.</p>'
            '<div class="overflow"><table><thead><tr><th>Ajan</th><th>Durum</th><th>Şu anda</th><th>Son görev</th><th>Sırada</th>'
            f'<th>Sonraki çalışma</th></tr></thead><tbody id="live-agents">{rows}</tbody></table></div></section>'
            '<section class="card"><h2>Canlı olay akışı (son 2 saat)</h2><p class="nexus-meta">Görev başlangıçları, tamamlananlar, '
            'başarısız görevlerin gerçek nedenleri, ajanlar arası aktarımlar, üretilen raporlar ve onaylar.</p>'
            f'<ol class="nexus-feed" id="live-feed" aria-live="polite">{events or "<li class=\"nexus-ev\">Son 2 saatte kayıt yok.</li>"}</ol></section>'
            '<script src="/nexus/nexus-live.js" defer></script>')


def model_status(db):
    """LARA'nın kullanabileceği bulut model zinciri (anahtar değerleri gösterilmez)."""
    if llm._backend['fn']:
        return {'model': True, 'zincir': ['Test arka ucu'], 'gercek': False, 'not': 'Benzetim: test model arka ucu etkin.'}
    import ai_providers
    try:
        config = ai_providers.settings()
        chain = []
        for entry in ai_providers._chain('dialog', config):
            why = ai_providers.eligibility(entry['provider'], entry['model'], 'synthetic', config)
            chain.append(f"{labels.get(labels.PROVIDER, entry['provider'])} ({entry['model']}): {'hazır' if why is None else why}")
    except Exception as exc:
        return {'model': False, 'zincir': [], 'gercek': True, 'not': f'Model ayarları okunamadı ({type(exc).__name__}).'}
    ready = llm.available(db, 'lara')
    return {'model': ready, 'zincir': chain, 'gercek': True,
            'not': 'Gerçek bulut model bağlantısı.' if ready else 'Uygun ücretsiz model yok; LARA yanıt veremez.'}


def voice_panel(h, c, db, actor, compact=False):
    """LARA sesli görüşme bileşeni (genel bakış üst bölümü ve LARA ekranı)."""
    config = store.settings(db)
    realtime = config['realtime_approved'] and len(os.getenv('OPENAI_API_KEY', '')) >= 20
    return (f'<section class="card nexus-voice{" compact" if compact else ""}" id="lara-voice" data-csrf="{c.e(actor["csrf"])}" '
            f'data-prefix="{c.e(h.server.public_prefix)}">'
            '<div class="nexus-voice-head"><div class="nexus-avatar lara" aria-hidden="true">L</div><div>'
            '<h2>LARA ile Konuş</h2><p class="nexus-meta">Görüşmeyi bir kez başlatın; siz bitirene kadar karşılıklı '
            'konuşursunuz. LARA konuşurken sözünü kesebilirsiniz.</p></div>'
            '<div class="nexus-voice-state" id="lara-state" role="status" data-state="hazir"><span class="dot"></span>'
            '<span class="text">Hazır</span></div></div>'
            '<p class="nexus-meta" id="lara-model">Model bağlantısı denetleniyor…</p>'
            '<div class="nexus-voice-controls">'
            '<button type="button" id="lara-start" class="primary">Görüşmeyi başlat</button>'
            '<button type="button" id="lara-stop" class="danger" disabled>Görüşmeyi sonlandır</button>'
            '<button type="button" id="lara-mic" disabled aria-pressed="false">Mikrofon: kapalı</button>'
            '<button type="button" id="lara-speaker" aria-pressed="true">Ses: açık</button>'
            + ('' if compact else '<button type="button" id="lara-check">Tarayıcı ses testi</button>') +
            '<label class="nexus-engine">Ses motoru<select id="lara-engine"><option value="browser">Tarayıcı (ücretsiz)</option>'
            f'<option value="realtime"{"" if realtime else " disabled"}>OpenAI Realtime (ücretli{"" if realtime else ", kapalı"})</option>'
            '</select></label></div>'
            f'<ol id="lara-log" class="nexus-log{" short" if compact else ""}" aria-live="polite"></ol>'
            '<form id="lara-text" class="nexus-text"><label class="sr-only" for="lara-input">LARA\'ya yazın</label>'
            '<input id="lara-input" autocomplete="off" maxlength="2000" placeholder="İsterseniz yazarak da konuşabilirsiniz" disabled>'
            '<button id="lara-send" disabled>Gönder</button></form>'
            '<audio id="lara-audio" autoplay></audio></section><script src="/nexus/nexus.js" defer></script>')


def overview(h, c, db, actor, query):
    config = store.settings(db)
    health = scheduler_health(db, config)
    beat = health['beat']
    system = ('<span class="status status-rejected">Acil durdurma</span>' if config['emergency_stop'] else
              '<span class="status status-approved">Sistem çalışıyor</span>' if config['running'] else
              '<span class="status status-pending">Sistem duraklatıldı</span>')
    loop_css = {'calisiyor': 'status-approved', 'duraklatildi': 'status-pending'}.get(health['state'], 'status-rejected')
    controls = (_post(c, actor, '/nexus/islem/sistem', c.hidden('islem', 'duraklat' if config['running'] else 'baslat'),
                      'Sistemi duraklat' if config['running'] else 'Sistemi başlat')
                + _post(c, actor, '/nexus/islem/sistem', c.hidden('islem', 'tick'), 'Döngüyü şimdi çalıştır')
                + (_post(c, actor, '/nexus/islem/sistem', c.hidden('islem', 'acil_kaldir') +
                         '<label>Onay metni<input name="onay" placeholder="ACİL DURDURMAYI KALDIR" required></label>',
                         'Acil durdurmayı kaldır') if config['emergency_stop'] else
                   _post(c, actor, '/nexus/islem/sistem', c.hidden('islem', 'acil_durdur'), 'Tüm sistemi acil durdur', 'danger')))
    failed_today = db.execute("SELECT COUNT(*) FROM nexus_tasks WHERE status='basarisiz' AND updated_at>=?",
                              (store.days_ago(1),)).fetchone()[0]
    done_today = db.execute("SELECT COUNT(*) FROM nexus_tasks WHERE status='tamamlandi' AND updated_at>=?",
                            (store.days_ago(1),)).fetchone()[0]
    stats = ''.join(f'<div><strong>{v}</strong><span>{k}</span></div>' for k, v in (
        ('Son 24 saatte tamamlanan görev', done_today), ('Son 24 saatte başarısız görev', failed_today),
        ('Onay bekleyen işlem', db.execute("SELECT COUNT(*) FROM nexus_approvals WHERE status='bekliyor'").fetchone()[0]),
        ('Bugünkü harcama', store.money_split(db))))
    head = ('<section class="card nexus-system"><div class="nexus-system-row"><div><h2>Sistem durumu</h2>'
            f'<p>{system} <span class="status {loop_css}">Otomatik döngü: {c.e({"calisiyor": "çalışıyor", "duraklatildi": "çalışıyor, sistem duraklatıldı", "kapali": "çalışmıyor", "durdu": "durdu"}[health["state"]])}</span></p>'
            f'<p class="nexus-meta">{c.e(health["text"])} Son döngü: {_ago(beat.get("at")) if beat.get("at") else "hiç çalışmadı"}'
            + (f' · son döngüde {int(beat.get("executed", 0))} görev çalıştı' if beat.get('at') else '') +
            f'</p></div><div class="nexus-actions">{controls}</div></div><div class="nexus-stats">{stats}</div></section>')
    cards = []
    for agent in agents.ORDER:
        spec = agents.AGENTS[agent]
        st = agent_state(db, agent, config, health)
        label, css = WORK[st['work']]
        enabled_css = {'Etkin': 'status-approved', 'Pasif': 'status-pending', 'Durduruldu': 'status-rejected'}[st['enabled']]
        report = db.execute('SELECT title,body,level,stamp,kind FROM nexus_reports WHERE agent=? ORDER BY stamp DESC LIMIT 1',
                            (agent,)).fetchone()
        last = st['last']
        last_text = (f'{_ago(last["updated_at"])} · {c.e(last["title"])} · '
                     f'{"başarılı" if last["status"] == "tamamlandi" else "başarısız"}' if last else 'Henüz çalışmadı')
        next_at, next_routine = st['next']
        result = (f'<span class="status {LEVEL[report["level"]]}">{c.e(labels.LEVEL[report["level"]])}</span>{_source(c, report["kind"])} '
                  f'{c.e(report["body"].splitlines()[0][:200])}' if report else 'Henüz rapor yok.')
        options = ''.join(f'<option value="{c.e(t)}">{c.e(labels.routine(t))}</option>' for t in spec['tools'] if t in tools.ROUTINES)
        run = _post(c, actor, '/nexus/islem/ajan', c.hidden('ajan', agent) + c.hidden('islem', 'calistir') +
                    f'<label class="sr-only" for="run-{agent}">Görev seçin</label><select id="run-{agent}" name="arac">{options}</select>',
                    'Şimdi çalıştır', 'nexus-run')
        kill = _post(c, actor, '/nexus/islem/ajan', c.hidden('ajan', agent) + c.hidden('islem', 'baslat' if st['settings']['killed'] else 'durdur'),
                     'Yeniden başlat' if st['settings']['killed'] else 'Acil durdur', '' if st['settings']['killed'] else 'danger')
        talk = ('<button type="button" class="primary nexus-talk" data-lara-start>LARA ile Konuş</button>' if agent == 'lara' else '')
        duties = ''.join(f'<li>{c.e(d)}</li>' for d in spec['duties'])
        plan = ''.join(f'<li>{c.e(labels.routine(r["id"]))}: {c.e(agents.schedule_text(r))}</li>' for r in spec['routines'])
        cards.append(
            f'<article class="card nexus-agent" id="{agent}" data-work="{st["work"]}">'
            f'<header><div class="nexus-avatar {agent}" aria-hidden="true">{c.e(spec["name"][0])}</div><div><h2>{c.e(spec["name"])}</h2>'
            f'<p class="nexus-title">{c.e(spec["title"])}</p></div></header>'
            f'<p class="nexus-badges"><span class="status {css}">{c.e(label)}</span> <span class="status {enabled_css}">{c.e(st["enabled"])}</span></p>'
            f'<p class="nexus-why">{c.e(st["why"])}</p>'
            f'<dl class="nexus-facts"><dt>Uzmanlık</dt><dd>{c.e(spec["expertise"])}</dd>'
            f'<dt>Son çalışma</dt><dd>{last_text}</dd>'
            f'<dt>Sonraki çalışma</dt><dd>{next_at.strftime("%d.%m.%Y %H.%M")} · {c.e(labels.routine(next_routine["id"]))}</dd>'
            f'<dt>Son sonuç</dt><dd>{result}</dd>'
            f'<dt>Bugün</dt><dd>{st["tasks_today"]} görev · {c.e(store.money_split(db, agent=agent))}</dd></dl>'
            f'<details><summary>Görev tanımı ve çalışma takvimi</summary><ul class="nexus-list">{duties}</ul>'
            f'<ul class="nexus-list nexus-plan">{plan}</ul></details>'
            f'<div class="nexus-card-actions">{talk}{run}{kill}</div></article>')
    messages = db.execute('SELECT sender,recipient,body,stamp FROM nexus_messages ORDER BY stamp DESC LIMIT 15').fetchall()
    feed = c.table(('Zaman', 'Kimden', 'Kime', 'İleti'), [(_ago(m['stamp']), c.e(labels.actor(m['sender'])),
                                                          c.e(labels.actor(m['recipient'])), c.e(m['body'][:200])) for m in messages])
    return (voice_panel(h, c, db, actor, compact=True) + head + f'<div class="nexus-grid">{"".join(cards)}</div>'
            + c.card('Ajanlar arası iletişim (son 15 ileti)', feed))


def lara_screen(h, c, db, actor, query):
    sessions = db.execute("SELECT s.id,s.created_at,c.seconds,c.provider FROM nexus_sessions s LEFT JOIN nexus_calls c ON c.session_id=s.id "
                          "WHERE s.channel='tarayici' AND s.party='kurucu' ORDER BY s.created_at DESC LIMIT 10").fetchall()
    history = []
    for row in sessions:
        turns = db.execute('SELECT role,content FROM nexus_turns WHERE session_id=? ORDER BY seq', (row['id'],)).fetchall()
        if not turns:
            continue
        lines = ''.join(f'<li class="{"user" if t["role"] == "user" else "lara"}"><strong>{"Siz" if t["role"] == "user" else "LARA"}:</strong> '
                        f'{c.e(t["content"])}</li>' for t in turns)
        seconds = int(row['seconds'] or 0)
        history.append(f'<details><summary>{_ago(row["created_at"])} · {len(turns)} ileti · {seconds // 60} dk {seconds % 60} sn · '
                       f'{c.e(labels.get(labels.PROVIDER, row["provider"] or "browser"))}</summary><ol class="nexus-log">{lines}</ol></details>')
    memory = db.execute("SELECT summary,stamp FROM nexus_memory WHERE scope='kurucu' ORDER BY stamp DESC LIMIT 6").fetchall()
    notes = ''.join(f'<li>{_ago(m["stamp"])} · {c.e(m["summary"][:300])}</li>' for m in memory)
    return (voice_panel(h, c, db, actor)
            + c.card('Görüşme geçmişi', ''.join(history) or '<p>Henüz görüşme yok.</p>')
            + c.card('LARA\'nın hatırladıkları', f'<ul class="nexus-list">{notes}</ul>' if notes else '<p>Henüz kayıtlı hafıza yok.</p>'))


def tasks_screen(h, c, db, actor, query):
    approvals = db.execute("SELECT * FROM nexus_approvals WHERE status='bekliyor' ORDER BY created_at DESC LIMIT 50").fetchall()
    rows = [(c.e(_ago(a['created_at'])), c.e(agents.name(a['agent'])), c.e(labels.get(labels.APPROVAL, a['action'])), c.e(a['summary']),
             _post(c, actor, '/nexus/islem/onay', c.hidden('id', a['id']) + c.hidden('islem', 'onayla'), 'Onayla') +
             _post(c, actor, '/nexus/islem/onay', c.hidden('id', a['id']) + c.hidden('islem', 'reddet'), 'Reddet'))
            for a in approvals]
    options = [(a, agents.name(a)) for a in agents.ORDER]
    tool_options = [('', 'Otomatik (ajan seçer)')] + sorted({(t, labels.routine(t)) for a in agents.AGENTS.values() for t in a['tools'] if t in tools.ROUTINES}, key=lambda x: x[1])
    assign = c.form('/nexus/islem/gorev', actor, c.select('Ajan', 'ajan', options) + c.inp('Görev', 'baslik') +
                    c.select('Görev türü', 'arac', tool_options, required=False) +
                    '<label><input type="checkbox" name="hemen" value="1"> Hemen çalıştır</label>', 'Görevi ata')
    status = query.get('durum', '')
    sql, params = 'SELECT * FROM nexus_tasks', []
    if status in TASK_STATUS:
        sql += ' WHERE status=?'
        params.append(status)
    tasks = db.execute(sql + ' ORDER BY updated_at DESC LIMIT 100', params).fetchall()
    filters = ' · '.join(f'<a href="/nexus/gorevler?durum={k}">{v}</a>' for k, v in TASK_STATUS.items())
    task_rows = [(c.e(_ago(t['updated_at'])), c.e(agents.name(t['agent'])), c.e(t['title']), c.e(labels.get(labels.TASK_KIND, t['kind'])),
                  c.e(labels.actor(t['created_by'])),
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
        plan = '; '.join(f"{labels.routine(r['id'])} ({agents.schedule_text(r).lower()})" for r in spec['routines'])
        tool_boxes = ''.join(f'<label><input type="checkbox" name="arac_{t}" value="1"{"" if t in value["disabled_tools"] else " checked"}> {c.e(labels.routine(t))}</label>'
                             for t in spec['tools'])
        fields = (c.hidden('ajan', agent) + c.hidden('islem', 'matris') +
                  f'<label><input type="checkbox" name="aktif" value="1"{" checked" if value["active"] else ""}> Aktif</label>' +
                  c.select('Otonomi', 'otonomi', list(agents.AUTONOMY.items()), value['autonomy']) +
                  c.inp('Günlük model çağrısı sınırı', 'llm', value['llm_daily_calls'], 'number') +
                  c.inp('Günlük bütçe (TL, 0 = yalnız genel limit)', 'butce', f"{value['budget_daily_minor'] / 100:.2f}".replace('.', ','),
                        required=False) + f'<fieldset><legend>İzinli görevler ve yetenekler</legend>{tool_boxes}</fieldset>')
        rows = (('Uzmanlık', spec['expertise']), ('Görev ve sorumluluklar', '; '.join(spec['duties'])),
                ('Veri erişimi', '; '.join(spec['data'])), ('Otonom çalışma sınırı', spec['autonomy']),
                ('Günlük çalışma planı', plan), ('Raporlama', spec['reporting']),
                ('Başarı kriterleri', '; '.join(spec['success'])), ('Kurucu onayı gerektiren', '; '.join(spec['approval']) or '—'))
        table = '<dl class="nexus-matrix">' + ''.join(f'<dt>{c.e(k)}</dt><dd>{c.e(v)}</dd>' for k, v in rows) + '</dl>'
        blocks.append(f'<section class="card" id="{agent}"><h2>{c.e(spec["name"])} · {c.e(spec["title"])}</h2>{table}'
                      + _post(c, actor, '/nexus/islem/ajan', f'<div class="fields">{fields}</div>', 'Yetkileri kaydet') + '</section>')
    return '<p>Her ajanın görev tanımı ve yetkileri burada yönetilir. Değişiklikler denetim kaydına yazılır.</p>' + ''.join(blocks)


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
        return (c.e(_ago(r['started_at'])), c.e(labels.get(labels.DIRECTION, r['direction'])),
                c.e(labels.get(labels.PARTY, r['party'])), c.e(r['legal_name'] or r['number_masked'] or '—'),
                c.e(labels.get(labels.PROVIDER, r['provider'])), c.e(labels.get(labels.CALL_STATUS, r['status'])), f"{int(r['seconds']) // 60}:{int(r['seconds']) % 60:02d}",
                c.e(store.money(r['cost_try_minor']) + estimated), c.e(labels.outcome(r['outcome'])), c.e(r['summary'][:200] or '—'))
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
        lead_rows.append((c.e(lead['legal_name']), c.e(f"{lead['sector']} · {lead['city']}"), c.e(labels.get(labels.SEGMENT_CATEGORY, lead['category'])), c.e(lead['score']),
                          c.e(store.mask_phone(lead['phone']) or 'yok'), c.e(labels.get(labels.LEAD_STATUS, lead['call_status'])),
                          c.e(why or 'Aranabilir'), acts))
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
    locked = bool(config['paid_lock'])
    rows = []
    for agent in agents.ORDER:
        value = agents.agent_settings(db, agent)
        rows.append((c.e(agents.name(agent)), c.e(store.llm_calls_today(db, agent)), c.e(value['llm_daily_calls']),
                     c.e(store.money_split(db, agent=agent)), c.e(store.money_split(db, agent=agent, period='month'))))
    by_kind = db.execute('SELECT kind, provider, paid, estimated, COUNT(*) AS n, COALESCE(SUM(try_minor),0) AS m, '
                         'COALESCE(SUM(usd_micros),0) AS u FROM nexus_costs WHERE month=? GROUP BY kind, provider, paid, estimated '
                         'ORDER BY kind, provider', (store.month(),)).fetchall()
    kinds = {'llm': 'Yapay zekâ modeli', 'telefon': 'Telefon', 'realtime': 'Gerçek zamanlı ses'}

    def basis(paid, estimated):
        return ('Ücretsiz katman (ücret yok)' if not int(paid) else 'Tahmini (sağlayıcıdan doğrulanmadı)' if int(estimated)
                else 'Gerçek ücretli')
    kind_rows = [(c.e(kinds.get(r['kind'], r['kind'])), c.e(labels.get(labels.PROVIDER, r['provider'])), c.e(basis(r['paid'], r['estimated'])),
                  c.e(r['n']), c.e(store.money(r['m'])),
                  c.e(f"{int(r['u']) / 1e6:.4f} $" + (' (ücretli olsaydı eşdeğer)' if not int(r['paid']) else '')))
                 for r in by_kind]
    charged = db.execute('SELECT * FROM nexus_costs WHERE month=? AND paid=1 ORDER BY stamp DESC LIMIT 50', (store.month(),)).fetchall()
    charged_rows = [(c.e(_clock(r['stamp'])), c.e(agents.name(r['agent'])), c.e(kinds.get(r['kind'], r['kind'])),
                     c.e(labels.get(labels.PROVIDER, r['provider'])), c.e(r['model'] or '—'), c.e(r['units'] or '—'),
                     c.e(store.money(r['try_minor'])), c.e(f"{int(r['usd_micros']) / 1e6:.2f} $"),
                     c.e(basis(r['paid'], r['estimated']))) for r in charged]
    if locked:
        unlock = ('<label>Kilidi kaldırmak için onay metni (yalnız kilit kutusunun işaretini kaldırırken)'
                  '<input name="kilit_onay" autocomplete="off" placeholder="ÜCRETLİ KULLANIMI AÇ"></label>')
    else:
        unlock = '<input type="hidden" name="kilit_onay" value="ÜCRETLİ KULLANIMI AÇ">'
    saved_day = config.get('saved_daily_limit_try_minor', config['daily_limit_try_minor'])
    saved_month = config.get('saved_monthly_limit_try_minor', config['monthly_limit_try_minor'])
    limits = c.form('/nexus/islem/maliyet', actor,
                    f'<label><input type="checkbox" name="kilit" value="1"{" checked" if locked else ""}> '
                    '<strong>Ücretli kullanım kilidi</strong>: günlük ve aylık ücretli limit 0 TL, OpenAI Realtime kapalı, '
                    'ücretsiz kota bitince ücretli modele geçilmez</label>' + unlock +
                    c.inp('Günlük ücretli limit (TL, kilit kaldırılınca geçerli)', 'gunluk', f"{int(saved_day) / 100:.2f}".replace('.', ',')) +
                    c.inp('Aylık ücretli limit (TL, kilit kaldırılınca geçerli)', 'aylik', f"{int(saved_month) / 100:.2f}".replace('.', ',')) +
                    c.inp('USD/TRY kuru', 'kur', config['usd_try']) +
                    c.inp('SIP dakika ücreti (TL)', 'sip', f"{int(config['sip_try_per_minute_minor']) / 100:.2f}".replace('.', ',')) +
                    c.inp('Günlük en çok müşteri araması', 'gunluk_arama', config['max_calls_per_day'], 'number') +
                    c.inp('Arama başına en çok dakika', 'arama_dakika', config['max_call_minutes'], 'number') +
                    f'<label><input type="checkbox" name="ucretsiz" value="1"{" checked" if config["allow_free_tier_internal"] else ""}> '
                    'Kurucu sohbeti ve ajan raporlarında ücretsiz katman modelini kullan (kişisel veri gönderilmez)</label>' +
                    f'<label><input type="checkbox" name="realtime" value="1"{" checked" if config["realtime_approved"] else ""}'
                    f'{" disabled" if locked else ""}> Ücretli OpenAI Realtime sesini onaylıyorum (yalnız kilit kaldırılınca)</label>',
                    'Limitleri kaydet')
    summary = c.card(
        'Harcama özeti', '<dl class="nexus-facts">'
        f'<dt>Ücretli kullanım</dt><dd>{"Kilitli · günlük 0,00 TL / aylık 0,00 TL" if locked else "Açık · günlük " + store.money(config["daily_limit_try_minor"]) + " / aylık " + store.money(config["monthly_limit_try_minor"])}</dd>'
        f'<dt>Gerçek ücretli harcama</dt><dd>Bugün {store.money(store.spent(db, basis="gercek"))} · bu ay '
        f'{store.money(store.spent(db, period="month", basis="gercek"))}</dd>'
        f'<dt>Tahmini (doğrulanmamış)</dt><dd>Bugün {store.money(store.spent(db, basis="tahmini"))} · bu ay '
        f'{store.money(store.spent(db, period="month", basis="tahmini"))}</dd>'
        '<dt>Ücretsiz katman</dt><dd>Gemini ve Groq ücretsiz katman çağrıları 0 TL yazılır; ücretli olsaydı eşdeğeri yalnız bilgi '
        'amaçlı USD olarak gösterilir.</dd></dl>'
        '<p class="nexus-meta">Tahmini tutar: OpenAI Realtime görüşmesinin süresinden hesaplanan üst tahmindir; sağlayıcı faturası '
        'değildir. Kayıtlar silinmez. Limit denetimi temkinli olarak tahmini tutarları da sayar.</p>')
    import ai_providers
    try:
        ai_config = ai_providers.settings()
        chain = ' → '.join(f"{e['provider']}/{e['model']}" for e in ai_providers._chain('dialog', ai_config))
        last = {r['provider']: r for r in ai_providers.last_tests()}
    except Exception as exc:
        chain, last = f'okunamadı ({type(exc).__name__})', {}
    try:
        diag = provider_diagnostics()
    except Exception as exc:
        diag = []
        chain += f' · teşhis okunamadı ({type(exc).__name__})'
    key_rows = [(c.e(d['label']), c.e(d['model']), 'tanımlı' if d['key'] else 'yok',
                 f'<span class="status {"status-approved" if d["ready"] else "status-rejected"}">{c.e(d["why"])}</span>',
                 c.e(d['today']), c.e(d['last_error']),
                 c.e(f"{last[d['provider']]['status']} · {last[d['provider']]['created_at'][:16]}" if d['provider'] in last else 'test yok'))
                for d in diag]
    tests = db.execute("SELECT agent,title,body,level,stamp FROM nexus_reports WHERE kind='gercek_test' ORDER BY stamp DESC LIMIT 6").fetchall()
    test_rows = [(c.e(_ago(t['stamp'])), c.e(t['title']), f'<span class="status {LEVEL[t["level"]]}">{c.e(labels.LEVEL[t["level"]])}</span>',
                  c.e(t['body'][:400])) for t in tests]
    models = c.card('Bulut modeller (Ollama/yerel model kullanılmaz)', (
        f'<div id="modeller"><p>Sohbet zinciri: <strong>{c.e(chain)}</strong>. Kurucu sohbetinde ücretsiz katman: '
        f'{"açık" if config["allow_free_tier_internal"] else "kapalı"}. Müşteri görüşmelerinde ücretsiz katmana kişisel veri gönderilmez.</p>'
        + c.table(('Sağlayıcı', 'Model', 'Anahtar', 'Durum ve neden', 'Bugün', 'Son hata (zaman · tür · kod · amaç)',
                   'Son bağlantı testi'), key_rows)
        + '<div class="nexus-actions">'
        + _post(c, actor, '/nexus/islem/ai', c.hidden('islem', 'baglanti'), 'Gemini ve Groq bağlantısını test et (gerçek istek)')
        + _post(c, actor, '/nexus/islem/ai', c.hidden('islem', 'lara_test'), 'LARA\'yı gerçek modelle sına')
        + '</div><h3>Gerçek test sonuçları</h3>' + c.table(('Zaman', 'Test', 'Sonuç', 'Ayrıntı'), test_rows) + '</div>'))
    return (summary + models
            + c.card('Ajan bazında (gerçek · tahmini)', c.table(('Ajan', 'Bugünkü model çağrısı', 'Sınır', 'Bugün', 'Bu ay'), rows))
            + c.card('Bu ay sağlayıcı ve tür bazında', c.table(('Tür', 'Sağlayıcı', 'Kayıt türü', 'Adet', 'TL', 'USD'), kind_rows))
            + c.card('Bu ayki ücretli ve tahmini kayıtlar (ayrıntı)',
                     c.table(('Zaman', 'Ajan', 'İşlem', 'Sağlayıcı', 'Model', 'Birim', 'TL', 'USD', 'Kayıt türü'), charged_rows))
            + c.card('Harcama limitleri ve oranlar', limits))


def reports_screen(h, c, db, actor, query):
    agent = query.get('ajan', '')
    sql, params = 'SELECT * FROM nexus_reports', []
    if agent in agents.AGENTS:
        sql += ' WHERE agent=?'
        params.append(agent)
    rows = db.execute(sql + ' ORDER BY stamp DESC LIMIT 60', params).fetchall()
    
    filters = ' · '.join(f'<a href="/nexus/raporlar?ajan={a}">{c.e(agents.name(a))}</a>' for a in agents.ORDER)
    items = ''.join(f'<article class="nexus-report-item"><h3><span class="status {LEVEL[r["level"]]}">{c.e(labels.LEVEL[r["level"]])}</span> {_source(c, r["kind"])} '
                    f'{c.e(agents.name(r["agent"]))} · {c.e(r["title"])} <small>{_ago(r["stamp"])}</small></h3>'
                    f'<p>{c.e(r["body"]).replace(chr(10), "<br>")}</p></article>' for r in rows) or '<p>Henüz rapor yok.</p>'
    return c.card('Raporlar', f'<p>Süz: <a href="/nexus/raporlar">Tümü</a> · {filters}</p>{items}')


SCREENS = {'/nexus': overview, '/nexus/canli': live_screen, '/nexus/lara': lara_screen, '/nexus/gorevler': tasks_screen, '/nexus/matris': matrix_screen,
           '/nexus/aramalar': calls_screen, '/nexus/maliyet': cost_screen, '/nexus/raporlar': reports_screen}
