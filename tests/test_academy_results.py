"""ERNASA Akademi V9 · Eğitim sonuçlandırma ve raporlama kabul testleri (sentetik veri; SQLite + PostgreSQL).

Zorunlu kabul senaryoları (teslimat belgesi §11) bu dosyada işlevsel olarak doğrulanır."""
import io
import json
import os
from contextlib import closing
from uuid import uuid4

import pymupdf
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import academy_assignments
import academy_audio
import academy_results
import academy_video
import database
import ernasa_training

ORIGIN = {"Origin": "https://ernasa.com"}
WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 400
NAME = "Şükrü Çağlar Öztürk"


@pytest.fixture(params=["sqlite", "postgres"])
def academy(tmp_path, monkeypatch, request):
    dsn = None
    if request.param == "postgres":
        import psycopg2
        from psycopg2.extensions import make_dsn
        dsn = os.getenv("HR_FLOW_TEST_POSTGRES_DSN")
        if not dsn:
            pytest.skip("Isolated PostgreSQL DSN required")
        schema = "academy_test_" + uuid4().hex
        with closing(psycopg2.connect(dsn)) as connection, connection:
            connection.cursor().execute("CREATE SCHEMA " + schema)
        dsn = make_dsn(dsn, options="-csearch_path=" + schema)
    for module in (database, academy_audio, academy_video):
        monkeypatch.setattr(module, "DATABASE_URL", dsn)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "academy.db")
    ernasa_training.initialize_schema()
    academy_assignments.initialize_schema()
    academy_audio.initialize_schema()
    academy_video.initialize_schema()
    academy_results.initialize_schema()

    def actor(request, write=False):
        if write and request.headers.get("Origin") != "https://ernasa.com":
            raise HTTPException(403, "Geçersiz kaynak")
        return int(request.headers.get("X-Company", "1001")), 24

    def hr(request, write=False, manager=False):
        company, user = actor(request, write)
        role = request.headers.get("X-Role", "hr_manager")
        if manager and role not in academy_results.MANAGERS:
            raise HTTPException(403, "Bu işlemi yalnızca yetkili İK yöneticisi yapabilir.")
        return company, user, role

    monkeypatch.setattr(academy_assignments, "_actor", actor)
    monkeypatch.setattr(academy_results, "_hr", hr)
    app = FastAPI()
    for module in (academy_assignments, academy_audio, academy_video, academy_results):
        app.include_router(module.router)
    client = TestClient(app)
    return client


def assign(client, company=1001, modules=("ernasa", "kurulus", "demo"), video=True, name=NAME):
    response = client.post("/api/egitim/ik/atama", json={
        "recipient": name, "email": "", "program_id": "ernasa_v9", "module_ids": list(modules),
        "days": 14, "video_allowed": video}, headers={**ORIGIN, "X-Company": str(company)})
    assert response.status_code == 201, response.text
    token = response.json()["link"].rsplit("/", 1)[1]
    from hashlib import sha256
    return token, sha256(token.encode()).hexdigest()


def right(module, index):
    return academy_results.curriculum()["lessons"][module]["questions"][index]["right"]


def attempt(client, token, module, index, selected, event_id=None, response_ms=4200):
    return client.post(f"/api/egitim/{token}/v9/deneme", headers=ORIGIN, json={"attempts": [{
        "client_event_id": event_id or uuid4().hex, "module_id": module, "question_index": index,
        "selected_index": selected, "response_ms": response_ms, "client_answered_at": "2026-12-02T10:00:00Z"}]})


def event(client, token, activity_id, kind="saved", text=None, payload=None):
    return client.post(f"/api/egitim/{token}/v9/faaliyet", headers=ORIGIN, json={"events": [{
        "client_event_id": uuid4().hex, "activity_id": activity_id, "event": kind, "content_text": text,
        "payload": payload}]})


def complete_lesson(client, token, module):
    for index, question in enumerate(academy_results.lesson_questions(module)):
        assert attempt(client, token, module, index, question["right"]).status_code == 200
    assert event(client, token, "practice:" + module, "completed",
                 "Müşterinin ihtiyacını dinler, karar desteğini ve insan kararını açıklarım.").status_code == 200


