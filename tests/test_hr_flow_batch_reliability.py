"""Toplu ATS değerlendirmesi, eşzamanlı AI mülakatları ve mülakat bağlantısı yenileme (30.11.2026).

Gerçek backend/main, ATS, kuyruk işçileri ve PostgreSQL/SQLite şeması çalışır. Dış servisler
(OpenAI, e-posta sağlayıcısı, OCR) sentetik ve hata enjekte edilebilir yanıtlarla değiştirilir.
Gerçek aday verisi, gerçek e-posta veya üretim veritabanı kullanılmaz.
"""
import ast
import json
import pathlib
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import ats
import ats_matching
import ats_workflow
import hr_flow_automation as auto
import hr_flow_booking
import hr_flow_decisions
import hr_flow_screening
from services import invite_email
from tests.test_ats_public_cv import intake  # noqa: F401
from tests.test_hr_flow_automation import (_all, _complete_interview, _exec, _invitation_token, _one,  # noqa: F401
                                           automated)
from tests.test_hr_flow_decision_center import flow  # noqa: F401

pytestmark = pytest.mark.parametrize("intake", ["sqlite", "postgres"], indirect=True)
PAST = datetime(2000, 1, 1, tzinfo=timezone.utc).isoformat()


@pytest.fixture(autouse=True)
def _bulk_applications_allowed(monkeypatch):
    """Toplu senaryo: herkese açık başvuru hız sınırı (IP başına 8/saat) bu testin konusu değildir."""
    import ats_public_cv
    monkeypatch.setattr(ats_public_cv, "MAX_PER_VISITOR_HOUR", 10_000)
    monkeypatch.setattr(ats_public_cv, "MAX_PER_TENANT_HOUR", 10_000)


def _fast_forward():
    """Bekleyen yeniden deneme zamanlarını geçmişe çeker (zamanı ileri sarma)."""
    _exec("UPDATE flow_screening_jobs SET available_at=?", (PAST,))
    _exec("UPDATE flow_booking_jobs SET updated_at=? WHERE status IN ('pending_email','booked')", (PAST,))


def _drain(a, rounds=12):
    for _ in range(rounds):
        a["screen"]()
        a["book"]()
        _fast_forward()
        if not _all("SELECT document_id FROM flow_screening_jobs") and not _all(
                "SELECT application_id FROM flow_booking_jobs WHERE status IN ('pending_email','booked')"):
            break


# ---------------------------------------------------------------- 1 · toplu ATS (5/10/25/50) + hata enjeksiyonu
@pytest.mark.parametrize("size", [5, 10, 25, 50])
def test_batch_screening_each_candidate_completes_independently(automated, monkeypatch, size):
    a = automated
    emails = [f"toplu{size}.{n}@example.test" for n in range(size)]
    apps = [a["apply"](f"Toplu Aday {n}", email) for n, email in enumerate(emails)]
    # Geçici hatalar: her 3. aday ilk denemede OCR/servis 503, her 4. aday ilk 2 denemede bellek hatası.
    original, calls = ats_matching.evidence_match, {}

    def flaky(root, actor, app_id, document_id, override_text=None):
        calls[document_id] = calls.get(document_id, 0) + 1
        index = apps.index(app_id)
        if index % 3 == 0 and calls[document_id] == 1:
            raise HTTPException(503, "OCR servisi meşgul")
        if index % 4 == 1 and calls[document_id] <= 2:
            raise MemoryError()
        return original(root, actor, app_id, document_id, override_text)

    monkeypatch.setattr(ats_matching, "evidence_match", flaky)
    # E-posta sağlayıcısı: her 5. adayın ilk gönderiminde 429 (ileti sağlayıcıya ulaşmadı → güvenli tekrar)
    sends = {}
    base_send = a["availability"]

    def send_availability(candidate, url, **kwargs):
        sends[candidate["email"]] = sends.get(candidate["email"], 0) + 1
        if emails.index(candidate["email"]) % 5 == 2 and sends[candidate["email"]] == 1:
            raise invite_email.EmailDeliveryError("Brevo HTTP 429", retryable=True)
        base_send.append((candidate["email"], url))
        a["outgoing"].append(("availability", candidate["email"], url))
        return "synthetic-" + candidate["email"]

    a["book"].__globals__  # noqa: B018 (fixture yardımcı fonksiyonu korunur)
    monkeypatch.setattr(invite_email, "send_availability", send_availability)
    import hr_flow_booking as booking

    def book():
        while booking.process_one(a["main"].start_booked_flow, send_availability):
            pass

    a["book"] = book
    _drain(a)
    results = {r["application_id"]: r for r in _all("SELECT application_id,analysis_state,match_score,details_json "
                                                      "FROM flow_screening_results")}
    assert set(apps) <= set(results)  # her aday için sonuç var
    for app_id in apps:
        assert results[app_id]["analysis_state"] == "analyzed" and results[app_id]["match_score"] is not None
    assert all(n <= 3 for n in calls.values())  # sınırlı yeniden deneme
    delivered = [email for email, _ in base_send if email in emails]
    assert sorted(delivered) == sorted(emails)  # herkes TAM BİR uygunluk e-postası aldı (mükerrer yok)
    statuses = {r["status"] for r in _all("SELECT status FROM flow_booking_jobs")}
    assert statuses == {"waiting"}
    assert _all("SELECT * FROM flow_screening_jobs") == []
    assert _all("SELECT * FROM flow_automation_reviews") == []  # geçici hata adayı incelemeye düşürmedi


