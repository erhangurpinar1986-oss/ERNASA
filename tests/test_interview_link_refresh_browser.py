"""Karar Merkezi · Süreç Geçmişi: 'Mülakat Bağlantısını Yenile' kartı (Chromium, sentetik veri)."""
import pytest

from tests.test_ats_public_cv import intake  # noqa: F401
from tests.test_hr_decision_center_browser import SHOTS, VIEWPORTS, _no_horizontal_overflow, playwright
from tests.test_hr_flow_automation import _one, automated  # noqa: F401
from tests.test_hr_flow_automation_browser import _page, scene  # noqa: F401
from tests.test_hr_flow_decision_center import flow  # noqa: F401


@pytest.mark.parametrize("intake", ["sqlite"], indirect=True)
@pytest.mark.parametrize("device", ["desktop", "mobile"])
def test_refresh_link_card_creates_copyable_link(scene, monkeypatch, device):
    a = scene["a"]
    main = a["main"]
    sent = []
    monkeypatch.setattr(main, "_dispatch_interview_email",
                        lambda token, actor, **kw: sent.append(token) or {"message": "kabul edildi"})
    with playwright.sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True, args=["--no-sandbox"])
        context, page, errors = _page(browser, scene, VIEWPORTS[device])
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin="https://synthetic.ernasa.com")
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto("https://synthetic.ernasa.com/ik-v5")
        notice = page.locator("#ernasa-legal-notice button", has_text="Kapat")
        if notice.count():
            notice.first.click()
        if device == "mobile" and page.locator("#mobileMenuButton, .mobile-menu-toggle").count():
            page.locator("#mobileMenuButton, .mobile-menu-toggle").first.click()
        page.click("#selinIntakeMenu")
        page.wait_for_selector(".hdc-chip")
        page.locator(".hdc-chip", has_text="Tümü").first.click()
        page.locator(".hdc-row", has_text="Nazlı Randevu").click()
        page.wait_for_function("() => document.querySelector('.hdc-cand h3')?.textContent === 'Nazlı Randevu'")
        page.click("#hdc-tab-history")
        card = page.locator("#hdc-panel-history .hdc-linkcard")
        assert card.is_visible()
        page.fill("#hdc-link-start", "2026-12-24T11:00")
        card.get_by_role("button", name="Mülakat Bağlantısını Yenile").click()
        page.wait_for_selector("#hdc-panel-history .hdc-linkcard input[readonly]")
        url = card.locator("input[readonly]").input_value()
        assert "/interview/" in url and len(url.rsplit("/", 1)[1]) == 43
        assert "adayın kayıtlı e-posta adresine gönderildi" in card.inner_text()
        card.get_by_role("button", name="Bağlantıyı kopyala").click()
        assert page.evaluate("navigator.clipboard.readText()") == url
        assert _no_horizontal_overflow(page)
        card.scroll_into_view_if_needed()
        page.screenshot(path=str(SHOTS / f"baglanti_yenile_{device}.png"))
        assert sent == [url.rsplit("/", 1)[1]]
        assert _one("SELECT COUNT(*) AS n FROM interview_links WHERE status='superseded'")["n"] == 1
        assert errors == []
        context.close()
        browser.close()
