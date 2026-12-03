"""ERNASA CONTROL — BÖRÜ güvenli salt okunur API.

ERNASA BÖRÜ (kurucunun kişisel yapay zekâ kontrol merkezi) CEO paneli ve satış asistanı için CONTROL'den
yalnızca okuma yapar. Fiyat, paket limiti ve komisyon kuralları BÖRÜ'de tutulmaz; burada, mevcut
billing_catalog ve commission_report modüllerinden olduğu gibi okunur (bu modül onları değiştirmez).

Güvenlik
- Varsayılan KAPALI: ERNASA_BORU_API_ENABLED=1 olmadıkça her istek 404 alır.
- Yalnızca GET; diğer yöntemler 405.
- Süreli ve iptal edilebilir anahtarlar: veritabanında yalnızca SHA-256 özeti tutulur; en fazla 90 gün;
  `python -m control.boru_api revoke <id>` ile anında iptal.
- Yetki kapsamları (scope): overview, catalog, pipeline. Anahtar yalnızca kendisine verilen kapsamı okur.
- İstek sınırlaması: anahtar başına dakikada 60 istek; IP başına dakikada 10 hatalı kimlik denemesi → 429.
- Denetim kaydı: her istek (başarılı/başarısız) boru_api_audit tablosuna yazılır (anahtarın kendisi yazılmaz).
- Yanıtlar kişisel veri içermez (aday, kullanıcı e-postası, telefon, şifre, oturum yok).

Anahtar yönetimi (yalnızca sunucuya erişimi olan kurucu):
    python -m control.boru_api create --label "BÖRÜ" --days 30 --scopes overview,catalog [--db control.sqlite3]
    python -m control.boru_api list
    python -m control.boru_api revoke <anahtar_id>
PostgreSQL için ERNASA_CONTROL_DATABASE_URL ortam değişkeni kullanılır (CONTROL ile aynı).
"""
import argparse
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from contextlib import closing
from datetime import date, timedelta

