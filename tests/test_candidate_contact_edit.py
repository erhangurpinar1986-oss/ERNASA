"""Aday Bilgilerini Düzenle (ad soyad, e-posta, telefon) + davet bağlantısını tekrar gönderme.

Sentetik veri; gerçek e-posta gönderilmez (sağlayıcılar test çiftleriyle değiştirilir)."""
import functools
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import pytest
from fastapi import HTTPException

import hr_flow_automation as auto
import hr_flow_booking
import hr_flow_decisions
from tests.test_ats_public_cv import intake  # noqa: F401
from tests.test_hr_flow_automation import _all, _exec, _invitation_token, _one, automated  # noqa: F401
from tests.test_hr_flow_decision_center import flow  # noqa: F401

pytestmark = pytest.mark.parametrize("intake", ["sqlite", "postgres"], indirect=True)


def _snapshot(app_id):
    return {
        "screening": _one("SELECT analysis_state,match_score,details_json FROM flow_screening_results "
                          "WHERE application_id=?", (app_id,)),
        "documents": _all("SELECT id,size_bytes,created_at FROM ats_documents WHERE application_id=? ORDER BY id",
                          (app_id,)),
        "permission": _one("SELECT status,decided_at FROM flow_interview_permissions WHERE application_id=?",
                           (app_id,)),
        "candidates": _one("SELECT COUNT(*) AS n FROM ats_candidates")["n"],
        "applications": _one("SELECT COUNT(*) AS n FROM ats_applications")["n"],
    }


def _resend_with(monkeypatch, sent):
    def provider(candidate, url, **kwargs):
        sent.append((candidate["email"], url, kwargs.get("idempotency_key")))
        return "synthetic-resend-" + str(len(sent))
    monkeypatch.setattr(hr_flow_booking, "resend_availability",
                        functools.partial(hr_flow_booking.resend_availability, send_availability=provider))


def _body(main, **values):
    return main.CandidateContactUpdate(**values)


def test_email_change_keeps_records_and_resends_availability_link(automated, monkeypatch):
    """Canlıdaki senaryo: aday saat seçimini bekliyor, e-posta adresi hatalı."""
    a = automated
    main, actor = a["main"], a["actor"]
    old_email, new_email = "ipek.hatali@example.test", "ipek.dogru@example.test"
    app_id = a["apply"]("İpek Miraç Yıldırım", old_email)
    a["screen"]()
    a["book"]()
    old_url = a["booking_url"](old_email)
    assert a["client"].get(old_url).status_code == 200
    before = _snapshot(app_id)
    candidate_id = _one("SELECT candidate_id FROM ats_applications WHERE id=?", (app_id,))["candidate_id"]
    sent = []
    _resend_with(monkeypatch, sent)

    result = main.update_candidate_contact(app_id, _body(
        main, name="İpek Miraç Yıldırım", email="  IPEK.Dogru@Example.test ", phone="+90 555 111 22 33",
        expected_email=old_email, resend_invitation=True), actor)

    assert result["changed"] and result["email_changed"] and result["application"]["email"] == new_email
    assert result["resend"]["status"] == "done", result["resend"]
    assert result["resend"]["kind"] == "availability"
    assert result["resend"]["email"]["status"] == "provider_accepted"
    # aynı aday kaydı güncellendi; yeni aday veya başvuru yok; CV, ATS ve izin korunur
    after = _snapshot(app_id)
    assert after == before
    row = _one("SELECT id,name,email,phone FROM ats_candidates WHERE id=?", (candidate_id,))
    assert row == {"id": candidate_id, "name": "İpek Miraç Yıldırım", "email": new_email, "phone": "+90 555 111 22 33"}
    # yeni bağlantı yeni adrese gider; eski bağlantı geçersizdir; yeni bağlantı çalışır
    assert [(e, k[:26]) for e, _, k in sent] == [(new_email, "ernasa-availability-resend")]
    new_url = urlsplit(sent[0][1]).path
    assert new_url != old_url and new_url == urlsplit(result["resend"]["url"]).path
    assert a["client"].get(old_url).status_code == 404
    assert a["client"].get(new_url).status_code == 200
    assert _one("SELECT status FROM flow_booking_jobs WHERE application_id=?", (app_id,))["status"] == "waiting"
    assert _one("SELECT status FROM flow_contact_outbox WHERE application_id=? AND purpose='availability_request'",
                (app_id,))["status"] == "provider_accepted"
    # işlem geçmişi: eski/yeni değerler ve yeniden gönderim sonucu
    detail = hr_flow_decisions.detail(actor, app_id)
    assert detail["can_edit_contact"] and detail["invitation_resend"] == "availability"
    history = detail["contact_history"]
    assert len(history) == 1 and history[0]["user_id"] == actor.user_id
    assert {c["field"]: (c["old"], c["new"]) for c in history[0]["changes"]} == {
        "email": (old_email, new_email), "phone": ("", "+90 555 111 22 33")}
    assert history[0]["resend"]["kind"] == "availability" and history[0]["resend"]["email"] == "provider_accepted"
    assert _one("SELECT COUNT(*) AS n FROM recruitment_audit WHERE event='candidate_contact_updated' AND target=?",
                (candidate_id,))["n"] == 1
    # aday saati yeni bağlantıdan seçer; akış yeni adresle sürer (mükerrer süreç yok)
    _, options = a["slots"](new_url)
    assert a["client"].post(new_url, data={"starts_at": options[3]}).status_code in (200, 303)
    a["book"]()
    assert _invitation_token(a, new_email)
    assert not [o for o in a["outgoing"] if o[0] == "invitation" and o[1] == old_email]
    # saat seçildikten sonra uygunluk bağlantısı yeniden gönderilmez; mülakat bağlantısı yenilenir
    assert hr_flow_decisions.detail(actor, app_id)["invitation_resend"] == "interview"


