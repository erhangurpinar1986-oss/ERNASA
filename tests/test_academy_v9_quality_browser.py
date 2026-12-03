"""ERNASA Akademi V9 · son kalite kontrolü — gerçek tarayıcıda (Chromium) güvenilirlik ve aday deneyimi.

Çevrimdışı kuyruk ve bekleyen sayısı, 4xx yanıtların sessizce atılmaması, eski depolama anahtarının
taşınması, depolama hatası uyarısı, gönderilmemiş sesin yenilemede korunması, durum kontrolü başarısızken
sonuçlandırmanın durması, yeterlilik sınavı, ayrı durumlar, merkezi katalog hesaplayıcısı ve mobil düzen."""
import json
import time
from contextlib import closing

import pytest

import academy_content_v9 as content
import academy_results
import database
from tests.test_academy_results import NAME, academy, assign  # noqa: F401
from tests.test_hr_decision_center_browser import SHOTS, VIEWPORTS, _no_horizontal_overflow, playwright

BASE = "https://ernasa.com"


class Network:
    def __init__(self, client):
        self.client, self.offline, self.fail = client, False, {}

    def handle(self, route):
        request = route.request
        if not request.url.startswith(BASE + "/"):
            return route.abort()
        path = request.url[len(BASE):]
        if self.offline:
            return route.abort("internetdisconnected")
        for fragment, status in self.fail.items():
            if fragment in path:
                return route.fulfill(status=status, headers={"Content-Type": "application/json"},
                                     body=json.dumps({"detail": "Geçici sunucu hatası"}))
        headers = {k: v for k, v in request.headers.items() if k.lower() in ("content-type", "origin", "accept")}
        headers["X-Company"] = "1001"
        response = self.client.request(request.method, path, headers=headers, content=request.post_data_buffer)
        out = {k: v for k, v in response.headers.items()
               if k.lower() not in ("content-length", "content-encoding", "transfer-encoding", "set-cookie")}
        route.fulfill(status=response.status_code, headers=out, body=response.content)


def _count(sql, args=()):
    with closing(database.get_connection()) as db:
        c = db.cursor()
        c.execute(sql, args)
        return c.fetchone()["n"]


def _wait(page, predicate, timeout=10):
    """Playwright olay döngüsünü çalıştırarak bekler (yönlendirilen istekler bu sırada yanıtlanır)."""
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        page.wait_for_timeout(200)
    return False


def _open(browser, net, token, viewport=(1440, 900), init=None):
    context = browser.new_context(viewport={"width": viewport[0], "height": viewport[1]})
    context.grant_permissions(["microphone", "camera"], origin=BASE)
    if init:
        context.add_init_script(init)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("dialog", lambda dialog: dialog.accept())
    page.route("**/*", net.handle)
    page.goto(f"{BASE}/egitim/{token}")
    page.wait_for_function("() => document.getElementById('homeScreen')?.classList.contains('show')")
    page.wait_for_timeout(300)
    return context, page, errors