PREFIX = '/api/boru/v1/'
SCOPES = ('overview', 'catalog', 'pipeline')
MAX_DAYS = 90
RATE_PER_MIN = 60
FAIL_PER_MIN = 10
JSON_TYPE = 'application/json; charset=utf-8'

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS boru_api_keys(
        id TEXT PRIMARY KEY, key_hash TEXT UNIQUE NOT NULL, label TEXT NOT NULL, scopes TEXT NOT NULL,
        created_at BIGINT NOT NULL, expires_at BIGINT NOT NULL, revoked_at BIGINT, last_used_at BIGINT, created_by TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS boru_api_audit(
        id TEXT PRIMARY KEY, key_id TEXT, endpoint TEXT NOT NULL, status INTEGER NOT NULL,
        client TEXT NOT NULL, stamp BIGINT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS boru_api_audit_stamp ON boru_api_audit(stamp)",
)

_lock = threading.Lock()
_hits = {}   # key_id -> [zaman damgaları]
_fails = {}  # istemci -> [zaman damgaları]


def enabled():
    return os.getenv('ERNASA_BORU_API_ENABLED', '') == '1'


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


_schema_ready = set()


def _db_key(db):
    if hasattr(db, 'raw'):
        return 'postgres'
    return repr(tuple(tuple(r) for r in db.execute('PRAGMA database_list').fetchall()))


def ensure_schema(db):
    """Tablolar her veritabanı için süreç başına bir kez kurulur (her istekte DDL çalıştırmaz)."""
    key = _db_key(db)
    if key in _schema_ready:
        return
    for stmt in SCHEMA:
        db.execute(stmt)
    db.commit()
    _schema_ready.add(key)


def _window(store, key, limit, now):
    with _lock:
        recent = [t for t in store.get(key, ()) if now - t < 60]
        limited = len(recent) >= limit
        if not limited:
            recent.append(now)
        store[key] = recent
        return limited


def _audit(db, key_id, endpoint, status, client):
    try:
        db.execute('INSERT INTO boru_api_audit(id,key_id,endpoint,status,client,stamp) VALUES(?,?,?,?,?,?)',
                   (secrets.token_hex(8), key_id, endpoint[:80], status, client[:64], int(time.time())))
        db.commit()
    except Exception:
        pass


# ---------------- Anahtar yönetimi ----------------
def create_key(db, label, days, scopes, created_by='founder-cli'):
    days = int(days)
    if not 1 <= days <= MAX_DAYS:
        raise ValueError(f'Süre 1-{MAX_DAYS} gün olmalı')
    scopes = sorted({s.strip() for s in scopes if s.strip()})
    if not scopes or any(s not in SCOPES for s in scopes):
        raise ValueError(f'Geçerli kapsamlar: {", ".join(SCOPES)}')
    ensure_schema(db)
    key_id = secrets.token_hex(6)
    token = f'boru_{key_id}_{secrets.token_urlsafe(32)}'
    now = int(time.time())
    db.execute('INSERT INTO boru_api_keys(id,key_hash,label,scopes,created_at,expires_at,created_by) VALUES(?,?,?,?,?,?,?)',
               (key_id, _digest(token), str(label)[:60], ','.join(scopes), now, now + days * 86400, created_by))
    db.commit()
    return key_id, token


def revoke_key(db, key_id):
    ensure_schema(db)
    cur = db.execute('UPDATE boru_api_keys SET revoked_at=? WHERE id=? AND revoked_at IS NULL', (int(time.time()), key_id))
    db.commit()
    return cur.rowcount


def list_keys(db):
    ensure_schema(db)
    rows = db.execute('SELECT id,label,scopes,created_at,expires_at,revoked_at,last_used_at FROM boru_api_keys ORDER BY created_at DESC').fetchall()
    return [dict(zip(('id', 'label', 'scopes', 'created_at', 'expires_at', 'revoked_at', 'last_used_at'), tuple(r))) for r in rows]


def _key_for(db, header):
    if not header.startswith('Bearer boru_'):
        return None
    token = header[len('Bearer '):].strip()
    row = db.execute('SELECT id,key_hash,scopes,expires_at,revoked_at FROM boru_api_keys WHERE key_hash=?', (_digest(token),)).fetchone()
    if row is None:
        return None
    key_id, key_hash, scopes, expires_at, revoked_at = tuple(row)
    if not hmac.compare_digest(key_hash, _digest(token)) or revoked_at is not None or int(expires_at) <= int(time.time()):
        return None
    return {'id': key_id, 'scopes': set(scopes.split(','))}


# ---------------- Veri (salt okunur) ----------------
def _scalar(db, sql, params=()):
    try:
        row = db.execute(sql, params).fetchone()
        return row[0] if row is not None and row[0] is not None else 0
    except Exception:
        _rollback(db)
        return None


def _rows(db, sql, params=()):
    try:
        return [tuple(r) for r in db.execute(sql, params).fetchall()]
    except Exception:
        _rollback(db)
        return []


def _rollback(db):
    try:
        db.rollback()
    except Exception:
        pass


def overview(db):
    today = date.today()
    month_start = today.replace(day=1).isoformat()
    soon = (today + timedelta(days=30)).isoformat()
    return {
        'kaynak': 'ERNASA CONTROL', 'zaman': today.isoformat(),
        'firmalar': dict(_rows(db, 'SELECT status, COUNT(*) FROM companies GROUP BY status')),
        'abonelikler': {
            'duruma_gore': dict(_rows(db, 'SELECT status, COUNT(*) FROM subscriptions GROUP BY status')),
            'pakete_gore': dict(_rows(db, "SELECT package, COUNT(*) FROM subscriptions WHERE status='Aktif' GROUP BY package")),
            'otuz_gunde_bitecek': _scalar(db, "SELECT COUNT(*) FROM subscriptions WHERE status='Aktif' AND ends<=? AND ends>=?", (soon, today.isoformat())),
        },
        'satis': {
            'aktif_temsilci': _scalar(db, 'SELECT COUNT(*) FROM sales_accounts WHERE active=1'),
            'musteri': _scalar(db, 'SELECT COUNT(*) FROM sales_customers'),
            'firsatlar_ture_gore': dict(_rows(db, 'SELECT kind, COUNT(*) FROM sales_opportunities GROUP BY kind')),
            'teklifler_duruma_gore': dict(_rows(db, 'SELECT status, COUNT(*) FROM sales_proposals GROUP BY status')),
            'onayli_teklif_toplam_kurus': _scalar(db, "SELECT SUM(COALESCE(official_minor, requested_minor) - discount_minor) FROM sales_proposals WHERE status='approved'"),
            'bu_ay_tahsilat_kurus': _scalar(db, 'SELECT SUM(net_minor) FROM sales_collections WHERE collected_on>=?', (month_start,)),
            'bu_ay_tahsilat_adet': _scalar(db, 'SELECT COUNT(*) FROM sales_collections WHERE collected_on>=?', (month_start,)),
            'komisyon_duruma_gore_kurus': dict(_rows(db, 'SELECT status, SUM(amount_minor) FROM sales_commissions GROUP BY status')),
        },
        'not': 'Toplam değerlerdir; kişisel veri içermez. None = tablo bu kurulumda yok.',
    }


def catalog():
    from . import billing_catalog, commission_report

    def plan(p):
        return {'ad': p.name, 'aylik_usd': str(p.monthly_usd), 'kapasite': p.capacity, 'pozisyon': p.positions,
                'ik_kullanici': p.hr_users, 'komisyon_matrahi_usd': str(p.commission_usd) if p.commission_usd is not None else None}
    return {
        'kaynak': 'ERNASA CONTROL billing_catalog + commission_report',
        'hr_flow_ats': [plan(p) for p in billing_catalog.HR_FLOW],
        'egitim': [plan(p) for p in billing_catalog.EDUCATION],
        'komisyon_politikasi': commission_report.POLICY_SHORT,
        'not': "HR FLOW + ATS birleşik üründür. Fiyat ve komisyon kurallarının tek kaynağı CONTROL'dür.",
    }


def pipeline(db, limit=50):
    items = _rows(db, """SELECT o.id, o.title, o.kind, c.name,
                                (SELECT p.status FROM sales_proposals p WHERE p.opportunity_id=o.id ORDER BY p.version DESC LIMIT 1)
                         FROM sales_opportunities o JOIN sales_customers c ON c.id=o.customer_id
                         ORDER BY o.id DESC LIMIT ?""", (min(int(limit), 200),))
    return {'kaynak': 'ERNASA CONTROL', 'firsatlar': [
        {'id': i, 'baslik': t, 'tur': k, 'musteri_firma': n, 'son_teklif_durumu': s} for i, t, k, n, s in items]}


# ---------------- HTTP ----------------
def _json(h, status, body):
    h.reply(status, json.dumps(body, ensure_ascii=False, default=str).encode(), JSON_TYPE)


def handle(h, path, post):
    if not path.startswith(PREFIX):
        return False
    if not enabled():
        h.reply(404)
        return True
    if post:
        _json(h, 405, {'hata': 'salt okunur'})
        return True
    from . import app as c
    # Render'ın vekil sunucusu gerçek istemci adresini X-Forwarded-For listesinin SONUNA ekler; ilk değer istemcinin yazabileceği bir değerdir.
    forwarded = h.headers.get('X-Forwarded-For') or ''
    client = (forwarded.split(',')[-1].strip() if os.getenv('RENDER') == 'true' and forwarded else getattr(h, 'client_address', ('?',))[0]) or '?'
    name = path[len(PREFIX):].strip('/')
    now = time.time()
    with closing(c.connect(h.server.db_path)) as db:
        ensure_schema(db)
        with _lock:
            blocked = len([t for t in _fails.get(client, ()) if now - t < 60]) >= FAIL_PER_MIN
        if blocked:
            _audit(db, None, name, 429, client)
            _json(h, 429, {'hata': 'çok fazla hatalı deneme'})
            return True
        key = _key_for(db, h.headers.get('Authorization', ''))
        if key is None:
            with _lock:
                _fails.setdefault(client, []).append(now)
            _audit(db, None, name, 401, client)
            _json(h, 401, {'hata': 'yetkisiz'})
            return True
        if name not in SCOPES:
            _audit(db, key['id'], name, 404, client)
            _json(h, 404, {'hata': 'bilinmeyen'})
            return True
        if name not in key['scopes']:
            _audit(db, key['id'], name, 403, client)
            _json(h, 403, {'hata': 'bu anahtarın kapsamı dışında'})
            return True
        if _window(_hits, key['id'], RATE_PER_MIN, now):
            _audit(db, key['id'], name, 429, client)
            _json(h, 429, {'hata': 'istek sınırı aşıldı'})
            return True
        body = catalog() if name == 'catalog' else overview(db) if name == 'overview' else pipeline(db)
        db.execute('UPDATE boru_api_keys SET last_used_at=? WHERE id=?', (int(now), key['id']))
        db.commit()
        _audit(db, key['id'], name, 200, client)
    _json(h, 200, body)
    return True


# ---------------- Komut satırı (yalnızca kurucu, sunucu üzerinde) ----------------
def _target(db_arg):
    dsn = os.getenv('ERNASA_CONTROL_DATABASE_URL', '')
    if dsn:
        from . import postgres
        return postgres.Target(dsn)
    return db_arg


def main(argv=None):
    from . import app as c
    p = argparse.ArgumentParser(prog='python -m control.boru_api', description='BÖRÜ salt okunur API anahtarları')
    sub = p.add_subparsers(dest='cmd', required=True)
    cr = sub.add_parser('create'); cr.add_argument('--label', default='ERNASA BÖRÜ'); cr.add_argument('--days', type=int, default=30); cr.add_argument('--scopes', default='overview,catalog')
    sub.add_parser('list')
    rv = sub.add_parser('revoke'); rv.add_argument('key_id')
    p.add_argument('--db', default=str(c.ROOT / 'control.sqlite3'))
    a = p.parse_args(argv)
    with closing(c.connect(_target(a.db))) as db:
        if a.cmd == 'create':
            key_id, token = create_key(db, a.label, a.days, a.scopes.split(','))
            print(f'Anahtar oluşturuldu: id={key_id}, {a.days} gün, kapsam={a.scopes}')
            print('Anahtar (yalnızca şimdi gösterilir, BÖRÜ kasasına ERNASA_READ_KEY olarak girin):')
            print(token)
        elif a.cmd == 'list':
            for k in list_keys(db):
                state = 'İPTAL' if k['revoked_at'] else ('SÜRESİ DOLDU' if k['expires_at'] <= time.time() else 'aktif')
                print(f"{k['id']}  {k['label']}  [{k['scopes']}]  {state}  bitiş={time.strftime('%Y-%m-%d', time.localtime(k['expires_at']))}")
        elif a.cmd == 'revoke':
            print('İptal edildi.' if revoke_key(db, a.key_id) else 'Anahtar bulunamadı ya da zaten iptal.')


if __name__ == '__main__':
    main()
