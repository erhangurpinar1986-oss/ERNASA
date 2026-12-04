"""NEXUS 12 kalıcı kayıtları: şema, ayarlar, denetim, maliyet defteri ve limitler.

Tüm tablolar `nexus_` önekli ve yalnızca eklemelidir; mevcut CONTROL, Sales Hub, finans ve aday tablolarına
yazmaz (Sales Hub'a yalnızca sales.activity ve demo.create üzerinden, kendi kurallarıyla kayıt eklenir).
SQLite ve PostgreSQL için aynı DDL kullanılır (CONTROL'ün `?` → `%s` çevirisiyle uyumlu).
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

ISTANBUL = ZoneInfo('Europe/Istanbul')
ADVISORY = 47650
MIGRATION = Path(__file__).resolve().parents[2] / 'migrations' / 'control_postgresql' / '013_nexus.up.sql'

TABLES = ('nexus_settings', 'nexus_agent_settings', 'nexus_tasks', 'nexus_messages', 'nexus_approvals',
          'nexus_reports', 'nexus_costs', 'nexus_leads', 'nexus_suppressions', 'nexus_calls', 'nexus_sessions',
          'nexus_turns', 'nexus_memory', 'nexus_audit')


def _statements():
    text = MIGRATION.read_text(encoding='utf-8')
    body = text.split('-- @postgres-guards', 1)[0]
    parts, chunk = [], []
    for line in body.splitlines():
        if line.strip().startswith('--'):
            continue
        chunk.append(line)
        if line.rstrip().endswith(';'):
            statement = '\n'.join(chunk).strip().rstrip(';')
            if statement:
                parts.append(statement)
            chunk = []
    return parts


SQLITE_GUARDS = (
    """CREATE TRIGGER IF NOT EXISTS nexus_suppressions_no_delete BEFORE DELETE ON nexus_suppressions
       BEGIN SELECT RAISE(ABORT, 'Ret listesi kaydı silinemez'); END""",
    """CREATE TRIGGER IF NOT EXISTS nexus_suppressions_no_update BEFORE UPDATE ON nexus_suppressions
       BEGIN SELECT RAISE(ABORT, 'Ret listesi kaydı değiştirilemez'); END""",
    """CREATE TRIGGER IF NOT EXISTS nexus_audit_no_delete BEFORE DELETE ON nexus_audit
       BEGIN SELECT RAISE(ABORT, 'Denetim kaydı silinemez'); END""",
)

_ready = set()
_lock = threading.Lock()


def db_key(target):
    return repr(target)


def install_postgres(db):
    """PG: tek işlemde, danışma kilidiyle; her ifade IF NOT EXISTS olduğundan yeniden çalıştırma güvenlidir."""
    with db.raw, db.raw.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(184093, %s)' % ADVISORY)
        cursor.execute('SET LOCAL search_path = ernasa_control, pg_catalog')
        cursor.execute(MIGRATION.read_text(encoding='utf-8'))


def ensure_schema(target):
    from .. import app as c
    key = db_key(target)
    if key in _ready:
        return
    with _lock:
        if key in _ready:
            return
        db = c.connect(target)
        try:
            if hasattr(db, 'raw'):
                install_postgres(db)
            else:
                for statement in _statements():
                    db.execute(statement)
                for statement in SQLITE_GUARDS:
                    db.execute(statement)
                db.commit()
        finally:
            db.close()
        _ready.add(key)


# --------------------------------------------------------------------------- zaman ve kimlik
_clock = {'now': None}


def now():
    value = _clock['now']
    return value() if callable(value) else datetime.now(timezone.utc)


def set_clock(func):
    """Testler için sabit saat."""
    _clock['now'] = func


def epoch():
    return int(now().timestamp())


def local_now():
    return now().astimezone(ISTANBUL)


def today():
    return local_now().date().isoformat()


def month():
    return today()[:7]


def uid():
    return secrets.token_hex(10)


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), default=str)


def loads(value, default=None):
    if value in (None, ''):
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- ayarlar
DEFAULTS = {
    'running': False,                  # ajanların düzenli görevleri (kurucu başlatır)
    'emergency_stop': False,           # sistemin tamamını acil durdurma: hiçbir dış çağrı, arama, model isteği
    'telephony_provider': 'none',      # none | vapi
    'call_policy_approved': False,     # müşteri arama politikası kurucu onayı
    'call_hours': ['10:00', '17:30'],
    'max_calls_per_day': 5,
    'max_call_minutes': 6,
    'retry_days': 7,
    'max_attempts': 2,
    'daily_limit_try_minor': 0,        # ücretli kullanım limiti: 0 TL (kurucu kararı, 04.12.2026)
    'monthly_limit_try_minor': 0,
    'paid_lock': True,                 # açıkken günlük/aylık ücretli limit 0 TL, OpenAI Realtime kapalı, ücretli modele geçilmez
    'usd_try': '50.84',               # serbest piyasa satış, 01.12.2026 (kurucu günceller)
    'founder_phone': '',
    'founder_pin_hash': '',
    'allow_free_tier_internal': True,  # kurucu sohbetinde (kişisel veri içermeyen) ücretsiz katman modeli
    'browser_voice_engine': 'browser',  # browser | realtime
    'realtime_approved': False,        # ücretli OpenAI Realtime (WebRTC) kurucu onayı
    'realtime_model': 'gpt-realtime-2.1-mini',
    'realtime_voice': 'marin',
    'transcript_retention_days': 0,    # 0: tam metin saklanmaz, yalnız özet
    'trade_name': 'ERNASA',
    # Telefon (sağlayıcıdan bağımsız). Kanal yalnız KAAN ön denetimi geçtikten sonra kurucu onayıyla açılır.
    'telephony_enabled': False,
    'telephony_preflight': {},
    'phone_number_label': '',          # ERNASA'ya özel 0850/0216 numarası (yalnız gösterim)
    'sip_try_per_minute_minor': 110,   # Netgsm standart tarife 1,10 TL/dk (paketle daha düşük; kurucu günceller)
    'ai_usd_per_minute': '0.12',       # Sağlayıcı (model+ses+platform) dakika tahmini; gerçek maliyet raporla düzeltilir
    'phone_model': {'provider': 'openai', 'model': 'gpt-4.1-mini'},
    'phone_voice': {'provider': 'azure', 'voiceId': 'tr-TR-EmelNeural'},
    'phone_transcriber': {'provider': 'deepgram', 'model': 'nova-2', 'language': 'tr'},
    'brief_by_phone': False,
    'scheduler_heartbeat': {},         # son zamanlayıcı döngüsü (tüm sunucu örnekleri için ortak)
}


def settings(db):
    value = json.loads(json.dumps(DEFAULTS))
    for row in db.execute('SELECT key,value_json FROM nexus_settings').fetchall():
        if row['key'] in DEFAULTS:
            value[row['key']] = loads(row['value_json'], DEFAULTS[row['key']])
    if value['paid_lock']:
        # Ücretli kullanım kilidi: kayıtlı limitler ne olursa olsun etkin limit 0 TL'dir; kayıtlı değerler korunur.
        value['saved_daily_limit_try_minor'] = value['daily_limit_try_minor']
        value['saved_monthly_limit_try_minor'] = value['monthly_limit_try_minor']
        value['daily_limit_try_minor'] = value['monthly_limit_try_minor'] = 0
        value['realtime_approved'] = False
    env_name = os.getenv('ERNASA_NEXUS_TRADE_NAME', '').strip()
    if env_name:
        value['trade_name'] = env_name[:120]
    return value


def save_setting(db, key, value, actor):
    if key not in DEFAULTS:
        raise ValueError('Bilinmeyen ayar')
    db.execute('DELETE FROM nexus_settings WHERE key=?', (key,))
    db.execute('INSERT INTO nexus_settings(key,value_json,updated_at,updated_by) VALUES(?,?,?,?)',
               (key, dumps(value), epoch(), str(actor)[:80]))
    audit(db, actor, 'ayar', key, '' if key.endswith('_hash') else dumps(value)[:200])


def hash_pin(pin, salt=None):
    salt = salt or secrets.token_bytes(16)
    return salt.hex() + ':' + hashlib.pbkdf2_hmac('sha256', str(pin).encode(), salt, 200000).hex()


def check_pin(saved, pin):
    if not saved or ':' not in saved:
        return False
    salt = bytes.fromhex(saved.split(':', 1)[0])
    return hmac.compare_digest(saved, hash_pin(pin, salt))


# --------------------------------------------------------------------------- denetim
def audit(db, actor, action, target='', detail=''):
    db.execute('INSERT INTO nexus_audit(id,stamp,actor,action,target,detail) VALUES(?,?,?,?,?,?)',
               (uid(), epoch(), str(actor)[:80], str(action)[:80], str(target)[:120], str(detail)[:500]))


# --------------------------------------------------------------------------- maliyet defteri ve limitler
def usd_try(db, config=None):
    config = config or settings(db)
    try:
        rate = Decimal(str(config['usd_try']))
        if rate > 0:
            return rate
    except Exception:
        pass
    return Decimal('50.84')


def try_minor_from_usd(db, usd, config=None):
    return int((Decimal(str(usd)) * usd_try(db, config) * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def record_cost(db, agent, kind, provider, model, usd, *, units='', estimated=False, ref='', paid=True):
    """Her dış çağrının maliyeti (ücretsiz katmanda 0, eşdeğer USD ayrıca saklanır)."""
    usd = Decimal(str(usd or 0))
    charged = usd if paid else Decimal('0')
    db.execute('INSERT INTO nexus_costs(id,agent,kind,provider,model,units,usd_micros,try_minor,paid,estimated,ref,day,month,stamp)'
               ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
               (uid(), agent, kind, provider, model or '', str(units)[:80], int(usd * 1_000_000),
                try_minor_from_usd(db, charged), 1 if paid else 0, 1 if estimated else 0, str(ref)[:80], today(), month(), epoch()))


def spent(db, *, agent=None, kind=None, period='day', basis='all'):
    """TL toplamı (kuruş). basis: all (limit denetimi; tahminler dahil, temkinli) · gercek (sağlayıcı faturasına dayanan
    ücretli kayıt) · tahmini (süreden hesaplanan, sağlayıcıdan doğrulanmamış). Ücretsiz katman kayıtları her zaman 0 TL'dir."""
    column, value = ('day', today()) if period == 'day' else ('month', month())
    sql = f'SELECT COALESCE(SUM(try_minor),0) FROM nexus_costs WHERE {column}=?'
    if basis == 'gercek':
        sql += ' AND paid=1 AND estimated=0'
    elif basis == 'tahmini':
        sql += ' AND paid=1 AND estimated=1'
    params = [value]
    if agent:
        sql += ' AND agent=?'
        params.append(agent)
    if kind:
        sql += ' AND kind=?'
        params.append(kind)
    return int(db.execute(sql, params).fetchone()[0])


