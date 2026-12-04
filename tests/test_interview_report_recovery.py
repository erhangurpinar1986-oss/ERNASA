"""Acil düzeltme 02.12.2026 — mülakat raporu APITimeoutError ile üretilemediğinde kurtarma.

Sentetik adaylarla: cevaplar korunur, geçici hatalar sınırlı/otomatik yeniden denenir, deneme hakkı biterse durum
teknik hata olarak gösterilir (aday başarısızlığı değil), yetkili kullanıcı "Raporu Yeniden Oluştur" ile aday
yeniden mülakata alınmadan raporu üretir; mükerrer rapor ve gereksiz AI çağrısı olmaz."""
import hashlib
import json
from contextlib import closing
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import database
import hr_flow_decisions
import interview_assessments
from tests.test_ats_public_cv import intake  # noqa: F401
from tests.test_hr_flow_decision_center import SYNTHETIC_REPORT, flow  # noqa: F401


class APITimeoutError(Exception):
    """OpenAI istemcisinin zaman aşımı hatasıyla aynı sınıf adı (sınıflandırma ada göre yapılır)."""


class FakeGenerator:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def __call__(self, **kwargs):
        self.calls += 1
        outcome = self.outcomes.pop(0) if self.outcomes else SYNTHETIC_REPORT
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _row(token):
    with closing(database.get_connection()) as db:
        row = db.cursor().execute("""SELECT status,attempts,last_error,next_attempt_at FROM ik_interview_assessments
            WHERE token=?""", (token,)).fetchone()
        return dict(row) if row else None


def _reports(token):
    with closing(database.get_connection()) as db:
        return db.cursor().execute("SELECT COUNT(*) FROM interview_reports WHERE token=?", (token,)).fetchone()[0]


def _answers_digest(token):
    with closing(database.get_connection()) as db:
        rows = db.cursor().execute("""SELECT question_number,question,answer,created_at FROM interview_answers
            WHERE token=? ORDER BY question_number,id""", (token,)).fetchall()
        link = db.cursor().execute("SELECT status,cv_text FROM interview_links WHERE token=?", (token,)).fetchone()
    return hashlib.sha256(json.dumps([[tuple(r) for r in rows], tuple(link)], default=str).encode()).hexdigest()


def _failed_interview(flow, name, email):
    """02.12.2026 olayının sentetik kopyası: mülakat tamamlandı, 10 cevap kayıtlı, rapor üretilemedi."""
    app_id, _, token = flow["new"](name, email)
    with closing(database.get_connection()) as db:
        cur = db.cursor()
        cur.execute("DELETE FROM interview_reports WHERE token=?", (token,))  # yalnız sentetik test veritabanı
        cur.execute("DELETE FROM ik_interview_assessments WHERE token=?", (token,))
        interview_assessments.enqueue(cur, flow["actor"].company_id, token)
        db.commit()
    return app_id, token


def _make_due(token):
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with closing(database.get_connection()) as db:
        db.cursor().execute("UPDATE ik_interview_assessments SET next_attempt_at=?,lease_until=? WHERE token=?",
                            (past, past, token))
        db.commit()


@pytest.mark.parametrize("intake", ["sqlite", "postgres"], indirect=True)
def test_timeout_is_retried_automatically_once_and_report_is_created_once(flow):
    app_id, token = _failed_interview(flow, "Zaman Aşımı Aday", "zaman.asimi@example.test")
    before = _answers_digest(token)
    generate = FakeGenerator(APITimeoutError("Request timed out."))
    assert interview_assessments.process_one(generate)
    row = _row(token)
    assert row["status"] == "queued" and row["attempts"] == 1 and row["last_error"] == "APITimeoutError"
    assert datetime.fromisoformat(row["next_attempt_at"]) > datetime.now(timezone.utc)
    # Geri çekilme süresi dolmadan yeni AI çağrısı yapılmaz
    assert interview_assessments.process_one(generate) is False and generate.calls == 1
    detail = hr_flow_decisions.detail(flow["actor"], app_id)
    assert detail["report"]["assessment_status"] == "queued" and detail["report"]["assessment_technical_error"]
    assert detail["report"]["can_regenerate"] is False  # otomatik deneme planlıyken elle tetikleme gereksiz
    _make_due(token)
    assert interview_assessments.process_one(generate)
    assert generate.calls == 2 and _reports(token) == 1
    assert _row(token)["status"] == "completed" and _row(token)["last_error"] is None
    assert interview_assessments.process_one(generate) is False and generate.calls == 2
    assert _answers_digest(token) == before
    assert hr_flow_decisions.detail(flow["actor"], app_id)["report"]["ready"]