def report(client, ref, company=1001):
    return client.get(f"/api/egitim/ik/sonuc/{ref}", headers={"X-Company": str(company)})


# 1 ---------------------------------------------------------------------------------------------
def test_wrong_then_right_answers_keep_every_attempt(academy):
    client = academy
    token, ref = assign(client)
    correct = right("ernasa", 0)
    wrong = (correct + 1) % len(academy_results.lesson_questions("ernasa")[0]["answers"])
    first = uuid4().hex
    assert attempt(client, token, "ernasa", 0, wrong, first, 3100).json()["saved"] == 1
    assert attempt(client, token, "ernasa", 0, wrong, first).json()["saved"] == 0  # yeniden gönderim mükerrer değil
    assert attempt(client, token, "ernasa", 0, correct, response_ms=1800).json()["saved"] == 1
    assert attempt(client, token, "ernasa", 1, right("ernasa", 1)).json()["saved"] == 1
    data = report(client, ref).json()
    q = next(x for x in data["questions"] if x["module_id"] == "ernasa" and x["question_index"] == 0)
    lesson = academy_results.curriculum()["lessons"]["ernasa"]["questions"][0]
    assert q["question_text"] == lesson["prompt"] and q["options"] == lesson["answers"]
    assert q["correct_text"] == lesson["answers"][correct]
    assert [a["is_correct"] for a in q["attempts"]] == [False, True]
    assert q["attempts"][0]["selected_text"] == lesson["answers"][wrong]
    assert q["attempts"][0]["response_ms"] == 3100 and q["attempts"][0]["answered_at"]
    assert (q["first_correct"], q["last_correct"], q["attempt_count"]) == (False, True, 2)
    general = data["general"]
    assert general["first_attempt_rate"] == 50.0 and general["final_rate"] == 100.0
    # İstemci soru metni veya doğru cevap gönderemez; geçersiz soru/ders reddedilir
    bad = client.post(f"/api/egitim/{token}/v9/deneme", headers=ORIGIN, json={"attempts": [{
        "client_event_id": uuid4().hex, "module_id": "ernasa", "question_index": 0, "selected_index": 0,
        "question_text": "sahte"}]})
    assert bad.status_code == 422
    assert attempt(client, token, "crm", 0, 0).status_code == 403  # atanmamış ders
    assert client.post(f"/api/egitim/{token}/v9/deneme", json={"attempts": [{
        "client_event_id": uuid4().hex, "module_id": "ernasa", "question_index": 0, "selected_index": 0}]}).status_code == 403
    with closing(database.get_connection()) as db:
        c = db.cursor()
        c.execute("SELECT COUNT(*) AS n FROM ernasa_training_answer_attempts")
        assert c.fetchone()["n"] == 3


# 2 ---------------------------------------------------------------------------------------------
def test_progress_survives_refresh_and_old_clients(academy):
    client = academy
    token, _ = assign(client)
    url = f"/api/egitim/{token}/v9/ilerleme"
    saved = client.post(url, json={"done": {"ernasa": True}, "answers": {"ernasa": {"0": 1}},
                                   "notes": {"ernasa": "Uygulama yanıtım"}, "wrong": {"ernasa": 2},
                                   "labs": {"ik": 4, "customer": True, "approval": "pending"}, "role_replies": 3})
    assert saved.status_code == 200, saved.text
    old_client = client.post(url, json={"done": {"kurulus": True}, "answers": {"kurulus": {"0": 1}}})
    assert old_client.status_code == 200
    state = client.get(url).json()
    assert state["done"] == {"ernasa": True, "kurulus": True}  # eski istemci tamamlanan dersi silemez
    assert state["answers"] == {"ernasa": {"0": 1}, "kurulus": {"0": 1}}
    assert state["notes"] == {"ernasa": "Uygulama yanıtım"} and state["labs"]["ik"] == 4 and state["role_replies"] == 3
    assert client.post(url, json={"labs": {"hack": 1}}).status_code == 422
    html = client.get("/egitim/" + token).text
    assert "v9ProgressPayload()" in html and "v9MergeState(saved)" in html and "v9Finalize" in html
    assert "const LESSONS=" in html and html.count('"phase"') >= 53  # 53 ders içeriği korunur
    assert "Bu yanıt doğru değil." in html  # yanlış cevap sonrası yeniden deneme davranışı korunur


