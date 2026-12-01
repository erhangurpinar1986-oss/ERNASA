"""ERNASA HR FLOW: aday iletişim bilgilerinin (ad soyad, e-posta, telefon) yetkili İK tarafından düzeltilmesi.

İlkeler
* Aynı aday kaydı güncellenir; yeni aday veya başvuru oluşturulmaz. CV, ATS sonucu, mülakat
  geçmişi ve karar kayıtları değişmez.
* Firma (kurum) izolasyonu: başvuru yalnızca işlemi yapan yöneticinin firmasında aranır.
* Mükerrer e-posta: aynı firmada başka bir aday kaydında (veya doğrulama bekleyen çakışma
  kaydında) kullanılan adres reddedilir.
* Bekleyen gönderimler: aday bildirimleri ve uygunluk e-postaları alıcıyı gönderim anında aday
  kaydından okur; ayrıca başlamamış mülakat bağlantılarındaki alıcı kopyası güncellenir ve geçersiz
  adres değiştiğinde son 7 günde başarısız olan bildirimler yeni adrese yeniden kuyruğa alınır.
* Her değişiklik eski/yeni değerleriyle işlem geçmişine yazılır.
"""
import json
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

import ats
import recruitment
from services import invite_email

PENDING_LINK_STATES = ("waiting", "created", "opened")
REQUEUE_WINDOW = timedelta(days=7)
FIELD_LABELS = {"name": "Ad soyad", "email": "E-posta", "phone": "Telefon"}


class CandidateContact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=160)
    email: str = Field(min_length=3, max_length=254)
    phone: str = Field(default="", max_length=40)
    # Ekranda görülen e-posta: arada başka biri değiştirdiyse üzerine yazılmaz.
    expected_email: str | None = Field(default=None, max_length=254)
    resend_invitation: bool = False


def normalize_email(value):
    email = (value or "").strip().lower()
    problem = invite_email.recipient_problem(email)
    if problem:
        raise HTTPException(422, problem.replace("Adayın e-posta adresi geçersiz.", "Geçerli bir e-posta adresi girin."))
    return email


def normalize_phone(value):
    phone = " ".join((value or "").split())
    if not phone:
        return ""
    if not re.fullmatch(r"\+?[0-9 ()\-]{7,32}", phone) or not 7 <= len(re.sub(r"\D", "", phone)) <= 15:
        raise HTTPException(422, "Geçerli bir telefon numarası girin (en az 7, en fazla 15 rakam).")
    return phone


def require_manager(actor):
    if actor.role not in recruitment.MANAGERS:
        raise HTTPException(403, "Aday bilgilerini yalnızca yetkili İK yöneticisi düzenleyebilir.")