def test_duplicate_email_isolation_and_permissions(automated, monkeypatch):
    a = automated
    main, actor = a["main"], a["actor"]
    first = a["apply"]("Birinci Aday", "birinci@example.test")
    a["apply"]("İkinci Aday", "ikinci@example.test")
    a["screen"]()
    before = _all("SELECT id,name,email,phone FROM ats_candidates ORDER BY id")
    # mükerrer e-posta (büyük/küçük harf farkı dahil) reddedilir; hiçbir kayıt değişmez
    with pytest.raises(HTTPException) as error:
        main.update_candidate_contact(first, _body(main, name="Birinci Aday", email="IKINCI@example.test",
                                                   expected_email="birinci@example.test"), actor)
    assert error.value.status_code == 409 and "başka bir aday" in error.value.detail
    # İK personeli (yönetici değil) düzenleyemez
    staff = main.portal_access.Actor(actor.company_id, "hr_staff", a["portal"], 99, "revision-1", "Sentetik Firma",
                                     products=("ats", "ai"))
    with pytest.raises(HTTPException) as error:
        main.update_candidate_contact(first, _body(main, name="X Y", email="x@example.test"), staff)
    assert error.value.status_code == 403
    # başka firma adayı göremez/değiştiremez
    other = main.portal_access.Actor(7777, "hr_manager", a["portal"], 5, "revision-1", "Başka", products=("ats", "ai"))
    with pytest.raises(HTTPException) as error:
        main.update_candidate_contact(first, _body(main, name="X Y", email="x@example.test"), other)
    assert error.value.status_code == 404
    # bayat ekran: e-posta arada değiştiyse üzerine yazılmaz
    with pytest.raises(HTTPException) as error:
        main.update_candidate_contact(first, _body(main, name="Birinci Aday", email="yeni@example.test",
                                                   expected_email="eski@example.test"), actor)
    assert error.value.status_code == 409
    # geçersiz e-posta / telefon / ad
    for values in ({"email": "gecersiz"}, {"email": "a@b.c\r\nBcc: x@y.z"}, {"phone": "abc"},
                   {"phone": "12"}, {"name": "   "}):
        payload = {"name": "Birinci Aday", "email": "birinci@example.test", **values}
        with pytest.raises((HTTPException, ValueError)):
            main.update_candidate_contact(first, _body(main, **payload), actor)
    # bilinmeyen alan reddedilir (ör. company_id ile firma değiştirme denemesi)
    with pytest.raises(ValueError):
        _body(main, name="Birinci Aday", email="birinci@example.test", company_id=7777)
    assert _all("SELECT id,name,email,phone FROM ats_candidates ORDER BY id") == before
    assert _all("SELECT id FROM ats_candidate_contact_changes") == []
    # değişiklik yoksa kayıt da yazılmaz
    result = main.update_candidate_contact(first, _body(main, name="Birinci Aday", email="birinci@example.test",
                                                        expected_email="birinci@example.test"), actor)
    assert result["changed"] is False and _all("SELECT id FROM ats_candidate_contact_changes") == []