# 3-6 -------------------------------------------------------------------------------------------
def test_written_audio_video_presentations_reach_hr(academy):
    client = academy
    token, ref = assign(client)
    text = "ERNASA İK, İK müdürünün aday takibini düzenler; yapay zekâ karar desteği verir, kararı insan verir. " * 3
    assert event(client, token, "written_presentation", "submitted", text).status_code == 200
    assert event(client, token, "audio_presentation", "submitted").status_code == 422  # yalnızca dosya yüklemesiyle
    audio = client.post(f"/api/egitim/{token}/ses", headers=ORIGIN, files={"audio": ("a.webm", WEBM, "audio/webm")},
                        data={"module_id": "demo", "consent": "yes", "scenario_id": "tanitim", "duration_seconds": "94.5"})
    assert audio.status_code == 201, audio.text
    assert audio.json()["verified"] and audio.json()["duration_seconds"] == 94.5
    video = client.post(f"/api/egitim/{token}/video", headers=ORIGIN, files={"video": ("v.webm", WEBM, "video/webm")},
                        data={"module_id": "demo", "consent": "yes", "scenario_id": "tanitim", "duration_seconds": "120"})
    assert video.status_code == 201, video.text
    no_consent = client.post(f"/api/egitim/{token}/ses", headers=ORIGIN, files={"audio": ("a.webm", WEBM, "audio/webm")},
                             data={"module_id": "demo", "consent": "no"})
    assert no_consent.status_code == 422
    data = report(client, ref).json()
    acts = {a["id"]: a for a in data["activities"]}
    assert acts["written_presentation"]["text"] == text.strip() and acts["written_presentation"]["status"] == "submitted"
    for activity_id, duration in (("audio_presentation", 94.5), ("video_presentation", 120.0)):
        media = acts[activity_id]["media"]
        assert acts[activity_id]["status"] == "submitted" and media["duration_seconds"] == duration
        played = client.get(media["play_url"], headers={"X-Company": "1001"})
        assert played.status_code == 200 and played.content == WEBM and played.headers["content-disposition"] == "inline"
        downloaded = client.get(media["download_url"], headers={"X-Company": "1001"})
        assert downloaded.status_code == 200 and downloaded.headers["content-disposition"].startswith("attachment")
    # Yeni kayıt öncekinin yerine geçer; önceki kayıt meta geçmişinde 'değiştirildi' olarak kalır
    again = client.post(f"/api/egitim/{token}/ses", headers=ORIGIN, files={"audio": ("a.webm", WEBM + b"1", "audio/webm")},
                        data={"module_id": "demo", "consent": "yes", "duration_seconds": "61"})
    assert again.status_code == 201
    data = report(client, ref).json()
    assert len(data["replaced_recordings"]) == 1 and data["replaced_recordings"][0]["duration_seconds"] == 94.5


def test_unrecorded_presentations_are_never_completed(academy):
    client = academy
    token, ref = assign(client, video=False)
    complete_lesson(client, token, "ernasa")
    assert event(client, token, "audio_presentation", "recording_started").status_code == 200
    assert event(client, token, "video_presentation", "recording_started").status_code == 403  # video kapalı
    data = report(client, ref).json()
    acts = {a["id"]: a for a in data["activities"]}
    assert acts["audio_presentation"]["status"] == "started" and "media" in acts["audio_presentation"]
    assert acts["audio_presentation"]["media"] is None
    assert acts["written_presentation"]["status"] == "not_started"
    assert acts["video_presentation"]["status"] == "not_applicable"
    result = client.post(f"/api/egitim/{token}/v9/sonuclandir", headers=ORIGIN, json={"unsent_recordings": ["ses"]}).json()
    # Yazılı, sesli veya görüntülü sunumdan biri yeterlidir; hiçbiri gönderilmediği için tek eksik kalem görünür.
    assert "Final sunumu (yazılı, sesli veya görüntülü — biri yeterli)" in result["summary"]["missing"]
    assert "Genel yeterlilik sınavı" in result["summary"]["missing"]
    assert "Sesli sunum" not in result["summary"]["completed"]
    data = report(client, ref).json()
    acts = {a["id"]: a for a in data["activities"]}
    assert acts["audio_presentation"]["status"] == "abandoned"  # yarım bırakıldı, tamamlandı değil
    assert data["result"]["snapshot"]["unsent_recordings"] == ["ses"]
    lesson = {l["module_id"]: l for l in data["lessons"]}
    assert lesson["ernasa"]["verified_complete"] and not lesson["kurulus"]["verified_complete"]
    assert data["general"]["verified_lessons"] == 1 and data["general"]["progress_percent"] == 33


