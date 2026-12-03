"""Aday deneyimi anketi 403 düzeltmesi (02.12.2026) — sentetik veri.

Kök neden: anket ve Akademi sayfaları `Referrer-Policy: no-referrer` ile sunuluyordu. Bu politika altında
bazı tarayıcılar (WebKit/Safari; CONTROL kodunda da belgelenmiş davranış) aynı siteye yapılan POST
isteğinde `Origin: null` gönderir; sunucu yalnız tam alan adını kabul ettiği için gönderim 403 alıyordu.
Düzeltme: sayfalar `Referrer-Policy: same-origin` ile sunulur ve Origin "null"/eksikse tarayıcının
eklediği `Sec-Fetch-Site: same-origin` başlığı kabul edilir. Başka siteden gelen istek yine reddedilir."""
import socket
import threading
import time

import pytest
import uvicorn
from fastapi import FastAPI

import request_origin
from tests.test_candidate_experience import assigned, client, payload  # noqa: F401
from tests.test_hr_decision_center_browser import playwright


class Req:
    def __init__(self, **headers):
        self.headers = {k.replace("_", "-"): v for k, v in headers.items()}


@pytest.mark.parametrize("headers,ok", [
    ({"origin": "https://ernasa.com"}, True),
    ({"origin": "https://www.ernasa.com"}, True),
    ({"origin": "https://ernasa.onrender.com"}, True),
    ({"origin": "null", "sec_fetch_site": "same-origin"}, True),
    ({"sec_fetch_site": "same-origin"}, True),
    ({"origin": "null", "sec_fetch_site": "cross-site"}, False),
    ({"origin": "null"}, False),
    ({}, False),
    ({"origin": "https://evil.example", "sec_fetch_site": "same-origin"}, False),
    ({"origin": "https://ernasa.com.evil.example"}, False),
    # Origin = isteğin geldiği sunucu (özel alan adı / Render alt alan adı), şema X-Forwarded-Proto'dan
    ({"origin": "https://ik.ernasa-musteri.com.tr", "host": "ik.ernasa-musteri.com.tr", "x_forwarded_proto": "https"}, True),
    ({"origin": "https://ernasa.onrender.com", "host": "ernasa.onrender.com:443", "x_forwarded_proto": "https"}, True),
    ({"origin": "http://127.0.0.1:9123", "host": "127.0.0.1:9123", "x_forwarded_proto": "http"}, True),
    ({"origin": "http://ernasa.onrender.com", "host": "ernasa.onrender.com", "x_forwarded_proto": "https"}, False),
    ({"origin": "https://evil.example", "host": "ernasa.onrender.com", "x_forwarded_proto": "https"}, False),
    ({"origin": "https://ernasa.onrender.com.evil.example", "host": "ernasa.onrender.com", "x_forwarded_proto": "https"}, False),
    ({"origin": "https://evil.example", "host": "evil.example@ernasa.com", "x_forwarded_proto": "https"}, False),
    ({"origin": "null", "host": "ernasa.onrender.com", "sec_fetch_site": "same-site"}, False),
])
def test_same_origin_rules(headers, ok):
    assert request_origin.same_origin(Req(**headers)) is ok


def test_survey_accepts_null_origin_from_same_site_and_rejects_cross_site(client):  # noqa: F811
    token = assigned(client)
    page = client.get(f"/aday-deneyimi?source=egitim&token={token}")
    assert page.status_code == 200 and page.headers["referrer-policy"] == "same-origin"
    cross = client.post("/api/aday-deneyimi", json=payload(token),
                        headers={"Origin": "null", "Sec-Fetch-Site": "cross-site"})
    assert cross.status_code == 403
    ok = client.post("/api/aday-deneyimi", json=payload(token), headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"})
    assert ok.status_code == 200, ok.text and ok.json()["already_submitted"] is False


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_survey_submits_from_real_browser_over_http(client, monkeypatch):  # noqa: F811
    """Gerçek Chromium + gerçek HTTP sunucusu: sayfadan anket gönderimi 200 alır ve kayıt oluşur."""
    token = assigned(client)
    port = _free_port()
    monkeypatch.setenv("ERNASA_TRUSTED_ORIGINS", f"http://127.0.0.1:{port}")
    app = client.app
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    try:
        with playwright.sync_playwright() as engine:
            browser = engine.chromium.launch(headless=True, args=["--no-sandbox"])
            page = browser.new_page()
            seen = {}
            page.on("request", lambda r: seen.setdefault(r.url, r.headers) if r.method == "POST" else None)
            page.goto(f"http://127.0.0.1:{port}/aday-deneyimi?source=egitim&token={token}")
            for name in ("ease", "clarity", "overall", "training"):
                page.locator(f'input[name="{name}"]').first.check()
            page.check("#voluntary")
            page.click("#submit")
            page.wait_for_function("() => document.querySelector('#status').textContent.includes('Değerlendirmeniz alındı')")
            browser.close()
    finally:
        server.should_exit = True
        thread.join(5)
    import candidate_experience
    assert candidate_experience.summary()["egitim"]["count"] == 1
