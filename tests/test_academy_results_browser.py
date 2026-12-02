"""ERNASA Akademi V9 · gerçek tarayıcıda (Chromium, sahte kamera/mikrofon) aday akışı ve İK Eğitim Sonuç Raporu."""
import time
from contextlib import closing

import pytest

import academy_results
import database
from tests.test_academy_results import NAME, academy, assign  # noqa: F401
from tests.test_hr_decision_center_browser import SHOTS, VIEWPORTS, _no_horizontal_overflow, playwright

BASE = "https://ernasa.com"


def _forward(client, company="1001"):
    def handle(route):
        request = route.request
        if not request.url.startswith(BASE + "/"):
            return route.abort()
        headers = {k: v for k, v in request.headers.items() if k.lower() in ("content-type", "origin", "accept")}
        headers["X-Company"] = company
        response = client.request(request.method, request.url[len(BASE):], headers=headers,
                                  content=request.post_data_buffer)
        out = {k: v for k, v in response.headers.items()
               if k.lower() not in ("content-length", "content-encoding", "transfer-encoding", "set-cookie")}
        route.fulfill(status=response.status_code, headers=out, body=response.content)
    return handle


def _count(sql, args=()):
    with closing(database.get_connection()) as db:
        c = db.cursor()
        c.execute(sql, args)
        return c.fetchone()["n"]


def _wait(predicate, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.2)
    return False


