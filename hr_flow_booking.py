"""Candidate-confirmed scheduling for newly approved FLOW applications."""
import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import logging
import secrets
from zoneinfo import ZoneInfo

from fastapi import HTTPException

import ats
import ats_workflow
import control_integration as control
import hr_flow_contacts
import flow_delivery_log
import recruitment
from database import get_connection
from services import invite_email

LOCAL_ZONE = ZoneInfo("Europe/Istanbul")


def enqueue(cursor, actor, permission):
    if not actor.portal or "ai" not in actor.products:
        return
    app_id = permission["application_id"]
    app = ats.application(cursor,actor,app_id)
    if app["identity_conflict_email"] or not app["email"]:
        raise HTTPException(409,"Uygunluk e-postasından önce adayın e-posta adresini doğrulayın.")
    hr_flow_contacts.stage_availability_message(cursor, actor.company_id, app_id)
    cursor.execute("""INSERT INTO flow_booking_jobs
        (application_id,company_id,document_id,manager_id,access_version,slug,origin,status,updated_at)
        VALUES(?,?,?,?,?,?,?,'pending_email',?) ON CONFLICT(application_id) DO NOTHING""",
        (app_id, actor.company_id, permission["document_id"], actor.user_id,
         actor.access_version, actor.portal.slug, actor.portal.origin, ats.now()))


def _load_token(cursor, token, slug):
    cursor.execute("""SELECT * FROM flow_booking_jobs
        WHERE token_hash=? AND slug=? AND expires_at>?""",
        (sha256(token.encode()).hexdigest(), slug, ats.now()))
    row = cursor.fetchone()
    if not row or row["status"] not in ("waiting", "booked", "dispatching", "finished"):
        raise HTTPException(404, "Uygunluk bağlantısı geçersiz veya süresi dolmuş.")
    return dict(row)


def booking(token, slug):
    with closing(get_connection()) as db:
        return _load_token(db.cursor(), token, slug)


def _actor(job):
    portal = control.Portal(job["slug"], job["origin"])
    identity = control.control_call(portal, "session", id=str(job["manager_id"]))
    if (identity.get("company_id") != job["company_id"]
            or identity.get("version") != job["access_version"]
            or identity.get("role") not in recruitment.MANAGERS
            or identity.get("must_change_password")
            or not {"ats", "ai"}.issubset(identity.get("products", ()))):
        raise HTTPException(403, "Onaylayan yöneticinin yetkisi değişmiş.")
    return control.Actor(job["company_id"], identity["role"], portal, job["manager_id"],
                         job["access_version"], identity.get("company_name"),
                         products=tuple(identity["products"]),
                         interview_quota=identity.get("interview_quota"),
                         month_bounds=tuple(identity.get("month_bounds", ())))


def confirm(token, slug, local_start):
    job = booking(token, slug)
    if job["status"] != "waiting":
        return
    try:
        start = datetime.strptime(local_start, "%Y-%m-%dT%H:%M").replace(tzinfo=LOCAL_ZONE)
    except ValueError:
        raise HTTPException(422, "Geçerli bir gün ve saat seçin.") from None
    remaining = start.astimezone(timezone.utc) - datetime.now(timezone.utc)
    if not timedelta(minutes=15) <= remaining <= timedelta(days=30):
        raise HTTPException(422, "En az 15 dakika sonrası ve önümüzdeki 30 gün içinde bir saat seçin.")
    actor = _actor(job)
    tenant, app_id = job["company_id"], job["application_id"]
    with recruitment.write(tenant) as cursor:
        job = _load_token(cursor, token, slug)
        if job["status"] != "waiting":
            return
        hr_flow_contacts.require_fresh_approval(cursor, tenant, app_id, job["document_id"])
        import hr_flow_automation
        hr_flow_automation.require_offered(cursor, tenant, app_id, local_start)
        fields = ats_workflow.Schedule(
            interviewer_id=job["manager_id"], starts_at=start.isoformat(),
            ends_at=(start + timedelta(minutes=30)).isoformat(), kind="ai",
            notes="Aday tarafından ERNASA HR FLOW üzerinden seçildi.")
        schedule = ats_workflow.save_schedule(actor, app_id, fields, active_cursor=cursor)
        confirmed = start.astimezone(timezone.utc).isoformat()
        stamp = ats.now()
        cursor.execute("""INSERT INTO flow_candidate_appointment
            (application_id,company_id,proposed_at,confirmed_at,confirmed_by,confirmed_on,updated_at)
            VALUES(?,?,?,?,'candidate',?,?) ON CONFLICT(application_id) DO UPDATE SET
            proposed_at=excluded.proposed_at,confirmed_at=excluded.confirmed_at,
            confirmed_by=excluded.confirmed_by,confirmed_on=excluded.confirmed_on,
            updated_at=excluded.updated_at""", (app_id,tenant,confirmed,confirmed,stamp,stamp))
        cursor.execute("""UPDATE flow_booking_jobs SET status='booked',schedule_id=?,updated_at=?
            WHERE company_id=? AND application_id=?""", (schedule["id"],stamp,tenant,app_id))
        import hr_flow_decisions
        hr_flow_decisions.record_candidate_event(cursor, tenant, app_id, token, "appointment_selected")
        # Randevu onayı bildirimi; iptal sonrası yeniden seçimde mevcut mülakat jetonu yeni pencereye taşınır.
        if hr_flow_automation.after_confirm(cursor, tenant, app_id, schedule["id"], start):
            cursor.execute("""UPDATE flow_booking_jobs SET status='finished',updated_at=?
                WHERE company_id=? AND application_id=?""", (stamp,tenant,app_id))


