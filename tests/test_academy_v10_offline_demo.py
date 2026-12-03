"""Çevrimdışı Akademi V10 tanıtım dosyası: sunucusuz açılır, V9 sayfası çalışır, V10 akışları uçtan uca ilerler,
sayfa yenilenince kaldığı yerden devam eder, ağ isteği yapılmaz, mobilde yatay taşma olmaz."""
import pytest

from tests.test_hr_decision_center_browser import SHOTS, playwright


def test_offline_demo_runs_end_to_end_without_server(tmp_path, monkeypatch):
    import importlib.util, sys
    spec = importlib.util.spec_from_file_location("build_demo", "scripts/build_academy_v10_demo.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import os
    before = os.environ.get("ERNASA_ACADEMY_V10")
    out = module.build(str(tmp_path / "ernasa_akademi_v10.html"))
    assert os.environ.get("ERNASA_ACADEMY_V10") == before          # üretici ortamı kirletmez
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
            for _ in range(40):
                if "Tamamlandı" in customer.locator(".v10-status").inner_text():
                    break
                customer.locator("textarea").fill("Yazılı teyit ve CONTROL onayıyla ilerleriz; pilot planını paylaşırım.")
                customer.get_by_role("button", name="Cevabı gönder").click()
                page.wait_for_timeout(500)
            assert "Tamamlandı" in customer.locator(".v10-status").inner_text()
            shown = customer.inner_text()
            assert "Şube müdürü · Toros Otomotiv (sentetik)" in shown and "Tanıtım yanıtı — gerçek sistemde AI üretir" in shown
            assert "Ürünle ilgilenmez" not in shown                      # gizli profil gösterilmez
            # Laboratuvar: kayıt edilir, değerlendirme yapılmadığı açıkça söylenir
            lab = page.locator("#v10LabCard")
            lab.locator("details.open:not(.submitted) textarea").fill("Lojistik sektöründe 200+ çalışanlı, ayda 50+ başvuru alan firmalar.")
            lab.get_by_role("button", name="Aşamayı gönder").click()
            page.wait_for_function("() => document.getElementById('v10LabStatus').textContent.includes('1/12')")
            assert "Çevrimdışı tanıtımda değerlendirme yapılmaz" in lab.inner_text() and "Puan:" not in lab.inner_text()
            lab.locator('input[name="v10Company"][value="atlas"]').check()
            lab.locator("details.open:not(.submitted) textarea").fill("Atlas Lojistik 420 çalışanlı, ayda 85 başvuru.")
            lab.get_by_role("button", name="Aşamayı gönder").click()
            page.wait_for_function("() => document.getElementById('v10LabStatus').textContent.includes('2/12')")
            assert "Sinan A." in lab.inner_text()                        # seçilen firmanın sentetik profilleri
            # 60 günlük plan: CONTROL kataloğuyla tarayıcıda kontrol
            for key, value in (("daily_research", 12), ("weekly_research", 60), ("contacts", 300), ("meetings", 60),
                               ("demos", 30), ("offers", 20), ("sales", 8)):
                page.fill(f"#v10p_{key}", str(value))
            page.fill('[data-pkg="hr_flow:Growth:first"]', "5")
            page.fill('[data-pkg="hr_flow:Business:first"]', "3")
            page.fill("#v10PlanRevenue", "100")
            page.fill("#v10PlanCommission", "687,50")
            page.fill("#v10PlanText", "Haftalık takvim, CRM takibi ve demo sonrası 48 saat içinde teklif. " * 3)
            page.click("#v10PlanCheck")
            page.wait_for_function("() => document.getElementById('v10PlanStatus').textContent.includes('Toplam satış geliri')")
            page.fill("#v10PlanRevenue", "2997,12")
            page.click("#v10PlanSend")
            page.wait_for_function("() => document.getElementById('v10PlanStatus').textContent.startsWith('✓')")
            assert page.inner_text("#v10Done") == "3/4"
            assert "Eğitim Platformu — Starter: matrah 75 USD, KDV hariç satış 81.74 USD" in page.inner_text("#v10PlanRules")
            assert "laboratuvar aşamaları değerlendirilmez" in page.inner_text("#v10Screen")
            assert page.evaluate("document.documentElement.scrollWidth") <= viewport[0]
            assert errors == [] and network == []
            page.screenshot(path=str(SHOTS / f"akademi_v10_cevrimdisi_{size}.png"), full_page=False)
            context.close()
        browser.close()
