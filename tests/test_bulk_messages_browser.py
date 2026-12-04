"""Gerçek Chromium ile Toplu Aday İletişim kabul testi (masaüstü + mobil).

Gerçek İK V5 sayfası (ernasa_v5_ik.html + bulk_messages.js + hr_decision_center.js + ats_suite.js) açılır;
istekler gerçek FastAPI uygulamasına iletilir. E-posta sağlayıcısı SAHTEDİR (mock): gerçek adaya e-posta gitmez.
"""
from uuid import uuid4

import pytest

import bulk_messages
from tests.test_ats_public_cv import intake  # noqa: F401
from tests.test_hr_decision_center_browser import (SHOTS, VIEWPORTS, _no_horizontal_overflow, _open,  # noqa: F401
                                                   browser_app)
from tests.test_hr_flow_decision_center import flow  # noqa: F401

playwright = pytest.importorskip("playwright.sync_api")


def _fake_provider(sent):
    def send(recipient, subject, body, *, idempotency_key):
        assert recipient.endswith("@example.test")
        sent.append((recipient, subject, body))
        return "<browser-%s@brevo.invalid>" % uuid4().hex[:8]
    return send


def _row_box(page, name):
    return page.locator(".ebm-pick", has=page.locator(".hdc-row", has_text=name)).locator("input.ebm-row-check")


@pytest.mark.parametrize("intake", ["sqlite"], indirect=True)
def test_bulk_message_from_decision_center_desktop_and_mobile(browser_app):
    flow, names, token = browser_app
    SHOTS.mkdir(parents=True, exist_ok=True)
    sent = []
    with playwright.sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True, args=["--no-sandbox"])
        context, page, errors = _open(browser, flow["client"], token, VIEWPORTS["desktop"])
        assert page.locator(".hdc-row").count() == 4  # mevcut karar merkezi davranışı korunur
        bar = page.locator(".hdc-list-tools .ebm-bar")
        send_button = bar.get_by_role("button", name="✉ Toplu Mesaj Gönder")
        assert send_button.is_disabled()
        # Tekli ve çoklu seçim
        _row_box(page, "Ayşe Sentetik").check()
        assert bar.locator("strong").inner_text() == "1 aday seçildi"
        _row_box(page, "Burak Örnek").check()
        assert bar.locator("strong").inner_text() == "2 aday seçildi"
        # Seçim kutusu aday dosyasını açmaz; satır tıklaması eskisi gibi çalışır
        assert page.locator(".hdc-row[aria-current=true]").count() == 0
        # Filtrelenenlerin tümü ve seçimi kaldır
        bar.get_by_role("button", name="Filtrelenenlerin tümünü seç").click()
        assert bar.locator("strong").inner_text() == "4 aday seçildi"
        bar.get_by_role("button", name="Seçimi kaldır").click()
        assert bar.locator("strong").inner_text() == "0 aday seçildi"
        _row_box(page, "Ayşe Sentetik").check()
        _row_box(page, "Burak Örnek").check()
        send_button.click()
        dialog = page.get_by_role("dialog", name="Toplu Mesaj Gönder")
        dialog.wait_for()
        dialog.get_by_label("Hazır mesaj şablonu").select_option(label="Genel bilgilendirme")
        assert "{{first_name}}" in dialog.get_by_label("Mesaj içeriği").input_value()
        page.screenshot(path=str(SHOTS / "toplu_mesaj_01_olustur.png"))
        dialog.get_by_role("button", name="Ön izle ve devam et").click()
        confirm = page.get_by_role("dialog", name="Ön izleme ve gönderim onayı")
        confirm.wait_for()
        preview = confirm.locator(".ebm-preview").inner_text()
        assert "Merhaba Ayşe," in preview or "Merhaba Burak," in preview
        assert "{{" not in preview
        go = confirm.get_by_role("button", name="2 adaya gönder")
        assert go.is_disabled()
        confirm.locator("#ebm-confirm").check()
        page.screenshot(path=str(SHOTS / "toplu_mesaj_02_onizleme.png"))
        go.click()
        result = page.get_by_role("dialog", name="Toplu gönderim sonucu")
        result.wait_for()
        assert result.locator(".ebm-stat", has_text="Bekleyen").locator("b").inner_text() == "2"
        assert not sent  # tarayıcı isteği yalnızca kuyruğa alır
        while bulk_messages.process_one(_fake_provider(sent)):
            pass
        page.wait_for_function("""() => [...document.querySelectorAll('.ebm-stat')].some(
            s => s.textContent.includes('Başarılı') && s.querySelector('b').textContent === '2')""", timeout=10000)
        assert sorted(r for r, _, _ in sent) == ["ayse@example.test", "burak@example.test"]
        page.screenshot(path=str(SHOTS / "toplu_mesaj_03_sonuc.png"))
        result.get_by_role("button", name="Kapat").last.click()
        # İletişim geçmişi aday dosyasında görünür
        page.locator(".hdc-row", has_text="Ayşe Sentetik").click()
        page.get_by_role("tab", name="Bildirimler").click()
        history = page.locator(".ebm-history")
        history.get_by_text("Sağlayıcıya iletildi").first.wait_for()
        assert history.locator("h4").first.text_content() == "İletişim Geçmişi"
        assert "null" not in history.text_content()
        assert not errors, errors
        context.close()

        # Mobil: kaydırma taşması yok, oluşturma penceresi ekrana sığar
        context, page, errors = _open(browser, flow["client"], token, VIEWPORTS["mobile"])
        bar = page.locator(".hdc-list-tools .ebm-bar")
        _row_box(page, "Cem Deneme").check()
        bar.get_by_role("button", name="✉ Toplu Mesaj Gönder").click()
        dialog = page.get_by_role("dialog", name="Toplu Mesaj Gönder")
        dialog.wait_for()
        box = page.locator(".ebm-dialog").bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= VIEWPORTS["mobile"][0] + 1
        assert _no_horizontal_overflow(page)
        page.screenshot(path=str(SHOTS / "toplu_mesaj_04_mobil.png"))
        assert not errors, errors
        context.close()
        browser.close()
