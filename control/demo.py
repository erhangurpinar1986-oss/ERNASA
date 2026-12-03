"""Demo talepleri: kurumsal siteden gelen uzaktan demo görüşmesi talepleri.

Kayıt kaynağı CONTROL veritabanıdır. Kurumsal site (backend) talebi yalnız yerel, anahtarlı
iç köprü (/internal/ik, operation=demo_*) üzerinden iletir. Bu modül fiyat, teklif, komisyon
veya tahsilat kaydına dokunmaz; e-posta ya da ödeme sağlayıcısı çağırmaz.

KVKK: açık rıza sürümü ve zamanı saklanır, ham IP saklanmaz (yalnız anahtarlı özet),
saklama süresi dolan pasif kayıtlar kurucu kararıyla anonimleştirilir.
"""
from datetime import date, datetime, time, timedelta, timezone
from html import escape
import os
import re
import secrets
import threading
from urllib.parse import quote, urlsplit

from . import sales
from .ik_bridge import ISTANBUL

OPERATIONS = ('demo_slots', 'demo_create', 'demo_boru_list')
SALES_ACTIONS = ('demo_assign', 'demo_status', 'demo_anonymize')

# Yalnız gerçekten sunulan / CONTROL ürün kataloğunda bulunan ürünler. Fiyat bilgisi içermez.
PRODUCTS = {
    'hr_flow': 'ERNASA HR FLOW + ATS — aday takip, yapay zekâ destekli yazılı mülakat ve İK karar desteği',
    'education': 'ERNASA Eğitim Platformu — eğitim atama, ilerleme takibi ve bilgi ölçme',
    'ozel-cozum': 'Kuruma özel yazılım veya otomasyon ihtiyacı',
}
STATUS = {
    'yeni': 'Yeni talep',
    'iletisime_gecildi': 'İletişime geçildi',
    'planlandi': 'Görüşme planlandı',
    'tamamlandi': 'Görüşme tamamlandı',
    'iptal': 'İptal edildi',
}
ACTIVE = ('yeni', 'iletisime_gecildi', 'planlandi')
SLOT_TIMES = ('10:00', '11:00', '14:00', '15:00', '16:00')
SLOT_MINUTES = 45
WINDOW_DAYS = 21
MIN_LEAD_HOURS = 18
RETENTION_DAYS = 365
KVKK_VERSION = '2026-12-demo-v1'
MEETING_HOSTS = ('meet.google.com', 'teams.microsoft.com', 'teams.live.com', 'zoom.us', 'meet.jit.si')
FREE_MAIL = frozenset((
    'gmail.com', 'googlemail.com', 'hotmail.com', 'hotmail.com.tr', 'outlook.com', 'outlook.com.tr', 'live.com',
    'msn.com', 'yahoo.com', 'yahoo.com.tr', 'ymail.com', 'icloud.com', 'me.com', 'mac.com', 'yandex.com',
    'yandex.com.tr', 'yandex.ru', 'mail.ru', 'aol.com', 'gmx.com', 'gmx.net', 'proton.me', 'protonmail.com',
    'mynet.com', 'windowslive.com', 'zoho.com', 'tutanota.com', 'mail.com'))
# Sabit tarihli resmî tatiller; dinî bayramlar ERNASA_DEMO_TATILLER ile (YYYY-AA-GG,...) eklenir.
FIXED_HOLIDAYS = ('01-01', '04-23', '05-01', '05-19', '07-15', '08-30', '10-29')
DAYS = ('Pazartesi', 'Salı', 'Çarşamba', 'Perşembe', 'Cuma', 'Cumartesi', 'Pazar')
MONTHS = ('Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran', 'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık')

DDL = (
    """CREATE TABLE IF NOT EXISTS demo_requests(
 id TEXT PRIMARY KEY, ref TEXT NOT NULL UNIQUE, created TEXT NOT NULL,
 company TEXT NOT NULL, contact TEXT NOT NULL, email TEXT NOT NULL, phone TEXT NOT NULL,
 product TEXT NOT NULL, slot TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL DEFAULT 'yeni' CHECK(status IN ('yeni','iletisime_gecildi','planlandi','tamamlandi','iptal')),
 owner_id TEXT NOT NULL DEFAULT '', meeting_url TEXT NOT NULL DEFAULT '',
 kvkk_version TEXT NOT NULL, kvkk_at TEXT NOT NULL, marketing_consent INTEGER NOT NULL DEFAULT 0 CHECK(marketing_consent IN (0,1)),
 ip_hash TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT '', updated TEXT NOT NULL,
 anonymized INTEGER NOT NULL DEFAULT 0 CHECK(anonymized IN (0,1)))""",
    "CREATE UNIQUE INDEX IF NOT EXISTS demo_active_slot ON demo_requests(slot) "
    "WHERE status IN ('yeni','iletisime_gecildi','planlandi')",
    "CREATE INDEX IF NOT EXISTS demo_requests_ip ON demo_requests(ip_hash,created)",
    "CREATE INDEX IF NOT EXISTS demo_requests_owner ON demo_requests(owner_id)",
    """CREATE TABLE IF NOT EXISTS demo_events(
 id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES demo_requests(id),
 actor TEXT NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', stamp TEXT NOT NULL)""",
)
_ready = set()
_lock = threading.Lock()

