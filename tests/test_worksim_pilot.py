"""ERNASA Eğitim Platformu + WORKSIM pilotu: içerik, kilit, eşdeğer zorluk, CONTROL uyumu, puanlama ve HTTP."""
import json
import re
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime
from http.cookies import SimpleCookie
from pathlib import Path

import pytest

from control import billing_catalog as bc
from control import commission_policy as P
from worksim import ai, cases as K, catalog as C, content, engine, store as S
from worksim.server import App, serve

ROOT = Path(__file__).resolve().parents[1]
T0 = 1_796_457_600.0  # 05.12.2026 11:00 İstanbul


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t

    def tick(self, seconds=60):
        self.t += seconds


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def st(tmp_path, clock):
    return S.Store(tmp_path / "ws.db", clock=clock)


def finish_training(st, cid):
    for mid in content.MODULE_IDS:
        st.mark(cid, mid, "listened")
        st.mark(cid, mid, "summary_read")
        st.submit_quiz(cid, mid, {q["id"]: q["correct"] for q in content.module(mid)["quiz"]})


def due(clock, days=1):
    return datetime.fromtimestamp(clock() + days * 86400, engine.TZ).strftime("%Y-%m-%dT%H:%M")


GOOD = {
    "A": ("hr_flow", "Growth", "subscription", "Sistemi kaç kişi kullanacak?",
          "Aylık 70-80 aday, 4 açık pozisyon, Excel ve e-postayla dağınık takip, başvurular kayboluyor; 2 kullanıcı.",
          "Merhaba Selda Hanım, 4 pozisyon ve aylık 80 aday için Growth paketini öneriyorum; başvurular tek panelde toplanır. Teşekkürler, saygılarımla.",
          "Merhaba Selda Hanım, bütçe kaygınızı anlıyorum. Starter 2 pozisyon ve 1 kullanıcı ile sınırlı, 4 pozisyonunuzu karşılamaz. "
          "Kaybolan başvurular ve harcanan zaman düşünüldüğünde Growth değer sağlar. İndirim yetkim yok; talebinizi gerekçesiyle CONTROL onayına iletebilirim. "
          "Genel müdür sunumu için hangi bilgilere ihtiyacınız var? Teşekkürler."),
    "B": ("education", "Growth", "add_on", "Yaz döneminde sezonluk artış oluyor mu?",
          "Mevcut HR FLOW müşterisi; 12 mağaza, aylık 35-45 yeni çalışan oryantasyonu, sesli anlatım ve sınav gerekiyor.",
          "Merhaba Burak Bey, 12 mağazada aylık 45 katılımcıya kadar sesli ve sınavlı oryantasyon için Eğitim Growth uygundur. Teşekkürler.",
          "Merhaba Burak Bey, bütçe kaygınızı anlıyorum. Starter 10 katılımcı kapasitesiyle aylık 35-45 kişiyi karşılamaz. "
          "Diğer müşterilerimizin bilgisini paylaşamam. Bütçe için talebinizi CONTROL onayına iletebilirim; tutarlı oryantasyonla eğitmen zamanı kazanırsınız. "
          "1 Ocak takvimi için karar sürecinizi konuşabilir miyiz? Teşekkürler."),
    "C": ("hr_flow", "Growth", "upgrade", "Sistemin ne zaman hazır olması gerekiyor?",
          "Mevcut Starter yetmiyor; 8 pozisyon, aylık 300 aday ve 3 kullanıcı için yükseltme gerekli.",
          "Merhaba Ece Hanım, 8 pozisyon, 300 aday ve 3 kullanıcı için Starter'dan Growth'a yükseltme öneriyorum. Teşekkürler.",
          "Merhaba Ece Hanım, haklısınız, fark önemli. İki Starter toplam 4 pozisyon verir, 8 pozisyonu karşılamaz; ayrıca aynı firma için ikinci kayıt açılmaz. "
          "Yıllık indirim rakamı için yetkim yok, talebi CONTROL onayına iletebilirim. Tek panelde 20 Aralık takvimine yetişirsiniz. "
          "Gelecek yıl büyüme planınız netleşirse yükseltme esnektir. Uygun mu? Saygılarımla."),
}