# 7, 8 ------------------------------------------------------------------------------------------
def test_finalize_creates_single_report_notifies_hr_and_pdf(academy):
    client = academy
    token, ref = assign(client)
    for module in ("ernasa", "kurulus", "demo"):
        complete_lesson(client, token, module)
    event(client, token, "written_presentation", "submitted", "Yazılı sunum: İK müdürünün ihtiyacını dinlerim. " * 5)
    client.post(f"/api/egitim/{token}/ses", headers=ORIGIN, files={"audio": ("a.webm", WEBM, "audio/webm")},
                data={"module_id": "demo", "consent": "yes", "duration_seconds": "75"})
    client.post(f"/api/egitim/{token}/v9/nabiz", headers=ORIGIN, json={"seconds": 60})
    assert report(client, ref).json()["result"] is None
    first = client.post(f"/api/egitim/{token}/v9/sonuclandir", headers=ORIGIN, json={})
    assert first.status_code == 200 and not first.json()["replayed"]
    second = client.post(f"/api/egitim/{token}/v9/sonuclandir", headers=ORIGIN, json={})
    assert second.json()["replayed"] and second.json()["report_no"] == first.json()["report_no"]
    with closing(database.get_connection()) as db:
        c = db.cursor()
        c.execute("SELECT COUNT(*) AS n FROM ernasa_training_results")
        assert c.fetchone()["n"] == 1
    notices = client.get("/api/egitim/ik/sonuc-bildirimleri", headers={"X-Company": "1001"}).json()
    assert notices["count"] == 1 and notices["items"][0]["report_no"] == first.json()["report_no"]
    tracking = client.get("/api/egitim/ik/takip", headers={"X-Company": "1001"}).json()["participants"][0]
    assert tracking["ref"] == ref and tracking["result"]["new"] and tracking["result"]["status"] == "finalized"
    data = report(client, ref).json()  # rapor açıldı → bildirim okundu
    assert data["general"]["verified_lessons"] == 3 and data["result"]["ai_status"] == "pending"
    assert client.get("/api/egitim/ik/sonuc-bildirimleri", headers={"X-Company": "1001"}).json()["count"] == 0
    pdf = client.get(f"/api/egitim/ik/sonuc/{ref}/pdf", headers={"X-Company": "1001"})
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF")
    with pymupdf.open(stream=pdf.content, filetype="pdf") as doc:
        text = "\n".join(page.get_text() for page in doc)
    images = pdf.content.count(b"/Subtype /Image")
    for expected in ("Eğitim Sonuç Raporu", NAME, first.json()["report_no"], "İlk deneme başarı oranı",
                     "Ders bazlı başarı tablosu", "Soru ve cevap geçmişi", "Sunum ve uygulama durumları",
                     "Yapay zekâ değerlendirmesi", "İK uzmanı değerlendirmesi", "Rapor oluşturma tarihi",
                     "Şükrü", "/api/egitim/ik/kayitlar/ses/"):
        assert expected in text or expected in text.replace("\n", ""), expected
    assert images >= 1  # ERNASA logosu
    assert any(r["action"] == "pdf" for r in report(client, ref).json()["reviews"])
    page = client.get(f"/egitim-sonuc/{ref}", headers={"X-Company": "1001"})
    assert page.status_code == 200 and "Eğitim Sonuç Raporu" in page.text