fail = sales.fail


def install(db):
    for statement in DDL:
        db.execute(statement)


def ensure_schema(server):
    """Idempotent, additive DDL on a separate connection (same pattern as account_security)."""
    from . import app as c
    key = repr(server.db_path)
    if key in _ready:
        return
    with _lock:
        if key in _ready:
            return
        db = c.connect(server.db_path)
        try:
            if hasattr(db, 'raw'):
                with db.raw, db.raw.cursor() as cursor:
                    cursor.execute('SELECT pg_advisory_xact_lock(184093, 47640)')
                    for statement in DDL:
                        cursor.execute(statement)
            else:
                install(db)
                db.commit()
        finally:
            db.close()
        _ready.add(key)


def now_utc():
    return datetime.now(timezone.utc)


def holidays():
    extra = {d.strip() for d in os.getenv('ERNASA_DEMO_TATILLER', '').split(',') if re.fullmatch(r'\d{4}-\d{2}-\d{2}', d.strip())}
    return extra


def day_label(day):
    return f'{DAYS[day.weekday()]} {day.day} {MONTHS[day.month - 1]}'


def slot_label(slot):
    day, clock = slot.split('T')
    return f'{day_label(date.fromisoformat(day))}, {clock} (Türkiye saati)'


def candidate_slots(now=None):
    now = (now or now_utc()).astimezone(ISTANBUL)
    earliest = now + timedelta(hours=MIN_LEAD_HOURS)
    extra = holidays()
    for offset in range(1, WINDOW_DAYS + 1):
        day = (now + timedelta(days=offset)).date()
        if day.weekday() >= 5 or day.strftime('%m-%d') in FIXED_HOLIDAYS or day.isoformat() in extra:
            continue
        for clock in SLOT_TIMES:
            start = datetime.combine(day, time.fromisoformat(clock), ISTANBUL)
            if start >= earliest:
                yield f'{day.isoformat()}T{clock}'


def booked(db):
    marks = ','.join('?' * len(ACTIVE))
    return {r[0] for r in db.execute(f'SELECT slot FROM demo_requests WHERE status IN ({marks})', ACTIVE).fetchall()}


def slots(db, now=None):
    taken = booked(db)
    days = {}
    for slot in candidate_slots(now):
        if slot not in taken:
            day, clock = slot.split('T')
            days.setdefault(day, []).append(clock)
    return [{'tarih': day, 'gun': day_label(date.fromisoformat(day)), 'saatler': times} for day, times in days.items()]


def clean(data, key, label, limit, required=True):
    value = data.get(key, '')
    if not isinstance(value, str):
        fail(f'{label} okunamadı.', 422)
    value = re.sub(r'\s+', ' ', value).strip()
    if re.search(r'[\x00-\x1f\x7f<>]', value):
        fail(f'{label} geçersiz karakter içeriyor.', 422)
    if required and not value:
        fail(f'{label} gerekli.', 422)
    if len(value) > limit:
        fail(f'{label} en çok {limit} karakter olabilir.', 422)
    return value


def corporate_email(value):
    value = value.strip().lower()
    if len(value) > 160 or not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}", value):
        fail('Geçerli bir kurumsal e-posta adresi girin.', 422)
    if value.split('@', 1)[1] in FREE_MAIL:
        fail('Lütfen firmanıza ait kurumsal e-posta adresini kullanın (ör. ad@firmaniz.com).', 422)
    return value


def phone_number(value):
    digits = re.sub(r'[\s().-]', '', value)
    if digits.startswith('+90'):
        digits = digits[3:]
    elif digits.startswith('0090'):
        digits = digits[4:]
    elif digits.startswith('0'):
        digits = digits[1:]
    elif digits.startswith('+'):
        if not re.fullmatch(r'\+[1-9]\d{7,14}', digits):
            fail('Telefon numarası geçersiz.', 422)
        return digits
    if not re.fullmatch(r'[2-58]\d{9}', digits):
        fail('Telefon numarasını 0 5XX XXX XX XX biçiminde girin.', 422)
    return '+90' + digits