def llm_calls_today(db, agent):
    return int(db.execute("SELECT COUNT(*) FROM nexus_costs WHERE day=? AND agent=? AND kind='llm'",
                          (today(), agent)).fetchone()[0])


class LimitReached(RuntimeError):
    pass


def money_split(db, *, agent=None, period='day'):
    """Ekranlar için: gerçek ücretli harcama ve (varsa) ayrı gösterilen tahmini tutar."""
    real = spent(db, agent=agent, period=period, basis='gercek')
    estimate = spent(db, agent=agent, period=period, basis='tahmini')
    return f'{money(real)} gerçek' + (f' · {money(estimate)} tahmini' if estimate else '')


def check_budget(db, reserve_try_minor=0, config=None):
    """Günlük ve aylık toplam limit (telefon + ücretli model). Aşılırsa harcama yapılmaz. Kilit açıkken limit 0 TL."""
    config = config or settings(db)
    if config.get('paid_lock'):
        raise LimitReached('Ücretli kullanım kilitli (günlük ve aylık limit 0 TL).')
    if spent(db) + reserve_try_minor > int(config['daily_limit_try_minor']):
        raise LimitReached('Günlük harcama limitine ulaşıldı.')
    if spent(db, period='month') + reserve_try_minor > int(config['monthly_limit_try_minor']):
        raise LimitReached('Aylık harcama limitine ulaşıldı.')