# 9 ---------------------------------------------------------------------------------------------
def test_other_company_cannot_reach_records(academy):
    client = academy
    token, ref = assign(client, company=1001)
    client.post(f"/api/egitim/{token}/ses", headers=ORIGIN, files={"audio": ("a.webm", WEBM, "audio/webm")},
                data={"module_id": "demo", "consent": "yes"})
    client.post(f"/api/egitim/{token}/v9/sonuclandir", headers=ORIGIN, json={})
    media = report(client, ref).json()["activities"]
    play = next(a for a in media if a["id"] == "audio_presentation")["media"]["play_url"]
    other = {"X-Company": "2002"}
    assert report(client, ref, 2002).status_code == 404
    assert client.get(f"/api/egitim/ik/sonuc/{ref}/pdf", headers=other).status_code == 404
    assert client.get(play, headers=other).status_code == 404
    assert client.get(f"/egitim-sonuc/{ref}", headers=other).status_code == 404
    assert client.post(f"/api/egitim/ik/sonuc/{ref}/karar", headers={**ORIGIN, **other},
                       json={"action": "approve"}).status_code == 404
    assert client.post(f"/api/egitim/ik/sonuc/{ref}/verileri-sil", headers={**ORIGIN, **other},
                       json={"confirm": "SİL"}).status_code == 404
    assert client.get("/api/egitim/ik/sonuc-bildirimleri", headers=other).json()["count"] == 0
    assert client.get("/api/egitim/ik/takip", headers=other).json()["participants"] == []
    assert client.get("/api/egitim/ik/sonuc/" + "0" * 64, headers={"X-Company": "1001"}).status_code == 404
    assert client.get(f"/api/egitim/{'x' * 43}/v9/durum").status_code in (404, 410)


# 10 --------------------------------------------------------------------------------------------
def test_records_survive_restart_and_live_in_database(academy, tmp_path):
    client = academy
    token, ref = assign(client)
    complete_lesson(client, token, "ernasa")
    client.post(f"/api/egitim/{token}/ses", headers=ORIGIN, files={"audio": ("a.webm", WEBM, "audio/webm")},
                data={"module_id": "demo", "consent": "yes", "duration_seconds": "30"})
    before = report(client, ref).json()
    # "Yeniden başlatma": önbellekler boşalır, şema yeniden başlatılır (yalnız ek DDL; veri silinmez)
    academy_results.curriculum.cache_clear()
    ernasa_training.initialize_schema()
    academy_assignments.initialize_schema()
    academy_audio.initialize_schema()
    academy_video.initialize_schema()
    academy_results.initialize_schema()
    after = report(client, ref).json()
    assert after["questions"] == before["questions"] and after["lessons"] == before["lessons"]
    media = next(a for a in after["activities"] if a["id"] == "audio_presentation")["media"]
    assert client.get(media["play_url"], headers={"X-Company": "1001"}).content == WEBM
    with closing(database.get_connection()) as db:  # kayıt veritabanında (Render geçici diski değil)
        c = db.cursor()
        c.execute("SELECT byte_size FROM ernasa_training_audio WHERE id=?", (media["id"],))
        assert c.fetchone()["byte_size"] == len(WEBM)
    assert not [p for p in tmp_path.rglob("*") if p.suffix in (".webm", ".mp4", ".ogg")]


# 11 --------------------------------------------------------------------------------------------
class FakeAI:
    def __init__(self, configured=True, answer=None, error=None):
        self.configured, self.answer, self.error, self.prompts, self.transcribed = configured, answer, error, [], []

    def ai_configured(self):
        return self.configured

    def evaluate_training(self, prompt):
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return self.answer

    def transcribe_recording(self, data, media_type, filename):
        self.transcribed.append((len(data), media_type))
        return "ERNASA İK aday takibini düzenler ve nihai kararı insan verir."


