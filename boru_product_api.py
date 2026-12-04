"""ERNASA HR FLOW + ATS ve ERNASA Eğitim — BÖRÜ için güvenli, salt okunur toplam API'si.

ERNASA BÖRÜ (kurucunun kişisel yapay zekâ kontrol merkezi) CEO paneli için yalnızca TOPLAM sayıları okur.
Aday, çalışan, kullanıcı adı, e-posta, telefon, CV, cevap metni ya da belge içeriği DÖNDÜRMEZ.

Güvenlik (CONTROL'deki PR #94 ile aynı desen):
- Varsayılan KAPALI: ERNASA_BORU_API_ENABLED=1 olmadıkça her istek 404.
- Yalnızca GET; diğer yöntemler 405.
- Süreli (en fazla 90 gün) ve iptal edilebilir anahtarlar; veritabanında yalnızca SHA-256 özeti.
- Kapsamlar: hr_ats, egitim. Anahtar başına dakikada 60 istek; istemci başına dakikada 10 hatalı deneme → 429.
- Her istek boru_product_api_audit tablosuna yazılır (anahtarın kendisi yazılmaz).
- Hiçbir mevcut tabloya yazmaz; yalnızca kendi iki tablosunu oluşturur.

Anahtar yönetimi (sunucuda, kurucu):
    python -m boru_product_api create --label "BÖRÜ" --days 30 --scopes hr_ats,egitim
    python -m boru_product_api list
    python -m boru_product_api revoke <id>
"""
import argparse
import hashlib
import hmac
import os
import secrets
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone

import database

