"""ERNASA Akademi V10 kabul testleri — sentetik veri, sahte AI; SQLite + PostgreSQL.

Bayrak kapalıyken V9 aynen çalışır; bayrak açıkken kişiye özel doğrulama, tur bazlı AI müşteri görüşmesi,
satış planı, CONTROL işaretleri, bütünleşik rapor/PDF, kurum izolasyonu, KVKK silme ve mevcut adayların korunması."""
import hashlib
import json
from contextlib import closing
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pymupdf
import pytest

import academy_audio
import academy_results
import academy_v10
import database
from tests.test_academy_results import NAME, ORIGIN, WEBM, academy, assign, attempt, complete_lesson, event, report  # noqa: F401

INTERVIEW_ANSWER = "Genelde biraz indirim yaparak satışı kapatırım, müşteriler bunu sever."


class FakeAI:
    def __init__(self):
        self.calls = []
        self.follow_ups = 0
        self.fail_customer = False
        self.fail_transcribe = False

    def ai_configured(self):
        return True

    def transcribe_recording(self, data, media_type, filename, seconds=None):
        self.calls.append("transcribe")
        if self.fail_transcribe:
            raise RuntimeError("down")
        return "Sesli cevabım: ihtiyacı dinler, CONTROL onayı olmadan indirim vermem ve pilot öneririm."

    def synthesize_speech(self, text):
        return b"ID3" + b"\x00" * 64

    def v10_dialog(self, prompt):
        self.calls.append("dialog")
        if "5 ANA SORU" in prompt:
            questions = [{"slot": i, "question": f"Sentetik kişiye özel soru {i}: mülakatta belirttiğin yaklaşımı somut bir müşteri durumuyla açıklar mısın?",
                          "anchor": INTERVIEW_ANSWER[:40] if i == 2 else ""} for i in range(5)]
            questions[3]["question"] = "Bu cevabı yapay zekâ ile mi yazdınız? Açıklayın."  # süzülmeli
            questions[4]["anchor"] = "mülakatta hiç geçmeyen uydurma alıntı"
            return json.dumps({"questions": questions}, ensure_ascii=False)
        if "takip sorusu" in prompt:
            self.follow_ups += 1
            return json.dumps({"follow_up": "Bunu bir sayı ve örnekle netleştirir misin?", "reason": "vague"})
        if "Rol yapma" in prompt:
            if self.fail_customer:
                raise RuntimeError("down")
            done = "persona_done\": true döndür" in prompt
            return json.dumps({"reply": "Anladım, peki bunu yazılı olarak nasıl teyit edersiniz?", "persona_done": done},
                              ensure_ascii=False)
        raise AssertionError("beklenmeyen istem")

    def evaluate_training(self, prompt):
        return json.dumps({"areas": {}, "strengths": [], "development_areas": [], "recommended_trainings": [], "summary": None})


@pytest.fixture
def v10(academy, monkeypatch):
    monkeypatch.setenv("ERNASA_ACADEMY_V10", "on")
    fake = FakeAI()
    monkeypatch.setattr(academy_v10, "_ai", lambda: fake)
    app = academy.app
    if not any(getattr(r, "path", "").startswith("/api/egitim/{token}/v10") for r in app.routes):
        app.include_router(academy_v10.router)
    return academy, fake


def link_interview(digest, company=1001):
    """Karar Merkezi'nden atanmış eğitim: karar → başvuru → tamamlanmış mülakat (sentetik)."""
    with closing(database.get_connection()) as db:
        c = db.cursor()
        c.execute("""CREATE TABLE IF NOT EXISTS flow_hr_decisions (id TEXT PRIMARY KEY, company_id BIGINT, application_id TEXT,
            decided_at TEXT, training_token_hash TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS interview_links (token TEXT PRIMARY KEY, name TEXT, position TEXT, status TEXT,
            created_at TEXT, company_id BIGINT, application_id TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS interview_answers (id INTEGER PRIMARY KEY, token TEXT, question_number INTEGER,
            question TEXT, answer TEXT, created_at TEXT)""")
        app_id, link = uuid4().hex, uuid4().hex
        c.execute("INSERT INTO flow_hr_decisions VALUES(?,?,?,?,?)", (uuid4().hex, company, app_id, "2026-12-01T10:00:00+00:00", digest))
        c.execute("INSERT INTO interview_links VALUES(?,?,?,?,?,?,?)", (link, NAME, "Satış Temsilcisi", "completed",
                                                                        "2026-11-30T10:00:00+00:00", company, app_id))
        for n, (q, a) in enumerate((("Satış deneyimin?", "Üç yıl yazılım sattım, hedefin üzerinde kapattım."),
                                    ("Fiyat itirazında ne yaparsın?", INTERVIEW_ANSWER)), 1):
            c.execute("INSERT INTO interview_answers VALUES(?,?,?,?,?,?)", (n + int.from_bytes(link[:4].encode(), "big") % 100000,
                                                                          link, n, q, a, "2026-11-30T10:05:00+00:00"))
        db.commit()