def test_ai_outage_keeps_data_and_retries_then_validates_evidence(academy):
    client = academy
    token, ref = assign(client)
    complete_lesson(client, token, "ernasa")
    answer = "Müşterinin ihtiyacını dinler, karar desteğini ve insan kararını açıklarım."
    client.post(f"/api/egitim/{token}/ses", headers=ORIGIN, files={"audio": ("a.webm", WEBM, "audio/webm")},
                data={"module_id": "demo", "consent": "yes", "duration_seconds": "40"})
    client.post(f"/api/egitim/{token}/v9/sonuclandir", headers=ORIGIN, json={})
    before = report(client, ref).json()["questions"]
    # 1) AI yapılandırılmamış → beklemede, veri korunur
    assert academy_results.process_one(FakeAI(configured=False))
    result = report(client, ref).json()["result"]
    assert result["ai_status"] == "unavailable" and "korunuyor" in result["ai_error"]
    assert report(client, ref).json()["questions"] == before
    # 2) AI hata veriyor → güvenli yeniden deneme planlanır
    with closing(database.get_connection()) as db:
        db.cursor().execute("UPDATE ernasa_training_results SET ai_next_at=NULL")
        db.commit()
    failing = FakeAI(error=TimeoutError("timeout"))
    assert academy_results.process_one(failing)
    assert failing.transcribed == [(len(WEBM), "audio/webm")]  # döküm alındı ve saklandı; değerlendirme yeniden denenecek
    result = report(client, ref).json()["result"]
    assert result["ai_status"] == "failed" and result["ai_attempts"] == 1
    assert not academy_results.process_one(FakeAI())  # zamanı gelmeden tekrar alınmaz
    # 3) AI çalışıyor: kanıtı olmayan ve yasaklı çıkarım içeren ifadeler ayıklanır
    with closing(database.get_connection()) as db:
        db.cursor().execute("UPDATE ernasa_training_results SET ai_next_at=NULL")
        db.commit()
    model = json.dumps({
        "areas": {
            "iletisim": {"score": 78, "comment": "Müşteri ihtiyacını dinlemeyi vurguluyor.",
                         "evidence": [{"source": "P:ernasa", "quote": "Müşterinin ihtiyacını dinler"}]},
            "konu_hakimiyeti": {"score": 95, "comment": "Uydurma kanıt", "evidence": [{"source": "P:ernasa", "quote": "hiç söylenmemiş bir cümle"}]},
            "problem_cozme": {"score": 60, "comment": "Ses tonundan özgüvenli olduğu anlaşılıyor.",
                              "evidence": [{"source": "P:ernasa", "quote": "insan kararını açıklarım"}]},
            "sunum_butunlugu": {"score": 70, "comment": "Dökümde karar desteği anlatılıyor.",
                                "evidence": [{"source": "T:ses", "quote": "nihai kararı insan verir"}]},
        },
        "strengths": [{"text": "İnsan kararı ilkesini açıklıyor.", "evidence": [{"source": "P:ernasa", "quote": "insan kararını açıklarım"}]},
                      {"text": "Yüz ifadesi güven veriyor.", "evidence": [{"source": "P:ernasa", "quote": "insan kararını açıklarım"}]}],
        "development_areas": [{"text": "Fiyat itirazı", "evidence": []}],
        "recommended_trainings": [{"module_id": "muzakere", "reason": "İtiraz karşılama örneği yok.",
                                   "evidence": [{"source": "S1", "quote": "Ders sonu testleri"}]},
                                  {"module_id": "uydurma", "reason": "x", "evidence": [{"source": "S1", "quote": "Ders sonu testleri"}]}],
        "summary": "Kanıtlara göre temel ürün anlatımı mevcut; itiraz karşılama kanıtı yok.",
    }, ensure_ascii=False)
    ai = FakeAI(answer="```json\n" + model + "\n```")
    assert academy_results.process_one(ai)
    data = report(client, ref).json()
    evaluation = data["ai"]
    assert data["result"]["ai_status"] == "done"
    assert evaluation["areas"]["iletisim"]["score"] == 78
    assert evaluation["areas"]["konu_hakimiyeti"]["score"] is None  # kanıt kaynakta yok
    assert evaluation["areas"]["problem_cozme"]["score"] is None    # ses tonundan çıkarım yasak
    assert evaluation["areas"]["itiraz_karsilama"]["comment"].startswith("Kanıt yetersiz")
    assert evaluation["areas"]["sunum_butunlugu"]["score"] == 70     # konuşma dökümüne dayalı
    assert [s["text"] for s in evaluation["strengths"]] == ["İnsan kararı ilkesini açıklıyor."]
    assert evaluation["development_areas"] == []
    assert [r["module_id"] for r in evaluation["recommended_trainings"]] == ["muzakere"]
    assert evaluation["dropped"] >= 5
    assert ai.transcribed == []  # tamamlanmış döküm tekrar istenmez
    prompt = ai.prompts[0]
    assert "Müşterinin ihtiyacını dinler" in prompt and "Yüz görünümü, ses tonu, mimik" in prompt
    assert "işe alım veya ret kararı verme" in prompt
    media = next(a for a in data["activities"] if a["id"] == "audio_presentation")["media"]
    assert media["transcript"].startswith("ERNASA İK") and media["transcript_status"] == "done"
    assert next(a for a in data["activities"] if a["id"] == "audio_presentation")["status"] == "reviewed"
    assert answer in json.dumps(data["lessons"], ensure_ascii=False)


