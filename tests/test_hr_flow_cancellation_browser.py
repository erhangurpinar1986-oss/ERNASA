"""Karar Merkezi · randevu iptali bildirimi ve adaylıktan çekilme (Chromium, sentetik veri, masaüstü + mobil)."""
import pytest

from tests.test_ats_public_cv import intake  # noqa: F401
from tests.test_hr_decision_center_browser import SHOTS, VIEWPORTS, _no_horizontal_overflow, playwright
from tests.test_hr_flow_automation import _one, automated  # noqa: F401
from tests.test_hr_flow_automation_browser import _page, scene  # noqa: F401
from tests.test_hr_flow_decision_center import flow  # noqa: F401


@pytest.mark.parametrize("intake", ["sqlite"], indirect=True)
@pytest.mark.parametrize("device", ["desktop", "mobile"])
def test_cancellation_notice_history_and_withdrawal_in_decision_center(scene, device):
    a = scene["a"]
    app_id = scene["booked"]
    cancel = a["client"].post(scene["urls"]["booked"], data={"cancel": "1", "reason": "Ulaşım sorunu yaşıyorum."},
                              follow_redirects=False)
    assert cancel.status_code == 303
    with playwright.sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True, args=["--no-sandbox"])
        context, page, errors = _page(browser, scene, VIEWPORTS[device])
        page.on("dialog", lambda d: d.accept())
        page.goto("https://synthetic.ernasa.com/ik-v5")
        notice = page.locator("#ernasa-legal-notice button", has_text="Kapat")
        if notice.count():
            notice.first.click()
        if device == "mobile" and page.locator("#mobileMenuButton, .mobile-menu-toggle").count():
            page.locator("#mobileMenuButton, .mobile-menu-toggle").first.click()
        page.click("#selinIntakeMenu")
        page.wait_for_selector(".hdc-chip")
        page.wait_for_function("() => document.querySelector('.hdc-bell .hdc-badge')?.textContent === '1'")
        page.click(".hdc-bell")
        box = page.locator("#hdc-notices")
        assert "Mülakat randevusu iptal edildi: Nazlı Randevu" in box.inner_text()
        assert "Ulaşım sorunu yaşıyorum." in box.inner_text()
        page.screenshot(path=str(SHOTS / f"iptal_bildirimi_{device}.png"), full_page=False)
        box.get_by_role("button", name="Adayı aç").first.click()
        page.wait_for_function("() => document.querySelector('.hdc-cand h3')?.textContent === 'Nazlı Randevu'")
        page.wait_for_function("() => document.querySelector('.hdc-bell .hdc-badge')?.hidden === true")
        assert "Aday randevuyu iptal etti" in page.locator(".hdc-center").inner_text()
        page.click("#hdc-tab-history")
        history = page.locator("#hdc-panel-history").text_content()
        assert "Randevu iptalleri ve adaylıktan çekilme" in history and "Ulaşım sorunu yaşıyorum." in history
        assert "Geçersiz kılındı" in history and "Aday tarafından" in history and "Randevu iptal edildi" in history
        page.get_by_role("button", name="Adaylıktan çekildi olarak kaydet").click()
        dialog = page.locator(".hdc-dialog")
        dialog.get_by_label("Gerekçe / adayın bildirimi").fill("Aday telefonla adaylıktan çekildiğini bildirdi.")
        dialog.get_by_role("button", name="Kaydet").click()
        page.wait_for_function("() => (document.querySelector('.hdc-center')?.textContent || '').includes('Aday adaylıktan çekildi')")
        assert page.get_by_role("button", name="Adaylıktan çekildi olarak kaydet").count() == 0
        assert _one("SELECT closure FROM ats_applications WHERE id=?", (app_id,))["closure"] == "withdrawn"
        assert _no_horizontal_overflow(page)
        page.screenshot(path=str(SHOTS / f"adayliktan_cekildi_{device}.png"), full_page=False)
        assert errors == []
        context.close()
        browser.close()