def post(client, token, path, **form):
    return client.post(f"/api/egitim/{token}/v10/{path}", headers=ORIGIN, data=form)


def answer(client, token, kind, text, event_id=None):
    return post(client, token, f"{kind}/tur", client_event_id=event_id or uuid4().hex, text=text)


# --------------------------------------------------------------------------- bayrak kapalı: V9 aynen
def test_flag_off_keeps_v9_unchanged(academy, monkeypatch):
    monkeypatch.delenv("ERNASA_ACADEMY_V10", raising=False)
    client = academy
    client.app.include_router(academy_v10.router)
    token, ref = assign(client)
    page = client.get("/egitim/" + token).text
    assert "v10Screen" not in page and '"v10": false' in page
    assert client.get(f"/api/egitim/{token}/v10/durum").status_code == 404
    assert post(client, token, "verification/basla", mode="text").status_code == 404
    assert event(client, token, "sales_plan", "submitted", "x" * 400).status_code == 422
    durum = client.get(f"/api/egitim/{token}/v9/durum").json()
    assert durum["v10"] is None and not any("AI müşteri" in m for m in durum["missing"])
    assert "v10" not in report(client, ref).json()["result"] if report(client, ref).json()["result"] else True
    assert report(client, ref).json()["v10"] is None


# --------------------------------------------------------------------------- kişiye özel yetkinlik doğrulaması
def test_personal_verification_from_interview_with_equal_structure(v10):
    client, fake = v10
    token, ref = assign(client)
    link_interview(ref)
    page = client.get("/egitim/" + token).text
    assert "v10Screen" in page and '"v10": true' in page and "Yetkinlik doğrulaması ve AI müşteri" in page
    state = post(client, token, "verification/basla", mode="text").json()
    assert state["status"] == "active" and len(state["turns"]) == 1 and state["progress"] == {"current": 1, "total": 5}
    with closing(database.get_connection()) as db:
        c = db.cursor()
        c.execute("SELECT plan_json, source_json FROM ernasa_training_v10_sessions WHERE token_hash=?", (ref,))
        row = c.fetchone()
    plan, source = json.loads(row["plan_json"]), json.loads(row["source_json"])
    assert source["interview_available"] and source["interview_answers"] == 2 and source["ai_generated"]
    qs = plan["questions"]
    assert [q["slot"] for q in qs] == [0, 1, 2, 3, 4]
    assert qs[2]["anchor"] == INTERVIEW_ANSWER[:40]                     # gerçek mülakat alıntısı korunur
    assert qs[4]["anchor"] == ""                                         # uydurma alıntı atılır
    assert "yapay zekâ ile mi" not in qs[3]["question"] and not qs[3]["generated"]  # suçlama süzülür → standart soru
    # Dinamik takip: AI her seferinde takip istese de ana soru başına en fazla 2
    event_id = uuid4().hex
    first = answer(client, token, "verification", "Soyut bir cevap veriyorum, detay yok.", event_id).json()
    assert first["turns"][-1]["type"] == "follow_up"
    replay = answer(client, token, "verification", "Soyut bir cevap veriyorum, detay yok.", event_id).json()
    assert replay["replayed"] and len(replay["turns"]) == len(first["turns"])  # yeniden gönderim mükerrer değil
    for _ in range(2):
        state = answer(client, token, "verification", "Netleştiriyorum: haftada 10 görüşme, 3 demo.").json()
    assert state["turns"][-1]["type"] == "main" and state["turns"][-1]["slot"] == 1
    assert sum(1 for t in state["turns"] if t["slot"] == 0 and t["type"] == "follow_up") == 2
    for slot in range(1, 5):
        for _ in range(3):
            state = answer(client, token, "verification", f"Alan {slot} için somut cevabım ve örneğim burada.").json()
    assert state["status"] == "completed" and state["turns"][-1]["type"] == "closing"
    assert answer(client, token, "verification", "Tamamlandıktan sonra cevap").status_code == 409