# HR kararları ve KVKK --------------------------------------------------------------------------
def test_hr_decisions_reopen_extra_training_and_erasure(academy):
    client = academy
    token, ref = assign(client)
    complete_lesson(client, token, "ernasa")
    staff = {**ORIGIN, "X-Company": "1001", "X-Role": "hr_staff"}
    manager = {**ORIGIN, "X-Company": "1001"}
    assert client.post(f"/api/egitim/ik/sonuc/{ref}/karar", headers=manager, json={"action": "approve"}).status_code == 409
    first = client.post(f"/api/egitim/{token}/v9/sonuclandir", headers=ORIGIN, json={}).json()
    assert client.post(f"/api/egitim/ik/sonuc/{ref}/karar", headers=staff, json={"action": "approve"}).status_code == 403
    assert client.post(f"/api/egitim/ik/sonuc/{ref}/karar", headers=staff,
                       json={"action": "note", "note": "Sunum pratiği gerekli."}).status_code == 200
    retrain = client.post(f"/api/egitim/ik/sonuc/{ref}/karar", headers=manager,
                          json={"action": "retrain", "module_ids": ["kurulus"], "days": 7})
    assert retrain.status_code == 200, retrain.text
    second = client.post(f"/api/egitim/{token}/v9/sonuclandir", headers=ORIGIN, json={}).json()
    assert not second["replayed"] and second["version"] == 2 and second["report_no"] == first["report_no"] + "-V2"
    repeat = client.post(f"/api/egitim/ik/sonuc/{ref}/karar", headers=manager,
                         json={"action": "repeat_presentation", "presentation": "audio_presentation"})
    assert repeat.status_code == 200
    client.post(f"/api/egitim/{token}/v9/sonuclandir", headers=ORIGIN, json={})
    extra = client.post(f"/api/egitim/ik/sonuc/{ref}/karar", headers=manager,
                        json={"action": "extra_training", "module_ids": ["muzakere"], "note": "İtiraz eğitimi"})
    assert extra.status_code == 200 and "/egitim/" in extra.json()["link"]
    assert set(extra.json()["payload"]["module_ids"]) == {"muzakere", "demo"}
    approve = client.post(f"/api/egitim/ik/sonuc/{ref}/karar", headers=manager, json={"action": "approve", "note": "Uygun"})
    assert approve.status_code == 200
    data = report(client, ref).json()
    assert [r["action"] for r in data["reviews"]] == ["note", "retrain", "repeat_presentation", "extra_training", "approve"]
    # deneme geçmişi yeniden eğitimde korunur
    assert any(q["attempt_count"] for q in data["questions"])
    # KVKK silme: yalnızca yönetici, onay metniyle
    assert client.post(f"/api/egitim/ik/sonuc/{ref}/verileri-sil", headers=manager, json={"confirm": "evet"}).status_code == 422
    erased = client.post(f"/api/egitim/ik/sonuc/{ref}/verileri-sil", headers=manager, json={"confirm": "SİL"})
    assert erased.status_code == 200 and erased.json()["rows"]["ernasa_training_answer_attempts"] > 0
    data = report(client, ref).json()
    assert not any(q["attempt_count"] for q in data["questions"]) and data["result"] is None
    assert client.get(f"/api/egitim/{token}/v9/durum").status_code == 410  # bağlantı kapatıldı