def test_pending_sends_follow_new_address(automated, monkeypatch):
    a = automated
    main, actor = a["main"], a["actor"]
    app_id = a["apply"]("Bekleyen Gönderim", "bekleyen.eski@example.test")
    a["screen"]()
    a["notices"]()
    # geçersiz adres yüzünden başarısız olmuş yakın tarihli bir bildirim ve kuyrukta bekleyen bir bildirim
    a["sent"].clear()
    now = datetime.now(timezone.utc).isoformat()
    _exec("""INSERT INTO flow_candidate_notices(id,company_id,application_id,event,status,attempts,next_attempt_at,
        error_code,details_json,created_at,updated_at) VALUES('n-failed',?,?,'awaiting_hr_update','failed',0,?,
        'invalid_recipient','{}',?,?)""", (actor.company_id, app_id, now, now, now))
    old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    _exec("""INSERT INTO flow_candidate_notices(id,company_id,application_id,event,status,attempts,next_attempt_at,
        error_code,details_json,created_at,updated_at) VALUES('n-old',?,?,'awaiting_hr_update','failed',0,?,
        'invalid_recipient','{}',?,?)""", (actor.company_id, app_id, old, old, old))
    _exec("""INSERT INTO flow_candidate_notices(id,company_id,application_id,event,status,attempts,next_attempt_at,
        error_code,details_json,created_at,updated_at) VALUES('n-retry',?,?,'interview_reminder','retry',1,?,
        'EmailDeliveryError','{}',?,?)""", (actor.company_id, app_id, now, now, now))
    # başlamamış mülakat bağlantısının alıcı kopyası da güncellenir; tamamlanmış kayıt (geçmiş) korunur
    token = main.save_interview_link({"cv_text": ""}, actor, app_id)["interview_id"]
    completed = main.save_interview_link({"cv_text": ""}, actor, app_id)["interview_id"]
    _exec("UPDATE interview_links SET status='completed' WHERE token=?", (completed,))
    result = main.update_candidate_contact(app_id, _body(main, name="Bekleyen Gönderim", email="bekleyen.yeni@example.test",
                                                         phone="0532 000 00 00"), actor)
    assert result["pending"] == {"interview_links_updated": 1, "notices_requeued": 1}
    assert _one("SELECT email,phone FROM interview_links WHERE token=?", (token,)) == {
        "email": "bekleyen.yeni@example.test", "phone": "0532 000 00 00"}
    assert _one("SELECT email FROM interview_links WHERE token=?", (completed,))["email"] == "bekleyen.eski@example.test"
    assert _one("SELECT status FROM flow_candidate_notices WHERE id='n-old'")["status"] == "failed"
    a["notices"]()
    recipients = {m["to"] for m in a["sent"]}
    assert recipients == {"bekleyen.yeni@example.test"} and len(a["sent"]) == 2
    assert _one("SELECT status FROM flow_candidate_notices WHERE id='n-failed'")["status"] == "provider_accepted"


