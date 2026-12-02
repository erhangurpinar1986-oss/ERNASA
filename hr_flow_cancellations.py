"""ERNASA HR FLOW · randevu iptali, adaylıktan çekilme ve İK bildirimleri.

* Randevu iptali ile adaylıktan çekilme AYRI işlemlerdir:
  - Randevu iptali: planlı görüşme iptal edilir, başlamamış mülakat bağlantısı geçersiz kılınır
    (status='cancelled'), aday uygunluk bağlantısıyla yeni saat seçebilir; seçerse YENİ mülakat
    bağlantısı üretilir. Başvuru açık kalır.
  - Adaylıktan çekilme: başvuru 'Aday çekildi' (closure='withdrawn') olarak kapanır; planlı görüşmeler
    iptal edilir, başlamamış bağlantılar geçersiz kılınır, bekleyen aday e-postaları durdurulur.
* Hiçbir işlem CV, ATS sonucu, mülakat kaydı veya karar geçmişini silmez.
* Her iptal/çekilme tarih-saat ve (varsa) gerekçesiyle süreç geçmişine yazılır; yetkili İK
  kullanıcılarına panel içi bildirim ve (mümkünse) e-posta gider. Aday hiçbir durumda 8 saatlik
  mülakat süresi dolmadan "katılmadı" sayılmaz.
"""
import hashlib
import logging
import re
from contextlib import closing
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

import recruitment
from database import get_connection

LOG = logging.getLogger(__name__)
PENDING_LINKS = ("waiting", "created", "opened")
EMAIL_MAX_ATTEMPTS = 5
LOCAL = timezone(timedelta(hours=3))
KIND_LABELS = {"appointment_cancelled": "Mülakat randevusu iptal edildi",
               "candidate_withdrawn": "Aday adaylıktan çekildi"}
SOURCE_LABELS = {"candidate": "Aday tarafından", "hr": "İK tarafından", "withdrawal": "Adaylıktan çekilme nedeniyle",
                 "backfill": "Aday tarafından (kayıt sonradan tamamlandı)"}


def stamp(moment=None):
    return (moment or datetime.now(timezone.utc)).isoformat()


def local_text(value):
    try:
        return datetime.fromisoformat(value).astimezone(LOCAL).strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return "—"


def clean_reason(value, limit=500):
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", (value or "")).strip()
    text = re.sub(r"\s+", " ", text)[:limit]
    return text or None


# --------------------------------------------------------------------------- yardımcılar (açık işlem içinde)
def invalidate_links(cursor, company_id, application_id):
    """Başlamamış mülakat bağlantılarını geçersiz kılar (başlamış/tamamlanmış kayıtlar korunur)."""
    cursor.execute(f"""UPDATE interview_links SET status='cancelled' WHERE company_id=? AND application_id=?
        AND status IN ({",".join("?" * len(PENDING_LINKS))})""", (company_id, application_id, *PENDING_LINKS))
    return max(cursor.rowcount, 0)


def _candidate(cursor, company_id, application_id):
    cursor.execute("""SELECT c.name, p.name AS position FROM ats_applications a
        JOIN ats_candidates c ON c.id=a.candidate_id AND c.company_id=a.company_id
        LEFT JOIN company_positions p ON p.id=a.position_id AND p.company_id=a.company_id
        WHERE a.company_id=? AND a.id=?""", (company_id, application_id))
    row = cursor.fetchone()
    return (row["name"], row["position"] or "—") if row else ("Aday", "—")


def _routing(cursor, company_id, application_id):
    """E-posta alıcılarını CONTROL'den çözmek için gereken portal/yönetici bilgisi (randevu işinden)."""
    cursor.execute("""SELECT slug,origin,manager_id,access_version FROM flow_booking_jobs
        WHERE company_id=? AND application_id=?""", (company_id, application_id))
    row = cursor.fetchone()
    return dict(row) if row else None