@pytest.mark.parametrize("intake", ["sqlite", "postgres"], indirect=True)
def test_exhausted_retries_are_technical_and_hr_regenerates_from_saved_answers(flow, monkeypatch):
    main, client = flow["main"], flow["client"]
    monkeypatch.setattr(main.portal_access, "session_actor", lambda request, portal: flow["actor"])
    app_id, token = _failed_interview(flow, "Teknik Hata Aday", "teknik.hata@example.test")
    before = _answers_digest(token)
    always_timeout = FakeGenerator(*[APITimeoutError("timeout") for _ in range(10)])
    for _ in range(interview_assessments.AUTO_ATTEMPTS):
        _make_due(token)
        assert interview_assessments.process_one(always_timeout)
    assert always_timeout.calls == interview_assessments.AUTO_ATTEMPTS == 3
    assert _row(token)["status"] == "failed" and _reports(token) == 0
    _make_due(token)
    assert interview_assessments.process_one(always_timeout) is False  # başarısız iş kendiliğinden tüketmez
    # Karar Merkezi: teknik hata, aday sonucu değil; mülakat tamamlandı olarak kalır
    detail = hr_flow_decisions.detail(flow["actor"], app_id)
    assert detail["interview"]["status"] == "completed" and len(detail["answers"]) == 10
    report = detail["report"]
    assert report["assessment_status"] == "failed" and report["assessment_technical_error"] and report["can_regenerate"]
    row = next(c for c in hr_flow_decisions.list_center(flow["actor"])["candidates"] if c["application_id"] == app_id)
    assert "fail" not in row["state"] and "başarısız" not in row["state_label"].lower()
    # İK personeli yeniden oluşturamaz; yönetici oluşturur
    staff = main.portal_access.Actor(flow["actor"].company_id, "hr_staff", flow["portal"], flow["actor"].user_id,
                                     "revision-1", "Sentetik Firma", products=("ats", "ai"))
    with pytest.raises(HTTPException) as error:
        main.flow_decision_center_regenerate_report(app_id, staff)
    assert error.value.status_code == 403
    first = client.post(f"/api/ik/flow/decision-center/{app_id}/report/regenerate", json={})
    assert first.status_code == 200, first.text
    assert first.json() == {"assessment_status": "queued"}
    assert _row(token)["attempts"] == 0 and _row(token)["last_error"] is None
    # Çift tıklama / ikinci sekme: aynı iş, yeni kuyruk veya rapor yok
    assert client.post(f"/api/ik/flow/decision-center/{app_id}/report/regenerate", json={}).json() == {
        "assessment_status": "queued"}
    ok = FakeGenerator()
    assert interview_assessments.process_one(ok) and ok.calls == 1 and _reports(token) == 1
    assert client.post(f"/api/ik/flow/decision-center/{app_id}/report/regenerate", json={}).json() == {
        "assessment_status": "completed"}
    assert interview_assessments.process_one(ok) is False and ok.calls == 1
    assert _answers_digest(token) == before
    with closing(database.get_connection()) as db:
        audit = db.cursor().execute("""SELECT COUNT(*) FROM recruitment_audit WHERE target=?
            AND event='interview_assessment_requested'""", (token,)).fetchone()[0]
    assert audit == 1


