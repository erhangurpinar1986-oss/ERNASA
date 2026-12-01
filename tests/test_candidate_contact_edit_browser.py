"""Karar Merkezi · 'Aday Bilgilerini Düzenle' penceresi (Chromium, sentetik veri, masaüstü + mobil)."""
import functools

import pytest

import hr_flow_booking
from tests.test_ats_public_cv import intake  # noqa: F401
from tests.test_hr_decision_center_browser import SHOTS, VIEWPORTS, _no_horizontal_overflow, playwright
from tests.test_hr_flow_automation import _all, _one, automated  # noqa: F401
from tests.test_hr_flow_automation_browser import _page, scene  # noqa: F401
from tests.test_hr_flow_decision_center import flow  # noqa: F401


@pytest.mark.parametrize("intake", ["sqlite"], indirect=True)
@pytest.mark.parametrize("device", ["desktop", "mobile"])
def test_edit_contact_dialog_updates_candidate_and_resends_link(scene, monkeypatch, device):
    sent = []

    def provider(candidate, url, **kwargs):
        sent.append((candidate["email"], url))
        return "synthetic-resend"
    monkeypatch.setattr(hr_flow_booking, "resend_availability",
                        functools.partial(hr_flow_booking.resend_availability, send_availability=provider))
    candidates_before = _one("SELECT COUNT(*) AS n FROM ats_candidates")["n"]
    with playwright.sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True, args=["--no-sandbox"])
        context, page, errors = _page(browser, scene, VIEWPORTS[device])
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin="https://synthetic.ernasa.com")
        page.goto("https://synthetic.ernasa.com/ik-v5")
        notice = page.locator("#ernasa-legal-notice button", has_text="Kapat")
        if notice.count():
            notice.first.click()
        if device == "mobile" and page.locator("#mobileMenuButton, .mobile-menu-toggle").count():
            page.locator("#mobileMenuButton, .mobile-menu-toggle").first.click()
        page.click("#selinIntakeMenu")
        page.wait_for_selector(".hdc-chip")
        page.locator(".hdc-chip", has_text="Tümü").first.click()
        page.locator(".hdc-row", has_text="Okan Seçecek").click()
        page.wait_for_function("() => document.querySelector('.hdc-cand h3')?.textContent === 'Okan Seçecek'")
        page.get_by_role("button", name="Aday Bilgilerini Düzenle").click()
        dialog = page.locator(".hdc-dialog")
        assert dialog.get_by_label("E-posta adresi").input_value() == "okan.secer@example.test"
        dialog.get_by_label("Ad soyad").fill("Okan Seçecek Yılmaz")
        dialog.get_by_label("E-posta adresi").fill("okan.dogru@example.test")
        dialog.get_by_label("Telefon").fill("+90 532 000 11 22")
        resend = dialog.locator("input[name=resend_invitation]")
        assert resend.is_checked()  # e-posta değişince otomatik işaretlenir
        assert "Gün/Saat Seçim Bağlantısını Tekrar Gönder" in dialog.inner_text()
        page.screenshot(path=str(SHOTS / f"aday_bilgi_duzenle_form_{device}.png"))
        dialog.get_by_role("button", name="Kaydet").click()
        page.wait_for_selector(".hdc-flash")
        page.wait_for_function("() => document.querySelector('.hdc-cand h3')?.textContent === 'Okan Seçecek Yılmaz'")
        flash = page.locator(".hdc-flash").inner_text()
        assert "Aday bilgileri güncellendi." in flash and "okan.dogru@example.test adresine gönderildi" in flash
        box = page.locator(".hdc-center .hdc-linkcard input[readonly]")
        url = box.input_value()
        assert "/mulakat-uygunluk/" in url and sent == [("okan.dogru@example.test", url)]
        page.locator(".hdc-center .hdc-linkcard").get_by_role("button", name="Bağlantıyı kopyala").click()
        assert page.evaluate("navigator.clipboard.readText()") == url
        assert "okan.dogru@example.test" in page.locator(".hdc-cand").inner_text()
        assert _no_horizontal_overflow(page)
        page.screenshot(path=str(SHOTS / f"aday_bilgi_duzenle_sonuc_{device}.png"))
        page.click("#hdc-tab-history")
        history = page.locator("#hdc-panel-history").inner_text()
        assert "E-posta: okan.secer@example.test → okan.dogru@example.test" in history
        assert "Gün/saat seçim bağlantısı · e-posta gönderildi" in history
        assert _one("SELECT COUNT(*) AS n FROM ats_candidates")["n"] == candidates_before
        assert _all("SELECT email FROM ats_candidates WHERE email LIKE 'okan%'") == [{"email": "okan.dogru@example.test"}]
        assert errors == []
        context.close()
        browser.close()