def notify_hr(cursor, company_id, application_id, kind, ref, body, *, email=True):
    """Panel içi bildirim (her zaman) + e-posta kuyruğu. Aynı olay için ikinci bildirim oluşmaz."""
    name, position = _candidate(cursor, company_id, application_id)
    title = f"{KIND_LABELS[kind]}: {name} · {position}"
    routing = _routing(cursor, company_id, application_id) if email else None
    status = "pending" if routing else "not_required"
    cursor.execute("""INSERT INTO flow_hr_notifications
        (id,company_id,application_id,kind,ref,title,body,created_at,email_status,email_attempts,email_next_at,
         slug,origin,manager_id,access_version)
        VALUES(?,?,?,?,?,?,?,?,?,0,?,?,?,?,?) ON CONFLICT(company_id,kind,ref) DO NOTHING""",
        (uuid4().hex, company_id, application_id, kind, ref, title, body, stamp(), status, stamp(),
         (routing or {}).get("slug"), (routing or {}).get("origin"), (routing or {}).get("manager_id"),
         (routing or {}).get("access_version")))
    return cursor.rowcount == 1


def record_cancellation(cursor, company_id, application_id, schedule_id, *, source, reason=None,
                        cancelled_at=None, email=True, invalidate=True):
    """Bir planlı görüşmenin iptalini süreç geçmişine yazar, bağlantıyı geçersiz kılar, İK'yı bilgilendirir."""
    starts_at = None
    if schedule_id:
        cursor.execute("SELECT starts_at FROM ats_schedules WHERE company_id=? AND id=?", (company_id, schedule_id))
        row = cursor.fetchone()
        starts_at = row["starts_at"] if row else None
    links = invalidate_links(cursor, company_id, application_id) if invalidate else 0
    cancel_id = uuid4().hex
    moment = cancelled_at or stamp()
    reason = clean_reason(reason)
    cursor.execute("""INSERT INTO flow_appointment_cancellations
        (id,company_id,application_id,schedule_id,starts_at,cancelled_at,reason,source,invalidated_links,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(company_id,application_id,schedule_id) DO NOTHING""",
        (cancel_id, company_id, application_id, schedule_id or ("none:" + moment), starts_at, moment, reason,
         source, links, stamp()))
    if cursor.rowcount != 1:
        return None
    if source != "withdrawal":
        body = (f"{SOURCE_LABELS[source]} iptal edildi. İptal zamanı: {local_text(moment)}."
                + (f" Randevu: {local_text(starts_at)}." if starts_at else "")
                + (f" Gerekçe: {reason}" if reason else " Gerekçe belirtilmedi.")
                + (" Başlamamış mülakat bağlantısı geçersiz kılındı." if links else "")
                + " Başvuru açık; aday yeni saat seçerse yeni mülakat bağlantısı gönderilir.")
        notify_hr(cursor, company_id, application_id, "appointment_cancelled", cancel_id, body, email=email)
    return cancel_id


