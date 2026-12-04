"""NEXUS 12 · LARA sesli görüşme ve genel bakış — gerçek Chromium'da (masaüstü + mobil).

Headless Chromium'da mikrofon ve Google konuşma tanıma servisi olmadığı için konuşma tanıma, ses sentezi ve
mikrofon izni sahte nesnelerle değiştirilir (BENZETİM). Gerçek sayfa kodu, gerçek CONTROL sunucusu, CSRF/Origin,
LARA'nın araç çağrıları, sürekli dinleme, söz kesme, yankı koruması, ses kapatma ve mikrofon izni reddi uçtan uca
sınanır. Gerçek mikrofon, gerçek ses kalitesi ve gerçek model yanıtı bu testin kapsamı dışındadır."""
import threading
from contextlib import closing
from datetime import datetime, timezone

import pytest

from control import app as c
from control.nexus import llm, store
from tests.test_hr_decision_center_browser import SHOTS, _no_horizontal_overflow, playwright
from tests.test_nexus12 import CSRF, FOUNDER_TOKEN, ScriptedLLM

FAKE_SPEECH = """
window.__spoken = []; window.__cancelled = 0;
class FakeUtterance { constructor(text) { this.text = text; } }
window.SpeechSynthesisUtterance = FakeUtterance;
const queue = [];
const synth = {
  speak(u) { window.__spoken.push(u.text); queue.push(u); setTimeout(() => u.onstart && u.onstart(), 0); },
  cancel() { window.__cancelled += 1; queue.length = 0; },
  getVoices() { return [{ name: 'Google Türkçe', lang: 'tr-TR' }]; }, onvoiceschanged: null
};
window.__finishSpeech = () => { const items = queue.splice(0); items.forEach((u) => u.onend && u.onend()); };
Object.defineProperty(window, 'speechSynthesis', { value: synth, configurable: true });
class FakeRecognition {
  start() { window.__rec = this; window.__recStarted = (window.__recStarted || 0) + 1; }
  stop() { window.__recStopped = (window.__recStopped || 0) + 1; }
}
window.webkitSpeechRecognition = FakeRecognition; window.SpeechRecognition = FakeRecognition;
window.__say = (text, isFinal) => {
  const result = [{ transcript: text }]; result.isFinal = isFinal;
  window.__rec.onresult({ resultIndex: 0, results: [result] });
};
navigator.mediaDevices.getUserMedia = async () => ({ getAudioTracks: () => [1], getTracks: () => [{ stop() {} }] });
"""