def test_persistent_failure_ends_in_review_without_rejection(automated, monkeypatch):
    a = automated
    app_id = a["apply"]("Kalıcı Hata", "kalici.hata@example.test")
    monkeypatch.setattr(ats_matching, "evidence_match",
                        lambda *args, **kwargs: (_ for _ in ()).throw(HTTPException(503, "servis yok")))
    _drain(a, rounds=8)
    row = _one("SELECT analysis_state,details_json FROM flow_screening_results WHERE application_id=?", (app_id,))
    details = json.loads(row["details_json"])
    assert row["analysis_state"] == "review_required" and details["final"] and details["attempts"] == 5
    assert "otomatik reddedilmedi" in details["reason"]
    assert _one("SELECT closure FROM ats_applications WHERE id=?", (app_id,))["closure"] is None
    assert (app_id, "cv_unreadable") in {(r["application_id"], r["reason_code"])
                                         for r in _all("SELECT * FROM flow_automation_reviews")}
    assert _all("SELECT * FROM flow_screening_jobs") == []
    hr_flow_screening.reconcile()
    assert _all("SELECT * FROM flow_screening_jobs") == []  # nihai sonuç sonsuz döngüye girmez


def test_batch_endpoint_isolates_candidates_and_shares_queue_with_worker(automated, monkeypatch):
    a = automated
    main, actor = a["main"], a["actor"]
    apps = [a["apply"](f"Eşzamanlı {n}", f"eszaman.{n}@example.test") for n in range(10)]
    original, calls, lock = ats_matching.evidence_match, {}, threading.Lock()

    def counted(root, act, app_id, document_id, override_text=None):
        with lock:
            calls[document_id] = calls.get(document_id, 0) + 1
        if apps.index(app_id) == 4:
            raise HTTPException(503, "geçici")
        return original(root, act, app_id, document_id, override_text)

    monkeypatch.setattr(ats_matching, "evidence_match", counted)
    with ThreadPoolExecutor(max_workers=3) as pool:  # toplu istek + iki arka plan işçisi aynı anda
        batch = pool.submit(hr_flow_screening.screen_position, actor, a["position"], main.UPLOAD_DIRECTORY)
        workers = [pool.submit(lambda: [hr_flow_screening.process_one(main.UPLOAD_DIRECTORY) for _ in range(15)])
                   for _ in range(2)]
        result = batch.result()
        for w in workers:
            w.result()
    states = {c["application_id"]: c["analysis_state"] for c in result["candidates"]}
    assert set(states) == set(apps)  # bir adayın hatası partiyi durdurmadı
    assert all(count <= 2 for count in calls.values())  # kiralama: aynı belge eşzamanlı çift işlenmez
    monkeypatch.setattr(ats_matching, "evidence_match", original)
    _drain(a)
    assert {r["analysis_state"] for r in _all("SELECT analysis_state FROM flow_screening_results")} == {"analyzed"}