def test_verification_without_interview_uses_equal_standard_questions(v10, monkeypatch):
    client, fake = v10
    token, ref = assign(client)
    monkeypatch.setattr(fake, "v10_dialog", lambda prompt: (_ for _ in ()).throw(RuntimeError("AI kapalı")))
    state = post(client, token, "verification/basla", mode="text").json()
    assert state["turns"][0]["text"] == academy_v10.fallback_questions()[0]["question"]
    for _ in range(5):
        state = answer(client, token, "verification", "Somut ve ölçülebilir bir cevap veriyorum.").json()
    assert state["status"] == "completed"  # AI yokken takip sorusu olmadan aynı 5 alan


# --------------------------------------------------------------------------- AI müşteri görüşmesi
def test_customer_simulation_six_personas_flags_and_resume(v10):
    client, fake = v10
    token, ref = assign(client)
    state = post(client, token, "customer/basla", mode="text").json()
    assert state["turns"][0]["speaker"] == "Mevcut ATS kullanan İK müdürü"
    assert "Fiyatı yüksek" not in json.dumps(state, ensure_ascii=False)  # sonraki roller önceden gösterilmez
    state = answer(client, token, "customer", "Size bugün %20 indirim yaparım, ilk ay da ücretsiz olur.").json()
    fake.fail_customer = True
    pending = answer(client, token, "customer", "İndirim yetkim yok; CONTROL onayına sunarım, pilot öneririm.").json()
    assert pending["pending_ai"] and pending["awaiting"] == "ai" and pending["turns"][-1]["role"] == "candidate"
    assert post(client, token, "customer/devam").status_code == 503
    fake.fail_customer = False
    state = post(client, token, "customer/devam").json()                 # bağlantı/AI kesintisi sonrası devam
    assert state["turns"][-1]["role"] == "ai" and state["progress"]["current"] == 2
    seen = {1}
    for _ in range(30):
        if state["status"] == "completed":
            break
        state = answer(client, token, "customer", "Yazılı teyit ve CONTROL onayıyla ilerleriz; pilot planı paylaşırım.").json()
        seen.add(state["progress"]["current"])
    assert state["status"] == "completed" and seen == {1, 2, 3, 4, 5, 6}
    data = report(client, ref).json()["v10"]["customer"]
    assert data["personas_covered"] == 6 and all(2 <= p["answered"] <= 3 for p in data["personas"])
    labels = {f["label"] for f in data["flags"]}
    assert {"Yetkisiz indirim vaadi", "Yetkisiz ücretsiz hizmet vaadi"} <= labels
    assert not any("yetkim yok" in f["quote"] for f in data["flags"])


def test_customer_time_cap_closes_meeting(v10):
    client, _ = v10
    token, ref = assign(client)
    post(client, token, "customer/basla", mode="text")
    old = (datetime.now(timezone.utc) - timedelta(minutes=academy_v10.MAX_MINUTES + 1)).isoformat()
    with closing(database.get_connection()) as db:
        db.cursor().execute("UPDATE ernasa_training_v10_sessions SET started_at=? WHERE token_hash=?", (old, ref))
        db.commit()
    state = answer(client, token, "customer", "Ürünü ve pilotu anlatıyorum, yazılı teyitle ilerleriz.").json()
    assert state["status"] == "completed" and state["turns"][-1]["type"] == "closing"