# --------------------------------------------------------------------------- adaylıktan çekilme
def withdraw(company_id, application_id, *, source, reason=None, user_id=None, reported_at=None, email_hr=True,
             notify_candidate=False):
    """Başvuruyu 'Aday çekildi' olarak kapatır. CV, ATS ve mülakat geçmişi korunur. İdempotent."""
    reason = clean_reason(reason, 1000)
    moment = reported_at or stamp()
    with recruitment.write(company_id) as cursor:
        cursor.execute("SELECT stage,closure,revision FROM ats_applications WHERE company_id=? AND id=?",
                       (company_id, application_id))
        app = cursor.fetchone()
        if not app:
            raise HTTPException(404, "Başvuru bulunamadı.")
        cursor.execute("SELECT 1 FROM flow_candidate_withdrawals WHERE company_id=? AND application_id=?",
                       (company_id, application_id))
        if cursor.fetchone():
            return {"status": "already_withdrawn"}
        if app["closure"] and app["closure"] != "withdrawn":
            raise HTTPException(409, "Başvuru başka bir nedenle kapatılmış; adaylıktan çekilme kaydedilemez.")
        cursor.execute("""SELECT 1 FROM interview_links WHERE company_id=? AND application_id=? AND status='started'
            LIMIT 1""", (company_id, application_id))
        started = cursor.fetchone() is not None
        actor = SimpleNamespace(company_id=company_id, user_id=user_id or 0, role="hr_manager", permissions=())
        if app["closure"] != "withdrawn":
            import ats_workflow
            ats_workflow.move(actor, application_id, ats_workflow.Move(stage=app["stage"], revision=app["revision"],
                                                                       closure="withdrawn"), active_cursor=cursor)
        cursor.execute("""SELECT id FROM ats_schedules WHERE company_id=? AND application_id=? AND status='planned'""",
                       (company_id, application_id))
        for row in cursor.fetchall():
            cursor.execute("""UPDATE ats_schedules SET status='cancelled',revision=revision+1
                WHERE company_id=? AND id=? AND status='planned'""", (company_id, row["id"]))
            record_cancellation(cursor, company_id, application_id, row["id"], source="withdrawal",
                                reason="Adaylıktan çekilme", cancelled_at=moment, email=False)
        links = invalidate_links(cursor, company_id, application_id)
        cursor.execute("""UPDATE flow_booking_jobs SET status='withdrawn',schedule_id=NULL,error_code=NULL,updated_at=?
            WHERE company_id=? AND application_id=?""", (stamp(), company_id, application_id))
        cursor.execute("""UPDATE flow_candidate_notices SET status='cancelled',updated_at=? WHERE company_id=?
            AND application_id=? AND status IN ('prepared','retry')""", (stamp(), company_id, application_id))
        cursor.execute("""UPDATE flow_candidate_appointment SET confirmed_at=NULL,confirmed_on=NULL,updated_at=?
            WHERE company_id=? AND application_id=?""", (stamp(), company_id, application_id))
        withdrawal_id = uuid4().hex
        cursor.execute("""INSERT INTO flow_candidate_withdrawals
            (id,company_id,application_id,source,reason,reported_at,recorded_by,created_at)
            VALUES(?,?,?,?,?,?,?,?)""", (withdrawal_id, company_id, application_id, source, reason, moment,
                                         user_id, stamp()))
        body = (("Aday, başvuru takip sayfasından adaylık sürecinden çekildi." if source == "candidate" else
                 "İK, adayın adaylık sürecinden çekildiğini kaydetti.")
                + f" Bildirim zamanı: {local_text(moment)}."
                + (f" Gerekçe: {reason}" if reason else " Gerekçe belirtilmedi.")
                + (" Başlamamış mülakat bağlantısı geçersiz kılındı." if links else "")
                + (" Uyarı: devam eden bir mülakat oturumu vardı; kayıt korunuyor." if started else "")
                + " CV, ATS ve mülakat geçmişi korunur.")
        notify_hr(cursor, company_id, application_id, "candidate_withdrawn", withdrawal_id, body,
                  email=email_hr and source == "candidate")
        recruitment.record(cursor, actor, "candidate_withdrawn", application_id)
    return {"status": "withdrawn", "invalidated_links": links}


class WithdrawRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(default="", max_length=1000)
    reported_on: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


def hr_withdraw(actor, application_id, body: WithdrawRequest):
    if actor.role not in recruitment.MANAGERS:
        raise HTTPException(403, "Adaylıktan çekilmeyi yalnızca İK yöneticisi kaydedebilir.")
    import ats
    with closing(get_connection()) as db:
        ats.application(db.cursor(), actor, application_id)  # firma kapsamı
    reported = None
    if body.reported_on:
        day = datetime.strptime(body.reported_on, "%Y-%m-%d").replace(hour=12, tzinfo=LOCAL)
        if day > datetime.now(LOCAL) + timedelta(days=1):
            raise HTTPException(422, "Bildirim tarihi gelecekte olamaz.")
        reported = day.astimezone(timezone.utc).isoformat()
    return withdraw(actor.company_id, application_id, source="hr", reason=body.reason, user_id=actor.user_id,
                    reported_at=reported, email_hr=False)


def candidate_withdraw(token, reason, confirmed):
    """Başvuru takip sayfasından adaylıktan çekilme (randevu iptalinden ayrı, açık onay ister)."""
    if confirmed != "1":
        raise HTTPException(422, "Adaylıktan çekilmek için onay kutusunu işaretleyin.")
    import hr_flow_automation
    with closing(get_connection()) as db:
        tenant, app_id = hr_flow_automation._tracking_row(db.cursor(), token)
    return withdraw(tenant, app_id, source="candidate", reason=reason)


# --------------------------------------------------------------------------- İK paneli
def history(cursor, company_id, application_id):
    cursor.execute("""SELECT schedule_id,starts_at,cancelled_at,reason,source,invalidated_links
        FROM flow_appointment_cancellations WHERE company_id=? AND application_id=? ORDER BY cancelled_at""",
        (company_id, application_id))
    cancellations = [dict(r) | {"source_label": SOURCE_LABELS.get(r["source"], r["source"])} for r in cursor.fetchall()]
    cursor.execute("""SELECT source,reason,reported_at,recorded_by FROM flow_candidate_withdrawals
        WHERE company_id=? AND application_id=?""", (company_id, application_id))
    row = cursor.fetchone()
    withdrawal = dict(row) | {"source_label": "Aday" if row["source"] == "candidate" else "İK kaydı"} if row else None
    return cancellations, withdrawal


