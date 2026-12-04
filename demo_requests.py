"""Kurumsal site: "Demo Talep Et" formu.

Akış: GET /demo sayfası → GET /api/demo/form (uygun saatler + imzalı form belirteci) →
POST /api/demo/talep → doğrulama ve spam korumaları → CONTROL iç köprüsü (yalnız 127.0.0.1,
anahtarlı) → CONTROL kaydı (Satış Yönetimi / Sales Hub "Demo talepleri") → müşteriye
"talebiniz alındı" e-postası ve kurucuya bildirim e-postası.

Fiyat, teklif veya komisyon bilgisi üretmez ya da göstermez. Ham IP saklanmaz.
"""
import asyncio
import hashlib
import hmac
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request as URLRequest, build_opener

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

router = APIRouter()
PAGE = Path(__file__).resolve().parent / 'frontend' / 'corporate' / 'demo.html'
FIELDS = ('firma', 'yetkili', 'eposta', 'telefon', 'urun', 'slot', 'not', 'kvkk', 'iletisim_izni', 'kaynak')
TOKEN_MIN_SECONDS = 4
TOKEN_MAX_SECONDS = 2 * 3600
MAX_BODY = 4096


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def secret():
    value = os.getenv('ERNASA_DEMO_SECRET') or os.getenv('IK_SESSION_SECRET', '')
    if len(value) < 16:
        raise HTTPException(503, 'Demo formu şu anda kullanılamıyor. Lütfen iletisim@ernasa.com adresine yazın.')
    return value.encode()


def form_token(now=None):
    stamp = str(int(now if now is not None else time.time()))
    return stamp + '.' + hmac.new(secret(), b'demo-form:' + stamp.encode(), hashlib.sha256).hexdigest()[:32]


