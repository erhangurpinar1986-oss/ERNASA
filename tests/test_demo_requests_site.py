"""Kurumsal site demo formu: ağ, gerçek CONTROL veya gerçek e-posta kullanılmaz."""
import json
import time

import pytest

import demo_requests

SECRET = 'synthetic-demo-secret-for-tests-only'
RECORD = {'ref': 'DT-ABC234', 'slot': '2026-12-07T10:00', 'slot_label': 'Pazartesi 7 Aralık, 10:00 (Türkiye saati)',
          'urun': 'ERNASA HR FLOW — aday takip (ATS) ve yapay zekâ destekli mülakat', 'firma': 'Sentetik A.Ş.',
          'yetkili': 'Deneme Yetkili', 'eposta': 'yetkili@sentetik-firma.com.tr'}


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv('ERNASA_DEMO_SECRET', SECRET)
    monkeypatch.setenv('ERNASA_EMAIL_SANDBOX_DIR', str(tmp_path))
    monkeypatch.setenv('ERNASA_DEMO_NOTIFY_EMAIL', 'kurucu@ernasa.com')
    monkeypatch.setenv('TURNSTILE_MODE', 'off')
    return tmp_path


def test_form_token_rejects_fast_forged_and_expired(env):
    now = 1_800_000_000
    token = demo_requests.form_token(now)
    assert demo_requests.token_problem(token, now + 10) is None
    assert demo_requests.token_problem(token, now + 1) == 'too-fast'
    assert demo_requests.token_problem(token, now + 3 * 3600) == 'expired'
    assert demo_requests.token_problem(token[:-1] + ('0' if token[-1] != '0' else '1'), now + 10) == 'signature'
    assert demo_requests.token_problem('<script>', now) == 'format'


def test_mails_contain_no_pricing_and_founder_mail_has_no_contact_details(env):
    subject, body = demo_requests.customer_mail(RECORD)
    assert RECORD['ref'] in subject and 'uzaktan' in body and '/kvkk' in body
    _, founder = demo_requests.founder_mail(RECORD)
    assert RECORD['eposta'] not in founder and '[ERNASA DEMO]' in demo_requests.founder_mail(RECORD)[0]
    for text in (body, founder):
        assert not any(word in text.lower() for word in ('usd', 'fiyat:', '₺', 'komisyon', 'indirim'))


def test_notify_uses_sandbox_and_reports_status(env):
    status = demo_requests.notify(RECORD)
    assert status == {'musteri': 'gönderildi', 'kurucu': 'gönderildi'}
    assert len(list(env.iterdir())) == 2


def test_control_call_refuses_non_loopback(monkeypatch, env):
    monkeypatch.setenv('ERNASA_IK_CONTROL_URL', 'http://10.0.0.5:8108')
    monkeypatch.setenv('ERNASA_IK_CONTROL_KEY', 'k' * 40)
    with pytest.raises(demo_requests.HTTPException) as error:
        demo_requests.control_call('demo_slots')
    assert error.value.status_code == 503


def client(monkeypatch, env):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    calls = []

    def fake(operation, **fields):
        calls.append((operation, fields))
        if operation == 'demo_slots':
            return {'slots': [{'tarih': '2026-12-07', 'gun': 'Pazartesi 7 Aralık', 'saatler': ['10:00']}],
                    'urunler': {'hr_flow': 'ERNASA HR FLOW'}, 'kvkk_surum': 'v1'}
        return dict(RECORD)
    monkeypatch.setattr(demo_requests, 'control_call', fake)
    app = FastAPI()
    app.include_router(demo_requests.router)
    return TestClient(app), calls


def body(token, **changes):
    data = {'firma': 'Sentetik A.Ş.', 'yetkili': 'Deneme Yetkili', 'eposta': 'yetkili@sentetik-firma.com.tr',
            'telefon': '05320000000', 'urun': 'hr_flow', 'slot': '2026-12-07T10:00', 'not': '', 'kvkk': '1',
            'iletisim_izni': '0', 'kaynak': 'test', 'web_sitesi': '', 'belirtec': token}
    data.update(changes)
    return data


def old_token():
    return demo_requests.form_token(time.time() - 30)


