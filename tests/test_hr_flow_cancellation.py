"""ERNASA HR FLOW · mülakat randevusu iptali, adaylıktan çekilme ve İK bildirimleri (sentetik; SQLite + PostgreSQL).

Gerçek adaylara e-posta gönderilmez: aday e-postaları test çiftlerine, İK e-postaları sahte göndericiye gider."""
import re
from datetime import datetime, timedelta, timezone
from html import unescape

import pytest
from fastapi import HTTPException

import hr_flow_cancellations
import hr_flow_datafix_20261202
import hr_flow_decisions
from tests.test_ats_public_cv import intake  # noqa: F401
from tests.test_hr_flow_automation import _all, _exec, _invitation_token, _one, automated  # noqa: F401
from tests.test_hr_flow_decision_center import flow  # noqa: F401

pytestmark = pytest.mark.parametrize("intake", ["sqlite", "postgres"], indirect=True)


def _booked(a, name, email):
    app_id = a["apply"](name, email)
    a["screen"]()
    a["book"]()
    url = a["booking_url"](email)
    _, options = a["slots"](url)
    a["client"].post(url, data={"starts_at": options[3]})
    a["book"]()
    return app_id, url, _invitation_token(a, email)


def _tracking(a, email):
    confirm = [m for m in a["sent"] if m["to"] == email and "/basvuru-takip/" in m["body"]]
    if not confirm:
        a["notices"]()
        confirm = [m for m in a["sent"] if m["to"] == email and "/basvuru-takip/" in m["body"]]
    return re.search(r"/basvuru-takip/([A-Za-z0-9_-]{43})", confirm[-1]["body"]).group(1)


def _snapshot(app_id):
    return {
        "screening": _one("SELECT analysis_state,match_score FROM flow_screening_results WHERE application_id=?", (app_id,)),
        "documents": _all("SELECT id FROM ats_documents WHERE application_id=? ORDER BY id", (app_id,)),
        "candidate": _one("""SELECT c.id,c.name,c.email FROM ats_candidates c JOIN ats_applications a
            ON a.candidate_id=c.id WHERE a.id=?""", (app_id,)),
        "links": _all("SELECT token,created_at FROM interview_links WHERE application_id=? ORDER BY created_at", (app_id,)),
    }


def test_candidate_cancel_invalidates_link_records_reason_and_notifies_hr(automated):
    a = automated
    main, actor = a["main"], a["actor"]
    email = "kaan.ornek@example.test"
    app_id, url, token = _booked(a, "Kaan Örnek", email)
    schedule = _one("SELECT schedule_id FROM flow_booking_jobs WHERE application_id=?", (app_id,))["schedule_id"]
    page = unescape(a["client"].get(url).text)
    assert "İptal gerekçesi" in page and "adaylıktan çekilme anlamına gelmez" in page
    response = a["client"].post(url, data={"cancel": "1", "reason": "Aynı gün başka bir görüşmem çıktı."},
                                follow_redirects=False)
    assert response.status_code == 303
    # iptal gerçekten gerçekleşti: görüşme takvimi, randevu işi ve bağlantı
    assert _one("SELECT status FROM ats_schedules WHERE id=?", (schedule,))["status"] == "cancelled"
    assert _one("SELECT status,schedule_id FROM flow_booking_jobs WHERE application_id=?", (app_id,)) == {
        "status": "waiting", "schedule_id": None}
    assert _one("SELECT status FROM interview_links WHERE token=?", (token,))["status"] == "cancelled"
    for path in ("/api/interview-links/" + token, "/api/interviews/" + token + "/start"):
        method = a["client"].get if "interview-links" in path else a["client"].post
        blocked = method(path)
        assert blocked.status_code == 410 and "iptal edildi" in blocked.json()["detail"]
    # süreç geçmişi: tarih, saat ve gerekçe
    record = _one("SELECT schedule_id,reason,source,invalidated_links,cancelled_at FROM flow_appointment_cancellations WHERE application_id=?", (app_id,))
    assert record["schedule_id"] == schedule and record["reason"] == "Aynı gün başka bir görüşmem çıktı."
    assert record["source"] == "candidate" and record["invalidated_links"] == 1 and record["cancelled_at"]
    # Karar Merkezi otomatik güncellenir; başvuru açık kalır (çekilme değildir)
    detail = hr_flow_decisions.detail(actor, app_id)
    assert detail["state"] == "appointment_cancelled" and detail["application"]["closure"] is None
    assert detail["cancellations"][0]["reason"] == "Aynı gün başka bir görüşmem çıktı." and detail["withdrawal"] is None
    listing = hr_flow_decisions.list_center(actor)
    assert next(c for c in listing["candidates"] if c["application_id"] == app_id)["state"] == "appointment_cancelled"
    # İK panel içi bildirim + e-posta kuyruğu (aday değil, İK yöneticileri)
    notes = main.flow_hr_notifications(actor)
    assert notes["unread"] == 1 and notes["items"][0]["kind"] == "appointment_cancelled"
    assert "Kaan Örnek" in notes["items"][0]["title"] and "Gerekçe: Aynı gün" in notes["items"][0]["body"]
    assert notes["items"][0]["email_status"] == "pending"
    sent = []
    processed = hr_flow_cancellations.process_emails(
        send=lambda to, subject, body, idempotency_key: sent.append((to, subject, body, idempotency_key)),
        resolve=lambda row: ["ik.yonetici@example.test", "kurucu@example.test"])
    assert processed == 1 and [s[0] for s in sent] == ["ik.yonetici@example.test", "kurucu@example.test"]
    assert all(email not in s[0] for s in sent) and "Mülakat randevusu iptal edildi" in sent[0][1]
    assert hr_flow_cancellations.process_emails(send=lambda *x, **k: sent.append(x), resolve=lambda r: ["x@example.test"]) == 0
    assert main.flow_hr_notifications(actor)["items"][0]["email_status"] == "sent"
    main.flow_hr_notification_read(notes["items"][0]["id"], actor)
    assert main.flow_hr_notifications(actor)["unread"] == 0
    # adaya iptal bilgisi (gerçek gönderim yok; test çifti)
    a["notices"]()
    cancelled_mail = [m for m in a["sent"] if m["to"] == email and "iptal" in m["subject"].lower()]
    assert cancelled_mail and "yeni mülakat bağlantısı" in cancelled_mail[-1]["body"]