PREFIX = '/api/boru/v1/'
SCOPES = ('hr_ats', 'egitim')
MAX_DAYS = 90
RATE_PER_MIN = 60
FAIL_PER_MIN = 10
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS boru_product_api_keys(
        id TEXT PRIMARY KEY, key_hash TEXT UNIQUE NOT NULL, label TEXT NOT NULL, scopes TEXT NOT NULL,
        created_at BIGINT NOT NULL, expires_at BIGINT NOT NULL, revoked_at BIGINT, last_used_at BIGINT, created_by TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS boru_product_api_audit(
        id TEXT PRIMARY KEY, key_id TEXT, endpoint TEXT NOT NULL, status INTEGER NOT NULL, client TEXT NOT NULL, stamp BIGINT NOT NULL)""",
)
_lock = threading.Lock()
_hits, _fails = {}, {}


def enabled():
    return os.getenv('ERNASA_BORU_API_ENABLED', '') == '1'


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def ensure_schema(conn):
    for stmt in SCHEMA:
        conn.execute(stmt)
    conn.commit()


def _recent(store, key, now):
    return [t for t in store.get(key, ()) if now - t < 60]


def _audit(conn, key_id, endpoint, status, client):
    try:
        conn.execute('INSERT INTO boru_product_api_audit(id,key_id,endpoint,status,client,stamp) VALUES(?,?,?,?,?,?)',
                     (secrets.token_hex(8), key_id, endpoint[:80], status, client[:64], int(time.time())))
        conn.commit()
    except Exception:
        _rollback(conn)


def _rollback(conn):
    try:
        conn.rollback()
    except Exception:
        pass


# ---------------- Anahtarlar ----------------
def create_key(conn, label, days, scopes, created_by='founder-cli'):
    days = int(days)
    if not 1 <= days <= MAX_DAYS:
        raise ValueError(f'Süre 1-{MAX_DAYS} gün olmalı')
    scopes = sorted({s.strip() for s in scopes if s.strip()})
    if not scopes or any(s not in SCOPES for s in scopes):
        raise ValueError(f'Geçerli kapsamlar: {", ".join(SCOPES)}')
    ensure_schema(conn)
    key_id = secrets.token_hex(6)
    token = f'borup_{key_id}_{secrets.token_urlsafe(32)}'
    now = int(time.time())
    conn.execute('INSERT INTO boru_product_api_keys(id,key_hash,label,scopes,created_at,expires_at,created_by) VALUES(?,?,?,?,?,?,?)',
                 (key_id, _digest(token), str(label)[:60], ','.join(scopes), now, now + days * 86400, created_by))
    conn.commit()
    return key_id, token


def revoke_key(conn, key_id):
    ensure_schema(conn)
    cur = conn.execute('UPDATE boru_product_api_keys SET revoked_at=? WHERE id=? AND revoked_at IS NULL', (int(time.time()), key_id))
    conn.commit()
    return getattr(cur, 'rowcount', 0) if cur is not None else 0


def list_keys(conn):
    ensure_schema(conn)
    rows = conn.execute('SELECT id,label,scopes,created_at,expires_at,revoked_at,last_used_at FROM boru_product_api_keys ORDER BY created_at DESC').fetchall()
    return [dict(zip(('id', 'label', 'scopes', 'created_at', 'expires_at', 'revoked_at', 'last_used_at'), tuple(r))) for r in rows]


def _key_for(conn, header):
    if not str(header or '').startswith('Bearer borup_'):
        return None
    token = header[len('Bearer '):].strip()
    row = conn.execute('SELECT id,key_hash,scopes,expires_at,revoked_at FROM boru_product_api_keys WHERE key_hash=?', (_digest(token),)).fetchone()
    if row is None:
        return None
    key_id, key_hash, scopes, expires_at, revoked_at = tuple(row)
    if not hmac.compare_digest(key_hash, _digest(token)) or revoked_at is not None or int(expires_at) <= int(time.time()):
        return None
    return {'id': key_id, 'scopes': set(scopes.split(','))}


# ---------------- Toplamlar (kişisel veri yok) ----------------
def _scalar(conn, sql, params=()):
    try:
        row = conn.execute(sql, params).fetchone()
        return row[0] if row is not None and row[0] is not None else 0
    except Exception:
        _rollback(conn)
        return None


def _pairs(conn, sql, params=()):
    try:
        return {str(k): v for k, v in (tuple(r) for r in conn.execute(sql, params).fetchall())}
    except Exception:
        _rollback(conn)
        return {}


def _since(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def hr_ats(conn):
    avg = _scalar(conn, "SELECT AVG(match_score) FROM flow_screening_results WHERE analysis_state='done' AND match_score IS NOT NULL")
    return {
        'kaynak': 'ERNASA HR FLOW + ATS', 'zaman': datetime.now(timezone.utc).isoformat(),
        'ilanlar_duruma_gore': _pairs(conn, 'SELECT state, COUNT(*) FROM ats_jobs GROUP BY state'),
        'basvurular_asamaya_gore': _pairs(conn, 'SELECT stage, COUNT(*) FROM ats_applications WHERE closure IS NULL GROUP BY stage'),
        'kapanan_basvurular': _pairs(conn, 'SELECT closure, COUNT(*) FROM ats_applications WHERE closure IS NOT NULL GROUP BY closure'),
        'son_30_gun_basvuru': _scalar(conn, 'SELECT COUNT(*) FROM ats_applications WHERE created_at>=?', (_since(30),)),
        'son_7_gun_basvuru': _scalar(conn, 'SELECT COUNT(*) FROM ats_applications WHERE created_at>=?', (_since(7),)),
        'ats_kullanan_firma': _scalar(conn, 'SELECT COUNT(DISTINCT company_id) FROM ats_jobs'),
        'cv_tarama': {'analiz_edilen': _scalar(conn, "SELECT COUNT(*) FROM flow_screening_results WHERE analysis_state='done'"), 'ortalama_uyum': round(float(avg), 1) if avg else None},
        'planlanan_mulakat': _scalar(conn, 'SELECT COUNT(*) FROM flow_scheduled_interviews'),
        'not': 'Toplam değerlerdir; aday ya da kullanıcı kişisel verisi içermez. None = tablo bu kurulumda yok.',
    }


def egitim(conn):
    return {
        'kaynak': 'ERNASA Eğitim', 'zaman': datetime.now(timezone.utc).isoformat(),
        'sonuclar_duruma_gore': _pairs(conn, 'SELECT status, COUNT(*) FROM ernasa_training_results GROUP BY status'),
        'son_30_gun_tamamlanan': _scalar(conn, "SELECT COUNT(*) FROM ernasa_training_results WHERE status='finalized' AND finalized_at>=?", (_since(30),)),
        'sinav_gonderimi': _scalar(conn, 'SELECT COUNT(*) FROM ernasa_training_exam_results'),
        'ortalama_sinav_suresi_dk': (lambda v: round(v / 60, 1) if v else None)(_scalar(conn, 'SELECT AVG(duration_seconds) FROM ernasa_training_exam_results WHERE duration_seconds IS NOT NULL')),
        'son_7_gun_aktif_katilimci': _scalar(conn, 'SELECT COUNT(DISTINCT token_hash) FROM ernasa_training_activity_events WHERE created_at>=?', (_since(7),)),
        'son_7_gun_etkinlik': _pairs(conn, 'SELECT event, COUNT(*) FROM ernasa_training_activity_events WHERE created_at>=? GROUP BY event', (_since(7),)),
        'egitim_kullanan_firma': _scalar(conn, 'SELECT COUNT(DISTINCT company_id) FROM ernasa_training_results WHERE company_id IS NOT NULL'),
        'not': 'Toplam değerlerdir; katılımcı adı, cevap ya da kayıt içeriği içermez.',
    }


# ---------------- İstek işleme (çatıdan bağımsız; FastAPI yönlendiricisi aşağıda) ----------------
def handle(method, path, authorization, client, connect=database.get_connection):
    if not path.startswith(PREFIX) or path[len(PREFIX):].strip('/') not in SCOPES:
        return None
    if not enabled():
        return 404, {'detail': 'Not Found'}
    if method != 'GET':
        return 405, {'hata': 'salt okunur'}
    name = path[len(PREFIX):].strip('/')
    now = time.time()
    with closing(connect()) as conn:
        ensure_schema(conn)
        with _lock:
            blocked = len(_recent(_fails, client, now)) >= FAIL_PER_MIN
        if blocked:
            _audit(conn, None, name, 429, client)
            return 429, {'hata': 'çok fazla hatalı deneme'}
        key = _key_for(conn, authorization)
        if key is None:
            with _lock:
                _fails[client] = _recent(_fails, client, now) + [now]
            _audit(conn, None, name, 401, client)
            return 401, {'hata': 'yetkisiz'}
        if name not in key['scopes']:
            _audit(conn, key['id'], name, 403, client)
            return 403, {'hata': 'bu anahtarın kapsamı dışında'}
        with _lock:
            recent = _recent(_hits, key['id'], now)
            limited = len(recent) >= RATE_PER_MIN
            _hits[key['id']] = recent if limited else recent + [now]
        if limited:
            _audit(conn, key['id'], name, 429, client)
            return 429, {'hata': 'istek sınırı aşıldı'}
        body = hr_ats(conn) if name == 'hr_ats' else egitim(conn)
        try:
            conn.execute('UPDATE boru_product_api_keys SET last_used_at=? WHERE id=?', (int(now), key['id']))
            conn.commit()
        except Exception:
            _rollback(conn)
        _audit(conn, key['id'], name, 200, client)
    return 200, body


try:  # FastAPI yönlendiricisi (backend/main.py içinde include_router ile eklenir)
    from fastapi import APIRouter, Request
    from fastapi.responses import JSONResponse

    router = APIRouter()

    @router.api_route(PREFIX + '{name}', methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE'], include_in_schema=False)
    async def boru_product(name: str, request: Request):
        client = (request.headers.get('x-forwarded-for') or (request.client.host if request.client else '?')).split(',')[0].strip()
        r = handle(request.method, PREFIX + name, request.headers.get('authorization', ''), client)
        if r is None:
            return JSONResponse({'detail': 'Not Found'}, status_code=404)
        return JSONResponse(r[1], status_code=r[0])
except ImportError:  # yerel araç ortamında FastAPI yoksa yalnızca komut satırı ve handle() kullanılır
    router = None


def main(argv=None):
    p = argparse.ArgumentParser(prog='python -m boru_product_api', description='BÖRÜ HR FLOW + ATS / Eğitim salt okunur API anahtarları')
    sub = p.add_subparsers(dest='cmd', required=True)
    cr = sub.add_parser('create'); cr.add_argument('--label', default='ERNASA BÖRÜ'); cr.add_argument('--days', type=int, default=30); cr.add_argument('--scopes', default='hr_ats,egitim')
    sub.add_parser('list')
    rv = sub.add_parser('revoke'); rv.add_argument('key_id')
    a = p.parse_args(argv)
    with closing(database.get_connection()) as conn:
        if a.cmd == 'create':
            key_id, token = create_key(conn, a.label, a.days, a.scopes.split(','))
            print(f'Anahtar oluşturuldu: id={key_id}, {a.days} gün, kapsam={a.scopes}')
            print('Anahtar (yalnızca şimdi gösterilir; BÖRÜ kasasına ERNASA_URUN_KEY olarak girin):')
            print(token)
        elif a.cmd == 'list':
            for k in list_keys(conn):
                state = 'İPTAL' if k['revoked_at'] else ('SÜRESİ DOLDU' if k['expires_at'] <= time.time() else 'aktif')
                print(f"{k['id']}  {k['label']}  [{k['scopes']}]  {state}")
        elif a.cmd == 'revoke':
            print('İptal edildi.' if revoke_key(conn, a.key_id) else 'Anahtar bulunamadı ya da zaten iptal.')


if __name__ == '__main__':
    main()