def _server(tmp_path, monkeypatch):
    import database
    monkeypatch.setattr(database, 'DATABASE_PATH', tmp_path / 'hr.db')
    path = tmp_path / 'control.db'
    c.init(path)
    with closing(c.connect(path)) as db:
        db.execute("INSERT INTO users(email,name,secret,role) VALUES('kurucu@ernasa.com','Kurucu','x','founder')")
        db.execute('INSERT INTO sessions VALUES(?,?,?,?)', (c.token_hash(FOUNDER_TOKEN), 1, CSRF, 9999999999))
        db.commit()
    store.set_clock(lambda: datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc))
    server = c.server(path, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return path, server


def _state(page):
    return page.get_attribute('#lara-state', 'data-state')


@pytest.mark.parametrize('viewport', ['desktop', 'mobile'])
def test_lara_continuous_voice_conversation(tmp_path, monkeypatch, viewport):
    path, server = _server(tmp_path, monkeypatch)
    backend = ScriptedLLM({'Kaan': ('assign_task', {'agent': 'kaan', 'task': 'Güvenlik denetimi raporu hazırla'}),
                           'şirket': ('company_overview', {})})
    llm.set_backend(backend)
    size = {'desktop': (1440, 900), 'mobile': (390, 844)}[viewport]
    try:
        with playwright.sync_playwright() as engine:
            browser = engine.chromium.launch(headless=True, args=['--no-sandbox'])
            context = browser.new_context(viewport={'width': size[0], 'height': size[1]}, is_mobile=viewport == 'mobile')
            context.add_cookies([{'name': 'control_session', 'value': FOUNDER_TOKEN, 'url': server.origin}])
            context.add_init_script(FAKE_SPEECH)
            page = context.new_page()
            errors = []
            page.on('pageerror', lambda exc: errors.append(str(exc)))
            page.goto(server.origin + '/nexus/lara')
            page.locator('#lara-model:has-text("benzetim")').wait_for()   # test arka ucu açıkça "benzetim"
            # Kurucu cihazında ses testi (mikrofon izni + Türkçe ses)
            page.click('#lara-check')
            page.locator('#lara-log li:has-text("kaydedildi: TAMAM")').wait_for()
            # Bir kez başlat: açılış sesli okunur, mikrofon kendiliğinden açık kalır
            page.click('#lara-start')
            page.locator('#lara-log li.lara').first.wait_for()
            assert page.get_attribute('#lara-mic', 'aria-pressed') == 'true'
            assert _state(page) == 'konusuyor'
            page.evaluate('window.__finishSpeech()')
            assert _state(page) == 'dinliyor'
            # 1. tur: talimat → LARA Kaan'a görev verir (yeniden mikrofona basmadan)
            page.evaluate("window.__say(\"Kaan'a güvenlik raporu hazırlat\", true)")
            page.locator('#lara-log li.lara').nth(1).wait_for()
            assert 'Ajana görev verdi' in page.inner_text('#lara-log')
            assert _state(page) == 'konusuyor'
            # Yankı: LARA'nın kendi cümlesi mikrofondan geri gelirse kullanıcı sözü sayılmaz
            spoken = page.evaluate('window.__spoken[window.__spoken.length - 1]')
            users_before = page.locator('#lara-log li.user').count()
            page.evaluate('(t) => window.__say(t, true)', spoken)
            assert page.locator('#lara-log li.user').count() == users_before
            # Söz kesme: LARA konuşurken yeni sözler → ses anında durur, dinlemeye geçer
            before = page.evaluate('window.__cancelled')
            page.evaluate("window.__say('dur bir saniye lütfen', false)")
            assert page.evaluate('window.__cancelled') == before + 1 and _state(page) == 'dinliyor'
            # 2. tur: aynı görüşmede şirket bilgisi (yeniden başlatma yok)
            page.evaluate("window.__say('şirket durumunu özetle', true)")
            page.locator('#lara-log li.lara').nth(2).wait_for()
            assert 'Şirket özetini okudu' in page.inner_text('#lara-log')
            # Sesi kapat: yanıt yazılı gelir, okunmaz
            page.click('#lara-speaker')
            spoken_count = page.evaluate('window.__spoken.length')
            page.fill('#lara-input', 'Merhaba LARA')
            page.click('#lara-send')
            page.locator('#lara-log li.lara').nth(3).wait_for()
            assert page.evaluate('window.__spoken.length') == spoken_count
            # Mikrofonu kapat / aç; mikrofon izni reddi açıkça gösterilir
            page.click('#lara-mic')
            assert page.get_attribute('#lara-mic', 'aria-pressed') == 'false' and _state(page) == 'kapali'
            page.click('#lara-mic')
            page.evaluate("window.__rec.onerror({error: 'not-allowed'})")
            assert _state(page) == 'hata' and 'Mikrofon izni verilmedi' in page.inner_text('#lara-log')
            if viewport == 'mobile':
                assert _no_horizontal_overflow(page)
            SHOTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOTS / f'nexus-lara-{viewport}.png'), full_page=True)
            page.click('#lara-stop')
            page.locator('#lara-state[data-state="bitti"]').wait_for()
            # Görüşme geçmişi: yeniden yüklenince önceki görüşme listelenir
            page.reload()
            assert "Kaan'a güvenlik raporu hazırlat" in page.inner_text('body')
            assert not errors, errors
            browser.close()
        with closing(c.connect(path)) as db:
            assert db.execute("SELECT COUNT(*) FROM nexus_tasks WHERE agent='kaan'").fetchone()[0] == 1
            assert db.execute("SELECT status FROM nexus_calls WHERE direction='tarayici'").fetchone()[0] == 'tamamlandi'
            assert db.execute("SELECT COUNT(*) FROM nexus_memory WHERE scope='kurucu'").fetchone()[0] == 1
            assert db.execute("SELECT COUNT(*) FROM nexus_reports WHERE kind='gercek_test'").fetchone()[0] == 1
    finally:
        server.shutdown()
        store.set_clock(None)
        llm.set_backend(None)


