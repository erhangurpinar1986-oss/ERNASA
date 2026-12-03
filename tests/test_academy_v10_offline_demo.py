"""Çevrimdışı Akademi V10 tanıtım dosyası: sunucusuz açılır, V9 sayfası çalışır, V10 akışları uçtan uca ilerler,
sayfa yenilenince kaldığı yerden devam eder, ağ isteği yapılmaz, mobilde yatay taşma olmaz."""
import pytest

from tests.test_hr_decision_center_browser import SHOTS, playwright


def test_offline_demo_runs_end_to_end_without_server(tmp_path, monkeypatch):
    import importlib.util, sys
    spec = importlib.util.spec_from_file_location("build_demo", "scripts/build_academy_v10_demo.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    out = module.build(str(tmp_path / "ernasa_akademi_v10.html"))
    html = open(out, encoding="utf-8").read()
    assert "Çevrimdışı tanıtım dosyası" in html and "v10Screen" in html and "ERNASA_V10_OFFLINE_DEMO" in html
    with playwright.sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True, args=["--no-sandbox"])
        for size, viewport in (("desktop", (1440, 900)), ("mobile", (390, 844))):
            context = browser.new_context(viewport={"width": viewport[0], "height": viewport[1]})
            page = context.new_page()
            errors, network = [], []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: network.append(r.url) if r.url.startswith("http") else None)
            page.on("dialog", lambda d: d.accept())
            page.goto("file://" + out)
            page.locator('[data-screen="v10"]').first.click()
            page.check('input[name="v10Mode"][value="text"]')
            card = page.locator("#v10VerificationCard")
            card.get_by_role("button", name="Başlat").click()
            page.wait_for_function("() => document.querySelectorAll('#v10VerificationCard .v10-msg.ai').length === 1")
            for _ in range(15):
                if "Tamamlandı" in card.locator(".v10-status").inner_text():
                    break
                card.locator("textarea").fill("Somut cevabım: haftada 12 görüşme, 4 demo; indirim talebini CONTROL onayına sunarım.")
                card.get_by_role("button", name="Cevabı gönder").click()
                page.wait_for_timeout(500)
            assert "Tamamlandı" in card.locator(".v10-status").inner_text()
            customer = page.locator("#v10CustomerCard")
            customer.get_by_role("button", name="Başlat").click()
            page.wait_for_function("() => document.querySelectorAll('#v10CustomerCard .v10-msg.ai').length === 1")
            customer.locator("textarea").fill("Mevcut ATS'nizi koruyarak pilot öneririm; ölçütleri birlikte belirleriz.")
            customer.get_by_role("button", name="Cevabı gönder").click()
            page.wait_for_function("() => document.querySelectorAll('#v10CustomerCard .v10-msg.ai').length === 2")
            page.reload()  # yenileme: durum yerel depodan geri gelir
            page.locator('[data-screen="v10"]').first.click()
            page.wait_for_function("() => document.querySelectorAll('#v10CustomerCard .v10-msg').length === 3")
            page.check('input[name="v10Mode"][value="text"]')
            for _ in range(16):
                if "Tamamlandı" in customer.locator(".v10-status").inner_text():
                    break
                customer.locator("textarea").fill("Yazılı teyit ve CONTROL onayıyla ilerleriz; pilot planını paylaşırım.")
                customer.get_by_role("button", name="Cevabı gönder").click()
                page.wait_for_timeout(500)
            assert "Tamamlandı" in customer.locator(".v10-status").inner_text()
            assert "Ürün referansı ve garanti isteyen müşteri" in customer.inner_text()
            page.fill("#v10PlanText", "90 günlük hedefim 4 Growth ve 1 Eğitim Platformu müşterisi. " * 6)
            page.click("#v10PlanSend")
            page.wait_for_function("() => document.getElementById('v10PlanStatus').textContent.startsWith('✓')")
            assert page.inner_text("#v10Done") == "3/3"
            assert "Eğitim Platformu — Starter: matrah 75 USD, KDV hariç satış 81.74 USD" in page.inner_text("#v10PlanRules")
            assert page.evaluate("document.documentElement.scrollWidth") <= viewport[0]
            assert errors == [] and network == []
            page.screenshot(path=str(SHOTS / f"akademi_v10_cevrimdisi_{size}.png"), full_page=False)
            context.close()
        browser.close()
