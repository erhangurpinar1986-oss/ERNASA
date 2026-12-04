"""LARA telefon katmanı — sağlayıcıdan bağımsız, değiştirilebilir mimari.

Sağlayıcılar (store ayarı `telephony_provider`):
  none        Telefon kapalı (varsayılan). Tarayıcı sesli görüşmesi bundan etkilenmez.
  simulation  Ağ kullanmayan benzetim: arama kuyruğu, görüşme kaydı, maliyet ve sonuç akışı uçtan uca sınanır;
              müşteri rolünü kurucu CONTROL'de yazarak oynar. Gerçek arama YAPMAZ.
  vapi        Netgsm SIP hattı (0850/0216) → Vapi "BYO SIP Trunk" (Netgsm'in resmî Vapi rehberine göre). Ses, konuşma
              tanıma ve modeli Vapi işletir; LARA'nın araçları NEXUS webhook'unda çalışır.
  bridge      ERNASA'nın kendi SIP köprüsü (telephony_bridge/: Asterisk + Python köprü → OpenAI Realtime/Gemini Live).
              Aracı platform ücreti yoktur; ayrı bir sunucuda çalışır, ana sistemden yalıtılmıştır.

Güvenlik
- Gizli anahtarlar yalnız ortam değişkenlerindedir (Render ortam değişkenleri şifreli saklanır); veritabanına yazılmaz.
- Kanal ancak KAAN'ın telefon ön denetimi geçtikten sonra kurucu onayıyla açılır (`telephony_enabled`).
- Webhook'lar ayrı gizli anahtarla doğrulanır; telefon kanalı yalnız LARA'nın izinli araçlarını çağırabilir, aday/İK
  veritabanına erişmez. Ses kaydı alınmaz; tam metin varsayılan olarak saklanmaz.
"""
import hashlib
import hmac
import json
import os
import time
import urllib.request
from decimal import Decimal

from . import agents, lara, leads, runtime, store, tools

PROVIDERS = {'none': 'Kapalı', 'simulation': 'Benzetim (gerçek arama yok)', 'vapi': 'Netgsm SIP + Vapi',
             'bridge': 'Netgsm SIP + ERNASA SIP köprüsü (OpenAI Realtime / Gemini Live)'}
VAPI_HOSTS = ('https://api.vapi.ai', 'https://api.eu.vapi.ai')


class TelephonyError(RuntimeError):
    pass


def secret(name):
    return os.getenv(name, '')


def channel_open(db, config=None):
    """None → kanal açık; aksi hâlde gerekçe."""
    config = config or store.settings(db)
    if config['emergency_stop']:
        return 'Acil durdurma açık.'
    if config['telephony_provider'] == 'none':
        return 'Telefon sağlayıcısı seçilmedi.'
    if config['telephony_provider'] == 'simulation':
        return None
    if not config['telephony_enabled']:
        return 'Telefon kanalı kurucu tarafından açılmadı.'
    preflight = config.get('telephony_preflight') or {}
    if not preflight.get('passed') or int(preflight.get('at', 0)) < store.days_ago(7):
        return 'KAAN telefon ön denetimi son 7 günde geçmedi.'
    return None


