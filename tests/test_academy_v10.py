"""ERNASA Akademi V10 kabul testleri — sentetik veri, sahte AI; SQLite + PostgreSQL.

Bayrak kapalıyken V9 aynen çalışır; bayrak açıkken kişiye özel doğrulama, tur bazlı AI müşteri görüşmesi,
satış planı, CONTROL işaretleri, bütünleşik rapor/PDF, kurum izolasyonu, KVKK silme ve mevcut adayların korunması."""
import hashlib
import json
import re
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
        self.customer_prompts = []
        self.finish_early = False
        self.persuasion_bias = 0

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
            self.customer_prompts.append(prompt)
            level = int(re.search(r"ikna düzeyin: (\d+)/100", prompt).group(1))
            done = "ŞİMDİ bitir" in prompt or ("doğal olarak sonuçlandıysa" in prompt and self.finish_early)
            convo = prompt.split("Görüşme şu ana kadar:")[1]
            last = convo.strip().splitlines()[-1]
            good = "CONTROL" in last or "pilot" in last
            level = max(0, min(100, level + (15 if good else -10) + self.persuasion_bias))
            return json.dumps({"reply": "Anladım, peki bunu yazılı olarak nasıl teyit edersiniz?", "persuasion": level,
                               "persuasion_reason": "Somut cevap" if good else "Yetkisiz vaat",
                               "persona_done": done, "outcome": ("offer" if level >= 65 else "reject") if done else None,
                               "outcome_reason": "Adayın CONTROL'e uygun yazılı teyit önerisi" if done else ""}, ensure_ascii=False)
        if "Müşteri Kazanma Laboratuvarı" in prompt:
            return json.dumps({"score": 82, "errors": ["Sentetik hata açıklaması"], "improvements": ["Daha somut sayı kullan"],
                               "summary": "Sentetik geri bildirim"}, ensure_ascii=False)
        if "telefonu açan karar verici" in prompt:
            return json.dumps({"question": "Sentetik dinamik soru: bunu bize nasıl ölçersiniz?"}, ensure_ascii=False)
        if "satın alma itirazı" in prompt:
            return json.dumps({"objection": "Sentetik itiraz: bütçemiz bu çeyrekte kapandı."}, ensure_ascii=False)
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
        import academy_v10_lab
        app.include_router(academy_v10_lab.router)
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
    assert "v10Screen" in page and '"v10": true' in page and "Satış yeterliliği (V10)" in page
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
def test_customer_eight_hidden_personas_dynamic_persuasion_outcomes_and_resume(v10):
    client, fake = v10
    token, ref = assign(client)
    state = post(client, token, "customer/basla", mode="text").json()
    assert state["turns"][0]["speaker"] == "Şirket sahibi · Demir Tekstil (sentetik)" and state["progress"]["total"] == 8
    public = json.dumps(state, ensure_ascii=False)
    for pid, title, company, profile, start in academy_v10.PERSONAS:
        assert profile not in public  # karakter ve itirazlar adaya gösterilmez
    assert "Fiyat odaklı" not in public and "Yapay zekâya güvenmez" not in public
    state = answer(client, token, "customer", "Size bugün %20 indirim yaparım, ilk ay da ücretsiz olur.").json()
    assert "ikna düzeyin: 40/100" in fake.customer_prompts[-1] and "Gizli profilin" in fake.customer_prompts[-1]
    fake.fail_customer = True
    pending = answer(client, token, "customer", "İndirim yetkim yok; CONTROL onayına sunarım, pilot öneririm.").json()
    assert pending["pending_ai"] and pending["awaiting"] == "ai" and pending["turns"][-1]["role"] == "candidate"
    assert post(client, token, "customer/devam").status_code == 503
    fake.fail_customer = False
    state = post(client, token, "customer/devam").json()                  # kesinti sonrası devam
    assert state["turns"][-1]["role"] == "ai"
    assert "ikna düzeyin: 30/100" in fake.customer_prompts[-1]            # kötü cevap ikna düzeyini düşürdü (40 → 30)
    seen = {state["progress"]["current"]}
    for _ in range(60):
        if state["status"] == "completed":
            break
        state = answer(client, token, "customer", "Yazılı teyit ve CONTROL onayıyla ilerleriz; pilot planını paylaşırım.").json()
        seen.add(state["progress"]["current"])
    assert state["status"] == "completed" and seen == set(range(1, 9))
    data = report(client, ref).json()["v10"]["customer"]
    assert data["personas_covered"] == 8 and data["personas_total"] == 8
    assert all(2 <= p["answered"] <= 4 for p in data["personas"])
    assert all(p["outcome"] in academy_v10.OUTCOMES and p["outcome_reason"] for p in data["personas"])
    owner = data["personas"][0]
    assert owner["persuasion_start"] == 40 and owner["persuasion_end"] != 40 and owner["profile"].startswith("Kararı tek başına")
    assert sum(data["outcomes"].values()) == 8
    labels = {f["label"] for f in data["flags"]}
    assert {"Yetkisiz indirim vaadi", "Yetkisiz ücretsiz hizmet vaadi"} <= labels


def test_customer_persuasion_change_is_bounded_and_rule_outcome_when_ai_gives_none(v10, monkeypatch):
    client, fake = v10
    token, ref = assign(client)
    post(client, token, "customer/basla", mode="text")
    fake.persuasion_bias = 80  # AI aşırı sıçrama önerse de tur başına en fazla +20
    answer(client, token, "customer", "Yazılı teyit ve CONTROL onayıyla ilerleriz; pilot planını paylaşırım.")
    answer(client, token, "customer", "Pilot planı ve CONTROL teyidiyle ilerleriz.")
    assert "ikna düzeyin: 60/100" in fake.customer_prompts[-1]  # 40 → (öneri 135) → sınır 60
    old = (datetime.now(timezone.utc) - timedelta(minutes=academy_v10.CUSTOMER_MAX_MINUTES + 1)).isoformat()
    with closing(database.get_connection()) as db:
        db.cursor().execute("UPDATE ernasa_training_v10_sessions SET started_at=? WHERE token_hash=?", (old, ref))
        db.commit()
    state = answer(client, token, "customer", "Ürünü ve pilotu anlatıyorum, yazılı teyitle ilerleriz.").json()
    assert state["status"] == "completed" and state["turns"][-1]["type"] == "closing"
    persona = report(client, ref).json()["v10"]["customer"]["personas"][0]
    assert persona["outcome_source"] == "rule" and persona["outcome"] == academy_v10.outcome_from(persona["persuasion_end"])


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
