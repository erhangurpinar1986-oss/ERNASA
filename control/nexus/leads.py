"""NOVA → LARA: müşteri adayı kaydı, iletişim uygunluğu, onaylı arama kuyruğu ve merkezi ret listesi.

Kaynak: zamanlanmış NOVA Veri Havuzu görevinin ürettiği JSON (CONTROL › NOVA › Toplu içe aktar biçimi).
Kurallar
- Yalnız kurumsal kanal: cep telefonu (05xx), kişisel e-posta, kişi adı kaydedilmez.
- Mükerrer kayıt: firma anahtarı (ticari unvan sadeleştirilmiş) veya alan adı eşleşmesi.
- Ret listesi telefon / alan adı / firma düzeyinde, özet değerle tutulur ve silinemez (veritabanı tetikleyicisi).
- Arama yalnız: A kategorisi + kurumsal sabit hat + İYS kontrolü yapılmış + ret listesinde yok + kurucu onaylı.
"""
import hashlib
import json
import re
from urllib.parse import urlsplit

from . import store
from ..demo import FREE_MAIL, company_key

MAX_IMPORT = 2000
PERSONAL_MAIL = re.compile(r'^[a-zçğıöşü]+[._][a-zçğıöşü]+@', re.I)


class ImportError_(ValueError):
    pass


def domain_of(website, email=''):
    host = ''
    if website:
        value = website if '://' in website else 'https://' + website
        host = (urlsplit(value).hostname or '').lower()
    if not host and email and '@' in email:
        host = email.split('@', 1)[1].lower()
    return host[4:] if host.startswith('www.') else host


def normalize_phone(value):
    """Kurumsal sabit hat/0850/444 → +90XXXXXXXXXX; cep telefonu ve geçersiz numara → ''."""
    digits = re.sub(r'\D', '', str(value or ''))
    if digits.startswith('90') and len(digits) == 12:
        digits = digits[2:]
    elif digits.startswith('0') and len(digits) == 11:
        digits = digits[1:]
    if len(digits) == 7 and digits.startswith('444'):
        return '+90' + digits  # 444 XX XX
    if len(digits) != 10 or digits.startswith('5'):
        return ''
    if not digits[0] in '2348':
        return ''
    return '+90' + digits


def corporate_email(email, domain):
    email = str(email or '').strip().lower()
    if not email or '@' not in email or len(email) > 160:
        return ''
    host = email.split('@', 1)[1]
    if host in FREE_MAIL or PERSONAL_MAIL.match(email):
        return ''
    if domain and host != domain and not host.endswith('.' + domain):
        return ''
    return email


def _text(record, key, limit=300):
    value = record.get(key, '')
    return re.sub(r'[\x00-\x1f\x7f<>]', ' ', str(value if value is not None else '')).strip()[:limit]