LEGAL_SUFFIX = re.compile(r'\b(a\.?\s?ş|ltd|şti|limited|şirketi|anonim|ticaret|sanayi|san|tic|ve|holding|inc|llc|gmbh)\b\.?', re.I)


def company_key(name):
    """Firma adını karşılaştırma için sadeleştirir: 'Örnek Lojistik A.Ş.' ile 'ÖRNEK LOJİSTİK' aynı kabul edilir."""
    value = name.replace('İ', 'i').replace('I', 'ı').lower()
    value = LEGAL_SUFFIX.sub(' ', value)
    return re.sub(r'[^0-9a-zçğıöşü]+', '', value)


def event(db, request_id, actor, name, detail=''):
    db.execute('INSERT INTO demo_events VALUES(?,?,?,?,?,?)',
               (sales.uid(), request_id, actor, name, detail[:300], sales.stamp()))


def create(db, data, now=None):
    now = now or now_utc()
    if data.get('kvkk') != '1':
        fail('Devam etmek için KVKK aydınlatma metnini onaylamanız gerekir.', 422)
    company = clean(data, 'firma', 'Firma adı', 160)
    contact = clean(data, 'yetkili', 'Yetkili adı', 120)
    if len(contact) < 3:
        fail('Yetkili adı en az 3 karakter olmalıdır.', 422)
    email = corporate_email(clean(data, 'eposta', 'E-posta', 160))
    phone = phone_number(clean(data, 'telefon', 'Telefon', 30))
    product = data.get('urun', '')
    if product not in PRODUCTS:
        fail('İlgilendiğiniz ürünü listeden seçin.', 422)
    note = clean(data, 'not', 'Not', 600, required=False)
    slot = data.get('slot', '')
    if slot not in set(candidate_slots(now)):
        fail('Seçilen gün ve saat uygun değil. Lütfen listeden yeni bir zaman seçin.', 422)
    ip_hash = data.get('ip_hash', '')
    if not re.fullmatch(r'[0-9a-f]{64}', ip_hash):
        fail('İstek kaynağı doğrulanamadı.', 400)
    source = clean(data, 'kaynak', 'Kaynak', 60, required=False)
    hour_ago, day_ago = (now - timedelta(hours=1)).isoformat(), (now - timedelta(days=1)).isoformat()
    recent = db.execute('SELECT count(*) FROM demo_requests WHERE ip_hash=? AND created>=?', (ip_hash, hour_ago)).fetchone()[0]
    daily = db.execute('SELECT count(*) FROM demo_requests WHERE ip_hash=? AND created>=?', (ip_hash, day_ago)).fetchone()[0]
    if recent >= 3 or daily >= 8:
        fail('Kısa sürede çok sayıda talep gönderildi. Lütfen daha sonra tekrar deneyin.', 429)
    marks = ','.join('?' * len(ACTIVE))
    if db.execute(f'SELECT 1 FROM demo_requests WHERE email=? AND status IN ({marks})', (email, *ACTIVE)).fetchone():
        fail('Bu e-posta adresiyle bekleyen bir demo talebiniz bulunuyor. Ekibimiz sizinle iletişime geçecek.', 409)
    if db.execute(f'SELECT 1 FROM demo_requests WHERE phone=? AND status IN ({marks})', (phone, *ACTIVE)).fetchone():
        fail('Bu telefon numarasıyla bekleyen bir demo talebi bulunuyor. Ekibimiz sizinle iletişime geçecek.', 409)
    key = company_key(company)
    rows = db.execute(f'SELECT company FROM demo_requests WHERE product=? AND status IN ({marks})', (product, *ACTIVE)).fetchall()
    if any(company_key(r[0]) == key for r in rows):
        fail('Firmanız adına bu ürün için bekleyen bir demo talebi bulunuyor. Ekibimiz sizinle iletişime geçecek.', 409)
    domain = email.split('@', 1)[1]
    if db.execute(f"SELECT 1 FROM demo_requests WHERE product=? AND email LIKE ? AND status IN ({marks})", (product, '%@' + domain, *ACTIVE)).fetchone():
        fail('Firmanızın e-posta alan adından bu ürün için bekleyen bir demo talebi bulunuyor. Ekibimiz sizinle iletişime geçecek.', 409)
    if slot in booked(db):
        fail('Seçtiğiniz saat az önce doldu. Lütfen başka bir saat seçin.', 409)
    target, ref = sales.uid(), 'DT-' + ''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(6))
    stamp = now.isoformat()
    db.execute('INSERT INTO demo_requests(id,ref,created,company,contact,email,phone,product,slot,note,status,owner_id,'
               'meeting_url,kvkk_version,kvkk_at,marketing_consent,ip_hash,source,updated,anonymized) '
               "VALUES(?,?,?,?,?,?,?,?,?,?,'yeni','','',?,?,?,?,?,?,0)",
               (target, ref, stamp, company, contact, email, phone, product, slot, note,
                KVKK_VERSION, stamp, 1 if data.get('iletisim_izni') == '1' else 0, ip_hash, source, stamp))
    event(db, target, 'site', 'created', product)
    return {'ref': ref, 'slot': slot, 'slot_label': slot_label(slot), 'urun': PRODUCTS[product],
            'firma': company, 'yetkili': contact, 'eposta': email}


