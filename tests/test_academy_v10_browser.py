"""ERNASA Akademi V10 — gerçek tarayıcıda (Chromium, sahte mikrofon) aday deneyimi; masaüstü ve mobil.

Yazılı (eşdeğer alternatif) ve sesli cevap, sorunun önceden gösterilmemesi, yenileme sonrası kaldığı yerden devam,
gönderilemeyen sesli cevabın cihazda saklanıp yeniden gönderilmesi, satış planı ve İK raporundaki V10 bölümü."""
import pytest

from tests.test_academy_results import NAME, assign  # noqa: F401
import academy_v10
from tests.test_academy_v10 import FakeAI, academy, link_interview, v10  # noqa: F401
from tests.test_academy_v10_final import ANSWERS, LONG, good_plan
from tests.test_academy_v9_quality_browser import Network, _count, _wait
from tests.test_hr_decision_center_browser import SHOTS, VIEWPORTS, _no_horizontal_overflow, playwright

BASE = "https://ernasa.com"


def _page(browser, net, token, viewport):
    context = browser.new_context(viewport={"width": viewport[0], "height": viewport[1]})
    context.grant_permissions(["microphone"], origin=BASE)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda d: d.accept())
    page.route("**/*", net.handle)
    page.goto(f"{BASE}/egitim/{token}")
    page.wait_for_function("() => document.getElementById('homeScreen')?.classList.contains('show')")
    return context, page, errors