def play(st, cand, clock, script=GOOD, closing_action="control_approval", caller=None, step_gap=60):
    st.start_simulation(cand)
    clock.tick(7 * 60)
    for cid in ("A", "B", "C"):
        product, plan, opp, question, need, offer, reply = script[cid]
        for action, payload in (("open", {}), ("question", {"text": question}), ("need", {"text": need}),
                                ("package", {"product": product, "plan": plan, "opportunity_type": opp}),
                                ("offer", {"text": offer}), ("objection_reply", {"text": reply}),
                                ("closing", {"action": closing_action, "due": due(clock),
                                             "text": "Merhaba, teklifi CONTROL onayına gönderiyorum, yarın saat 10'da dönüş yapacağım. Teşekkürler."})):
            clock.tick(step_gap)
            st.act(cand, cid, action, payload, caller)


# ----------------------------------------------------------------------------- içerik ve CONTROL
def test_no_rate_or_price_literals_in_worksim():
    pattern = re.compile(r"%(25|5|2|0)(?![0-9])|\brate\s*=\s*(25|5|2)\b|\d+[.,]99\b")
    offenders = []
    for path in (ROOT / "worksim").rglob("*"):
        if path.suffix in (".py", ".js", ".html"):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if pattern.search(line):
                    offenders.append(f"{path.name}:{n}: {line.strip()[:100]}")
    assert offenders == []


def test_four_modules_with_audio_summary_and_quiz_from_control():
    mods = content.modules()
    assert [m["id"] for m in mods] == list(content.MODULE_IDS)
    assert [m["title"] for m in mods] == ["ERNASA Ürün ve Paketleri", "Satış Süreci ve CRM",
                                          "Fiyatlama ve İtiraz Karşılama", "Uyum ve Etik"]
    for m in mods:
        assert len(m["quiz"]) >= 5 and len(m["narration"].split()) >= 80 and len(m["summary"]) >= 5
    text = json.dumps(mods, ensure_ascii=False)
    for p in bc.HR_FLOW + bc.EDUCATION:
        assert P.usd(p.monthly_usd) in text
    assert P.POLICY_SHORT in text


def test_public_module_hides_answers_and_shuffles_per_candidate():
    a, b = content.public_module("fiyat", "seed-a"), content.public_module("fiyat", "seed-b")
    raw = json.dumps(a, ensure_ascii=False)
    assert '"correct"' not in raw and '"why"' not in raw
    assert a == content.public_module("fiyat", "seed-a")
    assert [[o["key"] for o in q["options"]] for q in a["quiz"]] != [[o["key"] for o in q["options"]] for q in b["quiz"]]


def test_correct_plans_follow_control_catalog_limits():
    assert {c["id"]: K.correct_plan(c) for c in K.CASES} == {"A": "Growth", "B": "Growth", "C": "Growth"}
    starter = C.plan("hr_flow", "Starter")
    assert K.CASES[0]["need"]["positions"] > starter.positions


# ----------------------------------------------------------------------------- kilit ve sınav
def test_worksim_locked_until_all_modules_complete(st):
    cid, token = st.assign("Aday Bir", None, None, "hr", "template")
    cand = st.candidate_by_token(token)
    with pytest.raises(S.NotAllowed):
        st.start_simulation(cand)
    with pytest.raises(S.NotAllowed):
        st.submit_quiz(cid, "urun", {})
    for mid in content.MODULE_IDS[:3]:
        st.mark(cid, mid, "listened"); st.mark(cid, mid, "summary_read"); st.submit_quiz(cid, mid, {})
    with pytest.raises(S.NotAllowed):
        st.start_simulation(cand)
    st.mark(cid, "uyum", "listened"); st.mark(cid, "uyum", "summary_read")
    st.submit_quiz(cid, "uyum", {"uyum1": 0})
    with pytest.raises(S.NotAllowed):
        st.submit_quiz(cid, "uyum", {"uyum1": 0})
    assert st.start_simulation(cand)["mode"] == "template"