def test_hr_email_retries_and_failures_keep_panel_notification(automated):
    a = automated
    actor = a["actor"]
    app_id, url, _ = _booked(a, "Deneme Tekrar", "deneme.tekrar@example.test")
    a["client"].post(url, data={"cancel": "1"})

    def broken(*args, **kwargs):
        raise OSError("bağlantı yok")
    hr_flow_cancellations.process_emails(send=broken, resolve=lambda r: ["ik@example.test"])
    row = _one("SELECT email_status,email_attempts,email_next_at FROM flow_hr_notifications WHERE application_id=?", (app_id,))
    assert row["email_status"] == "pending" and row["email_attempts"] == 1 and row["email_next_at"]
    for _ in range(6):
        _exec("UPDATE flow_hr_notifications SET email_next_at=NULL WHERE application_id=?", (app_id,))
        hr_flow_cancellations.process_emails(send=broken, resolve=lambda r: ["ik@example.test"])
    assert _one("SELECT email_status FROM flow_hr_notifications WHERE application_id=?", (app_id,))["email_status"] == "failed"
    assert a["main"].flow_hr_notifications(actor)["unread"] == 1  # panel bildirimi kaybolmaz


def test_reselection_after_cancel_issues_new_link_and_never_reopens_old(automated):
    a = automated
    email = "yeni.saat@example.test"
    app_id, url, old = _booked(a, "Yeni Saat", email)
    a["client"].post(url, data={"cancel": "1"})
    _, options = a["slots"](url)
    a["client"].post(url, data={"starts_at": options[8]})
    a["book"]()
    links = _all("SELECT token,status FROM interview_links WHERE application_id=? ORDER BY created_at", (app_id,))
    assert links[0] == {"token": old, "status": "cancelled"} and links[1]["status"] == "waiting"
    new = _invitation_token(a, email)
    assert new == links[1]["token"] and new != old
    assert a["client"].get("/api/interview-links/" + old).status_code == 410
    assert _one("SELECT status FROM flow_booking_jobs WHERE application_id=?", (app_id,))["status"] == "finished"
    assert hr_flow_decisions.detail(a["actor"], app_id)["state"] in ("interview_invited", "appointment_selected")