def money(minor):
    value = Decimal(int(minor or 0)) / 100
    text = f'{value:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
    return text + ' TL'


def mask_phone(number):
    digits = ''.join(ch for ch in str(number or '') if ch.isdigit())
    return ('•••• ' + digits[-4:]) if len(digits) >= 4 else ''


def phone_hash(number):
    digits = ''.join(ch for ch in str(number or '') if ch.isdigit())
    if digits.startswith('90') and len(digits) == 12:
        digits = digits[2:]
    elif digits.startswith('0') and len(digits) == 11:
        digits = digits[1:]
    key = os.getenv('ERNASA_NEXUS_HASH_KEY', '') or 'ernasa-nexus'
    return hmac.new(key.encode(), digits.encode(), hashlib.sha256).hexdigest() if digits else ''


def in_call_hours(config, moment=None):
    from ..demo import FIXED_HOLIDAYS, holidays
    moment = (moment or now()).astimezone(ISTANBUL)
    if moment.weekday() >= 5 or moment.strftime('%m-%d') in FIXED_HOLIDAYS or moment.date().isoformat() in holidays():
        return False
    start, end = config['call_hours']
    return start <= moment.strftime('%H:%M') < end


def days_ago(days):
    return epoch() - int(timedelta(days=days).total_seconds())