def test_concurrent_document_restore_is_atomic(automated):
    a = automated
    main, actor = a["main"], a["actor"]
    app_id = a["apply"]("Arşiv Yarışı", "arsiv.yarisi@example.test")
    doc = _one("SELECT id,size_bytes FROM ats_documents WHERE application_id=?", (app_id,))
    digest = _one("SELECT digest FROM ats_document_digests WHERE document_id=?", (doc["id"],))["digest"]
    for path in pathlib.Path(main.UPLOAD_DIRECTORY).rglob(doc["id"] + "*"):
        path.unlink()  # Render yeniden başlatması: disk boş, CV yalnız veritabanı arşivinde

    def read():
        path, _, _ = ats.get_document(main.UPLOAD_DIRECTORY, actor, app_id, doc["id"])
        data = path.read_bytes()
        import hashlib
        return len(data) == doc["size_bytes"] and hashlib.sha256(data).hexdigest() == digest

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(pool.map(lambda _: read(), range(32)))
    assert not list(pathlib.Path(main.UPLOAD_DIRECTORY).rglob("*.part"))


# ---------------------------------------------------------------- 2 · yarım kalan süreçler ve mükerrer koruma
def test_reconcile_repairs_legacy_technical_failures_once(automated, monkeypatch):
    a = automated
    app_id = a["apply"]("Eski Hata", "eski.hata@example.test")
    original = ats_matching.evidence_match
    monkeypatch.setattr(ats_matching, "evidence_match",
                        lambda *args, **kwargs: (_ for _ in ()).throw(HTTPException(404, "yok")))
    a["screen"]()  # kalıcı hata (404) nihai yazılır
    row = _one("SELECT details_json FROM flow_screening_results WHERE application_id=?", (app_id,))
    legacy = json.loads(row["details_json"])
    legacy.pop("final")  # eski sürümün yazdığı (final işaretsiz) geçici-hata kaydını taklit et
    legacy.pop("text_extraction_status")
    _exec("UPDATE flow_screening_results SET details_json=? WHERE application_id=?", (json.dumps(legacy), app_id))
    monkeypatch.setattr(ats_matching, "evidence_match", original)
    # İK'nın elle ilerlettiği aday onarılmaz (mevcut kayıt korunur)
    manual = a["apply"]("Elle Eski Hata", "elle.eski.hata@example.test")
    _exec("""INSERT INTO flow_screening_results SELECT company_id,?,position_id,
        (SELECT id FROM ats_documents WHERE application_id=?),
        (SELECT digest FROM ats_document_digests WHERE application_id=?),criteria_digest,analysis_state,
        match_score,coverage,details_json,analyzed_at FROM flow_screening_results WHERE application_id=?""",
          (manual, manual, manual, app_id))
    _exec("DELETE FROM flow_screening_jobs WHERE application_id=?", (manual,))
    a["main"].save_interview_link({"cv_text": ""}, a["actor"], manual)
    before = _one("SELECT details_json FROM flow_screening_results WHERE application_id=?", (manual,))
    assert hr_flow_screening.reconcile()["requeued"] == 1
    assert hr_flow_screening.reconcile()["requeued"] == 0  # idempotent
    assert _one("SELECT details_json FROM flow_screening_results WHERE application_id=?", (manual,)) == before
    a["screen"]()
    a["book"]()
    assert _one("SELECT analysis_state FROM flow_screening_results WHERE application_id=?",
                (app_id,))["analysis_state"] == "analyzed"
    assert len([e for e, _ in a["availability"] if e == "eski.hata@example.test"]) == 1


def test_manually_progressed_candidate_never_gets_automatic_email(automated):
    a = automated
    main, actor = a["main"], a["actor"]
    _exec("UPDATE flow_position_automation SET enabled=0")
    app_id = a["apply"]("Elle İlerletilen", "elle.ilerletilen@example.test")
    a["screen"]()
    main.save_interview_link({"cv_text": ""}, actor, app_id)  # İK elle mülakat bağlantısı oluşturdu
    _exec("UPDATE flow_position_automation SET enabled=1")
    assert hr_flow_screening.reconcile()["advanced"] == 0
    assert auto.on_screened(actor.company_id, app_id,
                            _one("SELECT id FROM ats_documents WHERE application_id=?", (app_id,))["id"]) == "existing"
    a["book"]()
    assert [e for e, _ in a["availability"] if e == "elle.ilerletilen@example.test"] == []
    auto.sweep()
    assert _all("SELECT event FROM flow_candidate_notices WHERE application_id=? AND event='cv_unreadable'",
                (app_id,)) == []