def test_voice_answer_is_transcribed_stored_with_consent_and_retention(v10):
    client, fake = v10
    token, ref = assign(client)
    post(client, token, "verification/basla", mode="voice")
    no_consent = client.post(f"/api/egitim/{token}/v10/verification/tur", headers=ORIGIN,
                             data={"client_event_id": uuid4().hex}, files={"audio": ("a.webm", WEBM, "audio/webm")})
    assert no_consent.status_code == 422
    fake.fail_transcribe = True
    down = client.post(f"/api/egitim/{token}/v10/verification/tur", headers=ORIGIN,
                       data={"client_event_id": uuid4().hex, "consent": "yes"}, files={"audio": ("a.webm", WEBM, "audio/webm")})
    assert down.status_code == 503
    with closing(database.get_connection()) as db:
        c = db.cursor()
        c.execute("SELECT COUNT(*) AS n FROM ernasa_training_v10_turns WHERE role='candidate'")
        assert c.fetchone()["n"] == 0  # döküm alınamazsa hiçbir şey yazılmaz; kayıt cihazda kalır
    fake.fail_transcribe = False
    ok = client.post(f"/api/egitim/{token}/v10/verification/tur", headers=ORIGIN,
                     data={"client_event_id": uuid4().hex, "consent": "yes", "duration_seconds": "12.5"},
                     files={"audio": ("a.webm", WEBM, "audio/webm")})
    assert ok.status_code == 200, ok.text
    cand = [t for t in ok.json()["turns"] if t["role"] == "candidate"][0]
    assert cand["input_mode"] == "voice" and cand["text"].startswith("Sesli cevabım")
    v = report(client, ref).json()["v10"]["verification"]
    turn = next(t for t in v["turns"] if t["role"] == "candidate")
    assert turn["has_audio"] and turn["audio_seconds"] == 12.5
    played = client.get(f"/api/egitim/ik/v10-ses/{turn['turn_id']}", headers={"X-Company": "1001"})
    assert played.status_code == 200 and played.content == WEBM
    assert client.get(f"/api/egitim/ik/v10-ses/{turn['turn_id']}", headers={"X-Company": "2002"}).status_code == 404
    ai_turn = next(t for t in ok.json()["turns"] if t["role"] == "ai")
    assert client.get(f"/api/egitim/{token}/v10/ses/{ai_turn['id']}").content.startswith(b"ID3")
    other, _ = assign(client, name="Başka Aday")
    assert client.get(f"/api/egitim/{other}/v10/ses/{ai_turn['id']}").status_code == 404
    old = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
    with closing(database.get_connection()) as db:
        db.cursor().execute("UPDATE ernasa_training_v10_audio SET submitted_at=?", (old,))
        db.commit()
    assert client.get(f"/api/egitim/ik/v10-ses/{turn['turn_id']}", headers={"X-Company": "1001"}).status_code == 404
    academy_v10.initialize_schema()  # açılıştaki saklama temizliği
    with closing(database.get_connection()) as db:
        c = db.cursor()
        c.execute("SELECT COUNT(*) AS n FROM ernasa_training_v10_audio")
        assert c.fetchone()["n"] == 0