MAX_SEND_ATTEMPTS = 4
STALE_CLAIM = timedelta(minutes=15)


def recover_stale(now=None):
    """Yeniden başlatma/çökme nedeniyle 'sending' veya 'dispatching' durumunda kalan işleri
    güvenli şekilde sonuçlandırır. Sağlayıcı kabulü kesin değilse e-posta TEKRAR GÖNDERİLMEZ:
    iş İK kontrolüne bırakılır (mükerrer e-posta koruması)."""
    now = now or datetime.now(timezone.utc)
    cutoff = (now - STALE_CLAIM).isoformat()
    with closing(get_connection()) as db:
        cursor = db.cursor()
        cursor.execute("""SELECT company_id,application_id,status FROM flow_booking_jobs
            WHERE status IN ('sending','dispatching') AND updated_at<?""", (cutoff,))
        stale = [dict(row) for row in cursor.fetchall()]
    fixed = 0
    for job in stale:
        tenant, app_id = job["company_id"], job["application_id"]
        with recruitment.write(tenant) as cursor:
            if job["status"] == "sending":
                cursor.execute("""SELECT status FROM flow_contact_outbox WHERE company_id=? AND application_id=?
                    AND purpose='availability_request'""", (tenant, app_id))
                row = cursor.fetchone()
                accepted = bool(row and row["status"] in ("provider_accepted", "delivered"))
                target, code = ("waiting", None) if accepted else ("failed", "send_unconfirmed")
            else:
                cursor.execute("""SELECT 1 FROM selin_cases WHERE company_id=? AND application_id=?
                    AND status='interview_invited'""", (tenant, app_id))
                target, code = ("finished", None) if cursor.fetchone() else ("failed", "dispatch_unconfirmed")
            cursor.execute("""UPDATE flow_booking_jobs SET status=?,error_code=?,updated_at=?
                WHERE company_id=? AND application_id=? AND status=? AND updated_at<?""",
                (target, code, ats.now(), tenant, app_id, job["status"], cutoff))
            fixed += cursor.rowcount
    return fixed