def test_booking_failures_retry_safely_and_stale_claims_never_resend(automated, monkeypatch):
    a = automated
    main = a["main"]
    ok, bad, stale_sent, stale_unknown = (a["apply"](n, e) for n, e in (
        ("Tekrar Başarılı", "tekrar.ok@example.test"), ("Reddedilen", "reddedilen@example.test"),
        ("Yarım Gönderildi", "yarim.gonderildi@example.test"), ("Yarım Belirsiz", "yarim.belirsiz@example.test")))
    a["screen"]()
    sent = []

    def provider(candidate, url, **kwargs):
        if candidate["email"] == "reddedilen@example.test":
            raise invite_email.EmailDeliveryError("Brevo HTTP 400", retryable=False)
        if candidate["email"] == "tekrar.ok@example.test" and not any(e == "#fail" for e, _ in sent):
            sent.append(("#fail", url))
            raise invite_email.EmailDeliveryError("Brevo HTTP 503", retryable=True)
        sent.append((candidate["email"], url))
        return "ok-" + candidate["email"]

    # yarım kalan iki iş (yeniden başlatma): biri sağlayıcı kabul etmiş, biri belirsiz
    old = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    _exec("UPDATE flow_booking_jobs SET status='sending',updated_at=? WHERE application_id IN (?,?)",
          (old, stale_sent, stale_unknown))
    _exec("UPDATE flow_contact_outbox SET status='provider_accepted' WHERE application_id=?", (stale_sent,))
    assert hr_flow_booking.recover_stale() == 2
    for _ in range(4):
        while hr_flow_booking.process_one(main.start_booked_flow, provider):
            pass
        _fast_forward()
    jobs = {r["application_id"]: r for r in _all("SELECT application_id,status,error_code FROM flow_booking_jobs")}
    assert jobs[ok]["status"] == "waiting"
    assert jobs[bad]["status"] == "failed" and jobs[bad]["error_code"] == "EmailDeliveryError"
    assert jobs[stale_sent]["status"] == "waiting"
    assert jobs[stale_unknown] == {"application_id": stale_unknown, "status": "failed", "error_code": "send_unconfirmed"}
    assert [e for e, _ in sent if e == "tekrar.ok@example.test"] == ["tekrar.ok@example.test"]
    assert not any(e in ("yarim.gonderildi@example.test", "yarim.belirsiz@example.test") for e, _ in sent)
    # İK yöneticisi belirsiz işi açıkça yeniden başlatır; sağlayıcının kabul ettiği iş yeniden başlatılamaz
    staff = main.portal_access.Actor(a["actor"].company_id, "hr_staff", a["portal"], 99, "revision-1",
                                     "Sentetik Firma", products=("ats", "ai"))
    with pytest.raises(HTTPException) as error:
        hr_flow_booking.retry_failed(staff, stale_unknown)
    assert error.value.status_code == 403
    assert hr_flow_booking.retry_failed(a["actor"], stale_unknown) == {"status": "pending_email"}
    while hr_flow_booking.process_one(main.start_booked_flow, provider):
        pass
    assert [e for e, _ in sent if e == "yarim.belirsiz@example.test"] == ["yarim.belirsiz@example.test"]
    with pytest.raises(HTTPException) as error:
        hr_flow_booking.retry_failed(a["actor"], stale_unknown)
    assert error.value.status_code == 409


def test_notice_sweep_runs_on_postgres_without_index_error(automated):
    a = automated
    a["apply"]("Tarama", "tarama@example.test")
    a["screen"]()
    auto.sweep()  # PostgreSQL'de LIKE '%…%' sabiti IndexError üretiyordu
    auto.sweep(now=datetime.now(timezone.utc) + timedelta(days=9))