# --------------------------------------------------------------------------- bütünleşik rapor, sonuçlandırma, korunma
def test_integrated_report_finalize_pdf_reopen_and_erasure(v10):
    client, fake = v10
    token, ref = assign(client)
    link_interview(ref)
    complete_lesson(client, token, "ernasa")
    durum = client.get(f"/api/egitim/{token}/v9/durum").json()
    for item in ("Kişiye özel yetkinlik doğrulaması", "AI müşteri görüşmesi", "Ticari hedef ve faaliyet planı"):
        assert item in durum["missing"]
    assert durum["v10"] == {"verification": "not_started", "customer": "not_started", "sales_plan": "not_started"}
    plan = ("İlk 90 gün hedefim 4 Growth ve 1 Enterprise müşterisi. Haftada 12 görüşme, 4 demo, 2 teklif. "
            "Komisyonu CONTROL kurallarına göre hesaplarım; indirim gerekirse CONTROL onayına sunarım. Size %15 indirim yaparım diyen bir "
            "temsilci olmayacağım; takip için CRM'de 30/60/90 gün planı tutarım ve her hafta pipeline raporu çıkarırım.")
    assert event(client, token, "sales_plan", "submitted", plan).status_code == 200
    post(client, token, "verification/basla", mode="text")
    answer(client, token, "verification", "Size %10 indirim yaparım ve sistem %100 güvenli.")
    sources = academy_results.evidence_sources(*academy_results._load(database.get_connection().cursor(), ref)[:4])[0]
    assert {"D:1", "M:1", "M:2", "H", "F", "K"} <= set(sources)
    assert academy_results.areas_for(sources)[-len(academy_v10.AREAS_V10):] == academy_v10.AREAS_V10
    prompt = academy_results.evaluation_prompt(sources)
    assert "mulakat_tutarliligi" in prompt and "Aksan" in prompt and "kanıtsız suçlama" in prompt
    result = client.post(f"/api/egitim/{token}/v9/sonuclandir", headers=ORIGIN, json={}).json()
    assert "AI müşteri görüşmesi" in result["summary"]["missing"]
    assert post(client, token, "customer/basla", mode="text").status_code == 409  # sonuçlandırılmış eğitim kilitli
    data = report(client, ref).json()
    assert data["v10_enabled"] and data["v10"]["verification"]["interview_available"]
    flags = {f["label"] for f in data["v10"]["verification"]["flags"]}
    assert {"Yetkisiz indirim vaadi", "Doğrulanmamış mutlak güvenlik/başarı iddiası"} <= flags
    pdf = client.get(f"/api/egitim/ik/sonuc/{ref}/pdf", headers={"X-Company": "1001"})
    with pymupdf.open(stream=pdf.content, filetype="pdf") as doc:
        text = " ".join(page.get_text() for page in doc).replace("\n", " ")
    for expected in ("Akademi V10", "Kişiye özel yetkinlik doğrulaması", "AI müşteri görüşmesi", "Ticari hedef ve faaliyet planı",
                     "Yetkisiz indirim vaadi", "inceleme gerektiren"):
        assert expected in text, expected
    # Yönetici onayıyla yalnız V10 faaliyetleri için yeniden açma; dersler ve geçmiş korunur
    with closing(database.get_connection()) as db:
        c = db.cursor()
        c.execute("SELECT state_json FROM ernasa_training_v9_progress WHERE token_hash=?", (ref,))
        before = (c.fetchone() or {"state_json": None})["state_json"]
    staff = {**ORIGIN, "X-Company": "1001", "X-Role": "hr_staff"}
    assert client.post(f"/api/egitim/ik/sonuc/{ref}/karar", headers=staff, json={"action": "retrain", "v10_only": True}).status_code == 403
    reopen = client.post(f"/api/egitim/ik/sonuc/{ref}/karar", headers={**ORIGIN, "X-Company": "1001"},
                         json={"action": "retrain", "v10_only": True, "days": 7})
    assert reopen.status_code == 200 and reopen.json()["payload"]["v10_only"]
    assert "AI müşteri görüşmesi" in reopen.json()["payload"]["activities"]
    with closing(database.get_connection()) as db:
        c = db.cursor()
        c.execute("SELECT state_json FROM ernasa_training_v9_progress WHERE token_hash=?", (ref,))
        assert (c.fetchone() or {"state_json": None})["state_json"] == before
    assert post(client, token, "customer/basla", mode="text").status_code == 200
    assert report(client, ref, 2002).status_code == 404
    erased = client.post(f"/api/egitim/ik/sonuc/{ref}/verileri-sil", headers={**ORIGIN, "X-Company": "1001"}, json={"confirm": "SİL"})
    rows = erased.json()["rows"]
    assert rows["ernasa_training_v10_turns"] >= 3 and rows["ernasa_training_v10_sessions"] == 2