@pytest.mark.parametrize("academy", ["sqlite"], indirect=True)
def test_v10_candidate_flow_text_voice_resume_and_hr_report(v10):
    client, fake = v10
    token, ref = assign(client, modules=("ernasa", "demo"), video=False)
    link_interview(ref)
    net = Network(client)
    with playwright.sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True, args=["--no-sandbox", "--use-fake-ui-for-media-stream",
                                                               "--use-fake-device-for-media-stream"])
        context, page, errors = _page(browser, net, token, VIEWPORTS["desktop"])
        page.locator('[data-screen="v10"]').first.click()
        assert page.inner_text("#screenTitle") == "Satış yeterliliği (V10)"
        card = page.locator("#v10VerificationCard")
        page.wait_for_function("() => document.querySelector('#v10VerificationCard .v10-status').textContent.includes('Henüz')")
        assert "Sentetik kişiye özel soru" not in page.inner_text("#v10Screen")      # sorular önceden gösterilmez
        page.check('input[name="v10Mode"][value="text"]')
        card.get_by_role("button", name="Başlat").click()
        page.wait_for_function("() => document.querySelectorAll('#v10VerificationCard .v10-msg.ai').length === 1")
        assert "Sentetik kişiye özel soru 0" in card.inner_text()
        card.locator("textarea").fill("Somut cevabım: başvurudan karara kadar ATS, mülakat ve rapor adımları.")
        card.get_by_role("button", name="Cevabı gönder").click()
        page.wait_for_function("() => document.querySelectorAll('#v10VerificationCard .v10-msg.candidate').length === 1")
        page.screenshot(path=str(SHOTS / "akademi_v10_dogrulama_desktop.png"))
        # Sesli cevap: izin olmadan mikrofon açılmaz; izinle kayıt → Türkçe döküm (sahte AI)
        page.check('input[name="v10Mode"][value="voice"]')
        card.get_by_role("button", name="🎙 Cevaplamaya başla").click()
        assert "izin" in card.locator(".v10-status").inner_text()
        page.check("#v10Consent")
        card.get_by_role("button", name="🎙 Cevaplamaya başla").click()
        page.wait_for_timeout(900)
        card.get_by_role("button", name="■ Bitir ve gönder").click()
        page.wait_for_function("() => [...document.querySelectorAll('#v10VerificationCard .v10-msg.candidate')].some(m => m.textContent.includes('Sesli cevabım'))",
                               timeout=20000)
        assert _count("SELECT COUNT(*) AS n FROM ernasa_training_v10_audio") == 1
        # Döküm servisi kesilirse kayıt cihazda saklanır ve otomatik yeniden gönderilir
        fake.fail_transcribe = True
        card.get_by_role("button", name="🎙 Cevaplamaya başla").click()
        page.wait_for_timeout(800)
        card.get_by_role("button", name="■ Bitir ve gönder").click()
        page.wait_for_function("() => document.querySelector('#v10VerificationCard .v10-status').textContent.includes('cihazında saklanıyor')",
                               timeout=20000)
        before = _count("SELECT COUNT(*) AS n FROM ernasa_training_v10_turns WHERE role='candidate'")
        fake.fail_transcribe = False
        # Yenileme: durum sunucudan gelir, bekleyen kayıt yeniden gönderilir
        page.reload()
        page.wait_for_function("() => document.getElementById('homeScreen')?.classList.contains('show')")
        page.locator('[data-screen="v10"]').first.click()
        assert _wait(page, lambda: _count("SELECT COUNT(*) AS n FROM ernasa_training_v10_turns WHERE role='candidate'") == before + 1, 20)
        assert _count("SELECT COUNT(*) AS n FROM ernasa_training_v10_audio") == 2
        # AI müşteri görüşmesi yazılı modda başlar; ilk müşteri rolü görünür, sonrakiler görünmez
        page.check('input[name="v10Mode"][value="text"]')
        customer = page.locator("#v10CustomerCard")
        customer.get_by_role("button", name="Başlat").click()
        page.wait_for_function("() => document.querySelectorAll('#v10CustomerCard .v10-msg.ai').length === 1")
        shown = customer.inner_text()
        assert "Şirket sahibi · Demir Tekstil (sentetik)" in shown
        assert not any(profile in shown for _, _, _, profile, _ in academy_v10.PERSONAS)   # karakter gizli
        customer.locator("textarea").fill("Mevcut ATS'nizi koruyarak pilot öneririm; indirim yetkim yok, CONTROL onayına sunarım.")
        customer.get_by_role("button", name="Cevabı gönder").click()
        page.wait_for_function("() => document.querySelectorAll('#v10CustomerCard .v10-msg.ai').length === 2")
        # Müşteri kazanma laboratuvarı: aşama formu, sentetik firma kartı seçimi ve açıklamalı geri bildirim
        lab = page.locator("#v10LabCard")
        page.wait_for_function("() => document.getElementById('v10LabStatus').textContent.includes('0/12')")
        lab.locator("details.open:not(.submitted) textarea").fill(ANSWERS["hedef"]["text"])
        lab.get_by_role("button", name="Aşamayı gönder").click()
        page.wait_for_function("() => document.getElementById('v10LabStatus').textContent.includes('1/12')")
        assert "Puan: 82/100" in lab.inner_text() and "Sentetik hata açıklaması" in lab.inner_text()
        lab.locator('input[name="v10Company"][value="ege"]').check()
        lab.locator("details.open:not(.submitted) textarea").fill("Ege Yazılım 12 çalışanlı, yeni ürün lansmanı var; şu an işe alım planı yok." + LONG)
        lab.get_by_role("button", name="Aşamayı gönder").click()
        page.wait_for_function("() => document.getElementById('v10LabStatus').textContent.includes('2/12')")
        assert "✗ Seçilen firmanın işe alım ihtiyacı düşük/yok" in lab.inner_text()
        assert lab.get_by_role("button", name="Bu aşamayı tekrar dene (1/3)").count() == 1
        # 60 günlük plan: hatalı hesap açıklanır (doğru tutar gösterilmez), düzeltilince gönderilir
        rules = page.inner_text("#v10PlanRules")
        assert "Yeni müşterinin ilk ürün aboneliği" in rules and "Eğitim Platformu — Starter: matrah 75 USD" in rules
        assert "5.000,00" in page.inner_text("#v10Campaign")
        plan = good_plan()
        for key in ("daily_research", "weekly_research", "contacts", "meetings", "demos", "offers", "sales"):
            page.fill(f"#v10p_{key}", str(plan[key]))
        page.fill('[data-pkg="hr_flow:Growth:first"]', "5")
        page.fill('[data-pkg="hr_flow:Business:first"]', "3")
        page.fill("#v10PlanRevenue", "3000")
        page.fill("#v10PlanCommission", plan["commission_usd"])
        page.fill("#v10PlanText", plan["narrative"])
        page.click("#v10PlanCheck")
        page.wait_for_function("() => document.getElementById('v10PlanStatus').textContent.includes('Düzeltilmesi gerekenler')")
        assert "Toplam satış geliri" in page.inner_text("#v10PlanStatus") and "2997" not in page.inner_text("#v10PlanStatus")
        page.fill("#v10PlanRevenue", plan["revenue_usd"])
        page.click("#v10PlanSend")
        page.wait_for_function("() => document.getElementById('v10PlanStatus').textContent.startsWith('✓')")
        assert _no_horizontal_overflow(page) and errors == []
        context.close()
        # Mobil düzen
        context, page, errors = _page(browser, net, token, VIEWPORTS["mobile"])
        page.locator('[data-screen="v10"]').first.click()
        page.wait_for_function("() => document.querySelectorAll('#v10CustomerCard .v10-msg').length >= 3")
        page.wait_for_function("() => document.getElementById('v10LabStatus').textContent.includes('2/12')")
        page.wait_for_function(f"() => document.getElementById('v10PlanRevenue').value === '{plan['revenue_usd']}'")  # plan geri gelir
        assert _no_horizontal_overflow(page) and errors == []
        page.screenshot(path=str(SHOTS / "akademi_v10_musteri_mobile.png"), full_page=True)
        context.close()
        # İK raporu: V10 bölümü ve ses kaydı oynatıcısı
        hr = browser.new_context(viewport={"width": 1440, "height": 900})
        view = hr.new_page()
        hr_errors = []
        view.on("pageerror", lambda e: hr_errors.append(str(e)))
        view.route("**/*", net.handle)
        view.goto(f"{BASE}/egitim-sonuc/{ref}")
        view.wait_for_selector("#report:not([hidden])")
        text = view.inner_text("main")
        for expected in ("Akademi V10 — yetkinlik doğrulaması, müşteri kazanma laboratuvarı", "Mülakat cevaplarına dayalı",
                         "60 günlük satış faaliyet planı", "AI müşteri görüşmeleri", "Müşteri kazanma laboratuvarı (sentetik senaryo)",
                         "2/12 aşama", "Gelir (KDV hariç): aday " + plan["revenue_usd"]):
            assert expected in text, expected
        view.locator("#v10 details").first.locator("summary").click()
        assert view.locator("audio[src*='/api/egitim/ik/v10-ses/']").count() == 2
        view.screenshot(path=str(SHOTS / "egitim_sonuc_v10_desktop.png"), full_page=True)
        assert hr_errors == []
        hr.close()
        browser.close()