def test_candidate_withdrawal_is_separate_from_cancellation_and_keeps_records(automated):
    a = automated
    main, actor = a["main"], a["actor"]
    email = "cekilen.aday@example.test"
    app_id, url, token = _booked(a, "Çekilen Aday", email)
    before = _snapshot(app_id)
    tracking = _tracking(a, email)
    page = unescape(a["client"].get("/basvuru-takip/" + tracking).text)
    assert "Adaylık sürecinden çekil" in page and "yalnızca randevunuzu değil" in page
    refused = a["client"].post(f"/basvuru-takip/{tracking}/cekil", data={"reason": "Başka iş"})
    assert refused.status_code == 422 and _one("SELECT closure FROM ats_applications WHERE id=?", (app_id,))["closure"] is None
    pending_before = _one("SELECT COUNT(*) AS n FROM flow_candidate_notices WHERE application_id=? AND status IN ('prepared','retry')", (app_id,))["n"]
    done = a["client"].post(f"/basvuru-takip/{tracking}/cekil", data={"reason": "Başka bir teklifi kabul ettim.", "confirm": "1"})
    assert done.status_code == 200 and "Adaylık sürecinden çekildiniz" in unescape(done.text)
    assert _one("SELECT closure FROM ats_applications WHERE id=?", (app_id,))["closure"] == "withdrawn"
    assert _one("SELECT status FROM interview_links WHERE token=?", (token,))["status"] == "cancelled"
    assert _one("SELECT COUNT(*) AS n FROM ats_schedules WHERE application_id=? AND status='planned'", (app_id,))["n"] == 0
    assert _one("SELECT status FROM flow_booking_jobs WHERE application_id=?", (app_id,))["status"] == "withdrawn"
    assert _one("SELECT COUNT(*) AS n FROM flow_candidate_notices WHERE application_id=? AND status IN ('prepared','retry')", (app_id,))["n"] == 0 or pending_before == 0
    after = _snapshot(app_id)
    assert after == before  # CV, ATS, aday ve mülakat kayıtları korunur
    detail = hr_flow_decisions.detail(actor, app_id)
    assert detail["state"] == "withdrawn" and detail["withdrawal"]["reason"] == "Başka bir teklifi kabul ettim."
    assert detail["withdrawal"]["source"] == "candidate" and detail["can_withdraw"] is False
    assert any(c["source"] == "withdrawal" for c in detail["cancellations"])
    kinds = [n["kind"] for n in main.flow_hr_notifications(actor)["items"]]
    assert kinds == ["candidate_withdrawn"]  # çekilmeye bağlı randevu iptali ayrı bildirim üretmez
    assert "Adaylık sürecinden çekildiniz" in unescape(a["client"].get("/basvuru-takip/" + tracking).text)
    assert "Adaylık sürecinden çekil</h2>" not in unescape(a["client"].get("/basvuru-takip/" + tracking).text)
    # ikinci istek idempotent; yeni bağlantı oluşturulamaz
    assert hr_flow_cancellations.withdraw(actor.company_id, app_id, source="candidate")["status"] == "already_withdrawn"
    with pytest.raises(HTTPException) as error:
        main.resend_candidate_invitation(app_id, main.InvitationResend(), actor)
    assert error.value.status_code == 409


def test_hr_records_withdrawal_with_permissions_and_isolation(automated):
    a = automated
    main, actor = a["main"], a["actor"]
    app_id = a["apply"]("Telefonla Çekilen", "telefon.cekilen@example.test")
    a["screen"]()
    body = hr_flow_cancellations.WithdrawRequest(reason="Aday telefonda devam etmek istemediğini söyledi.", reported_on="2026-12-01")
    staff = main.portal_access.Actor(actor.company_id, "hr_staff", a["portal"], 99, "revision-1", "Sentetik Firma", products=("ats", "ai"))
    with pytest.raises(HTTPException) as error:
        main.flow_application_withdraw(app_id, body, staff)
    assert error.value.status_code == 403
    other = main.portal_access.Actor(7777, "hr_manager", a["portal"], 5, "revision-1", "Başka", products=("ats", "ai"))
    with pytest.raises(HTTPException) as error:
        main.flow_application_withdraw(app_id, body, other)
    assert error.value.status_code == 404
    with pytest.raises(ValueError):
        hr_flow_cancellations.WithdrawRequest(reason="x", reported_on="01.12.2026")
    result = main.flow_application_withdraw(app_id, body, actor)
    assert result["status"] == "withdrawn"
    row = _one("SELECT source,reason,reported_at,recorded_by FROM flow_candidate_withdrawals WHERE application_id=?", (app_id,))
    assert row["source"] == "hr" and row["recorded_by"] == actor.user_id and row["reported_at"].startswith("2026-12-01")
    note = main.flow_hr_notifications(actor)["items"][0]
    assert note["kind"] == "candidate_withdrawn" and note["email_status"] == "not_required"
    assert _one("SELECT closure FROM ats_applications WHERE id=?", (app_id,))["closure"] == "withdrawn"
    assert _one("""SELECT closure,user_id FROM ats_stage_events WHERE application_id=? ORDER BY occurred_at DESC LIMIT 1""",
                (app_id,)) == {"closure": "withdrawn", "user_id": actor.user_id}