@pytest.mark.parametrize("academy", ["sqlite"], indirect=True)
def test_offline_queue_rejections_storage_and_media_survive(academy):
    client = academy
    token, ref = assign(client, modules=("ernasa", "demo"), video=False)
    net = Network(client)
    lesson = academy_results.curriculum()["lessons"]["ernasa"]
    legacy = json.dumps({"done": {}, "answers": {}, "notes": {"ernasa": "Eski cihazdaki uygulama notu"}})
    migrate = ("if(!sessionStorage.getItem('seeded')){sessionStorage.setItem('seeded','1');"
               f"localStorage.setItem('ERNASA_ADAY_AKADEMI_V9_{token}', {json.dumps(legacy)});}}")
    with playwright.sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True, args=[
            "--no-sandbox", "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
        context, page, errors = _open(browser, net, token, init=migrate)
        # Eski (belirteç içeren) depolama anahtarı taşınır ve silinir; veri kaybolmaz
        keys = page.evaluate("Object.keys(localStorage)")
        assert all(token not in k for k in keys), keys
        assert page.evaluate("data.notes.ernasa") == "Eski cihazdaki uygulama notu"
        assert content.storage_id(token) in " ".join(keys)
        # Canlı eğitimde demo/önizleme ifadesi yok
        body = page.inner_text("body")
        for demo, _ in content.LIVE_TEXT:
            assert demo not in body
        assert page.locator("#resetState").is_hidden()

        # --- çevrimdışı: cevap değerlendirilemez ama kaybolmaz; uygulama kaydı kuyrukta bekler, sayı görünür
        page.locator('[data-screen="lessons"]').first.click()
        net.offline = True
        context.set_offline(True)
        page.wait_for_function("() => document.getElementById('v9NetBadge').textContent.includes('Çevrimdışısın')")
        right = lesson["questions"][0]["right"]
        page.locator(f'[data-answer="0:{right}"]').click()
        page.wait_for_function("() => document.getElementById('feed-0').textContent.includes('değerlendirilemedi')")
        assert not page.locator(f'[data-answer="0:{right}"]').is_disabled()  # tekrar seçilebilir
        page.fill("#practiceAnswer", "Çevrimdışıyken yazdığım uygulama yanıtı; ihtiyaç, kanıt ve insan kararı.")
        page.click("#savePractice")
        page.wait_for_function("() => /\\d+ kayıt bağlantı gelince/.test(document.getElementById('v9NetBadge').textContent)")
        assert page.evaluate("JSON.parse(localStorage.getItem(STORAGE+'_OUTBOX')).length") >= 1
        page.screenshot(path=str(SHOTS / "akademi_cevrimdisi_desktop.png"))
        assert _count("SELECT COUNT(*) AS n FROM ernasa_training_activity_events") == 0
        # --- 4xx yanıt veren kayıt sessizce atılmaz: diğerleri gönderilir, hatalı olan görünür listede kalır
        page.evaluate("""() => { const items = JSON.parse(localStorage.getItem(STORAGE+'_OUTBOX'));
            items.push({type:'event', item:{client_event_id:'invalid-roleplay-01', activity_id:'roleplay:9:9', event:'saved',
                        content_text:'geçersiz senaryo', payload:null}});
            localStorage.setItem(STORAGE+'_OUTBOX', JSON.stringify(items)); }""")
        net.offline = False
        context.set_offline(False)
        page.evaluate("window.dispatchEvent(new Event('online'))")
        assert _wait(page, lambda: _count("SELECT COUNT(*) AS n FROM ernasa_training_activity_events WHERE activity_id=?",
                                    ("practice:ernasa",)) == 1)
        page.wait_for_function("() => document.getElementById('v9NetBadge').textContent.includes('kabul edilmedi')")
        rejected = page.evaluate("JSON.parse(localStorage.getItem(STORAGE+'_REJECTED'))")
        assert len(rejected) == 1 and rejected[0]["item"]["client_event_id"] == "invalid-roleplay-01"
        assert page.evaluate("JSON.parse(localStorage.getItem(STORAGE+'_OUTBOX')).length") == 0
        page.locator(f'[data-answer="0:{right}"]').click()
        page.wait_for_function("() => document.getElementById('feed-0').textContent.includes('Doğru yanıt')")

        # --- gönderilmemiş ses kaydı yenilemede korunur ve bağlantı düzelince gönderilir
        page.locator('[data-screen="record"]').first.click()
        page.check("#v9MediaConsent")
        net.fail = {"/ses": 503}
        page.click("#recordAudio")
        page.wait_for_function("() => !document.getElementById('stopAudio').disabled")
        page.wait_for_timeout(1500)
        page.click("#stopAudio")
        page.wait_for_function("() => document.getElementById('v9UploadStatus').textContent.includes('cihazında saklanıyor')",
                               timeout=20000)
        assert _count("SELECT COUNT(*) AS n FROM ernasa_training_audio") == 0
        page.reload()
        page.wait_for_function("() => document.getElementById('homeScreen')?.classList.contains('show')")
        page.wait_for_function("() => document.getElementById('v9UploadStatus').textContent.includes('Gönderim tamamlanamadı') || document.getElementById('v9UploadStatus').textContent.includes('korunuyor')",
                               timeout=15000)
        assert page.evaluate("audioBlob && audioBlob.size > 0")
        net.fail = {}
        page.evaluate("window.dispatchEvent(new Event('online'))")
        assert _wait(page, lambda: _count("SELECT COUNT(*) AS n FROM ernasa_training_audio") == 1, 20)
        page.wait_for_function("() => document.getElementById('v9UploadStatus').textContent.includes('sunucuya kaydedildi')")
        assert page.evaluate("""() => new Promise(r => { const o = indexedDB.open('ERNASA_V9_MEDIA', 1);
            o.onsuccess = () => { const q = o.result.transaction('pending').objectStore('pending').count();
            q.onsuccess = () => r(q.result); }; })""") == 0

        # --- durum kontrolü başarısızsa sonuçlandırma yapılmaz
        page.locator('[data-screen="report"]').first.click()
        page.wait_for_function("() => document.getElementById('v9ServerStatus').textContent.includes('eksik olanlar')")
        assert "Genel yeterlilik sınavı" in page.inner_text("#v9ServerStatus")
        net.fail = {"/v9/durum": 500}
        page.click("#v9Finalize")
        page.wait_for_function("() => document.getElementById('v9FinalizeMessage').textContent.includes('doğrulanamadı')")
        assert _count("SELECT COUNT(*) AS n FROM ernasa_training_results") == 0
        net.fail = {}
        assert errors == []
        context.close()

        # --- tarayıcı depolaması kapalıysa aday uyarılır; cevaplar yine sunucuda değerlendirilir
        blocked = "Storage.prototype.setItem = function(){ throw new DOMException('QuotaExceededError'); };"
        context, page, errors = _open(browser, net, token, init=blocked)
        page.locator('[data-screen="report"]').first.click()
        page.wait_for_function("() => !document.getElementById('v9StorageWarning').hidden")
        page.locator('[data-screen="lessons"]').first.click()
        page.locator('[data-lesson="ernasa"]').click()
        q1 = lesson["questions"][1]
        page.locator(f'[data-answer="1:{q1["right"]}"]').click()
        page.wait_for_function("() => document.getElementById('feed-1').textContent.includes('Doğru yanıt')")
        assert errors == []
        context.close()
        browser.close()


@pytest.mark.parametrize("academy", ["sqlite"], indirect=True)
def test_exam_statuses_commission_lab_and_mobile_layout(academy):
    client = academy
    token, ref = assign(client, modules=("ernasa", "demo"), video=False)
    net = Network(client)
    bank = {q["id"]: q for q in content.exam_questions()}
    with playwright.sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True, args=["--no-sandbox"])
        for device in ("desktop", "mobile"):
            context, page, errors = _open(browser, net, token, VIEWPORTS[device])
            page.locator('[data-screen="report"]').first.click()
            expected = "henüz yapılmadı" if device == "desktop" else "tamamlandı"
            page.wait_for_function(f"() => document.getElementById('v9ExamState').textContent.includes('{expected}')")
            page.wait_for_function("() => document.getElementById('v9FinalizeState').textContent.includes('henüz yapılmadı')")
            assert _no_horizontal_overflow(page)
            page.screenshot(path=str(SHOTS / f"akademi_yeterlilik_durum_{device}.png"), full_page=False)
            if device == "desktop":
                page.click("#v9ExamStart")
                buttons = page.locator("[data-exam]")
                assert buttons.count() == 60
                for qid, q in bank.items():
                    choice = q["right"] if q["area"] != "ticari" else (q["right"] + 1) % 3
                    page.locator(f'[data-exam="{qid}:{choice}"]').click()
                assert page.evaluate("Object.keys(data.examDraft).length") == 20
                page.click("#v9ExamSubmit")
                page.wait_for_function("() => document.getElementById('v9ExamStatus').textContent.includes('Sınavı tamamladın')")
                assert "%80" in page.inner_text("#v9ExamStatus") and "ölçüt karşılanmadı" in page.inner_text("#v9ExamState")
                assert _count("SELECT COUNT(*) AS n FROM ernasa_training_exam_results") == 1
                page.screenshot(path=str(SHOTS / "akademi_yeterlilik_sonuc_desktop.png"), full_page=False)
                # Merkezi katalog hesaplayıcısı: yeni kurallar
                page.locator('[data-screen="saleslab"]').first.click()
                page.click('[data-tab="payment"]')
                from control import commission_policy as policy
                page.select_option("#commissionPlan", "hr_flow:Growth")
                page.select_option("#commissionKind", "acquisition_first")
                assert page.inner_text("#commissionValue").startswith("62,50 USD")
                assert page.locator("#commissionFromWrap").is_hidden()
                page.select_option("#commissionPlan", "hr_flow:Enterprise")
                page.select_option("#commissionKind", "upgrade_month")
                assert page.locator("#commissionFromWrap").is_visible()  # eski paket seçimi (matrah farkı)
                page.select_option("#commissionFromPlan", "hr_flow:Starter")
                assert page.inner_text("#commissionValue").startswith("18,00 USD")   # (999,99 − 99,99) × %2
                page.select_option("#commissionFromPlan", "hr_flow:Growth")
                assert page.inner_text("#commissionValue").startswith("15,00 USD")   # (999,99 − 249,99) × %2
                page.select_option("#commissionKind", "upgrade_later")
                assert page.inner_text("#commissionValue").startswith("50,00 USD")
                page.select_option("#commissionPlan", "education:Starter")
                page.select_option("#commissionKind", "second_product_first")
                assert page.inner_text("#commissionValue").startswith("3,75 USD")    # ilk dönem dahil %5
                page.select_option("#commissionKind", "second_product_later")
                assert page.inner_text("#commissionValue").startswith("3,75 USD")
                page.select_option("#commissionKind", "existing_customer")
                assert page.inner_text("#commissionValue").startswith("0,00 USD")
                page.select_option("#commissionKind", "excluded_module")
                assert "komisyon dışıdır" in page.inner_text("#commissionExplainer")
                labels = page.locator("#commissionPlan option").all_inner_texts()
                assert any("Enterprise" in l for l in labels) and not any("PRO" in l for l in labels if "HR FLOW" in l)
                assert page.locator("#commissionRules li").count() == len(policy.POLICY_RULES)
                page.screenshot(path=str(SHOTS / "akademi_komisyon_control_desktop.png"), full_page=False)
                page.locator('[data-screen="faq"]').first.click()
                page.fill("#faqSearch", "WhatsApp")
                assert "komisyon dışıdır" in page.text_content("#faqResults")
            else:
                assert "✓ Yeterlilik sınavı tamamlandı" in page.inner_text("#v9ExamState")
                assert _no_horizontal_overflow(page)
            assert errors == []
            context.close()
        browser.close()