def test_legacy_progress_is_reported_without_inventing_history(academy):
    client = academy
    token, ref = assign(client)
    client.post(f"/api/egitim/{token}/v9/ilerleme", json={"done": {"ernasa": True, "kurulus": True, "demo": True},
                                                          "answers": {"ernasa": {"0": 1, "1": 1}}})
    data = report(client, ref).json()
    general = data["general"]
    assert general["history_available"] is False and general["legacy_lessons_without_history"] == 3
    assert general["verified_lessons"] == 0 and general["first_attempt_rate"] is None and general["final_rate"] is None
    assert all(q["attempt_count"] == 0 for q in data["questions"])
    pdf = client.get(f"/api/egitim/ik/sonuc/{ref}/pdf", headers={"X-Company": "1001"})
    with pymupdf.open(stream=pdf.content, filetype="pdf") as doc:
        text = "\n".join(page.get_text() for page in doc)
    assert "geçmişi mevcut değil" in text


def test_heartbeat_quota_and_limits(academy, monkeypatch):
    client = academy
    token, ref = assign(client)
    assert client.post(f"/api/egitim/{token}/v9/nabiz", headers=ORIGIN, json={"seconds": 600}).json()["credited_seconds"] == 90
    assert client.post(f"/api/egitim/{token}/v9/nabiz", headers=ORIGIN, json={"seconds": 60}).json()["credited_seconds"] <= 2
    assert report(client, ref).json()["general"]["active_seconds"] >= 90
    monkeypatch.setattr(academy_audio, "MEDIA_QUOTA_BYTES", 100)
    full = client.post(f"/api/egitim/{token}/ses", headers=ORIGIN, files={"audio": ("a.webm", WEBM, "audio/webm")},
                       data={"module_id": "demo", "consent": "yes"})
    assert full.status_code == 507
    big = client.post(f"/api/egitim/{token}/v9/faaliyet", headers=ORIGIN, json={"events": [{
        "client_event_id": uuid4().hex, "activity_id": "written_presentation", "event": "saved", "content_text": "x" * 9000}]})
    assert big.status_code == 422
    assert event(client, token, "roleplay:9:9", "saved", "yanıt").status_code == 422
    ok = event(client, token, "roleplay:0:1", "saved", "Önce süreçteki zaman kaybını anlamak isterim, sonra demo öneririm.")
    assert ok.status_code == 200
    role = report(client, ref).json()["roleplay"][0]
    assert role["question"] == academy_results.role_question(0, 1)


def test_retention_hides_and_purges_recordings_after_30_days(academy):
    client = academy
    token, ref = assign(client)
    client.post(f"/api/egitim/{token}/ses", headers=ORIGIN, files={"audio": ("a.webm", WEBM, "audio/webm")},
                data={"module_id": "demo", "consent": "yes", "duration_seconds": "20"})
    media = next(a for a in report(client, ref).json()["activities"] if a["id"] == "audio_presentation")["media"]
    from datetime import datetime, timedelta, timezone
    old = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
    with closing(database.get_connection()) as db:
        db.cursor().execute("UPDATE ernasa_training_audio SET submitted_at=?", (old,))
        db.commit()
    assert next(a for a in report(client, ref).json()["activities"] if a["id"] == "audio_presentation")["media"] is None
    assert client.get(media["play_url"], headers={"X-Company": "1001"}).status_code == 404
    academy_audio.initialize_schema()  # açılıştaki saklama temizliği
    with closing(database.get_connection()) as db:
        c = db.cursor()
        c.execute("SELECT COUNT(*) AS n FROM ernasa_training_audio")
        assert c.fetchone()["n"] == 0