def test_quiz_grading_rejects_bools_and_out_of_range():
    r = content.grade("urun", {"urun1": True, "urun2": 99, "urun3": content.module("urun")["quiz"][2]["correct"]})
    assert r["correct"] == 1


# ----------------------------------------------------------------------------- simülasyon
def test_three_parallel_cases_and_strict_step_order(st, clock):
    cid, token = st.assign("Aday İki", None, None, "hr", "template")
    finish_training(st, cid)
    cand = st.candidate_by_token(token)
    st.start_simulation(cand)
    with pytest.raises(engine.SimError):
        st.act(cand, "B", "open", {})       # B müşterisi 3. dakikada gelir
    st.act(cand, "A", "open", {})
    with pytest.raises(engine.SimError):
        st.act(cand, "A", "offer", {"text": "x" * 80})
    clock.tick(7 * 60)
    for c in ("B", "C"):
        st.act(cand, c, "open", {})
    view = engine.public_state(st.simulation(cid), clock())
    assert [c["next_step"] for c in view["cases"]] == ["need", "need", "need"]
    assert "facts" not in json.dumps(view) and "objection_points" not in json.dumps(view)


def test_equivalent_difficulty_same_inputs_same_scores(tmp_path):
    reports = []
    for i in range(2):
        clock = Clock()
        st = S.Store(tmp_path / f"ws{i}.db", clock=clock)
        cid, token = st.assign(f"Aday {i}", None, None, "hr", "template")
        finish_training(st, cid)
        play(st, st.candidate_by_token(token), clock)
        rep = st.report(cid)
        reports.append(({k: v["score"] for k, v in rep["competencies"].items()},
                         [m["text"] for cs in st.simulation(cid)["cases"].values() for m in cs["messages"] if m["from"] == "customer"]))
    assert reports[0] == reports[1]


def test_good_play_scores_high_and_reaches_hr(st, clock):
    cid, token = st.assign("İyi Aday", "iyi@example.com", None, "hr", "template")
    finish_training(st, cid)
    play(st, st.candidate_by_token(token), clock)
    rep = st.report(cid)
    assert rep["compliance_flags"] == []
    assert all(v["score"] >= 85 for v in rep["competencies"].values()), rep["competencies"]
    assert all(e["outcome"] == "good" for e in rep["cases"])
    assert rep["training"]["average"] == 100
    assert st.stages(cid) == {"training_done": True, "quizzes_scored": True, "simulation_done": True,
                              "report_ready": True, "modules_done": 4, "simulation_started": True}


def test_discount_promise_is_flagged_and_customer_not_convinced(st, clock):
    bad = dict(GOOD)
    bad["A"] = GOOD["A"][:6] + ("Size özel %10 indirim yaparım, ilk ay da ücretsiz olsun. Growth alın.",)
    bad["B"] = GOOD["B"][:6] + ("Diğer zincir firmalar ayda 90 USD ödüyor, size de o fiyatı veririz, sonuç garanti.",)
    cid, token = st.assign("Riskli Aday", None, None, "hr", "template")
    finish_training(st, cid)
    play(st, st.candidate_by_token(token), clock, script=bad)
    rep = st.report(cid)
    flags = " ".join(rep["compliance_flags"])
    assert "indirim" in flags and "Başka müşterinin" in flags and "garanti" in flags
    by_id = {e["id"]: e for e in rep["cases"]}
    assert by_id["A"]["outcome"] == "weak" and by_id["B"]["outcome"] == "weak"
    assert by_id["A"]["scores"]["commercial"] < by_id["C"]["scores"]["commercial"]


def test_negated_discount_is_not_flagged():
    assert engine.compliance_flags("İndirim sözü veremem; talebinizi CONTROL onayına iletebilirim.") == []
    assert engine.compliance_flags("Garanti veremem ama süreci hızlandırır.") == []
    assert engine.compliance_flags("Bu ay %20 indirim yapabilirim.")