def retry_failed(actor, application_id):
    """İK yöneticisinin açık kararıyla başarısız uygunluk/davet işini yeniden kuyruğa alır.
    Sağlayıcının daha önce kabul ettiği bir e-posta veya oluşmuş mülakat varsa reddedilir."""
    if actor.role not in recruitment.MANAGERS:
        raise HTTPException(403, "Yeniden gönderimi yalnızca İK yöneticisi başlatabilir.")
    with recruitment.write(actor.company_id) as cursor:
        ats.application(cursor, actor, application_id)
        cursor.execute("""SELECT * FROM flow_booking_jobs WHERE company_id=? AND application_id=?""",
                       (actor.company_id, application_id))
        job = cursor.fetchone()
        if not job or job["status"] != "failed":
            raise HTTPException(409, "Yalnızca başarısız durumdaki davet işlemleri yeniden başlatılabilir.")
        cursor.execute("""SELECT 1 FROM interview_links WHERE company_id=? AND application_id=? LIMIT 1""",
                       (actor.company_id, application_id))
        if cursor.fetchone():
            raise HTTPException(409, "Bu adayın mülakat bağlantısı zaten var; mükerrer davet gönderilmez.")
        if job["schedule_id"]:
            target = "booked"  # saat seçilmiş, mülakat daveti oluşturulamamış
        else:
            cursor.execute("""SELECT status FROM flow_contact_outbox WHERE company_id=? AND application_id=?
                AND purpose='availability_request'""", (actor.company_id, application_id))
            row = cursor.fetchone()
            if row and row["status"] in ("provider_accepted", "delivered"):
                raise HTTPException(409, "Uygunluk e-postası sağlayıcı tarafından zaten kabul edilmiş; tekrar gönderilmez.")
            target = "pending_email"
            cursor.execute("""UPDATE flow_contact_outbox SET status='prepared',updated_at=?
                WHERE company_id=? AND application_id=? AND purpose='availability_request'""",
                (ats.now(), actor.company_id, application_id))
        cursor.execute("""UPDATE flow_booking_jobs SET status=?,error_code=NULL,updated_at=?
            WHERE company_id=? AND application_id=? AND status='failed'""",
            (target, ats.now(), actor.company_id, application_id))
        cursor.execute("DELETE FROM flow_job_attempts WHERE kind='booking' AND job_id=?", (application_id,))
        recruitment.record(cursor, actor, "flow_booking_retry", application_id)
    return {"status": target}


RESEND_COOLDOWN = timedelta(minutes=2)