def test_resend_interview_link_supersedes_old_and_protects_completed(automated, monkeypatch):
    a = automated
    main, actor = a["main"], a["actor"]
    email = "mulakat.eski@example.test"
    app_id = a["apply"]("Mülakat Adayı", email)
    a["screen"]()
    a["book"]()
    url = a["booking_url"](email)
    _, options = a["slots"](url)
    a["client"].post(url, data={"starts_at": options[2]})
    a["book"]()
    old_token = _invitation_token(a, email)
    result = main.update_candidate_contact(app_id, _body(main, name="Mülakat Adayı", email="mulakat.yeni@example.test",
                                                         expected_email=email, resend_invitation=True), actor)
    resend = result["resend"]
    assert resend["status"] == "done" and resend["kind"] == "interview"
    new_token = resend["url"].rsplit("/", 1)[1]
    assert new_token != old_token and _invitation_token(a, "mulakat.yeni@example.test") == new_token
    assert _one("SELECT status FROM interview_links WHERE token=?", (old_token,))["status"] == "superseded"
    assert _one("SELECT email FROM interview_links WHERE token=?", (new_token,))["email"] == "mulakat.yeni@example.test"
    assert a["client"].post("/api/interviews/" + old_token + "/start").status_code == 410
    # tamamlanmış mülakat: bilgi düzeltilebilir ama bağlantı sıfırlanamaz; kayıt korunur
    _exec("UPDATE interview_links SET status='completed' WHERE token=?", (new_token,))
    result = main.update_candidate_contact(app_id, _body(main, name="Mülakat Adayı", email="mulakat.son@example.test",
                                                         resend_invitation=True), actor)
    assert result["changed"] and result["resend"]["status"] == "not_sent"
    assert _one("SELECT status,email FROM interview_links WHERE token=?", (new_token,)) == {
        "status": "completed", "email": "mulakat.yeni@example.test"}
    with pytest.raises(HTTPException) as error:
        main.resend_candidate_invitation(app_id, main.InvitationResend(), actor)
    assert error.value.status_code == 409
    assert hr_flow_decisions.detail(actor, app_id)["invitation_resend"] is None


def test_resend_failure_keeps_corrected_contact_and_copyable_link(automated, monkeypatch):
    a = automated
    main, actor = a["main"], a["actor"]
    app_id = a["apply"]("Gönderim Hatası", "hata.eski@example.test")
    a["screen"]()
    a["book"]()

    def failing(candidate, url, **kwargs):
        raise main.invite_email.EmailDeliveryError("Brevo HTTP 503", retryable=True)
    monkeypatch.setattr(hr_flow_booking, "resend_availability",
                        functools.partial(hr_flow_booking.resend_availability, send_availability=failing))
    result = main.update_candidate_contact(app_id, _body(main, name="Gönderim Hatası", email="hata.yeni@example.test",
                                                         resend_invitation=True), actor)
    assert _one("SELECT c.email FROM ats_candidates c JOIN ats_applications a ON a.candidate_id=c.id WHERE a.id=?",
                (app_id,))["email"] == "hata.yeni@example.test"
    assert result["resend"]["status"] == "done" and result["resend"]["email"]["status"] == "failed"
    link = urlsplit(result["resend"]["url"]).path
    assert a["client"].get(link).status_code == 200  # İK kopyalayıp iletebilir
    assert _one("SELECT status FROM flow_booking_jobs WHERE application_id=?", (app_id,))["status"] == "waiting"
    # otomatik işçi bu işi tekrar göndermez (mükerrer e-posta yok)
    before = len(a["availability"])
    a["book"]()
    assert len(a["availability"]) == before
    history = hr_flow_decisions.detail(actor, app_id)["contact_history"]
    assert len(history) == 1 and history[0]["resend"]["email"] == "failed"
    assert json.loads(_one("SELECT changes_json FROM ats_candidate_contact_changes")["changes_json"])["email"]["new"] \
        == "hata.yeni@example.test"


def test_staff_role_cannot_resend_and_routes_require_manager(automated):
    a = automated
    main = a["main"]
    routes = {r.path: r for r in main.app.routes if hasattr(r, "path")}
    for path in ("/api/ik/ats/applications/{application_id}/candidate-contact",
                 "/api/ik/ats/applications/{application_id}/invitation/resend"):
        deps = [d.call for d in routes[path].dependant.dependencies]
        assert main.require_ats_manager in deps
    staff = main.portal_access.Actor(a["actor"].company_id, "hr_staff", a["portal"], 99, "revision-1",
                                     "Sentetik Firma", products=("ats", "ai"))
    app_id = a["apply"]("Yetki Kontrol", "yetki@example.test")
    a["screen"]()
    a["book"]()
    with pytest.raises(HTTPException) as error:
        hr_flow_booking.resend_availability(staff, app_id)
    assert error.value.status_code == 403
    assert auto  # modül içe aktarımı (sweep ile birlikte kullanılır)