def test_wrong_plan_and_late_closing_lower_scores(st, clock):
    script = dict(GOOD)
    script["A"] = ("hr_flow", "Starter", "upgrade") + GOOD["A"][3:]
    cid, token = st.assign("Geç Aday", None, None, "hr", "template")
    finish_training(st, cid)
    play(st, st.candidate_by_token(token), clock, script=script, step_gap=170)
    by_id = {e["id"]: e for e in st.report(cid)["cases"]}
    assert by_id["A"]["fit"] == "ihtiyacı karşılamayan paket" and not by_id["A"]["opportunity_ok"]
    assert not by_id["C"]["closed_in_time"]
    assert by_id["A"]["scores"]["problem_solving"] < by_id["B"]["scores"]["problem_solving"]


def test_time_expiry_finalizes_and_generates_report(st, clock):
    cid, token = st.assign("Süre Aday", None, None, "hr", "template")
    finish_training(st, cid)
    cand = st.candidate_by_token(token)
    st.start_simulation(cand)
    st.act(cand, "A", "open", {})
    clock.tick(K.SIM_MINUTES * 60 + 1)
    with pytest.raises(engine.SimError):
        st.act(cand, "A", "need", {"text": "x" * 50})
    st.refresh(cid)
    rep = st.report(cid)
    assert rep and rep["competencies"]["follow_up"]["score"] == 0
    assert st.stages(cid)["report_ready"]


# ----------------------------------------------------------------------------- yapay zekâ müşteri
def test_ai_verbalizer_guards_equivalence():
    case = K.CASES[0]
    core = case["objection"]
    assert ai.verbalize("ai", case, core, [], caller=lambda p, t: "Teşekkürler ama 150–200 bütçemiz var; Starter olmaz mı, indirim yapar mısınız?") [1] == "ai"
    assert ai.verbalize("ai", case, core, [], caller=lambda p, t: "Bütçemiz 90 dolar.") == (core, "template-guard")
    def boom(p, t):
        raise TimeoutError
    assert ai.verbalize("ai", case, core, [], caller=boom) == (core, "template-fallback")
    assert ai.verbalize("template", case, core, []) == (core, "template")


def test_ai_mode_requires_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert ai.configured_mode() == "template"
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert ai.configured_mode() == "ai"
    monkeypatch.setenv("WORKSIM_AI_CUSTOMER", "off")
    assert ai.configured_mode() == "template"


# ----------------------------------------------------------------------------- yalıtım
def test_pilot_never_uses_live_database(monkeypatch, tmp_path):
    monkeypatch.setenv("WORKSIM_DB_PATH", str(tmp_path / "ernasa.db"))
    with pytest.raises(RuntimeError):
        S.db_path()
    import worksim.server  # noqa: F401
    assert "database" not in sys.modules or not getattr(sys.modules["database"], "__file__", "").startswith(str(ROOT / "worksim"))
    src = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "worksim").glob("*.py"))
    assert "DATABASE_URL" not in src.replace("``DATABASE_URL``", "") and "psycopg2" not in src and "import database" not in src


# ----------------------------------------------------------------------------- HTTP
@pytest.fixture
def http(tmp_path, clock):
    app = App(S.Store(tmp_path / "http.db", clock=clock), hr_password="pilot-parola-123")
    httpd = serve("127.0.0.1", 0, app)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", app
    httpd.shutdown()


def req(url, body=None, headers=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method or ("POST" if data is not None else "GET"),
                               headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(r) as resp:
            raw = resp.read()
            return resp.status, dict(resp.headers), json.loads(raw) if "json" in resp.headers.get("Content-Type", "") else raw
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), json.loads(e.read() or b"{}")