def resend_availability(actor, application_id, send_availability=invite_email.send_availability, *, send_email=True):
    """Adaya gün/saat seçim (uygunluk) bağlantısını YENİ bir bağlantıyla tekrar gönderir.

    Eski bağlantı hemen geçersiz olur (yalnız yeni belirtecin özeti saklanır). Yalnızca aday henüz
    saat seçmemişse ('waiting') ya da ilk gönderim başarısız olmuşsa kullanılabilir; saat seçilmiş
    veya mülakat bağlantısı oluşmuşsa mükerrer süreç başlatılmaz. Alıcı her zaman aday kaydındaki
    güncel adrestir."""
    if actor.role not in recruitment.MANAGERS:
        raise HTTPException(403, "Yeniden gönderimi yalnızca İK yöneticisi başlatabilir.")
    token = secrets.token_urlsafe(32)
    digest = sha256(token.encode()).hexdigest()
    expires = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    with recruitment.write(actor.company_id) as cursor:
        app = ats.application(cursor, actor, application_id)
        cursor.execute("SELECT * FROM flow_booking_jobs WHERE company_id=? AND application_id=?",
                       (actor.company_id, application_id))
        job = cursor.fetchone()
        if not job:
            raise HTTPException(409, "Bu aday için gün/saat seçimi süreci başlatılmamış.")
        if job["status"] not in ("waiting", "failed") or job["schedule_id"]:
            raise HTTPException(409, "Aday görüşme saatini seçmiş veya davet işlemi sürüyor; "
                                     "uygunluk bağlantısı yeniden gönderilmez.")
        cursor.execute("SELECT 1 FROM interview_links WHERE company_id=? AND application_id=? LIMIT 1",
                       (actor.company_id, application_id))
        if cursor.fetchone():
            raise HTTPException(409, "Bu adayın mülakat bağlantısı var; mülakat bağlantısını yenileyin.")
        if app["identity_conflict_email"] or not app["email"]:
            raise HTTPException(409, "Önce adayın e-posta adresini doğrulayın.")
        if send_email:
            problem = invite_email.recipient_problem(app["email"])
            if problem:
                raise HTTPException(422, problem + " Önce “Aday Bilgilerini Düzenle” ile adresi düzeltin.")
        cursor.execute("""SELECT status,updated_at FROM flow_contact_outbox WHERE company_id=? AND application_id=?
            AND purpose='availability_request'""", (actor.company_id, application_id))
        outbox = cursor.fetchone()
        if job["status"] == "waiting" and outbox and outbox["status"] == "provider_accepted":
            try:
                recent = datetime.now(timezone.utc) - datetime.fromisoformat(outbox["updated_at"]) < RESEND_COOLDOWN
            except (TypeError, ValueError):
                recent = False
            if recent:  # aradan sonra adres değiştiyse yeni adrese gönderim mükerrer sayılmaz
                cursor.execute("""SELECT 1 FROM ats_candidate_contact_changes WHERE company_id=? AND candidate_id=?
                    AND created_at>? AND changes_json LIKE ? LIMIT 1""",
                    (actor.company_id, app["candidate_id"], outbox["updated_at"], '%"email"%'))
                recent = cursor.fetchone() is None
            if recent:  # çift tıklama / eşzamanlı istek: mükerrer e-posta engellenir
                raise HTTPException(409, "Uygunluk e-postası az önce gönderildi. Mükerrer gönderim yapılmadı.")
        hr_flow_contacts.require_fresh_approval(cursor, actor.company_id, application_id, job["document_id"])
        cursor.execute("""UPDATE flow_booking_jobs SET token_hash=?,expires_at=?,status='sending',
            error_code=NULL,updated_at=? WHERE company_id=? AND application_id=? AND status=?""",
            (digest, expires, ats.now(), actor.company_id, application_id, job["status"]))
        if cursor.rowcount != 1:
            raise HTTPException(409, "Davet durumu değişti. Ekranı yenileyin.")
        cursor.execute("""UPDATE flow_contact_outbox SET status='prepared',updated_at=?
            WHERE company_id=? AND application_id=? AND purpose='availability_request'""",
            (ats.now(), actor.company_id, application_id))
        cursor.execute("DELETE FROM flow_job_attempts WHERE kind='booking' AND job_id=?", (application_id,))
        recruitment.record(cursor, actor, "flow_availability_resent", application_id)
    url = job["origin"].rstrip("/") + "/mulakat-uygunluk/" + token
    failure = None
    if not send_email:  # İK bağlantıyı kopyalayıp adaya kendisi iletecek; e-posta gönderilmez
        provider_id, outbox_status = None, "cancelled"
        email = {"status": "not_requested"}
    else:
        try:
            provider_id = send_availability(app, url, idempotency_key="ernasa-availability-resend-" + digest[:24])
            email = {"status": "provider_accepted"}
            outbox_status = "provider_accepted"
        except Exception as error:  # bağlantı geçerli kalır; İK kopyalayıp iletebilir
            logging.getLogger(__name__).warning("FLOW availability resend failed (%s; HTTP %s; %s)", type(error).__name__,
                                                getattr(error, "status", None) or "-",
                                                getattr(error, "provider_code", "") or "-")
            provider_id, outbox_status, failure = None, "failed", error
            email = {"status": "failed", "message": flow_delivery_log.describe(error)}
    with recruitment.write(actor.company_id) as cursor:
        if failure is not None:
            flow_delivery_log.record(cursor, actor.company_id, application_id, "availability", failure,
                                     recipient=app["email"])
        elif send_email:
            flow_delivery_log.resolve(cursor, actor.company_id, application_id, "availability")
        cursor.execute("""UPDATE flow_contact_outbox SET status=?,provider_message_id=?,updated_at=?
            WHERE company_id=? AND application_id=? AND purpose='availability_request'""",
            (outbox_status, provider_id, ats.now(), actor.company_id, application_id))
        cursor.execute("""UPDATE flow_booking_jobs SET status='waiting',updated_at=?
            WHERE company_id=? AND application_id=? AND status='sending' AND token_hash=?""",
            (ats.now(), actor.company_id, application_id, digest))
    return {"kind": "availability", "url": url, "expires_at": expires, "email": email,
            "notice": "Önceki gün/saat seçim bağlantısı geçersiz kılındı. Yeni bağlantı 7 gün geçerlidir."
                      + ("" if send_email else " E-posta gönderilmedi; bağlantıyı kopyalayıp adaya iletin.")}


