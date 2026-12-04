"""Üretim yolu: ana uygulama /control/* isteklerini render_gateway.forward ile CONTROL'e iletir. NEXUS JSON API'sinin
CSRF başlığı ve webhook gizli başlıkları bu ağ geçidinden geçmelidir (yoksa canlıda 403/401 olur)."""
import json
import threading
from contextlib import closing

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from control import app as c, render_gateway
from control.nexus import llm, store
from tests.test_nexus12 import CSRF, FOUNDER_TOKEN

ORIGIN = 'https://ernasa.test'


def test_gateway_forwards_nexus_csrf_and_webhook_headers(tmp_path, monkeypatch):
    import database
    monkeypatch.setattr(database, 'DATABASE_PATH', tmp_path / 'hr.db')
    monkeypatch.setenv('ERNASA_NEXUS_WEBHOOK_SECRET', 'w' * 40)
    path = tmp_path / 'control.db'
    c.init(path)
    with closing(c.connect(path)) as db:
        db.execute("INSERT INTO users(email,name,secret,role) VALUES('kurucu@ernasa.com','Kurucu','x','founder')")
        db.execute('INSERT INTO sessions VALUES(?,?,?,?)', (c.token_hash(FOUNDER_TOKEN), 1, CSRF, 9999999999))
        db.commit()
    server = c.server(path, 0)
    server.origin, server.public_prefix = ORIGIN, '/control'
    threading.Thread(target=server.serve_forever, daemon=True).start()
    llm.set_backend(lambda m, t, d: {'content': 'Merhaba', 'tool_calls': [], 'provider': 'test', 'model': 't'})

    async def forward(request):
        return await render_gateway.forward(request, server)
    gateway = Starlette(routes=[Route('/control/{rest:path}', forward, methods=['GET', 'POST'])])
    try:
        with TestClient(gateway, base_url=ORIGIN) as client:
            client.cookies.set('control_session', FOUNDER_TOKEN)
            page = client.get('/control/nexus/lara')
            assert page.status_code == 200 and "connect-src 'self'" in page.headers['content-security-policy']
            assert 'src="/control/nexus/nexus.js"' in page.text
            headers = {'Origin': ORIGIN, 'X-CSRF-Token': CSRF, 'Content-Type': 'application/json', 'User-Agent': 'Chrome/140 test'}
            start = client.post('/control/nexus/api/lara/basla', content=b'{}', headers=headers)
            assert start.status_code == 200, start.text
            session = start.json()['oturum']
            reply = client.post('/control/nexus/api/lara/soyle', content=json.dumps({'oturum': session, 'metin': 'Merhaba'}).encode(),
                                headers=headers)
            assert reply.status_code == 200 and reply.json()['reply'] == 'Merhaba'
            check = client.post('/control/nexus/api/lara/tarayici-testi', content=b'{"mikrofon":true}', headers=headers)
            assert check.status_code == 200
            assert client.post('/control/nexus/api/lara/basla', content=b'{}',
                               headers={**headers, 'X-CSRF-Token': 'yanlis'}).status_code == 403
            hook = {'message': {'type': 'status-update', 'call': {'id': 'yok'}}}
            assert client.post('/control/nexus/hook/vapi', json=hook, headers={'x-vapi-secret': 'w' * 40}).status_code == 422
            assert client.post('/control/nexus/hook/vapi', json=hook, headers={'x-vapi-secret': 'x'}).status_code == 401
        with closing(c.connect(path)) as db:
            assert 'Chrome/140' in db.execute("SELECT body FROM nexus_reports WHERE kind='gercek_test'").fetchone()[0]
    finally:
        server.shutdown()
        llm.set_backend(None)
        store.set_clock(None)
