"""Gerçek aday akışı, gerçek Chromium (masaüstü + mobil), SQLite ve PostgreSQL — sentetik veri.

03.12.2026 canlı hata: mülakatı tamamlayan aday, mülakat sonrası değerlendirme (aday deneyimi anketi) gönderiminde
"Değerlendirme gönderilemedi: İstek kaynağı geçersiz." aldı (Render istek kaydı: POST /api/aday-deneyimi → 403,
18:08–18:25 TSİ, canlı sürüm f06df0a).

Kök neden (f06df0a'daki kod): anket sayfası `Referrer-Policy: no-referrer` ile sunuluyordu; bu politika altında tarayıcılar
aynı kökenli fetch POST isteğinde `Origin: null` gönderir (Fetch standardı). Sunucu yalnız `https://ernasa.com` ve
`https://www.ernasa.com` Origin'ini kabul ediyordu; ayrıca hizmetin asıl adresi `https://ernasa.onrender.com` listede yoktu.
Sonuç: her gönderim 403. PR #92 (main) düzeltmesi + bu PR: sayfa `Referrer-Policy: same-origin`, Origin null ise
tarayıcının eklediği `Sec-Fetch-Site: same-origin`, Origin = isteğin geldiği sunucu (şema + Host) kabul; başka kökenler red.

Bu test adayın gerçekte yaptığını yapar: davet bağlantısından mülakat sayfasını açar, onayları verir, 10 soruyu tarayıcıda
yanıtlar, tamamlanma ekranındaki "deneyimi değerlendir" bağlantısına tıklar, anketi doldurup gönderir. Kayıt veritabanında
doğrulanır; mükerrer gönderim ve yetkisiz/başka kökenli gönderim reddedilir; mülakat cevapları ve rapor değişmez.
"""
import re
from contextlib import closing
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import pytest

import database
import hr_flow_automation as auto
from tests.test_ats_public_cv import intake  # noqa: F401
from tests.test_hr_decision_center_browser import SHOTS, _no_horizontal_overflow, playwright
from tests.test_hr_flow_automation import _exec, _invitation_token, automated  # noqa: F401
from tests.test_hr_flow_decision_center import flow  # noqa: F401

pytestmark = pytest.mark.parametrize("intake", ["sqlite", "postgres"], indirect=True)

DEVICES = {
    "desktop": {"viewport": {"width": 1440, "height": 900}},
    "mobile": {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True,
               "user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
                             "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"},
}
OLD_ALLOWED = {"https://ernasa.com", "https://www.ernasa.com"}   # f06df0a'daki kural
PR92_ALLOWED = OLD_ALLOWED | {"https://ernasa.onrender.com"}     # PR #92 (main) sabit listesi
PORTAL_HOST = "synthetic.ernasa.com"   # adaylar mülakatı firma portalı alt alan adında açar (<firma>.ernasa.com)


def _count(sql, args=()):
    with closing(database.get_connection()) as db:
        return db.cursor().execute(sql, args).fetchone()[0]


def _rows(sql, args=()):
    with closing(database.get_connection()) as db:
        return [tuple(r) for r in db.cursor().execute(sql, args).fetchall()]


def _candidate_with_open_interview(a, email):
    import candidate_experience
    candidate_experience.initialize_schema()            # üretimde uygulama açılışında kurulur
    app_id = a["apply"]("Sentetik Aday", email)
    a["screen"]()
    a["book"]()
    url = a["booking_url"](email)
    _, options = a["slots"](url)
    assert a["client"].post(url, data={"starts_at": options[2]}, follow_redirects=False).status_code == 303
    a["book"]()
    token = _invitation_token(a, email)
    now = datetime.now(timezone.utc)                   # mülakat penceresi şimdi açık
    _exec("UPDATE ats_schedules SET starts_at=?,ends_at=? WHERE application_id=? AND status='planned'",
          ((now - timedelta(minutes=1)).isoformat(), (now + timedelta(minutes=29)).isoformat(), app_id))
    _exec("UPDATE interview_links SET expires_at=? WHERE token=?", ((now + timedelta(hours=8)).isoformat(), token))
    return app_id, token