def test_brevo_error_body_is_parsed_safely_and_bad_domains_are_caught(intake):  # noqa: F811
    import io
    from urllib.error import HTTPError
    from services import invite_email
    assert invite_email.recipient_problem("mustafayilmazer6@hotmail.c").startswith("E-posta adresinin alan adı eksik")
    for good in ("ipek.mirac73@gmail.com", "ad.soyad+is@firma.com.tr", "x@example.test"):
        assert invite_email.recipient_problem(good) is None
    for bad in ("a..b@gmail.com", "ad@-x.com", "Ad <a@b.com>", "a@b", "a@b.c\r\nBcc: x@y.z"):
        assert invite_email.recipient_problem(bad)
    body = json.dumps({"code": "invalid_parameter", "message": "email is not valid in to: kisi@hotmail.c"}).encode()
    error = HTTPError("https://api.brevo.com/v3/smtp/email", 400, "Bad Request", {}, io.BytesIO(body))

    def fake_urlopen(*args, **kwargs):
        raise error
    original = invite_email.urlopen
    invite_email.urlopen = fake_urlopen
    try:
        with pytest.raises(invite_email.EmailDeliveryError) as raised:
            invite_email._send_brevo(api_key="k", sender="iletisim@ernasa.com", recipient="kisi@hotmail.com",
                                     subject="s", text="t")
    finally:
        invite_email.urlopen = original
    exc = raised.value
    assert exc.status == 400 and exc.provider_code == "invalid_parameter" and exc.recipient_rejected
    assert not exc.retryable and "kisi@hotmail.c" not in str(exc) and "[adres]" in str(exc)
    assert "Alıcı e-posta adresi Brevo tarafından geçersiz bulundu" in str(exc)