@pytest.mark.parametrize("intake", ["sqlite"], indirect=True)
@pytest.mark.parametrize("device", ["desktop", "mobile"])
def test_failed_email_card_shows_reason_and_manual_link(scene, monkeypatch, device):
    from tests.test_hr_flow_automation import _exec
    sent = []

    def provider(candidate, url, **kwargs):
        sent.append((candidate["email"], url))
        return "synthetic-resend"
    monkeypatch.setattr(hr_flow_booking, "resend_availability",
                        functools.partial(hr_flow_booking.resend_availability, send_availability=provider))
    app_id = scene["waiting"]
    # canlıdaki durum: eksik alan adlı adres, başarısız uygunluk e-postası
    _exec("""UPDATE ats_candidates SET email='okan.secer@hotmail.c' WHERE id=(SELECT candidate_id FROM ats_applications
        WHERE id=?)""", (app_id,))
    _exec("UPDATE flow_booking_jobs SET status='failed',error_code='EmailDeliveryError' WHERE application_id=?", (app_id,))
    _exec("UPDATE flow_contact_outbox SET status='failed' WHERE application_id=?", (app_id,))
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
        row = page.locator(".hdc-row", has_text="Okan Seçecek")
        assert "E-posta gönderilemedi" in row.inner_text()
        row.click()
        card = page.locator(".hdc-delivery")
        card.wait_for()
        text = card.inner_text()
        assert "E-posta gönderilemedi" in text and "alan adı eksik" in text and "hotmail.c" in text
        assert card.get_by_role("button", name="Tekrar Gönder").is_disabled()  # bozuk adrese gönderilmez
        card.scroll_into_view_if_needed()
        page.screenshot(path=str(SHOTS / f"eposta_hatasi_kart_{device}.png"))
        # İK bağlantıyı e-postasız oluşturup kopyalar (adaya manuel iletmek için)
        card.get_by_role("button", name="Bağlantıyı oluştur ve kopyala (e-postasız)").click()
        box = page.locator(".hdc-center .hdc-linkcard input[readonly]")
        box.wait_for()
        url = box.input_value()
        assert "/mulakat-uygunluk/" in url and sent == []
        page.locator(".hdc-center .hdc-linkcard").get_by_role("button", name="Bağlantıyı kopyala").click()
        assert page.evaluate("navigator.clipboard.readText()") == url
        # adres düzeltilip tekrar gönderilince hata kartı kalkar
        page.locator(".hdc-delivery").get_by_role("button", name="Aday Bilgilerini Düzenle").click()
        dialog = page.locator(".hdc-dialog")
        dialog.get_by_label("E-posta adresi").fill("okan.secer@hotmail.com")
        assert dialog.locator("input[name=resend_invitation]").is_checked()
        dialog.get_by_role("button", name="Kaydet").click()
        page.wait_for_function("() => (document.querySelector('.hdc-flash')?.textContent || '').includes('okan.secer@hotmail.com')")
        assert page.locator(".hdc-delivery").count() == 0
        assert [e for e, _ in sent] == ["okan.secer@hotmail.com"]
        assert _no_horizontal_overflow(page)
        assert errors == []
        context.close()
        browser.close()