def test_no_show_only_after_full_8_hour_window(automated):
    a = automated
    actor = a["actor"]
    app_id, url, token = _booked(a, "Sekiz Saat", "sekiz.saat@example.test")
    now = datetime.now(timezone.utc)
    # randevu saati geçti ama 8 saatlik süre dolmadı → katılmadı DEĞİL
    _exec("UPDATE interview_links SET expires_at=? WHERE token=?", ((now + timedelta(hours=3)).isoformat(), token))
    _exec("UPDATE ats_schedules SET starts_at=? WHERE application_id=? AND status='planned'",
          ((now - timedelta(hours=5)).isoformat(), app_id))
    assert hr_flow_decisions.detail(actor, app_id)["state"] == "interview_invited"
    _exec("UPDATE interview_links SET status='opened' WHERE token=?", (token,))
    assert hr_flow_decisions.detail(actor, app_id)["state"] == "interview_opened"
    # süre doldu → katılmadı
    _exec("UPDATE interview_links SET expires_at=? WHERE token=?", ((now - timedelta(minutes=1)).isoformat(), token))
    assert hr_flow_decisions.detail(actor, app_id)["state"] == "interview_missed"
    # iptal edilen bağlantı, süresi geçse bile "katılmadı" sayılmaz
    _exec("UPDATE interview_links SET status='cancelled' WHERE token=?", (token,))
    _exec("UPDATE flow_booking_jobs SET status='waiting',schedule_id=NULL WHERE application_id=?", (app_id,))
    assert hr_flow_decisions.detail(actor, app_id)["state"] == "appointment_cancelled"


def test_datafix_backfills_legacy_cancellations_and_kaan_withdrawal(automated, monkeypatch):
    a = automated
    actor = a["actor"]
    # Eski sürümde iptal: takvim iptal, randevu işi bekliyor, aday iptal e-postası var, bağlantı hâlâ açık
    legacy, url, legacy_token = _booked(a, "Kaan Sert", "kaan.sert.sentetik@example.test")
    schedule = _one("SELECT schedule_id FROM flow_booking_jobs WHERE application_id=?", (legacy,))["schedule_id"]
    _exec("UPDATE ats_schedules SET status='cancelled' WHERE id=?", (schedule,))
    _exec("UPDATE flow_booking_jobs SET status='waiting',schedule_id=NULL WHERE application_id=?", (legacy,))
    now = datetime.now(timezone.utc).isoformat()
    _exec("""INSERT INTO flow_candidate_notices(id,company_id,application_id,event,status,attempts,next_attempt_at,
        details_json,created_at,updated_at) VALUES('legacy-cancel',?,?,'appointment_cancelled','provider_accepted',1,?,'{}',?,?)""",
          (actor.company_id, legacy, now, now, now))
    # Yeniden saat seçmiş başka aday: geçerli bağlantısına dokunulmamalı
    other, other_url, other_token = _booked(a, "Yeniden Seçen", "yeniden.secen@example.test")
    old_schedule = _one("SELECT schedule_id FROM flow_booking_jobs WHERE application_id=?", (other,))["schedule_id"]
    _exec("UPDATE ats_schedules SET status='cancelled' WHERE id=?", (old_schedule,))
    _exec("""INSERT INTO flow_candidate_notices(id,company_id,application_id,event,status,attempts,next_attempt_at,
        details_json,created_at,updated_at) VALUES('other-cancel',?,?,'appointment_cancelled','provider_accepted',1,?,'{}',?,?)""",
          (actor.company_id, other, now, now, now))
    before = _snapshot(legacy)
    monkeypatch.setattr(hr_flow_datafix_20261202, "KAAN", {"company_id": actor.company_id, "application_id": legacy,
                                                            "name": "Kaan Sert"})
    first = hr_flow_datafix_20261202.apply()
    assert first["kaan_withdrawal"] == "withdrawn" and len(first["cancellations"]) == 2
    assert _one("SELECT status FROM interview_links WHERE token=?", (legacy_token,))["status"] == "cancelled"
    assert _one("SELECT status FROM interview_links WHERE token=?", (other_token,))["status"] == "waiting"
    assert _one("SELECT source FROM flow_appointment_cancellations WHERE application_id=? AND schedule_id=?",
                (legacy, schedule))["source"] == "backfill"
    detail = hr_flow_decisions.detail(actor, legacy)
    assert detail["state"] == "withdrawn" and "adaylık sürecine devam etmek" in detail["withdrawal"]["reason"]
    assert _snapshot(legacy) == before
    assert all(n["email_status"] == "not_required" for n in a["main"].flow_hr_notifications(actor)["items"])
    second = hr_flow_datafix_20261202.apply()
    assert second == {"cancellations": [], "kaan_withdrawal": "already_recorded"}
    assert _one("SELECT COUNT(*) AS n FROM flow_hr_notifications")["n"] == 3
    monkeypatch.setattr(hr_flow_datafix_20261202, "KAAN", {"company_id": actor.company_id, "application_id": other,
                                                            "name": "Kaan Sert"})
    assert hr_flow_datafix_20261202.apply()["kaan_withdrawal"] == "not_found"  # ad eşleşmezse dokunulmaz