def test_failed_availability_is_visible_fixable_and_never_duplicated(automated, monkeypatch):
    """Canlıdaki Mustafa Yılmazer senaryosu: kayıtlı adres 'hotmail.c' → uygunluk e-postası başarısız."""
    a = automated
    main, actor = a["main"], a["actor"]
    # yeni başvuruda eksik alan adı artık başvuru anında reddedilir
    job = _one("SELECT id FROM ats_jobs WHERE company_id=?", (actor.company_id,))["id"]
    rejected = a["client"].post("/api/ats/jobs/" + job + "/apply-with-cv",
                                data={"name": "Eksik Alan", "email": "eksik@hotmail.c", "notice_version": "v1",
                                      "acknowledge": "true", "source": "direct"},
                                files={"cv": ("cv.pdf", b"%PDF-1.4", "application/pdf")})
    assert rejected.status_code in (400, 422) and "alan adı eksik" in rejected.text
    # eski kayıt (doğrulama öncesi): veritabanında bozuk adres
    app_id = a["apply"]("Mustafa Yılmazer", "mustafa.gecici@example.test")
    candidate_id = _one("SELECT candidate_id FROM ats_applications WHERE id=?", (app_id,))["candidate_id"]
    a["screen"]()  # onay + uygunluk işi kuyruğa alındı (canlıdaki eski kayıtla aynı durum)
    _exec("UPDATE ats_candidates SET email='mustafayilmazer6@hotmail.c' WHERE id=?", (candidate_id,))
    a["book"]()
    assert _one("SELECT status FROM flow_booking_jobs WHERE application_id=?", (app_id,))["status"] == "failed"
    assert _one("SELECT status FROM flow_contact_outbox WHERE application_id=? AND purpose='availability_request'",
                (app_id,))["status"] == "failed"
    assert not [e for e, _ in a["availability"] if e.endswith("hotmail.c")]
    # panelde gerçek neden görünür; listede uyarı
    detail = hr_flow_decisions.detail(actor, app_id)
    assert detail["delivery"]["failed"] and detail["invitation_resend"] == "availability"
    assert "alan adı eksik" in detail["delivery"]["errors"][0]["message"]
    assert "alan adı eksik" in detail["delivery"]["recipient_problem"]
    listing = hr_flow_decisions.list_center(actor)
    assert next(c for c in listing["candidates"] if c["application_id"] == app_id)["delivery_failed"]
    # adres düzeltilmeden tekrar gönderim yapılmaz (sağlayıcıya bozuk adres gitmez)
    sent = []
    _resend_with(monkeypatch, sent)
    with pytest.raises(HTTPException) as error:
        main.resend_candidate_invitation(app_id, main.InvitationResend(), actor)
    assert error.value.status_code == 422 and sent == []
    # İK adresi düzeltir ve tekrar gönderir; aynı aday kaydı, CV ve ATS korunur
    before = _snapshot(app_id)
    result = main.update_candidate_contact(app_id, _body(
        main, name="Mustafa Yılmazer", email="mustafayilmazer6@hotmail.com",
        expected_email="mustafayilmazer6@hotmail.c", resend_invitation=True), actor)
    assert _snapshot(app_id) == before
    assert result["resend"]["status"] == "done" and result["resend"]["email"]["status"] == "provider_accepted"
    assert [e for e, _, _ in sent] == ["mustafayilmazer6@hotmail.com"]
    detail = hr_flow_decisions.detail(actor, app_id)
    assert not detail["delivery"]["failed"] and detail["delivery"]["recipient_problem"] is None
    # çift tıklama / ikinci istek: mükerrer e-posta gönderilmez
    with pytest.raises(HTTPException) as error:
        main.resend_candidate_invitation(app_id, main.InvitationResend(), actor)
    assert error.value.status_code == 409 and len(sent) == 1
    # e-postasız bağlantı (İK kopyalayıp iletir): e-posta gitmez, bağlantı çalışır, eskisi geçersiz
    old_link = urlsplit(sent[0][1]).path
    _exec("UPDATE flow_contact_outbox SET updated_at=? WHERE application_id=?",
          ((datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(), app_id))
    manual = main.resend_candidate_invitation(app_id, main.InvitationResend(send_email=False), actor)
    assert manual["email"]["status"] == "not_requested" and len(sent) == 1
    assert a["client"].get(urlsplit(manual["url"]).path).status_code == 200
    assert a["client"].get(old_link).status_code == 404
    # otomatik işçi bu adayı tekrar göndermez
    a["book"]()
    assert len(sent) == 1 and not [e for e, _ in a["availability"] if "mustafayilmazer6" in e]


def test_provider_rejection_is_recorded_with_real_reason(automated, monkeypatch):
    a = automated
    main, actor = a["main"], a["actor"]
    app_id = a["apply"]("Sağlayıcı Reddi", "ret@example.test")
    a["screen"]()

    def brevo_rejects(candidate, url, **kwargs):
        raise main.invite_email.EmailDeliveryError(
            "Brevo HTTP 400 (invalid_parameter): Alıcı e-posta adresi Brevo tarafından geçersiz bulundu.",
            status=400, provider_code="invalid_parameter", recipient_rejected=True)
    while hr_flow_booking.process_one(main.start_booked_flow, brevo_rejects):
        pass
    row = _one("SELECT kind,recipient,http_status,provider_code,message FROM flow_delivery_errors WHERE application_id=?",
               (app_id,))
    assert row["kind"] == "availability" and row["recipient"] == "ret@example.test"
    assert row["http_status"] == 400 and row["provider_code"] == "invalid_parameter"
    assert "Brevo tarafından geçersiz" in row["message"]
    shown = hr_flow_decisions.detail(actor, app_id)["delivery"]["errors"][0]
    assert shown["http_status"] == 400 and shown["provider_code"] == "invalid_parameter"
    # bildirimler: kesin alıcı reddi tekrar denenmez, doğrudan başarısız ve kayıtlı
    attempts = []

    def notice_rejects(recipient, subject, body, *, idempotency_key):
        attempts.append(recipient)
        raise main.invite_email.EmailDeliveryError("Brevo HTTP 400", status=400, provider_code="invalid_parameter",
                                                   recipient_rejected=True)
    while auto.process_notice(notice_rejects):
        pass
    failed = _all("SELECT status,attempts FROM flow_candidate_notices WHERE application_id=?", (app_id,))
    assert failed and all(r["status"] == "failed" and r["attempts"] == 1 for r in failed)
    assert len(attempts) == len(failed)
    assert _one("SELECT COUNT(*) AS n FROM flow_delivery_errors WHERE application_id=? AND kind='notice'",
                (app_id,))["n"] == len(failed)