def respond(db, data):
    operation = data.get('operation')
    if operation == 'demo_slots':
        return {'slots': slots(db), 'urunler': PRODUCTS, 'kvkk_surum': KVKK_VERSION}
    if operation == 'demo_create':
        return create(db, data)
    if operation == 'demo_boru_list':
        return {'talepler': boru_list(db)}
    fail('İşlem bulunamadı.', 404)


def boru_list(db, now=None):
    """BÖRÜ için salt okunur özet: kişi adı, e-posta, telefon ve not İÇERMEZ."""
    since = ((now or now_utc()) - timedelta(days=60)).isoformat()
    rows = db.execute('SELECT ref,created,company,product,slot,status,owner_id,meeting_url FROM demo_requests '
                      'WHERE anonymized=0 AND (created>=? OR status IN (?,?,?)) ORDER BY slot', (since, *ACTIVE)).fetchall()
    return [{'ref': r['ref'], 'firma': r['company'], 'urun': PRODUCTS.get(r['product'], r['product']), 'zaman': r['slot'],
             'zaman_metin': slot_label(r['slot']), 'durum': r['status'], 'durum_metin': STATUS[r['status']], 'olusturma': r['created'][:16],
             'sorumlu_atandi': bool(r['owner_id']), 'baglanti_hazir': bool(r['meeting_url'])} for r in rows]


def meeting_link(value):
    value = value.strip()
    if not value:
        return ''
    parts = urlsplit(value)
    host = (parts.hostname or '').lower()
    if (parts.scheme != 'https' or parts.username or parts.password or len(value) > 300
            or not any(host == h or host.endswith('.' + h) for h in MEETING_HOSTS)):
        fail('Görüşme bağlantısı Google Meet, Microsoft Teams, Zoom veya Jitsi için https bağlantısı olmalıdır.', 422)
    return value


def owned(db, actor, target):
    row = db.execute('SELECT * FROM demo_requests WHERE id=? AND anonymized=0', (target,)).fetchone()
    if not row or (not actor.founder and row['owner_id'] != actor.id):
        fail('Demo talebi bulunamadı.', 404)
    return row


def command(db, actor, data):
    action = data.get('action')
    who = 'kurucu' if actor.founder else actor.id
    if action == 'demo_assign':
        sales.admin(actor)
        row = owned(db, actor, clean(data, 'id', 'Talep', 32))
        owner = clean(data, 'owner_id', 'Temsilci', 32, required=False)
        if owner and not db.execute('SELECT 1 FROM sales_accounts WHERE id=? AND active=1', (owner,)).fetchone():
            fail('Aktif satış temsilcisi bulunamadı.', 404)
        db.execute('UPDATE demo_requests SET owner_id=?,updated=? WHERE id=?', (owner, sales.stamp(), row['id']))
        event(db, row['id'], who, 'assigned', owner or 'kurucu')
        return {'id': row['id'], 'owner_id': owner}
    if action == 'demo_status':
        row = owned(db, actor, clean(data, 'id', 'Talep', 32))
        status = data.get('status', '')
        if status not in STATUS:
            fail('Durum geçersiz.', 422)
        if row['status'] in ('tamamlandi', 'iptal'):
            fail('Kapanmış talep yeniden açılamaz; yeni talep oluşturulmalıdır.', 409)
        url = meeting_link(data.get('meeting_url', '') or row['meeting_url'])
        if status == 'planlandi' and not url:
            fail('Görüşmeyi planlamak için uzaktan görüşme bağlantısı girin.', 422)
        note = clean(data, 'note', 'Not', 300, required=False)
        db.execute('UPDATE demo_requests SET status=?,meeting_url=?,updated=? WHERE id=?', (status, url, sales.stamp(), row['id']))
        event(db, row['id'], who, 'status:' + status, note)
        return {'id': row['id'], 'status': status}
    if action == 'demo_anonymize':
        sales.admin(actor)
        limit = (now_utc() - timedelta(days=RETENTION_DAYS)).isoformat()
        rows = db.execute("SELECT id FROM demo_requests WHERE anonymized=0 AND status IN ('tamamlandi','iptal') AND updated<?", (limit,)).fetchall()
        for row in rows:
            db.execute("UPDATE demo_requests SET company='[anonim]',contact='[anonim]',email=?,phone='',note='',"
                       "meeting_url='',ip_hash='',anonymized=1 WHERE id=?", ('anonim-' + row['id'] + '@invalid', row['id']))
            event(db, row['id'], who, 'anonymized')
        return {'anonimlestirilen': len(rows)}
    fail('İşlem bulunamadı.', 404)