def process_one(create_case, send_availability=invite_email.send_availability):
    with closing(get_connection()) as db:
        cursor = db.cursor()
        cursor.execute("""SELECT * FROM flow_booking_jobs WHERE status IN ('pending_email','booked')
            AND updated_at<=? ORDER BY updated_at LIMIT 1""", (ats.now(),))
        job = cursor.fetchone()
    if not job:
        return False
    tenant, app_id = job["company_id"], job["application_id"]
    sending = job["status"] == "pending_email"
    claim = "sending" if sending else "dispatching"
    with recruitment.write(tenant) as cursor:
        cursor.execute("""UPDATE flow_booking_jobs SET status=?,updated_at=?
            WHERE company_id=? AND application_id=? AND status=?""",
            (claim,ats.now(),tenant,app_id,job["status"]))
        if cursor.rowcount != 1:
            return False
    app = None
    try:
        actor = _actor(job)
        if sending:
            token = secrets.token_urlsafe(32)
            expires = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
            with recruitment.write(tenant) as cursor:
                hr_flow_contacts.require_fresh_approval(cursor, tenant, app_id, job["document_id"])
                app = ats.application(cursor, actor, app_id)
                invite_email.validate_recipient(app["email"])
                cursor.execute("""UPDATE flow_booking_jobs SET token_hash=?,expires_at=?
                    WHERE company_id=? AND application_id=?""",
                    (sha256(token.encode()).hexdigest(), expires, tenant,app_id))
            provider_id = send_availability(app, actor.portal.origin + "/mulakat-uygunluk/" + token,
                                            idempotency_key="ernasa-availability-" + app_id)
            with recruitment.write(tenant) as cursor:
                cursor.execute("""UPDATE flow_contact_outbox SET status='provider_accepted',
                    provider_message_id=?,updated_at=? WHERE company_id=? AND application_id=?
                    AND purpose='availability_request'""", (provider_id,ats.now(),tenant,app_id))
                cursor.execute("""UPDATE flow_booking_jobs SET status='waiting',updated_at=?
                    WHERE company_id=? AND application_id=?""", (ats.now(),tenant,app_id))
                flow_delivery_log.resolve(cursor, tenant, app_id, "availability")
        else:
            case = create_case(actor, app_id, job["document_id"])
            if case["status"] != "interview_invited":
                raise RuntimeError("FLOW interview invitation requires review")
            with recruitment.write(tenant) as cursor:
                cursor.execute("""UPDATE flow_booking_jobs SET status='finished',updated_at=?
                    WHERE company_id=? AND application_id=?""", (ats.now(),tenant,app_id))
                cursor.execute("""UPDATE selin_intake_queue SET status='assigned',case_id=?
                    WHERE company_id=? AND application_id=? AND status='pending_review'""",
                    (case["id"],tenant,app_id))
    except Exception as error:
        error_code = type(error).__name__
        # Otomatik tekrar yalnızca uygunluk e-postası aşamasında: mülakat daveti (dispatch) mülakat
        # bağlantısı ürettiği için tekrar edilmez; İK kontrolüne bırakılır.
        retryable = sending and getattr(error, "retryable", False) is True
        if retryable:
            with recruitment.write(tenant) as cursor:
                import hr_flow_screening
                attempts = hr_flow_screening.record_attempt(cursor, "booking", app_id, tenant, app_id, error_code)
                if attempts < MAX_SEND_ATTEMPTS:
                    # İleti sağlayıcıya ulaşmadı (429/5xx/bağlantı yok): aynı işi artan beklemeyle tekrar dene.
                    later = (datetime.now(timezone.utc) + timedelta(minutes=2 ** attempts)).isoformat()
                    cursor.execute("""UPDATE flow_booking_jobs SET status=?,error_code=?,updated_at=?
                        WHERE company_id=? AND application_id=? AND status=?""",
                        (job["status"], "retry:" + error_code, later, tenant, app_id, claim))
                    logging.getLogger(__name__).warning("FLOW booking retry scheduled (%s, %s)", error_code, attempts)
                    return True
        logging.getLogger(__name__).warning("FLOW booking requires review (%s; HTTP %s; %s)", error_code,
                                            getattr(error, "status", None) or "-", getattr(error, "provider_code", "") or "-")
        with recruitment.write(tenant) as cursor:
            if sending:
                flow_delivery_log.record(cursor, tenant, app_id, "availability", error,
                                         recipient=app.get("email") if app else None)
            cursor.execute("""UPDATE flow_booking_jobs SET status='failed',error_code=?,updated_at=?
                WHERE company_id=? AND application_id=?""", (error_code,ats.now(),tenant,app_id))
            if sending:
                cursor.execute("""UPDATE flow_contact_outbox SET status='failed',updated_at=?
                    WHERE company_id=? AND application_id=? AND purpose='availability_request'""",
                    (ats.now(),tenant,app_id))
    return True


async def worker(create_case, stop):
    loop = asyncio.get_running_loop()
    last_recovery = 0.0
    while not stop.is_set():
        try:
            if loop.time() - last_recovery > 60:
                last_recovery = loop.time()
                await asyncio.to_thread(recover_stale)
            if await asyncio.to_thread(process_one, create_case):
                continue
        except Exception as error:
            logging.getLogger(__name__).warning("FLOW booking worker unavailable (%s)",type(error).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=1)
        except TimeoutError:
            pass