# ---------------------------------------------------------------- 3 · AI mülakatı saat kuralı ve eşzamanlılık
@pytest.mark.parametrize("size", [5, 10, 50])
def test_concurrent_ai_interviews_same_slot_independent_sessions(automated, monkeypatch, size):
    a = automated
    monkeypatch.setenv("ERNASA_AI_SLOT_CAPACITY", str(max(size, 25)))
    monkeypatch.setenv("ERNASA_AI_MAX_ACTIVE_INTERVIEWS", str(size))
    emails = [f"ai{size}.{n}@example.test" for n in range(size)]
    apps = [a["apply"](f"AI Aday {n}", e) for n, e in enumerate(emails)]
    a["screen"]()
    a["book"]()
    slot = None
    for email in emails:
        url = a["booking_url"](email)
        _, options = a["slots"](url)
        slot = slot or options[3]
        assert a["client"].post(url, data={"starts_at": slot}, follow_redirects=False).status_code == 303
    a["book"]()
    tokens = [_invitation_token(a, e) for e in emails]
    assert len(set(tokens)) == size  # her aday bağımsız bağlantı
    now = datetime.now(timezone.utc)
    _exec("UPDATE ats_schedules SET starts_at=?,ends_at=? WHERE status='planned'",
          ((now - timedelta(minutes=1)).isoformat(), (now + timedelta(minutes=29)).isoformat()))
    origin = a["portal"].origin

    def start(token):
        client = TestClient(a["main"].app, base_url=origin, headers={"Origin": origin})
        return client.post("/api/interviews/" + token + "/start").status_code

    with ThreadPoolExecutor(max_workers=min(size, 16)) as pool:
        codes = list(pool.map(start, tokens))
    assert codes == [200] * size  # aynı saatte farklı adaylar eşzamanlı başladı
    assert {r["status"] for r in _all("SELECT status FROM interview_links")} == {"started"}
    # kapasite doluyken yeni aday başlatamaz (429), bağlantısı geçerli kalır
    extra = a["apply"]("Fazla Aday", f"fazla{size}@example.test")
    a["screen"]()
    a["book"]()
    url = a["booking_url"](f"fazla{size}@example.test")
    _, options = a["slots"](url)
    a["client"].post(url, data={"starts_at": options[0]})
    a["book"]()
    token = _invitation_token(a, f"fazla{size}@example.test")
    _exec("UPDATE ats_schedules SET starts_at=?,ends_at=? WHERE application_id=? AND status='planned'",
          ((now - timedelta(minutes=1)).isoformat(), (now + timedelta(minutes=29)).isoformat(), extra))
    assert start(token) == 429
    assert _one("SELECT status FROM interview_links WHERE token=?", (token,))["status"] == "waiting"
    # aynı aday mükerrer randevu/mülakat oluşturamaz
    with pytest.raises(HTTPException) as error:
        ats_workflow.save_schedule(a["actor"], apps[0], ats_workflow.Schedule(
            interviewer_id=a["actor"].user_id, starts_at=(now + timedelta(minutes=5)).isoformat(),
            ends_at=(now + timedelta(minutes=20)).isoformat(), kind="ai"))
    assert error.value.status_code == 409


def test_human_interviewer_conflict_is_preserved(automated):
    a = automated
    actor = a["actor"]
    first, second, third = (a["apply"](f"İnsan {n}", f"insan.{n}@example.test") for n in range(3))
    start = datetime.now(timezone.utc) + timedelta(days=2)
    window = dict(starts_at=start.isoformat(), ends_at=(start + timedelta(minutes=30)).isoformat())
    ats_workflow.save_schedule(actor, first, ats_workflow.Schedule(interviewer_id=actor.user_id, kind="video", **window))
    with pytest.raises(HTTPException) as error:  # aynı görüşmeci, aynı saat, insan mülakatı
        ats_workflow.save_schedule(actor, second, ats_workflow.Schedule(interviewer_id=actor.user_id, kind="onsite", **window))
    assert error.value.status_code == 409
    # AI mülakatı aynı saatte, aynı yönetici adına: izinli (görüşmeci takvimini meşgul etmez)
    ats_workflow.save_schedule(actor, second, ats_workflow.Schedule(interviewer_id=actor.user_id, kind="ai", **window))
    # ve AI kaydı insan mülakatını engellemez
    ats_workflow.save_schedule(actor, third, ats_workflow.Schedule(
        interviewer_id=actor.user_id, kind="phone",
        starts_at=(start + timedelta(hours=3)).isoformat(), ends_at=(start + timedelta(hours=3, minutes=30)).isoformat()))