def list_notifications(actor, limit=50):
    with closing(get_connection()) as db:
        cursor = db.cursor()
        cursor.execute("""SELECT id,application_id,kind,title,body,created_at,read_at,email_status
            FROM flow_hr_notifications WHERE company_id=? ORDER BY created_at DESC LIMIT ?""",
            (actor.company_id, limit))
        items = [dict(r) for r in cursor.fetchall()]
    return {"unread": sum(1 for i in items if not i["read_at"]), "items": items}


def mark_read(actor, notification_id):
    with recruitment.write(actor.company_id) as cursor:
        cursor.execute("""UPDATE flow_hr_notifications SET read_at=?,read_by=? WHERE company_id=? AND id=?
            AND read_at IS NULL""", (stamp(), actor.user_id, actor.company_id, notification_id))
        changed = cursor.rowcount
        if not changed:
            cursor.execute("SELECT 1 FROM flow_hr_notifications WHERE company_id=? AND id=?",
                           (actor.company_id, notification_id))
            if not cursor.fetchone():
                raise HTTPException(404, "Bildirim bulunamadı.")
    return {"read": True}


# --------------------------------------------------------------------------- İK e-postası (kuyruk)
def _recipients(row):
    """Yetkili İK yöneticilerinin e-posta adresleri (CONTROL; yöneticinin güncel yetkisiyle)."""
    import control_integration as control
    portal = control.Portal(row["slug"], row["origin"])
    result = control.control_call(portal, "hr_recipients", id=str(row["manager_id"]), version=row["access_version"])
    emails = sorted({str(u.get("email", "")).strip().lower() for u in result.get("users", []) if u.get("email")})
    return emails


def process_emails(send=None, resolve=None, limit=10):
    """Bekleyen İK bildirim e-postalarını gönderir; geçici hatada artan beklemeyle tekrar dener."""
    if send is None:
        from services import invite_email
        send = invite_email.send_notice
    resolve = resolve or _recipients
    now = stamp()
    processed = 0
    with closing(get_connection()) as db:
        cursor = db.cursor()
        cursor.execute("""SELECT * FROM flow_hr_notifications WHERE email_status='pending'
            AND (email_next_at IS NULL OR email_next_at<=?) ORDER BY created_at LIMIT ?""", (now, limit))
        rows = [dict(r) for r in cursor.fetchall()]
    for row in rows:
        with recruitment.write(row["company_id"]) as cursor:
            cursor.execute("""UPDATE flow_hr_notifications SET email_status='sending' WHERE id=?
                AND email_status='pending'""", (row["id"],))
            if cursor.rowcount != 1:
                continue
        processed += 1
        try:
            recipients = resolve(row)
            if not recipients:
                raise LookupError("Yetkili İK alıcısı bulunamadı")
            subject = "ERNASA HR FLOW · " + row["title"]
            body = (row["body"] + "\n\nAyrıntılar için ERNASA HR FLOW → İK Karar Merkezi'ni açın."
                    "\nBu e-posta otomatik bilgilendirmedir; işe alım kararı içermez.")
            for email in recipients:
                send(email, subject, body,
                     idempotency_key="ernasa-hr-" + row["id"] + "-" + hashlib.sha256(email.encode()).hexdigest()[:10])
            final = ("sent", None, row["email_attempts"] + 1, None)
        except Exception as error:
            attempts = row["email_attempts"] + 1
            LOG.warning("FLOW HR notification email deferred (%s)", type(error).__name__)
            message = (str(error)[:200] if isinstance(error, LookupError) else type(error).__name__)
            if attempts >= EMAIL_MAX_ATTEMPTS:
                final = ("failed", message, attempts, None)
            else:
                final = ("pending", message, attempts,
                         stamp(datetime.now(timezone.utc) + timedelta(minutes=2 ** attempts)))
        with recruitment.write(row["company_id"]) as cursor:
            cursor.execute("""UPDATE flow_hr_notifications SET email_status=?,email_error=?,email_attempts=?,
                email_next_at=? WHERE id=?""", (*final, row["id"]))
    return processed