@pytest.mark.parametrize("academy", ["sqlite"], indirect=True)
def test_candidate_flow_and_hr_report_in_browser(academy):
    client = academy
    token, ref = assign(client, modules=("ernasa", "demo"), video=True)
    lesson = academy_results.curriculum()["lessons"]["ernasa"]
    right = lesson["questions"][0]["right"]
    wrong = (right + 1) % len(lesson["questions"][0]["answers"])
    with playwright.sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True, args=[
            "--no-sandbox", "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.grant_permissions(["microphone", "camera"], origin=BASE)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("dialog", lambda dialog: dialog.accept())
        page.route("**/*", _forward(client))
        page.goto(f"{BASE}/egitim/{token}")
        page.wait_for_function("() => document.getElementById('homeScreen')?.classList.contains('show')")
        # Ders: önce yanlış, sonra doğru cevap (mevcut yeniden cevaplama davranışı)
        page.locator('[data-screen="lessons"]').first.click()
        # Doğru cevap sayfada yok; seçenekler adaya özel sırayla gösterilir, değerlendirme sunucuda yapılır
        assert page.evaluate("LESSONS.every(l=>l.questions.every(q=>q.right===undefined&&q.why===undefined&&Array.isArray(q.order)))")
        assert page.evaluate("EXAM.questions.every(q=>q.right===undefined)")
        assert page.evaluate("Object.keys(localStorage).every(k=>!k.includes(window.ERNASA_V9_CONTEXT.token))")
        page.locator(f'[data-answer="0:{wrong}"]').click()
        page.wait_for_function("() => document.getElementById('feed-0').textContent.includes('Bu yanıt doğru değil')")
        page.locator(f'[data-answer="0:{right}"]').click()
        page.wait_for_function("() => document.getElementById('feed-0').textContent.includes('Doğru yanıt')")
        for qi, question in enumerate(lesson["questions"][1:], start=1):
            page.locator(f'[data-answer="{qi}:{question["right"]}"]').click()
            page.wait_for_function(f"() => document.getElementById('feed-{qi}').textContent.includes('Doğru yanıt')")
        page.fill("#practiceAnswer", "İK müdürüne önce ihtiyacını sorarım; ERNASA İK karar desteği verir, kararı insan verir.")
        page.click("#finishLesson")
        assert _wait(lambda: _count("SELECT COUNT(*) AS n FROM ernasa_training_answer_attempts") == len(lesson["questions"]) + 1)
        assert _wait(lambda: _count("SELECT COUNT(*) AS n FROM ernasa_training_activity_events WHERE activity_id=?",
                                    ("practice:ernasa",)) >= 1)
        page.wait_for_timeout(1300)  # ilerleme senkronu (1 sn)
        # Sayfa yenilenince (ve cihaz verisi silinse bile) ilerleme sunucudan geri gelir
        page.evaluate("localStorage.clear()")
        page.reload()
        page.wait_for_function("() => document.getElementById('homeScreen')?.classList.contains('show')")
        page.locator('[data-screen="lessons"]').first.click()
        assert "✓ Tamamlandı" in page.locator('[data-lesson="ernasa"]').inner_text()
        page.locator('[data-lesson="ernasa"]').click()
        assert "karar desteği" in page.input_value("#practiceAnswer")
        # Kayıt: izin olmadan mikrofon açılmaz
        page.locator('[data-screen="record"]').first.click()
        page.click("#recordAudio")
        assert "izin" in page.locator("#v9UploadStatus").inner_text()
        assert page.locator("#stopAudio").is_disabled()
        page.check("#v9MediaConsent")
        page.screenshot(path=str(SHOTS / "akademi_kayit_izni_desktop.png"), full_page=False)
        page.click("#recordAudio")
        page.wait_for_function("() => !document.getElementById('stopAudio').disabled")
        page.wait_for_timeout(1600)
        page.click("#stopAudio")
        page.wait_for_function("() => document.getElementById('v9UploadStatus').textContent.includes('sunucuya kaydedildi')",
                               timeout=30000)
        assert _count("SELECT COUNT(*) AS n FROM ernasa_training_audio") == 1
        with closing(database.get_connection()) as db:
            c = db.cursor()
            c.execute("SELECT duration_seconds FROM ernasa_training_media_meta")
            assert 1.0 <= c.fetchone()["duration_seconds"] <= 10
        page.fill("#writtenPresentation", "ERNASA İK, aday takibini ve mülakat raporlamasını düzenler. " * 4)
        page.click("#sendWritten")
        page.wait_for_function("() => document.getElementById('writtenStatus').textContent.startsWith('✓')")
        # Eğitimi Sonuçlandır
        page.locator('[data-screen="report"]').first.click()
        page.wait_for_function("() => document.getElementById('v9ServerStatus').textContent.includes('Sunucuda doğrulanan')")
        page.click("#v9Finalize")
        page.wait_for_function("() => document.getElementById('v9FinalizeMessage').textContent.includes('Rapor numarası')",
                               timeout=15000)
        message = page.locator("#v9FinalizeMessage").inner_text()
        assert "Eksik olarak raporlanan" in message and "Ürün sunumu" in message  # demo dersi tamamlanmadı
        assert "Final sunumu" not in message  # sesli/yazılı sunum gönderildi
        assert "✓ Eğitim sonuçlandırıldı" in page.locator("#v9FinalizeState").inner_text()
        page.screenshot(path=str(SHOTS / "akademi_sonuclandir_desktop.png"), full_page=False)
        assert _count("SELECT COUNT(*) AS n FROM ernasa_training_results") == 1
        assert errors == []
        # İK Eğitim Sonuç Raporu (masaüstü + mobil)
        for device in ("desktop", "mobile"):
            hr = browser.new_context(viewport=dict(zip(("width", "height"), VIEWPORTS[device])), accept_downloads=True)
            view = hr.new_page()
            hr_errors = []
            view.on("pageerror", lambda error: hr_errors.append(str(error)))
            view.route("**/*", _forward(client))
            view.goto(f"{BASE}/egitim-sonuc/{ref}")
            view.wait_for_selector("#report:not([hidden])")
            text = view.inner_text("main")
            for expected in (NAME, "Genel bilgiler", "Sunum ve kayıt merkezi", "Soru ve cevap detayları",
                             "İK karar merkezi", "Yapay zekâ değerlendirmesi", "Değerlendirme kuyrukta",
                             "Görüntülü sunum", "Sunum yapılmadı veya sunucuya gönderilmedi",
                             "Yetkinlik alanları ve genel yeterlilik sınavı", "Ticari kurallar",
                             "Genel yeterlilik sınavı yapılmadı", "Final sunumu şartı"):
                assert expected in text, expected
            assert view.locator("audio[src*='/api/egitim/ik/kayitlar/ses/']").count() == 1
            assert view.get_by_text("Ses kaydını indir").count() == 1
            view.locator("details", has_text=lesson["title"]).first.locator("summary").click()
            attempts = view.locator(".attempt").all_inner_texts()
            assert "Yanlış" in attempts[0] and "Doğru" in attempts[1]
            assert _no_horizontal_overflow(view)
            view.screenshot(path=str(SHOTS / f"egitim_sonuc_raporu_{device}.png"), full_page=True)
            if device == "desktop":
                with view.expect_download() as info:
                    view.click("#pdf")
                assert info.value.suggested_filename.startswith("ERNASA_Egitim_Sonuc_Raporu_")
                view.fill("#note", "Sunum dersini tamamlaması gerekiyor.")
                view.click("#addNote")
                view.wait_for_function("() => document.getElementById('reviews').textContent.includes('Değerlendirme notu')")
            assert hr_errors == []
            hr.close()
        context.close()
        browser.close()