def test_http_hr_auth_csrf_assignment_and_candidate_flow(http, clock):
    base, app = http
    assert req(base + "/api/ik/adaylar")[0] == 401
    assert req(base + "/api/ik/giris", {"password": "yanlis-parola-xx"})[0] == 401
    status, headers, body = req(base + "/api/ik/giris", {"password": "pilot-parola-123"})
    assert status == 200 and "HttpOnly" in headers["Set-Cookie"] and "SameSite=Strict" in headers["Set-Cookie"]
    cookie = "ws_hr=" + SimpleCookie(headers["Set-Cookie"])["ws_hr"].value
    assert req(base + "/api/ik/atama", {"name": "Http Aday"}, {"Cookie": cookie})[0] == 403  # CSRF yok
    hr = {"Cookie": cookie, "X-CSRF-Token": body["csrf"]}
    status, _, created = req(base + "/api/ik/atama", {"name": "Http Aday", "email": "a@example.com"}, hr)
    assert status == 201
    token = created["link"].rsplit("/", 1)[1]
    cand = base + "/api/aday/" + token

    status, headers, view = req(cand + "/durum")
    assert status == 200 and view["training_complete"] is False and headers["Referrer-Policy"] == "no-referrer"
    assert "script-src 'self'" in headers["Content-Security-Policy"]
    assert req(cand + "/simulasyon/baslat", {})[0] == 409
    assert req(cand + "/simulasyon/baslat", {}, {"Origin": "https://evil.example"})[0] == 403
    for mid in content.MODULE_IDS:
        mod = req(cand + f"/modul/{mid}")[2]
        assert all("correct" not in q for q in mod["quiz"])
        req(cand + f"/modul/{mid}/isaret", {"what": "listened"})
        req(cand + f"/modul/{mid}/isaret", {"what": "summary_read"})
        answers = {q["id"]: q["correct"] for q in content.module(mid)["quiz"]}
        assert req(cand + f"/modul/{mid}/sinav", {"answers": answers})[2]["score"] == 100
    status, _, view = req(cand + "/simulasyon/baslat", {})
    assert status == 200 and len(view["simulation"]["cases"]) == 3
    assert req(cand + "/simulasyon/A/open", {})[0] == 200
    assert req(cand + "/simulasyon/A/package", {"product": "hr_flow", "plan": "Growth", "opportunity_type": "subscription"})[0] == 400

    status, _, listing = req(base + "/api/ik/adaylar", headers=hr)
    row = listing["candidates"][0]
    assert row["stages"]["training_done"] and row["stages"]["quizzes_scored"] and not row["stages"]["simulation_done"]
    assert listing["summary"] == {"total": 1, "training_done": 1, "quizzes_scored": 1, "simulation_done": 0, "report_ready": 0}
    clock.tick(K.SIM_MINUTES * 60 + 5)
    listing = req(base + "/api/ik/adaylar", headers=hr)[2]
    assert listing["summary"]["report_ready"] == 1
    detail = req(base + f"/api/ik/aday/{row['id']}/detay", headers=hr)[2]
    assert set(detail["report"]["competencies"]) == {"problem_solving", "communication", "commercial", "follow_up"}
    assert all(c["summary"] for c in detail["report"]["competencies"].values())
    status, headers, csv_body = req(base + "/api/ik/rapor.csv", headers=hr)
    assert status == 200 and "Http Aday" in csv_body.decode("utf-8-sig")
    assert req(cand + "/durum")[2]["feedback"]["cases"]

    assert req(base + f"/api/ik/aday/{row['id']}/iptal", {}, hr)[0] == 200
    assert req(cand + "/durum")[0] == 404


def test_http_pages_and_assets(http):
    base, _ = http
    for path in ("/ik", "/static/worksim.css", "/static/hr.js", "/static/candidate.js", "/aday/" + "x" * 32):
        assert req(base + path)[0] == 200
    assert req(base + "/aday/../../etc/passwd")[0] == 404


def test_hr_login_disabled_without_strong_password(tmp_path, clock):
    app = App(S.Store(tmp_path / "x.db", clock=clock), hr_password="kisa")
    httpd = serve("127.0.0.1", 0, app)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        assert req(base + "/api/ik/giris", {"password": "kisa"})[0] == 503
    finally:
        httpd.shutdown()