@pytest.mark.parametrize("intake", ["sqlite", "postgres"], indirect=True)
def test_hr_panel_detail_offers_regenerate_and_never_calls_ai_on_view(flow, monkeypatch):
    main, client = flow["main"], flow["client"]
    monkeypatch.setattr(main.portal_access, "session_actor", lambda request, portal: flow["actor"])
    _, token = _failed_interview(flow, "Panel Aday", "panel.aday@example.test")
    assert interview_assessments.process_one(FakeGenerator(ValueError("Ten saved answers are required")))
    assert _row(token)["status"] == "failed" and _row(token)["attempts"] == 1  # kalıcı hata yeniden denenmez
    monkeypatch.setattr(main, "generate_job_fit_analysis",
                        lambda **kwargs: (_ for _ in ()).throw(AssertionError("ekran açılışı AI çağırmamalı")))
    portal_view = client.get("/api/hr/interviews/" + token).json()
    assert portal_view["assessment_status"] == "failed" and portal_view["can_retry_assessment"] is True
    assert portal_view["assessment"]["last_error"] == "ValueError" and len(portal_view["answers"]) == 10
    staff = main.portal_access.Actor(flow["actor"].company_id, "hr_staff", flow["portal"], flow["actor"].user_id,
                                     "revision-1", "Sentetik Firma", products=("ats", "ai"))
    with pytest.raises(HTTPException) as error:
        main.require_manager(staff)
    assert error.value.status_code == 403
    assert client.post("/api/hr/interviews/" + token + "/assessment").json() == {"assessment_status": "queued"}
    page = client.get("/static/ernasa_v5_ik.js").text
    assert "Raporu Yeniden Oluştur" in page and "adayın mülakat sonucu değildir" in page
    center = client.get("/static/hr_decision_center.js").text
    assert "Raporu Yeniden Oluştur" in center and "report/regenerate" in center


@pytest.mark.parametrize("intake", ["sqlite", "postgres"], indirect=True)
def test_expired_lease_does_not_run_forever(flow):
    _, token = _failed_interview(flow, "Kira Aday", "kira.aday@example.test")
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    with closing(database.get_connection()) as db:
        db.cursor().execute("""UPDATE ik_interview_assessments SET status='running',lease_until=?,attempts=?,
            claim_id='dead-worker' WHERE token=?""", (past, interview_assessments.AUTO_ATTEMPTS, token))
        db.commit()
    generate = FakeGenerator()
    assert interview_assessments.process_one(generate) is False and generate.calls == 0
    assert _row(token)["status"] == "failed" and _row(token)["last_error"] == "LeaseExpired"


def test_report_timeout_and_lease_cover_long_reports(monkeypatch):
    from services import ai_service
    captured = {}

    class Client:
        class responses:
            @staticmethod
            def create(model, input, store=None):
                captured["model"] = model
                captured["store"] = store
                return SimpleNamespace(output_text=SYNTHETIC_REPORT)

        def with_options(self, **kwargs):
            captured.update(kwargs)
            return self

    monkeypatch.setattr(ai_service, "LOCAL_PREVIEW", False)
    monkeypatch.setattr(ai_service, "client", Client())
    monkeypatch.delenv("ERNASA_INTERVIEW_REPORT_TIMEOUT", raising=False)
    ai_service.generate_job_fit_analysis(cv_text="Sentetik CV", position="Satış", interview_answers="Soru 1: x")
    assert captured["timeout"] == 240 and captured["max_retries"] == 0 and captured["model"] == "gpt-5" and captured["store"] is False
    assert interview_assessments.lease_seconds() > interview_assessments.report_timeout() + 30  # AI yoğunluk beklemesi dahil
    assert interview_assessments.transient(APITimeoutError()) and not interview_assessments.transient(ValueError())
    assert interview_assessments.transient(SimpleNamespace(status_code=503)) is True
    assert interview_assessments.transient(SimpleNamespace(status_code=400)) is False