def estimate_try_minor(db, seconds, config=None):
    config = config or store.settings(db)
    minutes = max(1, -(-int(seconds) // 60))
    sip = int(config['sip_try_per_minute_minor']) * minutes
    ai = store.try_minor_from_usd(db, Decimal(str(config['ai_usd_per_minute'])) * minutes, config)
    return sip, ai


# --------------------------------------------------------------------------- arama kuyruğu (LARA rutini)
def process_queue(ctx):
    db, config = ctx.db, ctx.config
    blocked = channel_open(db, config)
    if blocked:
        return tools.result('Arama kuyruğu', f'Arama yapılmadı: {blocked}', 'bilgi', {'blocked': blocked})
    if not config['call_policy_approved']:
        return tools.result('Arama kuyruğu', 'Arama yapılmadı: müşteri arama politikası kurucu onayında değil.', 'bilgi')
    if not store.in_call_hours(config):
        return tools.result('Arama kuyruğu', 'Arama saatleri dışında (hafta içi, resmî tatil hariç).', 'bilgi')
    today_count = int(db.execute("SELECT COUNT(*) FROM nexus_calls WHERE direction='giden' AND party='musteri' AND started_at>=?",
                                 (int(store.local_now().replace(hour=0, minute=0, second=0).timestamp()),)).fetchone()[0])
    room = int(config['max_calls_per_day']) - today_count
    if room <= 0:
        return tools.result('Arama kuyruğu', 'Günlük arama sınırına ulaşıldı.', 'bilgi', {'today': today_count})
    rows = db.execute("SELECT * FROM nexus_leads WHERE call_status='onayli' ORDER BY score DESC, updated_at LIMIT ?", (room,)).fetchall()
    placed, skipped = [], []
    for lead in rows:
        why = leads.call_block_reason(db, lead, config)
        if why:
            skipped.append(why)
            continue
        try:
            call_id = place_call(db, lead=lead, config=config)
            placed.append(call_id)
        except (TelephonyError, store.LimitReached) as exc:
            skipped.append(str(exc))
            break
    level = 'uyari' if skipped and not placed else 'bilgi'
    return tools.result('Arama kuyruğu', f'{len(placed)} arama başlatıldı; {len(skipped)} atlandı.'
                        + (f' Gerekçeler: {"; ".join(sorted(set(skipped)))}' if skipped else ''), level,
                        {'placed': placed, 'skipped': skipped})


def place_call(db, *, lead=None, founder=False, config=None):
    """Giden arama (müşteri: yalnız onaylı ve uygun aday; kurucu: kayıtlı kurucu numarası)."""
    config = config or store.settings(db)
    blocked = channel_open(db, config)
    if blocked:
        raise TelephonyError(blocked)
    if founder:
        number = config['founder_phone']
        if not number:
            raise TelephonyError('Kurucu telefon numarası tanımlı değil.')
        party, lead_id = 'kurucu', None
    else:
        why = leads.call_block_reason(db, lead, config)
        if why:
            raise TelephonyError(why)
        number, party, lead_id = lead['phone'], 'musteri', lead['id']
    sip, ai = estimate_try_minor(db, int(config['max_call_minutes']) * 60, config)
    if config['telephony_provider'] != 'simulation':  # benzetim ücretsizdir; maliyet defterine yazılmaz
        store.check_budget(db, sip + ai, config)
    call_id = store.uid()
    session_id = lara.start_session(db, 'telefon', party, lead_id=lead_id, call_id=call_id)
    db.execute('INSERT INTO nexus_calls(id,direction,channel,provider,party,lead_id,number_masked,number_hash,status,started_at,'
               "session_id) VALUES(?,?,?,?,?,?,?,?,'planlandi',?,?)",
               (call_id, 'giden', 'telefon', config['telephony_provider'], party, lead_id, store.mask_phone(number),
                store.phone_hash(number), store.epoch(), session_id))
    provider_call_id = provider(config).outbound(db, call_id, session_id, number, config)
    db.execute("UPDATE nexus_calls SET provider_call_id=?,status='caliyor' WHERE id=?", (provider_call_id, call_id))
    if lead_id:
        db.execute("UPDATE nexus_leads SET attempts=attempts+1,last_call_at=?,call_status='arandi',updated_at=? WHERE id=?",
                   (store.epoch(), store.epoch(), lead_id))
    store.audit(db, 'lara', 'giden_arama', call_id, f"{party} {store.mask_phone(number)} {config['telephony_provider']}")
    return call_id


def classify_caller(db, number, config=None):
    """Gelen arama: kurucu numarası mı, kayıtlı aday mı, bilinmiyor mu? Numara yalnız özetle karşılaştırılır."""
    config = config or store.settings(db)
    digest = store.phone_hash(number)
    if config['founder_phone'] and digest and digest == store.phone_hash(config['founder_phone']):
        return 'kurucu', None
    lead = db.execute('SELECT id FROM nexus_leads WHERE phone_hash=?', (digest,)).fetchone() if digest else None
    if lead:
        return 'musteri', lead['id']
    return 'bilinmiyor', None


def incoming(db, provider_call_id, number, provider_name):
    """Gelen arama oturumu açar; (çağrı kimliği, oturum kimliği) döner."""
    party, lead_id = classify_caller(db, number)
    call_id = store.uid()
    session_id = lara.start_session(db, 'telefon', party, lead_id=lead_id, call_id=call_id)
    db.execute('INSERT INTO nexus_calls(id,direction,channel,provider,provider_call_id,party,lead_id,number_masked,number_hash,'
               "status,started_at,session_id) VALUES(?,?,?,?,?,?,?,?,?,'gorusmede',?,?) ON CONFLICT (provider_call_id) DO NOTHING",
               (call_id, 'gelen', 'telefon', provider_name, provider_call_id, party, lead_id, store.mask_phone(number),
                store.phone_hash(number), store.epoch(), session_id))
    store.audit(db, 'lara', 'gelen_arama', call_id, f'{party} {store.mask_phone(number)}')
    if party == 'bilinmiyor' and leads.suppressed(db, phone=number):
        db.execute("UPDATE nexus_calls SET outcome='ret_listesinde_arayan' WHERE id=?", (call_id,))
    return call_id, session_id


def finish(db, call_id, *, status, seconds, provider_cost_usd=None, summary='', ended_reason='', transcript=''):
    """Görüşme sonu: süre, maliyet (SIP tahmini + sağlayıcı gerçek/tahmini), özet ve oturum kapanışı."""
    call = db.execute('SELECT * FROM nexus_calls WHERE id=?', (call_id,)).fetchone()
    if not call or call['ended_at']:
        return False
    config = store.settings(db)
    seconds = max(0, int(seconds or 0))
    sip, ai_estimate = estimate_try_minor(db, seconds, config) if seconds else (0, 0)
    estimated = provider_cost_usd is None
    ai = ai_estimate if estimated else store.try_minor_from_usd(db, provider_cost_usd, config)
    simulated = call['provider'] == 'simulation'
    if seconds and not simulated:  # benzetim maliyeti yalnız tahmin olarak gösterilir; harcama/limit defterine girmez
        store.record_cost(db, 'lara', 'telefon', 'sip', '', Decimal(sip) / 100 / store.usd_try(db, config),
                          units=f'{seconds} sn', estimated=True, ref=call_id)
        store.record_cost(db, 'lara', 'telefon', call['provider'], '', provider_cost_usd if not estimated
                          else Decimal(str(config['ai_usd_per_minute'])) * max(1, -(-seconds // 60)),
                          units=f'{seconds} sn', estimated=estimated, ref=call_id)
    keep = int(config['transcript_retention_days']) > 0
    db.execute('UPDATE nexus_calls SET status=?,ended_at=?,seconds=?,cost_try_minor=?,cost_estimated=?,summary=CASE WHEN summary=? '
               'THEN ? ELSE summary END,transcript=?,outcome=CASE WHEN outcome=? THEN ? ELSE outcome END WHERE id=?',
               (status, store.epoch(), seconds, sip + ai, 1 if estimated else 0, '', summary[:2000],
                transcript[:20000] if keep else '', '', ended_reason[:60], call_id))
    if call['session_id']:
        try:
            lara.close(db, call['session_id'], summary=summary or None)
        except ValueError:
            pass
    if call['lead_id'] and status in ('cevapsiz', 'basarisiz'):
        db.execute("UPDATE nexus_leads SET call_status=CASE WHEN attempts>=? THEN 'uygun_degil' ELSE 'onayli' END,"
                   "reason=CASE WHEN attempts>=? THEN 'Ulaşılamadı' ELSE reason END,updated_at=? WHERE id=? AND call_status='arandi'",
                   (int(config['max_attempts']), int(config['max_attempts']), store.epoch(), call['lead_id']))
    return True


# --------------------------------------------------------------------------- sağlayıcılar
def provider(config):
    name = config['telephony_provider']
    if name == 'simulation':
        return Simulation()
    if name == 'vapi':
        return Vapi()
    if name == 'bridge':
        return Bridge()
    raise TelephonyError('Telefon sağlayıcısı seçilmedi.')


class Simulation:
    name = 'simulation'

    def outbound(self, db, call_id, session_id, number, config):
        return 'sim-' + call_id


# ---- Vapi (Netgsm BYO SIP Trunk) -------------------------------------------------------------------
def _vapi_base():
    base = os.getenv('ERNASA_NEXUS_VAPI_API_BASE', 'https://api.vapi.ai').rstrip('/')
    if base not in VAPI_HOSTS:
        raise TelephonyError('Vapi adresi izinli değil.')
    return base


def _vapi_request(method, path, body=None, timeout=15):
    key = secret('ERNASA_NEXUS_VAPI_API_KEY')
    if len(key) < 20:
        raise TelephonyError('Vapi API anahtarı tanımlı değil.')
    request = urllib.request.Request(_vapi_base() + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read() or b'{}')
    except urllib.error.HTTPError as exc:  # sağlayıcı hata gövdesi kişisel veri içerebilir; loglanmaz
        raise TelephonyError(f'Vapi isteği reddedildi (HTTP {exc.code}).') from None
    except OSError as exc:
        raise TelephonyError(f'Vapi bağlantı hatası ({type(exc).__name__}).') from None


def hook_url():
    origin = os.getenv('ERNASA_CONTROL_PUBLIC_ORIGIN', '').rstrip('/')
    return f'{origin}/control/nexus/hook/vapi' if origin else ''


def vapi_assistant(db, session_id, config=None):
    """Görüşme başına geçici asistan: LARA sistem istemi + sunucuda denetlenen araçlar."""
    config = config or store.settings(db)
    sess = lara.session(db, session_id)
    server = {'url': hook_url(), 'secret': secret('ERNASA_NEXUS_WEBHOOK_SECRET')}
    functions = [{'type': 'function', 'function': spec['function'], 'server': server, 'async': False}
                 for spec in lara.tool_specs(sess)]
    model = dict(config['phone_model'])
    model.update({'messages': [{'role': 'system', 'content': lara.system_prompt(db, sess)}], 'tools': functions,
                  'temperature': 0.4})
    return {
        'name': 'LARA', 'firstMessage': lara.opener(db, sess), 'firstMessageMode': 'assistant-speaks-first',
        'model': model, 'voice': dict(config['phone_voice']), 'transcriber': dict(config['phone_transcriber']),
        'server': server, 'serverMessages': ['tool-calls', 'status-update', 'end-of-call-report'],
        'maxDurationSeconds': int(config['max_call_minutes']) * 60, 'silenceTimeoutSeconds': 20,
        'endCallFunctionEnabled': True, 'backgroundSound': 'off',
        'artifactPlan': {'recordingEnabled': False},
        'stopSpeakingPlan': {'numWords': 1, 'voiceSeconds': 0.2, 'backoffSeconds': 1},
        'metadata': {'nexus_session': session_id},
    }


class Vapi:
    name = 'vapi'

    def outbound(self, db, call_id, session_id, number, config):
        phone_id = secret('ERNASA_NEXUS_VAPI_PHONE_NUMBER_ID')
        if not phone_id:
            raise TelephonyError('Vapi telefon numarası kimliği tanımlı değil.')
        result = _vapi_request('POST', '/call', {'phoneNumberId': phone_id, 'customer': {'number': number},
                                                 'assistant': vapi_assistant(db, session_id, config),
                                                 'metadata': {'nexus_call': call_id}})
        if not result.get('id'):
            raise TelephonyError('Vapi arama kimliği dönmedi.')
        return str(result['id'])[:80]


def vapi_authenticated(headers):
    expected = secret('ERNASA_NEXUS_WEBHOOK_SECRET')
    provided = headers.get('x-vapi-secret') or headers.get('X-Vapi-Secret') or ''
    return len(expected) >= 32 and hmac.compare_digest(expected.encode(), str(provided).encode())


def _call_by_provider_id(db, provider_call_id):
    return db.execute('SELECT * FROM nexus_calls WHERE provider_call_id=?', (provider_call_id,)).fetchone()


def handle_vapi(db, body):
    """Vapi sunucu mesajları. Dönen sözlük JSON yanıt olarak verilir."""
    message = body.get('message') if isinstance(body, dict) else None
    if not isinstance(message, dict):
        raise TelephonyError('Geçersiz ileti.')
    kind = message.get('type')
    call = message.get('call') or {}
    provider_call_id = str(call.get('id', ''))[:80]
    if kind == 'assistant-request':
        blocked = channel_open(db)
        if blocked:
            return {'error': 'LARA şu anda telefonla hizmet vermiyor.'}
        number = ((call.get('customer') or {}).get('number')) or ''
        _, session_id = incoming(db, provider_call_id, number, 'vapi')
        return {'assistant': vapi_assistant(db, session_id)}
    row = _call_by_provider_id(db, provider_call_id)
    if row is None:
        session_id = ((call.get('assistant') or {}).get('metadata') or {}).get('nexus_session') or \
                     ((call.get('metadata') or {}).get('nexus_session'))
        row = db.execute('SELECT * FROM nexus_calls WHERE session_id=?', (session_id,)).fetchone() if session_id else None
    if row is None:
        raise TelephonyError('Görüşme bulunamadı.')
    if kind == 'tool-calls':
        results = []
        for item in message.get('toolCallList') or message.get('toolCalls') or []:
            function = item.get('function') or {}
            arguments = function.get('arguments') or {}
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except ValueError:
                    arguments = {}
            try:
                value = lara.dispatch(db, row['session_id'], str(function.get('name', '')), arguments)
            except lara.ToolRefused as exc:
                value = {'hata': str(exc)}
            results.append({'toolCallId': item.get('id'), 'result': json.dumps(value, ensure_ascii=False, default=str)[:6000]})
        return {'results': results}
    if kind == 'status-update':
        status = {'ringing': 'caliyor', 'in-progress': 'gorusmede'}.get(message.get('status'))
        if status:
            db.execute('UPDATE nexus_calls SET status=? WHERE id=? AND ended_at IS NULL', (status, row['id']))
        return {}
    if kind == 'end-of-call-report':
        reason = str(message.get('endedReason', ''))
        seconds = message.get('durationSeconds') or (call.get('durationSeconds')) or 0
        status = 'tamamlandi' if seconds and 'error' not in reason else (
            'cevapsiz' if any(k in reason for k in ('no-answer', 'busy', 'voicemail')) else 'basarisiz')
        cost = message.get('cost', call.get('cost'))
        analysis = message.get('analysis') or {}
        transcript = (message.get('artifact') or {}).get('transcript') or message.get('transcript') or ''
        finish(db, row['id'], status=status, seconds=int(float(seconds or 0)),
               provider_cost_usd=Decimal(str(cost)) if cost not in (None, '') else None,
               summary=str(analysis.get('summary', ''))[:2000], ended_reason=reason, transcript=str(transcript))
        return {}
    return {}


def provision_vapi_netgsm(*, number, sip_username, sip_password, gateway='185.88.7.189', label='ERNASA LARA'):
    """Netgsm rehberine göre Vapi'de BYO SIP trunk kimliği ve numarası oluşturur (kurucu komutuyla, bir kez).
    Netgsm tarafında: Ses Hizmeti › Ayarlar › SIP Bilgileri › SIP Trunk = <credentialId>.sip.vapi.ai:5060,
    arayan prefix 0, aranan prefix +90 (Netgsm bilgi bankası). Dönen: {'credential_id','phone_number_id','netgsm_target'}"""
    credential = _vapi_request('POST', '/credential', {
        'provider': 'byo-sip-trunk', 'name': 'Netgsm', 'gateways': [{'ip': gateway, 'port': 5060, 'inboundEnabled': True,
                                                                      'outboundEnabled': True, 'outboundProtocol': 'tcp'}],
        'outboundAuthenticationPlan': {'authUsername': sip_username, 'authPassword': sip_password},
        'outboundLeadingPlusEnabled': True})
    phone = _vapi_request('POST', '/phone-number', {
        'provider': 'byo-phone-number', 'name': label, 'number': number, 'numberE164CheckEnabled': False,
        'credentialId': credential['id'], 'server': {'url': hook_url(), 'secret': secret('ERNASA_NEXUS_WEBHOOK_SECRET')}})
    return {'credential_id': credential['id'], 'phone_number_id': phone['id'],
            'netgsm_target': f"{credential['id']}.sip.vapi.ai:5060"}


# ---- ERNASA SIP köprüsü (aracı platformsuz) ---------------------------------------------------------
def bridge_sign(body, timestamp, key=None):
    key = key if key is not None else secret('ERNASA_NEXUS_BRIDGE_SECRET')
    return hmac.new(key.encode(), f'{timestamp}.'.encode() + body, hashlib.sha256).hexdigest()


def bridge_authenticated(headers, body, now=None):
    key = secret('ERNASA_NEXUS_BRIDGE_SECRET')
    timestamp = str(headers.get('x-nexus-timestamp') or headers.get('X-Nexus-Timestamp') or '')
    signature = str(headers.get('x-nexus-signature') or headers.get('X-Nexus-Signature') or '')
    if len(key) < 32 or not timestamp.isdigit() or abs((now or time.time()) - int(timestamp)) > 300:
        return False
    return hmac.compare_digest(bridge_sign(body, timestamp, key), signature)


def bridge_session_config(db, session_id):
    sess = lara.session(db, session_id)
    return {'session_id': session_id, 'instructions': lara.system_prompt(db, sess), 'opener': lara.opener(db, sess),
            'tools': [spec['function'] for spec in lara.tool_specs(sess)], 'max_seconds': int(store.settings(db)['max_call_minutes']) * 60}


class Bridge:
    name = 'bridge'

    def outbound(self, db, call_id, session_id, number, config):
        url = os.getenv('ERNASA_NEXUS_BRIDGE_URL', '').rstrip('/')
        if not url.startswith('https://'):
            raise TelephonyError('SIP köprüsü adresi (HTTPS) tanımlı değil.')
        body = json.dumps({'call_id': call_id, 'to': number, **bridge_session_config(db, session_id)}, ensure_ascii=False).encode()
        stamp = str(int(time.time()))
        request = urllib.request.Request(url + '/calls', method='POST', data=body, headers={
            'Content-Type': 'application/json', 'X-Nexus-Timestamp': stamp, 'X-Nexus-Signature': bridge_sign(body, stamp)})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return str(json.loads(response.read() or b'{}').get('id') or 'bridge-' + call_id)[:80]
        except OSError as exc:
            raise TelephonyError(f'SIP köprüsüne ulaşılamadı ({type(exc).__name__}).') from None


def handle_bridge(db, body):
    event = body.get('event') if isinstance(body, dict) else None
    if event == 'incoming':
        blocked = channel_open(db)
        if blocked:
            return {'accept': False, 'reason': blocked}
        _, session_id = incoming(db, str(body.get('provider_call_id', ''))[:80], str(body.get('from', '')), 'bridge')
        return {'accept': True, **bridge_session_config(db, session_id)}
    session_id = str(body.get('session_id', ''))
    call = db.execute('SELECT * FROM nexus_calls WHERE session_id=?', (session_id,)).fetchone()
    if not call:
        raise TelephonyError('Görüşme bulunamadı.')
    if event == 'answered':
        db.execute("UPDATE nexus_calls SET status='gorusmede' WHERE id=? AND ended_at IS NULL", (call['id'],))
        return {}
    if event == 'tool':
        try:
            return {'result': lara.dispatch(db, session_id, str(body.get('name', '')), body.get('arguments') or {})}
        except lara.ToolRefused as exc:
            return {'result': {'hata': str(exc)}}
    if event == 'end':
        usd = body.get('model_cost_usd')
        finish(db, call['id'], status=str(body.get('status', 'tamamlandi')) if body.get('status') in
               ('tamamlandi', 'cevapsiz', 'basarisiz', 'reddedildi') else 'tamamlandi',
               seconds=int(body.get('seconds') or 0), provider_cost_usd=Decimal(str(usd)) if usd not in (None, '') else None,
               summary=str(body.get('summary', ''))[:2000], ended_reason=str(body.get('reason', ''))[:60])
        return {}
    raise TelephonyError('Bilinmeyen olay.')


# --------------------------------------------------------------------------- benzetim (uçtan uca, gerçek arama yok)
def simulate_turn(db, call_id, text):
    """Benzetim aramasında karşı tarafın sözünü LARA'ya iletir (kurucu müşteri rolünü oynar)."""
    call = db.execute('SELECT * FROM nexus_calls WHERE id=?', (call_id,)).fetchone()
    if not call or call['provider'] != 'simulation' or call['ended_at']:
        raise TelephonyError('Etkin benzetim araması bulunamadı.')
    db.execute("UPDATE nexus_calls SET status='gorusmede' WHERE id=?", (call_id,))
    return lara.respond(db, call['session_id'], text)


def simulate_end(db, call_id, seconds):
    call = db.execute('SELECT * FROM nexus_calls WHERE id=?', (call_id,)).fetchone()
    if not call or call['provider'] != 'simulation':
        raise TelephonyError('Benzetim araması bulunamadı.')
    return finish(db, call_id, status='tamamlandi', seconds=seconds, summary='Benzetim görüşmesi (gerçek arama yapılmadı).')


def main(argv=None):
    """Kurucu komutu: python -m control.nexus.telephony provision-vapi --number +90850... (SIP bilgileri ortamdan)."""
    import argparse
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('provision-vapi')
    p.add_argument('--number', required=True)
    args = parser.parse_args(argv)
    user, password = secret('ERNASA_NEXUS_NETGSM_SIP_USERNAME'), secret('ERNASA_NEXUS_NETGSM_SIP_PASSWORD')
    if not user or not password:
        raise SystemExit('ERNASA_NEXUS_NETGSM_SIP_USERNAME / _PASSWORD ortam değişkenleri gerekli.')
    out = provision_vapi_netgsm(number=args.number, sip_username=user, sip_password=password)
    print(json.dumps(out, ensure_ascii=False))


if __name__ == '__main__':
    main()