def update_contact(actor, application_id, fields: CandidateContact):
    """Aday kaydını tek işlemde günceller. Yeniden gönderim bu işlemden SONRA ayrı yapılır;
    gönderim başarısız olsa bile düzeltilen bilgiler korunur."""
    require_manager(actor)
    name = ats.validate_candidate_name(fields.name)
    email = normalize_email(fields.email)
    phone = normalize_phone(fields.phone)
    stamp = ats.now()
    with recruitment.write(actor.company_id) as cursor:
        app = ats.application(cursor, actor, application_id)  # firma (ve personel kapsamı) kontrolü
        candidate_id = app["candidate_id"]
        current = {"name": app["name"], "email": (app["email"] or app["identity_conflict_email"] or ""),
                   "phone": app["phone"] or ""}
        if fields.expected_email is not None and fields.expected_email.strip().lower() != current["email"].lower():
            raise HTTPException(409, "Aday bilgileri başka bir işlemle değişti. Ekranı yenileyip tekrar deneyin.")
        wanted = {"name": name, "email": email, "phone": phone}
        changes = {key: {"old": current[key], "new": wanted[key]}
                   for key in wanted if current[key] != wanted[key]}
        conflict_pending = bool(app["identity_conflict_email"])
        email_changed = "email" in changes or conflict_pending
        if email_changed:
            cursor.execute("""SELECT 1 FROM ats_candidates c
                LEFT JOIN ats_candidate_email_conflicts e ON e.candidate_id=c.id AND e.company_id=c.company_id
                WHERE c.company_id=? AND c.id<>? AND (lower(c.email)=? OR lower(e.reported_email)=?) LIMIT 1""",
                (actor.company_id, candidate_id, email, email))
            if cursor.fetchone():
                raise HTTPException(409, "Bu e-posta adresi başka bir aday kaydında kullanılıyor. "
                                         "Mükerrer kayıt oluşturulmadı.")
        if not changes and not conflict_pending:
            return {"changed": False, "changes": {}, "candidate_id": candidate_id,
                    "application": {"name": name, "email": email, "phone": phone}, "pending": {}}
        cursor.execute("UPDATE ats_candidates SET name=?,email=?,phone=? WHERE company_id=? AND id=?",
                       (name, email, phone, actor.company_id, candidate_id))
        if cursor.rowcount != 1:
            raise HTTPException(409, "Aday kaydı güncellenemedi. Ekranı yenileyin.")
        if conflict_pending:  # doğrulanmış adresle çakışma kaydı kapanır
            cursor.execute("DELETE FROM ats_candidate_email_conflicts WHERE company_id=? AND candidate_id=?",
                           (actor.company_id, candidate_id))
        # Adayın tüm başvuruları (aynı kişi, farklı pozisyonlar) — kayıtlar silinmez, yalnız alıcı kopyası.
        cursor.execute("SELECT id FROM ats_applications WHERE company_id=? AND candidate_id=?",
                       (actor.company_id, candidate_id))
        app_ids = [row["id"] for row in cursor.fetchall()]
        links = notices = 0
        for app_id in app_ids:
            cursor.execute(f"""UPDATE interview_links SET name=?,email=?,phone=?
                WHERE company_id=? AND application_id=? AND status IN ({",".join("?" * len(PENDING_LINK_STATES))})""",
                (name, email, phone, actor.company_id, app_id, *PENDING_LINK_STATES))
            links += max(cursor.rowcount, 0)
            if email_changed:
                cutoff = (datetime.now(timezone.utc) - REQUEUE_WINDOW).isoformat()
                cursor.execute("""UPDATE flow_candidate_notices SET status='prepared',error_code=NULL,
                    next_attempt_at=?,updated_at=? WHERE company_id=? AND application_id=?
                    AND status='failed' AND created_at>=?""",
                    (stamp, stamp, actor.company_id, app_id, cutoff))
                notices += max(cursor.rowcount, 0)
                cursor.execute("""UPDATE flow_delivery_errors SET resolved_at=? WHERE company_id=?
                    AND application_id=? AND resolved_at IS NULL AND kind='notice'""", (stamp, actor.company_id, app_id))
        change_id = uuid4().hex
        cursor.execute("""INSERT INTO ats_candidate_contact_changes
            (id,company_id,candidate_id,application_id,user_id,changes_json,resend,created_at)
            VALUES(?,?,?,?,?,?,NULL,?)""",
            (change_id, actor.company_id, candidate_id, application_id, actor.user_id,
             json.dumps(changes, ensure_ascii=False), stamp))
        recruitment.record(cursor, actor, "candidate_contact_updated", candidate_id)
    return {"changed": True, "change_id": change_id, "candidate_id": candidate_id,
            "changes": {key: True for key in changes}, "email_changed": email_changed,
            "application": {"name": name, "email": email, "phone": phone},
            "pending": {"interview_links_updated": links, "notices_requeued": notices}}


def mark_resend(actor, change_id, result):
    """Yeniden gönderim sonucunu aynı geçmiş kaydına ekler (bağlantının kendisi saklanmaz)."""
    summary = {"kind": result.get("kind"), "email": (result.get("email") or {}).get("status"),
               "at": ats.now()}
    with recruitment.write(actor.company_id) as cursor:
        cursor.execute("UPDATE ats_candidate_contact_changes SET resend=? WHERE id=? AND company_id=?",
                       (json.dumps(summary, ensure_ascii=False), change_id, actor.company_id))


def record_standalone_resend(actor, application_id, result):
    with recruitment.write(actor.company_id) as cursor:
        app = ats.application(cursor, actor, application_id)
        cursor.execute("""INSERT INTO ats_candidate_contact_changes
            (id,company_id,candidate_id,application_id,user_id,changes_json,resend,created_at)
            VALUES(?,?,?,?,?,?,?,?)""",
            (uuid4().hex, actor.company_id, app["candidate_id"], application_id, actor.user_id, "{}",
             json.dumps({"kind": result.get("kind"), "email": (result.get("email") or {}).get("status"),
                         "at": ats.now()}, ensure_ascii=False), ats.now()))


def history(cursor, company_id, candidate_id):
    cursor.execute("""SELECT changes_json,resend,user_id,created_at FROM ats_candidate_contact_changes
        WHERE company_id=? AND candidate_id=? ORDER BY created_at""", (company_id, candidate_id))
    items = []
    for row in cursor.fetchall():
        try:
            changes = json.loads(row["changes_json"] or "{}")
            resend = json.loads(row["resend"]) if row["resend"] else None
        except (TypeError, ValueError):
            changes, resend = {}, None
        items.append({"changes": [{"field": key, "label": FIELD_LABELS.get(key, key),
                                   "old": value.get("old"), "new": value.get("new")}
                                  for key, value in changes.items()],
                      "resend": resend, "user_id": row["user_id"], "created_at": row["created_at"]})
    return items