def import_records(db, payload, actor):
    """NOVA JSON'u (liste veya {'firms':[...]}) içe aktarır. Dönen: eklenen/güncellenen/atlanan sayıları."""
    if isinstance(payload, (str, bytes)):
        try:
            payload = json.loads(payload)
        except ValueError as exc:
            raise ImportError_('JSON okunamadı.') from exc
    if isinstance(payload, dict):
        payload = payload.get('firms') or payload.get('kayitlar') or payload.get('records') or []
    if not isinstance(payload, list):
        raise ImportError_('Liste biçiminde kayıt bekleniyor.')
    if len(payload) > MAX_IMPORT:
        raise ImportError_(f'Tek seferde en çok {MAX_IMPORT} kayıt içe aktarılabilir.')
    added = updated = skipped = 0
    now = store.epoch()
    for record in payload:
        if not isinstance(record, dict):
            skipped += 1
            continue
        name = _text(record, 'legal_name', 200)
        key = company_key(name) if name else ''
        if not key:
            skipped += 1
            continue
        domain = domain_of(_text(record, 'website'), _text(record, 'email'))
        phone = normalize_phone(record.get('phone'))
        email = corporate_email(record.get('email'), domain)
        category = _text(record, 'category', 1).upper()
        category = category if category in ('A', 'B', 'C') else 'C'
        try:
            score = max(0, min(int(record.get('sales_score') or 0), 100))
        except (TypeError, ValueError):
            score = 0
        values = {
            'domain': domain, 'legal_name': name, 'sector': _text(record, 'sector', 120), 'city': _text(record, 'city', 60),
            'segment': _text(record, 'segment', 40), 'category': category, 'score': score, 'email': email,
            'phone': phone, 'phone_hash': store.phone_hash(phone) if phone else '',
            'phone_source_url': _text(record, 'phone_source_url', 400) if phone else '',
            'source_url': _text(record, 'source_url', 400), 'hr_role_title': _text(record, 'hr_role_title', 120),
            'sales_approach': _text(record, 'sales_approach', 600), 'suggested_package': _text(record, 'suggested_package', 20),
            'verified_on': _text(record, 'verified_on', 10),
        }
        existing = db.execute('SELECT * FROM nexus_leads WHERE company_key=?', (key,)).fetchone()
        if existing is None and domain:
            existing = db.execute('SELECT * FROM nexus_leads WHERE domain=?', (domain,)).fetchone()
        if existing is None:
            db.execute('INSERT INTO nexus_leads(id,company_key,domain,legal_name,sector,city,segment,category,score,email,phone,'
                       'phone_hash,phone_source_url,source_url,hr_role_title,sales_approach,suggested_package,verified_on,'
                       'created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (store.uid(), key, *values.values(), now, now))
            added += 1
        else:
            # Kanıtla güncelleme: boş alanlar mevcut değeri silmez; arama durumu ve ret korunur.
            merged = {k: (v if v not in ('', 0) else existing[k]) for k, v in values.items()}
            merged['legal_name'] = existing['legal_name'] or name  # ilk doğrulanan ticari unvan korunur
            if existing['category'] < merged['category']:  # A < B < C: kategori düşürülmez
                merged['category'] = existing['category']
            db.execute('UPDATE nexus_leads SET ' + ','.join(f'{k}=?' for k in merged) + ',updated_at=? WHERE id=?',
                       (*merged.values(), now, existing['id']))
            updated += 1
    store.audit(db, actor, 'nova_ice_aktarma', '', f'eklenen={added} güncellenen={updated} atlanan={skipped}')
    return {'added': added, 'updated': updated, 'skipped': skipped}


def _hash(kind, value):
    if kind == 'telefon':
        return store.phone_hash(value)
    return hashlib.sha256(str(value).strip().lower().encode()).hexdigest()


def suppressed(db, *, phone='', domain='', name=''):
    checks = []
    if phone:
        checks.append(('telefon', store.phone_hash(phone)))
    if domain:
        checks.append(('alan_adi', _hash('alan_adi', domain)))
    if name:
        checks.append(('firma', _hash('firma', company_key(name))))
    for kind, value in checks:
        if value and db.execute('SELECT 1 FROM nexus_suppressions WHERE kind=? AND value_hash=?', (kind, value)).fetchone():
            return True
    return False


def suppress(db, *, phone='', domain='', name='', reason, source):
    """Kalıcı ret: aynı değer tekrar eklenirse sessizce geçilir (kayıt değişmez/silinmez)."""
    items = []
    if phone:
        items.append(('telefon', store.phone_hash(phone)))
    if domain:
        items.append(('alan_adi', _hash('alan_adi', domain)))
    if name:
        items.append(('firma', _hash('firma', company_key(name))))
    for kind, value in items:
        if value:
            db.execute('INSERT INTO nexus_suppressions(id,kind,value_hash,reason,source,stamp) VALUES(?,?,?,?,?,?) '
                       'ON CONFLICT (kind, value_hash) DO NOTHING', (store.uid(), kind, value, reason[:200], source[:60], store.epoch()))
    if domain or name:
        db.execute("UPDATE nexus_leads SET call_status='ret',reason=?,updated_at=? WHERE domain=? OR company_key=?",
                   (reason[:200], store.epoch(), domain or '\x00', company_key(name) if name else '\x00'))
    if phone:
        db.execute("UPDATE nexus_leads SET call_status='ret',reason=?,updated_at=? WHERE phone_hash=?",
                   (reason[:200], store.epoch(), store.phone_hash(phone)))


def call_block_reason(db, lead, config, *, for_queue=False):
    """None → aranabilir. Aksi hâlde Türkçe gerekçe."""
    if lead['category'] != 'A':
        return 'A kategorisi değil (iletişim kanalı/ihtiyaç doğrulanmadı)'
    if not lead['phone']:
        return 'Kurumsal sabit hat yok (cep telefonu aranmaz)'
    if suppressed(db, phone=lead['phone'], domain=lead['domain'], name=lead['legal_name']):
        return 'Ret listesinde'
    if lead['call_status'] in ('ret', 'ilgilenmiyor', 'demo', 'temsilcide'):
        return 'Firma süreci kapalı veya temsilcide'
    if not int(lead['iys_checked']):
        return 'İYS/ret kontrolü kurucu tarafından işaretlenmedi'
    if int(lead['attempts']) >= int(config['max_attempts']):
        return 'Deneme sınırı doldu'
    if lead['last_call_at'] and int(lead['last_call_at']) > store.days_ago(int(config['retry_days'])) and not (
            lead['followup_on'] and lead['followup_on'] <= store.today()):
        return f"Son {config['retry_days']} gün içinde arandı"
    if not for_queue and lead['call_status'] != 'onayli':
        return 'Kurucu arama onayı yok'
    return None


def approve(db, lead_ids, actor):
    count = 0
    for lead_id in lead_ids:
        cursor = db.execute("UPDATE nexus_leads SET call_status='onayli',updated_at=? WHERE id=? AND call_status='onay_bekliyor'",
                            (store.epoch(), lead_id))
        count += cursor.rowcount or 0
    store.audit(db, actor, 'arama_listesi_onay', '', f'{count} firma')
    return count


def reject(db, lead_ids, actor):
    for lead_id in lead_ids:
        db.execute("UPDATE nexus_leads SET call_status='yeni',updated_at=? WHERE id=? AND call_status='onay_bekliyor'",
                   (store.epoch(), lead_id))
    store.audit(db, actor, 'arama_listesi_ret', '', f'{len(lead_ids)} firma')