# ---------------------------------------------------------------- 4 · mülakat bağlantısını yenile
def test_refresh_interview_link_supersedes_old_and_preserves_records(automated, monkeypatch):
    a = automated
    main, actor = a["main"], a["actor"]
    email = "yenile@example.test"
    app_id = a["apply"]("Bağlantı Yenile", email)
    a["screen"]()
    a["book"]()
    url = a["booking_url"](email)
    _, options = a["slots"](url)
    a["client"].post(url, data={"starts_at": options[2]})
    a["book"]()
    old_token = _invitation_token(a, email)
    ats_before = _one("SELECT analysis_state,match_score,details_json FROM flow_screening_results WHERE application_id=?",
                      (app_id,))
    docs_before = _all("SELECT id,size_bytes FROM ats_documents WHERE application_id=?", (app_id,))
    dispatched = []
    monkeypatch.setattr(main, "_dispatch_interview_email",
                        lambda token, act, **kw: dispatched.append(token) or {"message": "kabul edildi"})
    ref = hr_flow_decisions.subject_ref(old_token)
    new_start = (datetime.now(auto.LOCAL_ZONE) + timedelta(days=3)).replace(hour=11, minute=0, second=0, microsecond=0)
    body = main.InterviewLinkRefresh(expected_reference=ref, starts_at=new_start.strftime("%Y-%m-%dT%H:%M"))
    usage_before = None
    staff = main.portal_access.Actor(actor.company_id, "hr_staff", a["portal"], 99, "revision-1", "Sentetik Firma",
                                     products=("ats", "ai"))
    with pytest.raises(HTTPException) as error:
        main.refresh_interview_link(app_id, body, staff)
    assert error.value.status_code == 403
    other = main.portal_access.Actor(7777, "hr_manager", a["portal"], 5, "revision-1", "Başka", products=("ats", "ai"))
    with pytest.raises(HTTPException) as error:
        main.refresh_interview_link(app_id, body, other)
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:  # bayat ekran referansı
        main.refresh_interview_link(app_id, main.InterviewLinkRefresh(expected_reference="0" * 32), actor)
    assert error.value.status_code == 409
    result = main.refresh_interview_link(app_id, body, actor)
    new_token = result["interview_id"]
    assert new_token != old_token and re.fullmatch(r"[A-Za-z0-9_-]{43}", new_token)
    assert result["interview_url"].endswith("/interview/" + new_token) and result["email"]["status"] == "provider_accepted"
    assert dispatched == [new_token]
    assert datetime.fromisoformat(result["expires_at"]) == new_start + timedelta(hours=8)
    assert _one("SELECT status FROM interview_links WHERE token=?", (old_token,))["status"] == "superseded"
    # eski bağlantı adaya açık bir mesajla kapanır; kayıt silinmez
    assert a["client"].post("/api/interviews/" + old_token + "/start").status_code == 410
    assert a["client"].get("/api/interview/" + old_token).status_code in (404, 410)
    assert len(_all("SELECT token FROM interview_links WHERE application_id=?", (app_id,))) == 2
    # ATS puanı, CV ve başvuru korunur
    assert _one("SELECT analysis_state,match_score,details_json FROM flow_screening_results WHERE application_id=?",
                (app_id,)) == ats_before
    assert _all("SELECT id,size_bytes FROM ats_documents WHERE application_id=?", (app_id,)) == docs_before
    # yenileme kota tüketmez (eski bağlantı 'superseded' sayılmaz)
    import recruitment
    from types import SimpleNamespace
    with __import__("contextlib").closing(__import__("database").get_connection()) as db:
        usage = recruitment.monthly_usage(db.cursor(), SimpleNamespace(
            company_id=actor.company_id, month_bounds=("2000-01-01T00:00:00+00:00", "2100-01-01T00:00:00+00:00")))
    assert usage == len(_all("SELECT token FROM interview_links WHERE status<>'superseded'"))
    del usage_before
    # yeni bağlantı yeni saatte çalışır; tamamlanınca yenileme engellenir
    _complete_interview(a, new_token, app_id)
    with pytest.raises(HTTPException) as error:
        main.refresh_interview_link(app_id, main.InterviewLinkRefresh(
            expected_reference=hr_flow_decisions.subject_ref(new_token)), actor)
    assert error.value.status_code == 409 and "tamamlanmış" in error.value.detail
    assert _one("SELECT status FROM interview_links WHERE token=?", (new_token,))["status"] == "completed"