def test_http_flow_page_form_and_successful_request(monkeypatch, env):
    http, calls = client(monkeypatch, env)
    page = http.get('/demo')
    assert page.status_code == 200 and 'demo-form' in page.text and '<script>' not in page.text
    form = http.get('/api/demo/form').json()
    assert form['urunler'] == {'hr_flow': 'ERNASA HR FLOW'} and form['turnstile_site_key'] == ''
    response = http.post('/api/demo/talep', json=body(old_token()))
    assert response.status_code == 200, response.text
    assert response.json()['ref'] == 'DT-ABC234' and response.json()['eposta_gonderildi'] is True
    operation, fields = calls[-1]
    assert operation == 'demo_create' and len(fields['ip_hash']) == 64 and 'belirtec' not in fields
    assert 'web_sitesi' not in fields and '127.0.0.1' not in json.dumps(fields)


def test_http_spam_protections(monkeypatch, env):
    http, calls = client(monkeypatch, env)
    trap = http.post('/api/demo/talep', json=body(old_token(), web_sitesi='http://spam.example'))
    assert trap.status_code == 200 and not any(op == 'demo_create' for op, _ in calls)
    assert http.post('/api/demo/talep', json=body(demo_requests.form_token())).status_code == 429
    assert http.post('/api/demo/talep', json=body('1.' + '0' * 32)).status_code == 400
    assert http.post('/api/demo/talep', content='firma=x', headers={'Content-Type': 'application/x-www-form-urlencoded'}).status_code == 415
    assert http.post('/api/demo/talep', json=body(old_token()), headers={'Origin': 'https://evil.example'}).status_code == 403
    assert http.post('/api/demo/talep', json=body(old_token(), firma=['x'])).status_code == 400
    assert http.post('/api/demo/talep', json=body(old_token(), not_='x' * 5000)).status_code == 413
    assert not any(op == 'demo_create' for op, _ in calls)


def test_boru_endpoint_disabled_without_key_and_requires_bearer(monkeypatch, env):
    http, calls = client(monkeypatch, env)
    assert http.get('/api/demo/boru').status_code == 404
    monkeypatch.setenv('ERNASA_DEMO_BORU_KEY', 'b' * 40)
    assert http.get('/api/demo/boru').status_code == 401
    assert http.get('/api/demo/boru', headers={'Authorization': 'Bearer ' + 'x' * 40}).status_code == 401
    ok = http.get('/api/demo/boru', headers={'Authorization': 'Bearer ' + 'b' * 40})
    assert ok.status_code == 200 and calls[-1][0] == 'demo_boru_list'


def test_product_pages_link_to_demo_form_with_valid_product_preselection():
    """Kurumsal ürün sayfaları (PR #99) ile Demo Talep Et modülü (PR #98) birlikte çalışır."""
    import pathlib
    import re
    from urllib.parse import parse_qs, urlsplit
    from control import demo
    root = pathlib.Path(__file__).resolve().parents[1] / 'frontend/corporate'
    for page, key in (('detay/project-ik.html', 'hr_flow'), ('detay/project-egitim.html', 'education')):
        html = (root / page).read_text(encoding='utf-8')
        links = [l.replace('&amp;', '&') for l in re.findall(r'href="(/demo\?[^"]+)"', html)]
        assert len(links) == 2, page                                  # üst ve alt "Demo Talep Et"
        for link in links:
            query = parse_qs(urlsplit(link).query)
            assert query['urun'] == [key] and key in demo.PRODUCTS
            assert 0 < len(query['kaynak'][0]) <= 60
        assert 'Demo Talep Et' in html
    assert demo.PRODUCTS['hr_flow'].startswith('ERNASA HR FLOW + ATS')
    assert demo.PRODUCTS['education'].startswith('ERNASA Eğitim Platformu')
    script = (root / 'demo.js').read_text(encoding='utf-8')
    assert "get('urun')" in script and 'hasOwnProperty.call(d.urunler, wanted)' in script
    index = (root / 'index.html').read_text(encoding='utf-8')
    assert index.count('href="/demo?kaynak=') >= 3
    for link in re.findall(r'href="(detay/[^"#]+)"', index):
        assert (root / link).is_file(), link
