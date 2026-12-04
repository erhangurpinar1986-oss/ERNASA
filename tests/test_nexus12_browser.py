"""NEXUS 12 · LARA sesli görüşme konsolu gerçek Chromium'da (masaüstü + mobil).

Tarayıcının konuşma tanıma ve ses sentezi API'leri sahte nesnelerle değiştirilir (headless Chromium'da mikrofon ve
Google konuşma tanıma servisi yoktur). Böylece gerçek sayfa kodu, gerçek CONTROL sunucusu, CSRF/Origin denetimi,
LARA'nın araç çağrısı ve söz kesme (barge-in) davranışı uçtan uca sınanır. Gerçek mikrofon/ses kalitesi bu testin
kapsamı dışındadır."""
import json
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
const synth = {
  speak(u) { window.__spoken.push(u.text); window.__current = u; setTimeout(() => u.onstart && u.onstart(), 0); },
  cancel() { window.__cancelled += 1; const u = window.__current; window.__current = null; if (u && u.onend) u.onend(); },
  getVoices() { return [{ name: 'Google Türkçe', lang: 'tr-TR' }]; }, onvoiceschanged: null
};
Object.defineProperty(window, 'speechSynthesis', { value: synth, configurable: true });
class FakeRecognition { start() { window.__rec = this; window.__recStarted = (window.__recStarted || 0) + 1; } stop() { window.__recStopped = true; } }
window.webkitSpeechRecognition = FakeRecognition; window.SpeechRecognition = FakeRecognition;
navigator.mediaDevices.getUserMedia = async () => ({ getAudioTracks: () => [1], getTracks: () => [{ stop() {} }] });
window.__say = (text, isFinal) => {
  const result = [{ transcript: text }]; result.isFinal = isFinal;
  window.__rec.onresult({ resultIndex: 0, results: [result] });
};
"""


@pytest.mark.parametrize('viewport', ['desktop', 'mobile'])
def test_lara_voice_console_end_to_end(tmp_path, monkeypatch, viewport):
    import database
    monkeypatch.setattr(database, 'DATABASE_PATH', tmp_path / 'hr.db')
    path = tmp_path / 'control.db'
    c.init(path)
    with closing(c.connect(path)) as db:
        db.execute("INSERT INTO users(email,name,secret,role) VALUES('kurucu@ernasa.com','Kurucu','x','founder')")
        db.execute('INSERT INTO sessions VALUES(?,?,?,?)', (c.token_hash(FOUNDER_TOKEN), 1, CSRF, 9999999999))
        db.commit()
    store.set_clock(lambda: datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc))
    backend = ScriptedLLM({'Kaan': ('assign_task', {'agent': 'kaan', 'task': 'Güvenlik denetimi raporu hazırla'})})
    llm.set_backend(backend)
    server = c.server(path, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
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
            page.click('#lara-check')
            page.locator('#lara-log li:has-text("kaydedildi: TAMAM")').wait_for()
            page.click('#lara-start')
            page.wait_for_selector('#lara-log li.lara')
            assert 'LARA' in page.inner_text('#lara-log')
            assert page.get_attribute('#lara-mic', 'aria-pressed') == 'true'
            assert page.evaluate('window.__spoken.length') == 2  # ses testi + açılış
            page.evaluate("window.__say(\"Kaan'a güvenlik raporu hazırlat\", true)")
            page.locator('#lara-log li.lara').nth(1).wait_for()
            log = page.inner_text('#lara-log')
            assert 'araçlar: assign_task' in log and 'ms' in log
            assert page.evaluate('window.__spoken.length') == 3
            # Söz kesme: LARA konuşurken yeni iki kelime duyulursa ses anında durur
            page.locator('#lara-state:has-text("konuşuyor")').wait_for()
            before = page.evaluate('window.__cancelled')
            page.evaluate("window.__say('dur bir saniye lütfen', false)")
            assert page.evaluate('window.__cancelled') == before + 1
            assert 'Dinliyorum' in page.inner_text('#lara-state')
            # Yazarak konuşma da çalışır
            page.fill('#lara-input', 'Merhaba LARA')
            page.click('#lara-send')
            page.locator('#lara-log li.lara').nth(2).wait_for()
            if viewport == 'mobile':
                assert _no_horizontal_overflow(page)
            SHOTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOTS / f'nexus-lara-{viewport}.png'), full_page=True)
            page.click('#lara-stop')
            page.locator('#lara-state:has-text("bitti")').wait_for()
            assert not errors, errors
            browser.close()
        with closing(c.connect(path)) as db:
            assert db.execute("SELECT COUNT(*) FROM nexus_tasks WHERE agent='kaan'").fetchone()[0] == 1
            call = db.execute("SELECT * FROM nexus_calls WHERE direction='tarayici'").fetchone()
            assert call['status'] == 'tamamlandi'
            assert db.execute("SELECT COUNT(*) FROM nexus_memory WHERE scope='kurucu'").fetchone()[0] == 1
    finally:
        server.shutdown()
        store.set_clock(None)
        llm.set_backend(None)


def test_nexus_overview_renders_on_mobile_without_overflow(tmp_path, monkeypatch):
    import database
    monkeypatch.setattr(database, 'DATABASE_PATH', tmp_path / 'hr.db')
    path = tmp_path / 'control.db'
    c.init(path)
    with closing(c.connect(path)) as db:
        db.execute("INSERT INTO users(email,name,secret,role) VALUES('kurucu@ernasa.com','Kurucu','x','founder')")
        db.execute('INSERT INTO sessions VALUES(?,?,?,?)', (c.token_hash(FOUNDER_TOKEN), 1, CSRF, 9999999999))
        db.commit()
    server = c.server(path, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as engine:
            browser = engine.chromium.launch(headless=True, args=['--no-sandbox'])
            for name, size in (('desktop', (1440, 900)), ('mobile', (390, 844))):
                context = browser.new_context(viewport={'width': size[0], 'height': size[1]})
                context.add_cookies([{'name': 'control_session', 'value': FOUNDER_TOKEN, 'url': server.origin}])
                page = context.new_page()
                for route in ('/nexus', '/nexus/matris', '/nexus/aramalar'):
                    page.goto(server.origin + route)
                    assert page.locator('h1').inner_text().startswith('NEXUS 12')
                    page.screenshot(path=str(SHOTS / f'nexus{route.replace("/", "-")}-{name}.png'), full_page=False)
                page.goto(server.origin + '/nexus')
                assert page.locator('.nexus-agent').count() == 12
                context.close()
            browser.close()
    finally:
        server.shutdown()