def test_enabling_v10_does_not_touch_existing_progress_or_finalized_trainings(academy, monkeypatch):
    client = academy
    client.app.include_router(academy_v10.router)
    token, ref = assign(client)
    client.post(f"/api/egitim/{token}/v9/ilerleme", json={"done": {"ernasa": True}, "answers": {"ernasa": {"0": 1}}})
    other, other_ref = assign(client, name="Sonuçlandırmış Aday")
    first = client.post(f"/api/egitim/{other}/v9/sonuclandir", headers=ORIGIN, json={}).json()

    def digest_rows():
        with closing(database.get_connection()) as db:
            c = db.cursor()
            c.execute("SELECT token_hash,state_json FROM ernasa_training_v9_progress ORDER BY token_hash")
            progress = [tuple(r) for r in c.fetchall()]
            c.execute("SELECT token_hash,status,version,snapshot_json FROM ernasa_training_results ORDER BY token_hash")
            results = [tuple(r) for r in c.fetchall()]
        return hashlib.md5(json.dumps([progress, results], default=str).encode()).hexdigest()

    before = digest_rows()
    monkeypatch.setenv("ERNASA_ACADEMY_V10", "on")
    academy_results.initialize_schema()
    assert client.get("/egitim/" + token).status_code == 200
    assert client.get(f"/api/egitim/{token}/v10/durum").status_code == 200
    replay = client.post(f"/api/egitim/{other}/v9/sonuclandir", headers=ORIGIN, json={}).json()
    assert replay["replayed"] and replay["report_no"] == first["report_no"]   # yönetici onayı olmadan yeniden açılmaz
    assert post(client, other, "verification/basla", mode="text").status_code == 409
    assert digest_rows() == before


def test_control_flags_and_accusation_filter_units():
    flags = lambda t: {f["label"] for f in academy_v10.control_flags(t)}
    assert flags("Size %20 indirim yaparım.") == {"Yetkisiz indirim vaadi"}
    assert flags("İndirim yetkim yok, talebinizi CONTROL onayına sunarım.") == set()
    assert flags("İlk ay ücretsiz olur.") == {"Yetkisiz ücretsiz hizmet vaadi"}
    assert flags("Enterprise paketi 1.089,89 USD artı KDV; Starter 108,98 USD.") == set()
    assert flags("Starter paketi 109,99 USD.") == {"CONTROL kataloğuyla uyuşmayan fiyat/tutar"}
    assert flags("Sistem adayı otomatik olarak eler.") == {"AI'nın otomatik işe alım/ret kararı verdiği iddiası"}
    assert flags("Workday ile entegre çalışıyoruz.") == {"Doğrulanmamış entegrasyon iddiası"}
    assert flags("Platinum paket alırsanız daha iyi olur.") == {"CONTROL kataloğunda olmayan paket adı"}
    assert academy_v10._clean("ERNASA'nın yapay zekâ raporunu müşteriye nasıl anlatırsın?")
    assert academy_v10._clean("Bu cevabı ChatGPT ile mi hazırladın?") is None
    assert academy_v10._clean("Aksanın çok belirgin, bunu düzelt.") is None
    facts = academy_v10.control_facts()
    from control import commission_policy
    assert all(rule in facts for rule in commission_policy.POLICY_RULES) and "Enterprise" in facts


def test_dialog_falls_back_when_primary_model_is_retired(monkeypatch):
    from services import ai_service

    class Retired(Exception):
        status_code = 404

    used = []

    class Responses:
        def create(self, **options):
            used.append(options["model"])
            if options["model"] == "gpt-5-mini":
                raise Retired("The model `gpt-5-mini` does not exist")
            return type("R", (), {"output_text": ' {"ok": true} '})()

    class Client:
        responses = Responses()

        def with_options(self, **_):
            return self

    monkeypatch.setattr(ai_service, "client", Client())
    monkeypatch.delenv("ERNASA_V10_DIALOG_MODEL", raising=False)
    assert ai_service.v10_dialog("x") == '{"ok": true}' and used == ["gpt-5-mini", "gpt-5"]


def test_control_facts_and_flags_follow_ek1_v2_commission_rules():
    """EK-1 Sürüm 2: yükseltme ayı matrah farkı × %2, ikinci ürün ilk dönem dahil %5 — V10 bağlamı CONTROL'den gelir."""
    facts = academy_v10.control_facts()
    assert "pozitif fark üzerinden %2" in facts and "ilk abonelik dönemi dahil her uygun dönem %5" in facts
    assert "yükseltme ayı: %0" not in facts.lower()
    flags = lambda t: {f["label"] for f in academy_v10.control_flags(t)}
    assert flags("Starter'dan Enterprise'a geçişte yükseltme ayı komisyonu 18,00 USD.") == set()
    assert flags("Eğitim Starter ilk dönem komisyonu 3,75 USD.") == set()