def token_problem(token, now=None):
    """None when the signed render time is valid; otherwise a reason (never shown to bots in detail)."""
    if not isinstance(token, str) or not re.fullmatch(r'\d{9,12}\.[0-9a-f]{32}', token):
        return 'format'
    stamp, signature = token.split('.')
    expected = hmac.new(secret(), b'demo-form:' + stamp.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(signature, expected):
        return 'signature'
    age = (now if now is not None else time.time()) - int(stamp)
    if age < TOKEN_MIN_SECONDS:
        return 'too-fast'
    if age > TOKEN_MAX_SECONDS:
        return 'expired'
    return None


def client_ip(request):
    """Render'ın vekil sunucusu gerçek istemci adresini X-Forwarded-For listesinin SONUNA ekler."""
    forwarded = request.headers.get('x-forwarded-for', '')
    if os.getenv('RENDER') == 'true' and forwarded:
        candidate = forwarded.split(',')[-1].strip()
        try:
            return str(ip_address(candidate))
        except ValueError:
            pass
    return request.client.host if request.client else 'unknown'


def ip_hash(request):
    return hmac.new(secret(), b'demo-ip:' + client_ip(request).encode(), hashlib.sha256).hexdigest()


def control_call(operation, **fields):
    url = urlsplit(os.getenv('ERNASA_IK_CONTROL_URL', ''))
    key = os.getenv('ERNASA_IK_CONTROL_KEY', '')
    try:
        allowed = url.scheme == 'http' and ip_address(url.hostname).is_loopback and url.port
    except (TypeError, ValueError):
        allowed = False
    if not allowed or url.username or url.password or url.path or url.query or url.fragment or len(key) < 32:
        raise HTTPException(503, 'Demo talep sistemi şu anda kullanılamıyor. Lütfen iletisim@ernasa.com adresine yazın.')
    payload = json.dumps({'operation': operation, **fields}).encode()
    request = URLRequest(url.geturl() + '/internal/ik', data=payload,
                         headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {key}'})
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=6) as response:
            result = json.loads(response.read(200_000))
    except (URLError, OSError, ValueError) as error:
        raise HTTPException(503, 'Demo talep sistemi şu anda yanıt vermiyor. Lütfen birkaç dakika sonra tekrar deneyin.') from error
    if isinstance(result, dict) and 'error' in result:
        raise HTTPException(int(result['error'].get('status', 400)), str(result['error'].get('detail', 'Talep alınamadı.')))
    return result


def turnstile():
    from auth_security.turnstile import TurnstileVerifier
    return TurnstileVerifier()


def customer_mail(record):
    subject = f'ERNASA demo talebiniz alındı ({record["ref"]})'
    body = (
        f'Merhaba {record["yetkili"]},\n\n'
        f'{record["firma"]} adına ilettiğiniz demo talebi bize ulaştı.\n\n'
        f'Talep numarası: {record["ref"]}\n'
        f'İlgilenilen ürün: {record["urun"]}\n'
        f'Tercih ettiğiniz zaman: {record["slot_label"]}\n\n'
        'Görüşme uzaktan (çevrim içi) yapılacaktır. Ekibimiz zamanı teyit ettiğinde görüşme bağlantısını '
        'ayrı bir e-postayla iletecektir. Tercih ettiğiniz saat uygun olmazsa sizinle iletişime geçerek yeni bir zaman önereceğiz.\n\n'
        'Kişisel verileriniz yalnız bu demo talebini yanıtlamak amacıyla işlenir. Ayrıntılar: https://ernasa.com/kvkk\n'
        'Talebinizi geri çekmek veya verilerinizin silinmesini istemek için bu e-postayı yanıtlamanız yeterlidir.\n\n'
        'Saygılarımızla,\nERNASA\niletisim@ernasa.com'
    )
    return subject, body


def founder_mail(record):
    subject = f'[ERNASA DEMO] Yeni demo talebi {record["ref"]} - {record["firma"]}'
    body = (
        f'Yeni demo talebi: {record["ref"]}\nFirma: {record["firma"]}\nYetkili: {record["yetkili"]}\n'
        f'Ürün: {record["urun"]}\nİstenen zaman: {record["slot_label"]}\n\n'
        'İletişim bilgileri ve işlem için: CONTROL → Satış Yönetimi → Demo talepleri.\n'
        'Bu e-posta kişisel iletişim bilgisi içermez.'
    )
    return subject, body


def notify(record):
    """E-posta hatası talebi geçersiz kılmaz; kayıt CONTROL'de zaten vardır."""
    from services import invite_email
    status = {}
    for who, (recipient, (subject, body)) in {
        'musteri': (record['eposta'], customer_mail(record)),
        'kurucu': (os.getenv('ERNASA_DEMO_NOTIFY_EMAIL', '').strip(), founder_mail(record)),
    }.items():
        if not recipient:
            status[who] = 'yapılandırılmadı'
            continue
        try:
            invite_email.send_notice(recipient, subject, body, idempotency_key=f'demo-{record["ref"]}-{who}')
            status[who] = 'gönderildi'
        except Exception as error:  # sağlayıcı ayrıntısı veya alıcı adresi günlüğe yazılmaz
            status[who] = 'gönderilemedi'
            print(f'DEMO_EMAIL ref={record["ref"]} to={who} status=error type={type(error).__name__}', flush=True)
    return status


@router.get('/demo', include_in_schema=False)
@router.get('/demo-talep', include_in_schema=False)
def demo_page():
    return HTMLResponse(PAGE.read_text(encoding='utf-8'), headers={'Cache-Control': 'no-cache'})


@router.get('/api/demo/form')
def demo_form():
    info = control_call('demo_slots')
    verifier = turnstile()
    site_key = os.getenv('TURNSTILE_SITE_KEY', '') if verifier.mode != 'off' else ''
    return JSONResponse({'token': form_token(), 'slots': info['slots'], 'urunler': info['urunler'],
                         'kvkk_surum': info['kvkk_surum'], 'turnstile_site_key': site_key},
                        headers={'Cache-Control': 'private, no-store'})


@router.post('/api/demo/talep')
async def demo_request(request: Request):
    if request.headers.get('content-type', '').split(';')[0].strip() != 'application/json':
        raise HTTPException(415, 'İstek biçimi desteklenmiyor.')
    origin = request.headers.get('origin')
    allowed = {o.strip() for o in os.getenv('ERNASA_DEMO_ORIGINS', 'https://ernasa.com,https://www.ernasa.com').split(',') if o.strip()}
    if origin and origin not in allowed and origin != f'{request.url.scheme}://{request.headers.get("host", "")}':
        raise HTTPException(403, 'İstek kaynağı geçersiz.')
    raw = await request.body()
    if not 1 <= len(raw) <= MAX_BODY:
        raise HTTPException(413, 'İstek boyutu sınır dışında.')
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(400, 'İstek okunamadı.')
    if not isinstance(data, dict):
        raise HTTPException(400, 'İstek okunamadı.')
    # Bal küpü alanı: gerçek kullanıcı görmez; dolduran bot sessizce başarılı yanıt alır, kayıt oluşmaz.
    if str(data.get('web_sitesi', '')).strip():
        return {'ok': True, 'ref': 'DT-ALINDI', 'mesaj': 'Talebiniz alındı.'}
    problem = token_problem(data.get('belirtec'))
    if problem == 'too-fast':
        raise HTTPException(429, 'Form çok hızlı gönderildi. Lütfen bilgileri kontrol edip tekrar gönderin.')
    if problem:
        raise HTTPException(400, 'Form süresi doldu. Sayfayı yenileyip tekrar deneyin.')
    verifier = turnstile()
    if verifier.mode != 'off' and not verifier.verify(data.get('turnstile', ''), 'demo_request', client_ip(request)):
        raise HTTPException(403, 'Güvenlik doğrulaması tamamlanamadı. Lütfen tekrar deneyin.')
    fields = {key: data.get(key, '') for key in FIELDS}
    if any(not isinstance(value, str) for value in fields.values()):
        raise HTTPException(400, 'Form alanları okunamadı.')
    record = await asyncio.to_thread(lambda: control_call('demo_create', **fields, ip_hash=ip_hash(request)))
    mail = await asyncio.to_thread(notify, record)
    print(f'DEMO_REQUEST ref={record["ref"]} product_ok=1 mail_customer={mail["musteri"]} mail_founder={mail["kurucu"]}', flush=True)
    return {'ok': True, 'ref': record['ref'], 'zaman': record['slot_label'],
            'eposta_gonderildi': mail['musteri'] == 'gönderildi',
            'mesaj': 'Demo talebiniz alındı. Onay ve görüşme bağlantısı e-posta adresinize iletilecek.'}


@router.get('/api/demo/boru')
def demo_boru(request: Request):
    """BÖRÜ'nün salt okunur demo talebi özeti. ERNASA_DEMO_BORU_KEY tanımlı değilse kapalıdır (404)."""
    key = os.getenv('ERNASA_DEMO_BORU_KEY', '')
    if len(key) < 32:
        raise HTTPException(404, 'Bulunamadı.')
    given = request.headers.get('authorization', '')
    if not hmac.compare_digest(given.encode(), f'Bearer {key}'.encode()):
        raise HTTPException(401, 'Yetkisiz.')
    return JSONResponse(control_call('demo_boru_list'), headers={'Cache-Control': 'no-store'})