@pytest.mark.parametrize("device", ["desktop", "mobile"])
def test_candidate_completes_interview_and_submits_survey_in_real_browser(automated, device, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ERNASA_SURVEY_KEY", "synthetic-survey-key-" + "S" * 40)   # üretimde gizli anahtar (≥32 karakter)
    a = automated
    host = PORTAL_HOST
    app_id, token = _candidate_with_open_interview(a, f"aday.{device}@example.test")
    client = a["client"]
    base = f"https://{host}"
    survey_posts = []
    posts = []

    def forward(route):
        req = route.request
        parts = urlsplit(req.url)
        headers = {k: v for k, v in req.headers.items() if not k.startswith(":")}
        headers.update({"host": parts.netloc, "x-forwarded-proto": "https"})   # Render ön sunucusu gibi
        response_probe = None
        if req.method == "POST" and parts.path == "/api/aday-deneyimi":
            survey_posts.append(req.all_headers())
        response = client.request(req.method, parts.path + ("?" + parts.query if parts.query else ""),
                                  headers=headers, content=req.post_data_buffer)
        if req.method == "POST":
            posts.append((parts.path, response.status_code, response.text[:200]))
        route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

    SHOTS.mkdir(parents=True, exist_ok=True)
    with playwright.sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True, args=["--no-sandbox"])
        context = browser.new_context(**DEVICES[device])
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: d.dismiss())
        page.route(f"{base}/**", forward)

        # 1) Davet bağlantısı → mülakat sayfası, onaylar, 10 soru tarayıcıda
        page.goto(f"{base}/interview/{token}")
        banner = page.get_by_role("button", name="Kapat")
        if banner.count() and banner.first.is_visible():
            banner.first.click()                           # gizlilik bilgilendirmesini aday gibi kapat
        for box in ("#kvkkCheckbox", "#consentCheckbox", "#accuracyCheckbox"):
            page.locator(box).check()
        page.click("#startInterviewButton")
        for number in range(1, 11):
            page.wait_for_function(f"() => document.querySelector('#questionProgress') && "
                                   f"Number(document.querySelector('#questionProgress').dataset.number) === {number}")
            page.fill("#answerText", f"Sentetik yanıt {number}: depo süreçlerinde WMS ve sayım deneyimim var.")
            page.click("#submitAnswerButton")
        link = page.locator("a", has_text="deneyimini değerlendir")
        link.wait_for()
        assert _count("SELECT COUNT(*) FROM interview_answers WHERE token=?", (token,)) == 10
        answers_before = _rows("SELECT * FROM interview_answers WHERE token=? ORDER BY 1", (token,))

        # 2) Tamamlanma ekranındaki bağlantı → anket; sayfa başlığı ve form
        link.click()
        page.wait_for_url("**/aday-deneyimi?**")
        assert not page.locator("#interviewQuestion").is_hidden()
        for name in ("ease", "clarity", "interview", "overall"):
            page.locator(f'input[name="{name}"]').nth(3).check(force=True)
        page.fill("#comment", "Sentetik yorum: süreç anlaşılırdı.")
        page.check("#voluntary", force=True)
        assert _no_horizontal_overflow(page)
        page.click("#submit")
        page.wait_for_function("() => /Değerlendirmeniz alındı|gönderilemedi/.test(document.querySelector('#status').textContent)")
        status = page.inner_text("#status")
        page.screenshot(path=str(SHOTS / f"aday_anketi_{device}.png"), full_page=False)
        assert "Değerlendirmeniz alındı" in status, status
        assert _count("SELECT COUNT(*) FROM ernasa_candidate_experience WHERE source='mulakat'") == 1

        # Güncel sayfa (Referrer-Policy: same-origin) ile tarayıcı gerçek Origin'i gönderir
        sent = survey_posts[-1]
        assert sent.get("origin") == base
        # Kök neden: firma portalı kökeni ne f06df0a ne de PR #92'nin sabit listesinde var → ikisinde de 403
        assert sent["origin"] not in OLD_ALLOWED and sent["origin"] not in PR92_ALLOWED

        # 3) Mükerrer gönderim: yeni kayıt yok
        page.reload()
        for name in ("ease", "clarity", "interview", "overall"):
            page.locator(f'input[name="{name}"]').nth(1).check(force=True)
        page.check("#voluntary", force=True)
        page.click("#submit")
        page.wait_for_function("() => /Değerlendirmeniz alındı|gönderilemedi/.test(document.querySelector('#status').textContent)")
        assert _count("SELECT COUNT(*) FROM ernasa_candidate_experience WHERE source='mulakat'") == 1

        # 4) Yetkisiz / başka kökenli gönderimler
        body = {"source": "mulakat", "token": token, "ease": 1, "clarity": 1, "interview": 1, "overall": 1, "voluntary": True}
        cross = page.evaluate("""async ([url, body]) => {
            try { const r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'text/plain'}, body: JSON.stringify(body)});
                  return r.status; } catch (e) { return 'blocked'; } }""", [f"{base}/api/aday-deneyimi", body])
        assert cross in (403, 422)            # text/plain gövde veya köken kuralı: kayıt yok
        assert client.post("/api/aday-deneyimi", json=body,
                           headers={"Origin": "https://evil.example", "host": host, "x-forwarded-proto": "https"}).status_code == 403
        assert client.post("/api/aday-deneyimi", json={**body, "token": "X" * 43},
                           headers={"Origin": base, "host": host, "x-forwarded-proto": "https"}).status_code == 404
        assert client.post("/api/aday-deneyimi", json=body,
                           headers={"Origin": "null", "Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert _count("SELECT COUNT(*) FROM ernasa_candidate_experience") == 1

        # 5) Mülakat cevapları ve rapor kayıtları değişmedi
        assert _rows("SELECT * FROM interview_answers WHERE token=? ORDER BY 1", (token,)) == answers_before
        assert errors == []
        browser.close()


def _rule_f06df0a(headers):
    """Canlıdaki (f06df0a) candidate_experience._origin_ok kuralı."""
    return headers.get("origin", "") in OLD_ALLOWED


def _rule_pr92(headers):
    """PR #92 (main 68cc5a8) request_origin.same_origin kuralı."""
    origin = (headers.get("origin") or "").strip()
    if origin and origin != "null":
        return origin.rstrip("/") in PR92_ALLOWED
    return (headers.get("sec-fetch-site") or "").lower() == "same-origin"


def test_real_network_headers_on_company_portal_reproduce_the_403_and_pass_now(automated, monkeypatch):  # noqa: F811
    """Gerçek HTTP sunucusu + gerçek ağ başlıkları: Chromium firma portalı alt alan adına (DNS eşlemesiyle 127.0.0.1)
    bağlanır. Anket POST'unun Origin'i `http://synthetic.ernasa.com:<port>` olur; f06df0a ve PR #92 kuralları bu Origin'i
    reddeder (403 "İstek kaynağı geçersiz."), güncel kural (Origin = isteğin sunucusu) kabul eder ve kayıt oluşur."""
    import socket
    import threading
    import time

    import uvicorn
    from fastapi import FastAPI
    from starlette.middleware.base import BaseHTTPMiddleware
    import candidate_experience

    monkeypatch.setenv("ERNASA_SURVEY_KEY", "synthetic-survey-key-" + "S" * 40)
    a = automated
    app_id, token = _candidate_with_open_interview(a, "aday.portal@example.test")
    client = a["client"]
    portal = {"host": PORTAL_HOST, "origin": f"https://{PORTAL_HOST}"}
    started = client.post(f"/api/interviews/{token}/start", headers=portal)
    assert started.status_code == 200, started.text
    for number in range(started.json()["question_number"], 11):
        assert client.post(f"/api/interviews/{token}/answer", headers=portal,
                           json={"question_number": number, "answer": f"Yanıt {number}"}).status_code == 200
    seen = []
    app = FastAPI()
    app.include_router(candidate_experience.router)

    class Record(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            if request.method == "POST":
                seen.append({k: request.headers.get(k) for k in ("origin", "sec-fetch-site", "host")})
            return await call_next(request)
    app.add_middleware(Record)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    try:
        with playwright.sync_playwright() as engine:
            browser = engine.chromium.launch(headless=True, args=["--no-sandbox",
                                             f"--host-resolver-rules=MAP {PORTAL_HOST} 127.0.0.1"])
            page = browser.new_page()
            page.goto(f"http://{PORTAL_HOST}:{port}/aday-deneyimi?source=mulakat&token={token}")
            for name in ("ease", "clarity", "interview", "overall"):
                page.locator(f'input[name="{name}"]').nth(4).check()
            page.check("#voluntary")
            page.click("#submit")
            page.wait_for_function("() => /Değerlendirmeniz alındı|gönderilemedi/.test(document.querySelector('#status').textContent)")
            status = page.inner_text("#status")
            browser.close()
    finally:
        server.should_exit = True
        thread.join(5)
    sent = seen[-1]
    assert sent["origin"] == f"http://{PORTAL_HOST}:{port}"     # Sec-Fetch-* yalnız HTTPS/localhost kökenlerinde gönderilir
    assert sent["host"] == f"{PORTAL_HOST}:{port}"
    assert not _rule_f06df0a(sent) and not _rule_pr92(sent)           # canlıdaki ve PR #92'deki kural: 403
    assert "Değerlendirmeniz alındı" in status, status                  # güncel kural: kabul
    assert _count("SELECT COUNT(*) FROM ernasa_candidate_experience WHERE source='mulakat'") == 1


def test_safari_style_origin_null_is_accepted_only_with_same_origin_fetch_metadata(automated, monkeypatch):  # noqa: F811
    """WebKit/Safari `no-referrer` sayfasında POST'ta `Origin: null` gönderir (bu ortamda WebKit tarayıcısı yok; başlıklar
    Safari'nin gönderdiği biçimde verilir). f06df0a: 403; güncel: Sec-Fetch-Site same-origin ise kabul, cross-site red."""
    monkeypatch.setenv("ERNASA_SURVEY_KEY", "synthetic-survey-key-" + "S" * 40)
    a = automated
    app_id, token = _candidate_with_open_interview(a, "aday.safari@example.test")
    client = a["client"]
    portal = {"host": PORTAL_HOST, "origin": f"https://{PORTAL_HOST}"}
    started = client.post(f"/api/interviews/{token}/start", headers=portal)
    for number in range(started.json()["question_number"], 11):
        client.post(f"/api/interviews/{token}/answer", headers=portal, json={"question_number": number, "answer": f"Yanıt {number}"})
    body = {"source": "mulakat", "token": token, "ease": 5, "clarity": 5, "interview": 5, "overall": 5, "voluntary": True}
    safari = {"Origin": "null", "Sec-Fetch-Site": "same-origin", "host": PORTAL_HOST}
    assert not _rule_f06df0a({"origin": "null"})
    assert client.post("/api/aday-deneyimi", json=body, headers={**safari, "Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/api/aday-deneyimi", json=body, headers=safari).json() == {"received": True, "already_submitted": False}
    assert client.post("/api/aday-deneyimi", json=body, headers=safari).json()["already_submitted"] is True
    assert _count("SELECT COUNT(*) FROM ernasa_candidate_experience WHERE source='mulakat'") == 1