def test_overview_cards_and_lara_button(tmp_path, monkeypatch):
    path, server = _server(tmp_path, monkeypatch)
    llm.set_backend(ScriptedLLM({}))
    try:
        with playwright.sync_playwright() as engine:
            browser = engine.chromium.launch(headless=True, args=['--no-sandbox'])
            for name, size in (('desktop', (1440, 900)), ('mobile', (390, 844))):
                context = browser.new_context(viewport={'width': size[0], 'height': size[1]})
                context.add_cookies([{'name': 'control_session', 'value': FOUNDER_TOKEN, 'url': server.origin}])
                context.add_init_script(FAKE_SPEECH)
                page = context.new_page()
                for route in ('/nexus', '/nexus/matris', '/nexus/aramalar', '/nexus/gorevler', '/nexus/maliyet', '/nexus/raporlar'):
                    page.goto(server.origin + route)
                    assert page.locator('h1').inner_text().startswith('NEXUS 12')
                    if name == 'mobile':
                        assert _no_horizontal_overflow(page), route
                    SHOTS.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(SHOTS / f'nexus{route.replace("/", "-")}-{name}.png'), full_page=route == '/nexus')
                page.goto(server.origin + '/nexus')
                cards = page.locator('.nexus-agent')
                assert cards.count() == 12
                for i in range(12):  # standart kart: aynı alanlar, iki ayrı durum rozeti
                    card = cards.nth(i)
                    assert card.locator('.nexus-facts dt').all_inner_texts() == ['Uzmanlık', 'Son çalışma', 'Sonraki çalışma', 'Son sonuç', 'Bugün']
                    assert card.locator('.nexus-badges .status').count() == 2
                if name == 'desktop':
                    boxes = [cards.nth(i).locator('.nexus-card-actions').bounding_box() for i in range(3)]
                    bottoms = [b['y'] + b['height'] for b in boxes]
                    assert max(bottoms) - min(bottoms) < 2  # aynı satırdaki kartların eylem çubukları altta hizalı
                    heights = [cards.nth(i).bounding_box()['height'] for i in range(3)]
                    assert max(heights) - min(heights) < 2  # aynı satırdaki kartlar eşit yükseklikte
                # LARA kartındaki "LARA ile Konuş" görüşmeyi üst panelde başlatır
                page.click('#lara [data-lara-start]')
                page.locator('#lara-voice #lara-log li.lara').first.wait_for()
                assert page.get_attribute('#lara-mic', 'aria-pressed') == 'true'
                page.click('#lara-stop')
                context.close()
            browser.close()
    finally:
        server.shutdown()
        store.set_clock(None)
        llm.set_backend(None)


@pytest.mark.parametrize('viewport', ['desktop', 'mobile'])
def test_live_flow_updates_from_real_records(tmp_path, monkeypatch, viewport):
    """Canlı görev akışı: sayfa açıkken veritabanına düşen gerçek görev kayıtları sayfa yenilenmeden görünür."""
    from control.nexus import runtime
    path, server = _server(tmp_path, monkeypatch)
    try:
        with playwright.sync_playwright() as engine:
            browser = engine.chromium.launch(headless=True, args=['--no-sandbox'])
            size = (1440, 900) if viewport == 'desktop' else (390, 844)
            context = browser.new_context(viewport={'width': size[0], 'height': size[1]})
            context.add_cookies([{'name': 'control_session', 'value': FOUNDER_TOKEN, 'url': server.origin}])
            page = context.new_page()
            page.goto(server.origin + '/nexus/canli')
            assert page.locator('#live-agents tr').count() == 12
            assert page.locator('#live-feed [data-id]').count() == 0
            with closing(c.connect(path)) as db:
                store.ensure_schema(path)
                task = runtime.create_task(db, 'mert', 'Hata kaydı incelemesi', kind='manuel', created_by='defne')
                db.execute("UPDATE nexus_tasks SET status='basarisiz',error='Veritabanı işlemi tamamlanamadı: kilitli (OperationalError)' "
                           "WHERE id=?", (task,))
                db.commit()
            page.evaluate('window.__nexusLivePoll()')
            page.locator('#live-feed .nexus-ev-basarisiz').first.wait_for()
            text = page.locator('#live-feed').inner_text()
            assert 'Görev başarısız: Hata kaydı incelemesi' in text and 'OperationalError' in text
            assert 'Defne → Mert' in text
            if viewport == 'mobile':
                assert _no_horizontal_overflow(page)
            SHOTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOTS / f'nexus-canli-{viewport}.png'), full_page=True)
            context.close()
            browser.close()
    finally:
        server.shutdown()
        store.set_clock(None)
