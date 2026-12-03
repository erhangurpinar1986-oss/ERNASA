"""Kurumsal ürün sayfaları (PR #99) + Demo Talep Et (PR #98) gerçek tarayıcıda birlikte: ürün sayfasındaki
"Demo Talep Et" düğmesi formu açar, ürün ön seçilir, kaynak bilgisi talebe yazılır. Ağ yok; CONTROL çağrısı sahte."""
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient

import demo_requests
from control import demo
from tests.test_demo_requests_site import env  # noqa: F401
from tests.test_hr_decision_center_browser import SHOTS, VIEWPORTS, _no_horizontal_overflow, playwright

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("page_name,product", [("project-ik.html", "hr_flow"), ("project-egitim.html", "education")])
@pytest.mark.parametrize("device", ["desktop", "mobile"])
def test_product_page_demo_button_opens_form_with_product_preselected(monkeypatch, env, page_name, product, device):  # noqa: F811
    calls = []

    def fake(operation, **fields):
        calls.append((operation, fields))
        return {"slots": [{"tarih": "2026-12-07", "gun": "Pazartesi 7 Aralık", "saatler": ["10:00", "14:00"]}],
                "urunler": dict(demo.PRODUCTS), "kvkk_surum": "v1"}
    monkeypatch.setattr(demo_requests, "control_call", fake)
    app = FastAPI()
    app.include_router(demo_requests.router)
    app.mount("/corporate", StaticFiles(directory=ROOT / "frontend/corporate", html=True), name="corporate")
    client = TestClient(app)

    def forward(route):
        req = route.request
        url = req.url.replace("http://ernasa.test", "")
        response = client.request(req.method, url, headers={k: v for k, v in req.headers.items() if k.lower() != "host"},
                                  content=req.post_data_buffer)
        route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

    SHOTS.mkdir(parents=True, exist_ok=True)
    with playwright.sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True, args=["--no-sandbox"])
        context = browser.new_context(viewport=dict(zip(("width", "height"), VIEWPORTS[device])))
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("http://ernasa.test/**", forward)
        page.goto(f"http://ernasa.test/corporate/detay/{page_name}")
        assert _no_horizontal_overflow(page)
        page.locator("a", has_text="Demo Talep Et").first.click()
        page.wait_for_url("**/demo?**")
        page.wait_for_function("() => document.querySelector('select[name=urun]').options.length > 1")
        assert page.eval_on_selector("select[name=urun]", "e => e.value") == product
        assert _no_horizontal_overflow(page)
        page.screenshot(path=str(SHOTS / f"demo_{product}_{device}.png"), full_page=False)
        assert errors == []
        browser.close()
    assert calls and calls[0][0] == "demo_slots"