def visible(db, actor):
    if actor.founder:
        return db.execute('SELECT * FROM demo_requests WHERE anonymized=0 ORDER BY slot').fetchall()
    return db.execute('SELECT * FROM demo_requests WHERE anonymized=0 AND owner_id=? ORDER BY slot', (actor.id,)).fetchall()


def confirmation_mail(row):
    subject = f'ERNASA demo görüşmeniz planlandı ({row["ref"]})'
    body = (f'Merhaba {row["contact"]},\n\n{PRODUCTS.get(row["product"], "ERNASA")} demo görüşmeniz '
            f'{slot_label(row["slot"])} için planlanmıştır. Görüşme uzaktan yapılacaktır.\n\n'
            f'Görüşme bağlantısı: {row["meeting_url"]}\n\nSaygılarımızla,\nERNASA')
    return f'mailto:{quote(row["email"])}?subject={quote(subject)}&body={quote(body)}'


def sales_section(c, db, actor, f, inp, options):
    rows = visible(db, actor)
    reps = db.execute('SELECT id,name FROM sales_accounts WHERE active=1 ORDER BY name').fetchall() if actor.founder else []
    rep_name = {r['id']: r['name'] for r in reps}
    open_count = sum(r['status'] == 'yeni' for r in rows)
    intro = ('<p>Kurumsal sitedeki “Demo Talep Et” formundan gelen talepler. Görüşmeler uzaktan yapılır. '
             'Bu ekran fiyat, teklif veya komisyon kaydı oluşturmaz.</p>'
             f'<p><strong>{open_count}</strong> yeni talep yanıt bekliyor.</p>')
    if actor.founder:
        intro += f('demo_anonymize', '', f'{RETENTION_DAYS} günü geçen kapalı talepleri anonimleştir')
    else:
        intro += '<p>Yalnız size atanan talepleri görürsünüz.</p>'
    status_options = [(k, v) for k, v in STATUS.items()]
    table_rows = []
    for r in rows:
        who = c.e(rep_name.get(r['owner_id'], 'Kurucu' if not r['owner_id'] else r['owner_id']))
        actions = ''
        if r['status'] not in ('tamamlandi', 'iptal'):
            actions = f('demo_status', c.hidden('id', r['id']) + options('status', 'Durum', status_options)
                        + inp('meeting_url', 'Görüşme bağlantısı (https)', 'url', False) + inp('note', 'Not', 'text', False), 'Güncelle')
            if actor.founder:
                actions += f('demo_assign', c.hidden('id', r['id']) + options('owner_id', 'Temsilci', [('', 'Kurucu (atanmamış)')] + [(x['id'], x['name']) for x in reps]), 'Ata')
        if r['status'] == 'planlandi' and r['meeting_url']:
            actions += f'<p><a href="{escape(confirmation_mail(r), quote=True)}">Onay e-postasını hazırla</a></p>'
        table_rows.append([
            f'<strong>{c.e(r["ref"])}</strong><br><small>{c.e(r["created"][:16].replace("T", " "))}</small>',
            f'{c.e(r["company"])}<br><small>{c.e(r["contact"])}</small>',
            f'<a href="mailto:{escape(r["email"], quote=True)}">{c.e(r["email"])}</a><br><small>{c.e(r["phone"])}</small>',
            c.e(PRODUCTS.get(r['product'], r['product'])),
            c.e(slot_label(r['slot'])),
            c.e(STATUS[r['status']]) + (f'<br><small>{c.e(r["note"])}</small>' if r['note'] else ''),
            who, actions])
    table = (c.table(('Talep', 'Firma / yetkili', 'İletişim', 'Ürün', 'İstenen zaman', 'Durum', 'Sorumlu', 'İşlem'), table_rows)
             if table_rows else '<p class="sales-empty" role="status">Henüz demo talebi yok.</p>')
    return c.card('Demo talepleri', intro) + c.card('Talepler', table)
